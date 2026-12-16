"""WebSocket server that talks to the clients.

Runs an asyncio loop in a background thread. The GUI calls the public
methods from its own thread; events go back through the notify callback
(kind, serial, payload), which the GUI turns into Qt signals.
"""

import asyncio
import errno
import hmac
import logging
import threading
import time
import uuid

from .. import __version__
from ..common import jobs as J
from ..common import protocol
from ..common.discovery import Advertiser
from . import labdoo, present
from .tasks import TaskQueue

log = logging.getLogger(__name__)


# "address already in use" on Linux/macOS and from Winsock
ADDRESS_IN_USE = {errno.EADDRINUSE, 10048}


class PortInUse(RuntimeError):
    """Another program, usually a server already running, holds the port."""

    def __init__(self, port):
        super().__init__(f"port {port} is in use")
        self.port = port


class Backend:
    BIND_ATTEMPTS = 10  # one second apart

    def __init__(self, cfg, db, notify):
        self.cfg = cfg
        self.db = db
        self.notify = notify
        self.loop = None
        self.thread = None
        self.clients = {}  # serial -> websocket
        self.stages = {}  # serial -> stage name (live)
        self.jobs = {}  # serial -> {job id: job} running on the laptop (tests, wipe, installation, info)
        self.progress = {}  # serial -> shred progress 0..1, None if unknown
        self.eta = {}  # serial -> estimated seconds left of the shred or installation, None if unknown
        self.install = {}  # serial -> details of the running installation (item, fragments, rate)
        self.tasks = TaskQueue(db, self, notify, recover=False)
        if getattr(cfg, "cert", None) is None:
            from .tls import ServerCert

            cfg.cert = ServerCert.ephemeral()  # tests and tools; the server makes a lasting one
        self.cert = cfg.cert
        self.advertiser = None
        self.ready = threading.Event()
        self.error = None

    # ------------------------------------------------------------ lifecycle

    def start(self):
        self.tasks.start()
        self.thread = threading.Thread(target=self._run, name="backend", daemon=True)
        self.thread.start()
        self.ready.wait(10)
        if isinstance(self.error, PortInUse):
            raise self.error
        if self.error:
            raise RuntimeError(self.error)
        self.set_advertise(self.cfg.advertise)

    def set_advertise(self, on):
        """Announce the server on the network (mDNS and UDP broadcast) or
        stop announcing it; the laptops then use the address on the stick."""
        self.cfg.advertise = bool(on)
        if on and self.advertiser is None:
            self.advertiser = Advertiser(self.cfg.port)
            self.advertiser.start()
        elif not on and self.advertiser is not None:
            self.advertiser.stop()
            self.advertiser = None

    def stop(self):
        if self.advertiser:
            self.advertiser.stop()
        if self.loop:
            self.loop.call_soon_threadsafe(self.loop.stop)

    def _run(self):
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_until_complete(self._serve())
        except Exception as exc:
            log.error("cannot listen on %s:%d: %s", self.cfg.bind, self.cfg.port, exc)
            self.error = (
                exc if isinstance(exc, PortInUse) else f"cannot listen on {self.cfg.bind}:{self.cfg.port}: {exc}"
            )
            self.ready.set()
            return
        self.ready.set()
        self.loop.run_forever()

    def skip_tests(self, serial):
        """True: the client only reads its information on this boot (tested
        before, or automatic tests are off; "Re-run checks" tests it)."""
        return present.tested_before(self.db.get(serial)) or not getattr(self.cfg, "auto_test", True)

    async def _serve(self):
        from websockets.asyncio.server import serve

        # Retry for a moment: after "restart as administrator" the old
        # instance may still hold the port
        for attempt in range(10):
            try:
                self.server = await serve(
                    self._handler,
                    self.cfg.bind,
                    self.cfg.port,
                    ping_interval=10,
                    ping_timeout=30,
                    max_size=2**24,
                    ssl=self.cert.context,
                )
                break
            except OSError as exc:
                if attempt == self.BIND_ATTEMPTS - 1:
                    if exc.errno in ADDRESS_IN_USE:
                        raise PortInUse(self.cfg.port) from exc
                    raise
                await asyncio.sleep(1)
        # The port is ours, so no other server uses this database: tasks that
        # ran when the server closed are lost now. No await before this, so no
        # laptop reaches the task list first.
        self.tasks.recover()
        log.info("listening on %s:%d (TLS, certificate %s)", self.cfg.bind, self.cfg.port, self.cert.fingerprint[:16])

    # ------------------------------------------------------------ public API (any thread)

    def is_online(self, serial):
        return serial in self.clients

    def online(self):
        return set(self.clients)

    def running_jobs(self, serial):
        """The jobs running on the laptop, as it reported them."""
        return list(self.jobs.get(serial, {}).values())

    def doing(self, serial, kind):
        """The laptop runs a job of this kind."""
        return any(j["kind"] == kind for j in self.jobs.get(serial, {}).values())

    def _set_jobs(self, serial, jobs):
        self.jobs[serial] = {j["id"]: j for j in jobs if j["state"] == J.RUNNING}

    def _job(self, serial, job):
        running = self.jobs.setdefault(serial, {})
        if job["state"] == J.RUNNING:
            running[job["id"]] = job
        else:
            running.pop(job["id"], None)

    def _labdoo_id_from_cache(self, serial):
        """Take the Labdoo ID from the cached labdoo.org list when exactly one
        dootronic has this serial."""
        if not getattr(self.cfg, "labdoo_online", False):
            return
        try:
            dev = self.db.get(serial)
            if dev is None or dev.get("labdoo_id"):
                return
            index = labdoo.cached_index()
            found = index.find(serial) if index else []
            if len(found) == 1:
                self.db.set_labdoo(serial, found[0]["id"], found[0].get("status") or None)
                log.info("%s is Labdoo ID %s", serial, found[0]["id"])
        except Exception:
            log.exception("Labdoo ID lookup failed for %s", serial)

    def send_command(self, serial, action, command_id=None, **params):
        """Send a command (command_id: chosen by the caller, e.g. the task
        list, which records it first). Returns the id, or None if offline."""
        if serial not in self.clients:
            return None
        cid = command_id or uuid.uuid4().hex[:12]
        self.db.add_command(cid, serial, action, params)
        msg = protocol.encode("command", id=cid, action=action, **params)
        fut = asyncio.run_coroutine_threadsafe(self._send(serial, msg, cid), self.loop)
        try:
            fut.result(5)
        except Exception as exc:
            self.db.finish_command(cid, None, f"send failed: {exc}")
            self.notify("command_done", serial, {"id": cid})
            return None
        self.notify("command_sent", serial, {"id": cid, "action": action, "params": params})
        return cid

    async def _send(self, serial, msg, cid):
        ws = self.clients.get(serial)
        if ws is None:
            raise RuntimeError("device went offline")
        await ws.send(msg)

    # ------------------------------------------------------------ connection handler

    async def _handler(self, ws):
        peer = ws.remote_address[0] if ws.remote_address else None
        serial = None
        try:
            raw = await asyncio.wait_for(ws.recv(), 20)
            hello = protocol.decode(raw)
            if hello.get("type") != "hello" or not hello.get("serial"):
                await ws.send(protocol.encode("reject", reason="expected hello"))
                return
            if getattr(self.cfg, "authenticate", True) and not hmac.compare_digest(
                str(hello.get("token", "")), str(self.cfg.token)
            ):
                log.warning("rejected %s: wrong token", peer)
                await ws.send(protocol.encode("reject", reason="wrong token"))
                return
            serial = str(hello["serial"])
            old = self.clients.get(serial)
            if old is not None and old is not ws:
                log.info("%s reconnected, closing old connection", serial)
                await old.close()
            self.clients[serial] = ws
            self.db.adopt_import(serial, labdoo.same_serial)
            self.db.touch(serial, hello.get("hostname"), peer)
            self._labdoo_id_from_cache(serial)
            client_version = hello.get("version")
            if client_version:
                self.db.update_report(serial, {"client_version": str(client_version)})
            skip = self.skip_tests(serial)
            self.jobs[serial] = {}
            self.tasks.event("online", serial, {"run": hello.get("run")})
            await ws.send(
                protocol.encode(
                    "welcome",
                    server_time=time.time(),
                    version=__version__,
                    protocol=protocol.PROTOCOL_VERSION,
                    tested=skip,
                    stress_seconds=protocol.STRESS_SECONDS,
                )
            )
            log.info("%s connected from %s (client %s)", serial, peer, client_version or "unknown")
            self.notify("online", serial, {"ip": peer, "version": client_version})

            async for raw in ws:
                try:
                    msg = protocol.decode(raw)
                except ValueError:
                    continue
                try:
                    self._dispatch(serial, msg)
                except Exception:
                    # unexpected content from another client version: skip the message
                    log.exception("%s: could not handle %s message", serial, msg.get("type"))
        except Exception as exc:
            log.info("connection %s (%s) ended: %s", serial, peer, exc)
        finally:
            if serial and self.clients.get(serial) is ws:
                del self.clients[serial]
                stage = self.stages.pop(serial, None)
                self.jobs.pop(serial, None)
                self.progress.pop(serial, None)
                self.eta.pop(serial, None)
                self.install.pop(serial, None)
                if stage in ("stress_test", "shredding", "collecting", "installing"):
                    self.db.mark_lost(serial, stage)
                    self._incident(serial, f"connection lost during {stage}")
                self.tasks.event("offline", serial)
                self.notify("offline", serial, {"stage": stage})
                log.info("%s disconnected", serial)

    def _incident(self, serial, text):
        dev = self.db.get(serial)
        incidents = list((dev or {}).get("report", {}).get("incidents") or [])
        incidents.append(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}")
        self.db.update_report(serial, {"incidents": incidents})

    def _dispatch(self, serial, msg):
        t = msg["type"]
        if t == "stage":
            stage = msg.get("stage")
            if self.stages.get(serial) in ("shredding", "installing") and stage in (
                "collecting",
                "stress_test",
                "done",
            ):
                # the checks still running next to a wipe or installation: that
                # stays the stage, the check results show up in the tests anyway
                log.debug("%s: %s during the wipe", serial, stage)
                self.notify("report", serial, {"sections": []})
                return
            self.stages[serial] = stage
            if stage in ("shredding", "installing"):
                self.progress[serial] = msg.get("progress")
                eta = msg.get("eta")
                self.eta[serial] = eta if isinstance(eta, (int, float)) and eta >= 0 else None
                if stage == "installing" and isinstance(msg.get("install"), dict):
                    self.install[serial] = msg["install"]
            else:
                self.progress.pop(serial, None)
                self.eta.pop(serial, None)
                self.install.pop(serial, None)
            self.db.set_stage(serial, stage, msg.get("detail"))
            self.notify("stage", serial, {"stage": stage, "detail": msg.get("detail"), "progress": msg.get("progress")})
        elif t == "report":
            data = msg.get("data") or {}
            if not isinstance(data, dict):
                return
            data.pop("incidents", None)  # server owned
            self.db.update_report(serial, data, replace=bool(msg.get("full")))
            self.notify("report", serial, {"sections": list(data)})
        elif t == "jobs":
            jobs = [j for j in (J.valid(x) for x in msg.get("jobs") or []) if j]
            self._set_jobs(serial, jobs)
            self.tasks.event("jobs", serial, {"run": msg.get("run"), "jobs": jobs})
            self.notify("jobs", serial, {})
        elif t == "job":
            job = J.valid(msg.get("job"))
            if job is None:
                return
            self._job(serial, job)
            self.tasks.event("job", serial, {"job": job})
            self.notify("jobs", serial, {})
        elif t == "job_output":
            self.tasks.event("output", serial, {"id": msg.get("id"), "text": str(msg.get("text") or "")})
        elif t == "cmd_output":
            self.db.append_output(msg.get("id"), msg.get("text", ""))
            self.tasks.event("output", serial, {"id": msg.get("id"), "text": str(msg.get("text") or "")})
            self.notify("command_output", serial, {"id": msg.get("id"), "text": msg.get("text", "")})
        elif t == "cmd_done":
            self.db.finish_command(msg.get("id"), msg.get("rc"), msg.get("error"))
            self.tasks.event(
                "cmd_done",
                serial,
                {"id": msg.get("id"), "rc": msg.get("rc"), "error": msg.get("error"), "busy": bool(msg.get("busy"))},
            )
            self.notify(
                "command_done",
                serial,
                {
                    "id": msg.get("id"),
                    "rc": msg.get("rc"),
                    "error": msg.get("error"),
                    "result": msg.get("result"),
                    "busy": bool(msg.get("busy")),
                },
            )
        elif t == "checkpoint":
            # a wipe's or installation's last state: the task resumes from it
            state = msg.get("state")
            if not isinstance(state, dict):
                return
            self.tasks.event("checkpoint", serial, {"id": msg.get("job"), "state": state})
            if msg.get("kind") == J.INSTALL:
                self._install_state(serial, state)

    def _install_state(self, serial, state):
        self.db.set_install_state(serial, state)
        if state.get("finished") and not state.get("error"):
            dev = self.db.get(serial) or {}
            self.db.set_installed(serial, installed_after(dev.get("installed"), state))
        self.notify("install_state", serial, {"finished": bool(state.get("finished")), "error": state.get("error")})


def installed_after(before, state):
    """What is on the laptop after a finished installation: a new image
    replaces everything, a language package alone is added."""
    plan = state.get("plan") or {}
    image = (plan.get("image") or {}).get("name")
    lst = (plan.get("content") or {}).get("list")
    out = {} if image or not isinstance(before, dict) else dict(before)
    if image:
        out["image"] = image
    if state.get("os"):
        out["os"] = state["os"]
    content = [] if image else list(out.get("content") or [])
    if lst and lst not in content:
        content.append(lst)
    out["content"] = content
    out["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return out
