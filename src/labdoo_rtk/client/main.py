"""Labdoo Remote Toolkit Client.

Runs unattended on the laptop: joins the Wi-Fi, finds the server, runs the
hardware checks and keeps a connection open for commands. Nothing about the
laptop is written to disk, the same stick is used on many machines.
"""

import argparse
import asyncio
import json
import logging
import multiprocessing
import os
import subprocess
import sys
import threading
import time
import uuid

from .. import __version__
from ..common import discovery, fmt, protocol, tls
from ..common import jobs as J
from ..common import version as versions
from . import checks, config, control, install, shred, sound, wifi
from .collectors import battery, storage, system
from .jobs import Busy, Jobs
from .util import IS_LINUX, clean_env, info_once

log = logging.getLogger("labdoo_rtk.client")


def _wrong_server(exc):
    """The exception (or what caused it) is a certificate mismatch."""
    seen = 0
    while exc is not None and seen < 5:
        if isinstance(exc, tls.WrongServer):
            return True
        exc, seen = exc.__cause__ or exc.__context__, seen + 1
    return False


class Client:
    def __init__(self, cfg):
        self.cfg = cfg
        self.loop = None
        self.ws = None
        self.queue = None
        self.serial_info = system.serial_number()
        self.serial = self.serial_info[0]
        self.stage = ("connected", "", None)
        self.report = {}
        self.wifi_iface = None
        self.lock = threading.Lock()
        self.run_id = uuid.uuid4().hex[:12]  # this run of the client: the server tells a restarted laptop by it
        self.jobs = Jobs(self._report_job)  # tests, wipe, installation (one wipe or installation at a time)
        self.shred_stop = threading.Event()
        self.install_stop = threading.Event()
        self.halt = {}  # job kind -> "pause" or "cancel" while it is being halted
        self.checks_stop = threading.Event()  # "Stop tests" on the server
        self.server = None
        self.server_host = None  # address of the server we are connected to
        self.server_port = None
        self.override = None  # (host, port) from the console's "connect"
        self.wake = None  # asyncio.Event: stop waiting and connect again
        self.stage_eta = None
        self.local = {}  # id -> emit(event) for commands from the console
        self.activity = {}  # job kind -> last stage of it, for the console's status line
        self._reported = set()
        self.started = False
        self.registered = False
        self.offline = False  # console "disconnect": no connection to the server until "reconnect"

    # ------------------------------------------------------------ outgoing

    def send(self, msg_type, **fields):
        """Thread-safe send. Dropped if not connected; the full state is
        resent on reconnect."""
        if msg_type in ("cmd_output", "cmd_done") and str(fields.get("id", "")).startswith("local:"):
            emit = self.local.pop(fields["id"]) if msg_type == "cmd_done" else self.local.get(fields["id"])
            if emit is not None:
                emit(dict(fields, type=msg_type))
            if msg_type == "cmd_output" and self.jobs.get(fields["id"]):
                # a job started in the console: its messages go to its task on the server too
                self.send("job_output", id=fields["id"], text=fields.get("text") or "")
            return
        if self.loop is None or self.queue is None:
            return
        data = protocol.encode(msg_type, **fields)
        self.loop.call_soon_threadsafe(self._enqueue, data)

    def _enqueue(self, data):
        if self.ws is not None:
            self.queue.put_nowait(data)

    def set_stage(self, stage, detail="", progress=None, quiet=False, eta=None, **extra):
        self.stage = (stage, detail, progress)
        self.stage_eta = eta
        kind = JOB_OF_STAGE.get(stage)
        if kind == J.TESTS and self.jobs.of_kind(J.INFO):
            kind = J.INFO
        if kind:
            self.activity[kind] = {
                "stage": stage,
                "detail": detail,
                "progress": progress,
                "eta": eta,
                "install": extra.get("install"),
            }
            job = self.jobs.of_kind(kind)
            if job and kind == J.TESTS and not quiet:  # the information read is no task
                self._job_output(job["id"], _stage_line(stage, detail) + "\n")
        if not quiet:
            log.info("%s", _stage_line(stage, detail), extra={"kind": "stage"})
        # eta: estimated seconds left while wiping or installing
        self.send("stage", stage=stage, detail=detail, progress=progress, eta=eta, **extra)

    def send_report(self, part):
        with self.lock:
            self.report.update(part)
        # the battery is re-sent every few minutes; show it once
        repeat = set(part) <= {"battery"} and "battery" in self._reported
        self._reported.update(part)
        for k, v in part.items():
            if k not in QUIET_KEYS:
                (log.debug if repeat else log.info)("%s", _summary(k, v), extra={"kind": "result"})
        self.send("report", data=part)

    # ------------------------------------------------------------ jobs

    def _report_job(self, job):
        """A job started or ended: tell the server (dropped while offline;
        the list of all jobs goes out again after connecting)."""
        log.debug("job %s %s: %s%s", job["id"], job["kind"], job["state"], f" ({job['error']})" if job["error"] else "")
        self.send("job", job=job)

    def _job_output(self, job_id, text):
        """A message of a job for its task on the server (a console job's
        goes to the console as well, see send)."""
        self.send("job_output" if str(job_id).startswith("auto:") else "cmd_output", id=job_id, text=text)

    # ------------------------------------------------------------ checks

    def start_checks(self, tests=True, job_id=None, origin="auto"):
        """Run the checks in the background as a job ("tests", or "info"
        when only the information is read). Raises Busy while they run."""
        kind = J.TESTS if tests else J.INFO
        job = self.jobs.start(job_id or self.jobs.new_id("auto"), kind, origin)
        self.checks_stop.clear()
        threading.Thread(target=self._run_checks, args=(job, tests), daemon=True).start()
        return job

    def _run_checks(self, job, tests=True):
        try:
            completed = checks.run_all(
                self.cfg,
                self.serial_info,
                self.wifi_iface,
                self.set_stage,
                self.send_report,
                tests,
                stop=self.checks_stop,
            )
        except Exception as exc:
            log.exception("checks failed")
            self.set_stage("done", f"checks aborted: {exc}")
            self.jobs.end(job["id"], J.FAILED, f"checks aborted: {exc}")
            self._job_done(job, 1, f"checks aborted: {exc}")
            return
        if completed:
            self.jobs.end(job["id"], J.DONE)
            self._job_done(job, 0, None)
        else:
            self.jobs.end(job["id"], J.STOPPED, "stopped")
            self._job_done(job, 1, "stopped")

    def _job_done(self, job, rc, error):
        """The answer to the command that started the job."""
        if job["origin"] != "auto":
            self.send("cmd_done", id=job["id"], rc=rc, error=error)

    def battery_watch(self):
        """Re-read the battery periodically so unplugging AC gives a
        measured runtime estimate on the server."""
        last = None
        while True:
            time.sleep(max(15, self.cfg.battery_update_interval))
            if "battery" not in self.report:
                continue
            try:
                b = battery.collect(self.cfg.assumed_load_watts)
            except Exception:
                log.debug("battery read failed", exc_info=True)
                continue
            key = json.dumps(
                [
                    (
                        x.get("status"),
                        x.get("runtime_estimate_h"),
                        x.get("charge_percent"),
                        # resend every 5 minutes on AC so the server sees a
                        # battery that does not charge
                        int((x.get("charge_trend") or {}).get("minutes", 0) // 5),
                    )
                    for x in b["batteries"]
                ]
                + [b.get("ac_online")]
            )
            if key != last:
                last = key
                self.send_report({"battery": b})

    # ------------------------------------------------------------ commands

    def handle_command(self, msg):
        action = msg.get("action")
        cid = msg.get("id")
        if str(cid).startswith("local:"):
            log.info("console: %s", action)
        else:
            log.info("command %s: %s", cid, action)
        target = {
            "exec": self._cmd_exec,
            "shred": self._cmd_shred,
            "shutdown": lambda m: self._cmd_power(m, reboot=False),
            "reboot": lambda m: self._cmd_power(m, reboot=True),
            "recheck": self._cmd_recheck,
            "stop_tests": self._cmd_stop_tests,
            "pause": lambda m: self._cmd_halt(m, "pause"),
            "cancel": lambda m: self._cmd_halt(m, "cancel"),
            "resume": self._cmd_resume,
            "play_sound": self._cmd_play_sound,
            "install_probe": self._cmd_install_probe,
            "install": self._cmd_install,
        }.get(action)
        if target is None:
            self.send("cmd_done", id=cid, rc=None, error=f"unknown action {action}")
            return
        threading.Thread(target=self._guard, args=(target, msg), daemon=True).start()

    def _guard(self, fn, msg):
        try:
            fn(msg)
        except Exception as exc:
            log.exception("command failed")
            self.send("cmd_done", id=msg.get("id"), rc=None, error=str(exc))

    def _out(self, cid):
        return lambda text: self.send("cmd_output", id=cid, text=text)

    def _cmd_exec(self, msg):
        cid = msg["id"]
        cmd = msg.get("cmd", "")
        timeout = float(msg.get("timeout") or 600)
        out = self._out(cid)
        p = subprocess.Popen(
            cmd,
            shell=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=clean_env(),
            text=True,
            errors="replace",
            bufsize=1,
        )
        timed_out = threading.Event()

        def kill():
            timed_out.set()
            p.kill()

        timer = threading.Timer(timeout, kill)
        timer.start()
        buf = []
        last = time.monotonic()
        try:
            for line in p.stdout:
                buf.append(line)
                if time.monotonic() - last > 0.5 or len(buf) > 200:
                    out("".join(buf))
                    buf, last = [], time.monotonic()
            p.wait()
        finally:
            timer.cancel()
        if buf:
            out("".join(buf))
        err = f"timeout after {timeout:g} s" if timed_out.is_set() else None
        self.send("cmd_done", id=cid, rc=p.returncode, error=err)

    def _cmd_shred(self, msg):
        cid = msg["id"]
        send = self._out(cid)

        def out(text):  # the shred module emits single lines
            send(text if text.endswith("\n") else text + "\n")
            for line in text.splitlines():
                # progress lines go to the server; the screen gets a summary every 30 s
                if line.strip() and not shred.PASS_RE.search(line):
                    log.info("wipe: %s", line)

        resume = msg.get("resume") if isinstance(msg.get("resume"), dict) else None
        params = {k: msg[k] for k in ("passes", "pattern", "zero_pass", "secure_erase", "disks") if k in msg}
        try:
            self.jobs.start(cid, J.WIPE, _origin(cid), params=params, resume_of=_text(msg.get("resume_of")))
        except Busy as exc:
            self.send("cmd_done", id=cid, rc=None, error=str(exc), busy=True)
            return
        state, error = J.FAILED, "the wipe ended unexpectedly"
        self.halt.pop(J.WIPE, None)
        self.shred_stop.clear()
        try:
            only = msg.get("disks")
            only = [str(d) for d in only] if isinstance(only, list) and only else None
            try:
                if resume:
                    targets = shred.resume_targets(resume, self.cfg.shred_exclude_usb)
                    opts = shred.options(resume.get("options") or {})
                else:
                    targets = shred.select(shred.plan(self.cfg.shred_exclude_usb), only)
                    opts = shred.options(msg)
            except shred.ShredRefused as exc:
                log.warning("wipe refused: %s", exc)
                error = f"refused: {exc}"
                out(error)
                return
            if not resume:
                self._checkpoint(cid, J.WIPE, shred.new_state(opts, targets), force=True)
            step("Wipe")
            self.set_stage("shredding", ", ".join(t["name"] for t in targets), 0.0)
            last = [0.0, None]
            shown = [time.monotonic()]

            def on_progress(fraction, detail, eta=None):
                left = fmt.fmt_duration(eta)
                # on the laptop screen every 30 s
                if time.monotonic() - shown[0] >= 30:
                    shown[0] = time.monotonic()
                    pct = "?" if fraction is None else f"{fraction * 100:.0f} %"
                    log.info("wipe progress: %s (%s)%s", pct, detail, f", {left} left" if left else "")
                # at most one update every 2 s, but always the first and 100 %
                now = time.monotonic()
                if now - last[0] < 2 and fraction != 1.0 and last[1] is not None:
                    return
                last[0], last[1] = now, fraction
                self.set_stage(
                    "shredding", detail, None if fraction is None else round(fraction, 4), quiet=True, eta=eta
                )

            results = shred.shred_all(
                self.cfg.shred_exclude_usb,
                out,
                opts,
                on_progress,
                self.shred_stop,
                only,
                resume=resume,
                on_checkpoint=lambda st: self._checkpoint(cid, J.WIPE, st),
            )
            ok = all(r["ok"] for r in results)
            stopped = self.shred_stop.is_set() and not ok
            halt = self.halt.get(J.WIPE) or "cancel"
            self._checkpoint(cid, J.WIPE, None, force=True)  # the last one goes out now
            self.send_report(
                {
                    "shred": {
                        "finished_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "ok": ok,
                        "stopped": stopped,
                        "paused": stopped and halt == "pause",
                        "options": opts,
                        "method": shred.describe(opts),
                        "disks": results,
                    }
                }
            )
            if ok:
                self.set_stage("shred_done", "all drives wiped")
                state, error = J.DONE, None
            elif stopped and halt == "pause":
                self.set_stage("shred_done", "paused, drives only partly wiped")
                state, error = J.PAUSED, None
            elif stopped:
                self.set_stage("shred_done", "cancelled, drives only partly wiped")
                state, error = J.CANCELLED, None
            else:
                self.set_stage("shred_done", "errors, see log")
                state, error = J.FAILED, "one or more drives failed"
            if msg.get("shutdown") and not ok:
                out("not shutting down because the wipe did not complete")
                log.warning("not shutting down: the wipe did not complete")
        finally:
            self._end(cid, state, error)
        if msg.get("shutdown") and state == J.DONE:
            self.set_stage("shutting_down", "after shred")
            time.sleep(3)
            shred.power_off()

    def _end(self, cid, state, error):
        """End a job started by a command: free it, report it, answer the command."""
        self.jobs.end(cid, state, error)
        self.send(
            "cmd_done", id=cid, rc=0 if state == J.DONE else 1, error=error or (state if state != J.DONE else None)
        )

    def _checkpoint(self, cid, kind, state, force=False):
        """A job's last state to go on from: kept with the job and sent to
        the server (wipe states at most every 10 s). state None sends the
        last one held back."""
        with _HELD_LOCK:
            all_held = self.__dict__.setdefault("_held", {})
            held = all_held.setdefault(cid, {"t": 0.0, "state": None})
            if state is not None:
                self.jobs.checkpoint(cid, state)
                held["state"] = state
            now = time.monotonic()
            send = held["state"]
            if send is None or not (force or kind == J.INSTALL or now - held["t"] >= 10):
                return
            held["t"], held["state"] = now, None
            if force and state is None:
                all_held.pop(cid, None)
        self.send("checkpoint", job=cid, kind=kind, state=send)

    def _cmd_halt(self, msg, how):
        """pause / cancel a wipe or installation (job id in "job", or the
        running one). The answer comes when the job has ended."""
        cid, want = msg["id"], _text(msg.get("job"))
        running = [j for j in (self.jobs.of_kind(J.WIPE), self.jobs.of_kind(J.INSTALL)) if j]
        job = next((j for j in running if want in (None, j["id"])), None)
        if job is None:
            if how == "cancel":
                paused = self.jobs.paused()
                if paused and want in (None, paused["id"]):
                    self.jobs.cancel_paused(paused["id"])
                    self.send("cmd_done", id=cid, rc=0, error=None, job=paused["id"], state=J.CANCELLED)
                    return
            self.send("cmd_done", id=cid, rc=None, error="no wipe or installation running", job=want)
            return
        self.halt[job["kind"]] = how
        text = ("pausing" if how == "pause" else "cancelling") + (
            " the wipe" if job["kind"] == J.WIPE else " the installation"
        )
        if job["kind"] == J.WIPE:
            text += "; a running built-in SSD erase finishes first"
        log.info("%s", text)
        self.send("cmd_output", id=cid, text=text + "\n")
        (self.shred_stop if job["kind"] == J.WIPE else self.install_stop).set()
        while self.jobs.get(job["id"]):
            time.sleep(0.1)
        ended = next((j for j in self.jobs.snapshot() if j["id"] == job["id"]), {})
        self.send("cmd_done", id=cid, rc=0, error=None, job=job["id"], state=ended.get("state"))

    def _cmd_resume(self, msg):
        """Console "resume": go on with the last paused wipe or installation."""
        job = self.jobs.paused()
        if job is None:
            self.send("cmd_done", id=msg["id"], rc=None, error="nothing paused on this laptop")
            return
        params = dict(job.get("params") or {}, id=msg["id"], resume_of=job["id"])
        if job.get("checkpoint"):
            params["resume"] = job["checkpoint"]
        (self._cmd_shred if job["kind"] == J.WIPE else self._cmd_install)(params)

    def _cmd_install_probe(self, msg):
        result = install.probe(self.server_host, media=bool(msg.get("media")), exclude_disk=msg.get("disk"))
        self.send("cmd_done", id=msg["id"], rc=0, error=None, result=result)

    def _cmd_install(self, msg):
        cid = msg["id"]
        send = self._out(cid)

        def out(text):
            send(text + "\n")
            if not text.startswith(("$ ", "  ")):
                log.debug("install: %s", text)

        if str(cid).startswith("local:") and not msg.get("fragment"):
            msg = dict(msg, fragment=install.auto_fragment())
        params = {k: v for k, v in msg.items() if k not in ("id", "action", "resume", "resume_of", "type")}
        try:
            self.jobs.start(cid, J.INSTALL, _origin(cid), params=params, resume_of=_text(msg.get("resume_of")))
        except Busy as exc:
            self.send("cmd_done", id=cid, rc=None, error=str(exc), busy=True)
            return
        state, error = J.FAILED, "the installation ended unexpectedly"
        self.halt.pop(J.INSTALL, None)
        self.install_stop.clear()
        try:
            resume = msg.get("resume") if isinstance(msg.get("resume"), dict) else None
            opts = (resume or {}).get("options") or msg
            kind = (opts.get("source") or "server") if isinstance(opts.get("source"), str) else "server"
            if kind == "drive":
                root = opts.get("media")
                if not root or not os.path.isdir(root):
                    install.scan_media()  # mounts the drives again after a restart
                if not root or not os.path.isdir(root):
                    raise install.InstallError(f"content folder {root} not found on the laptop's drives")
                source = install.DirSource(root, self.install_stop)
            else:
                port = int(msg.get("port") or 0)
                source = install.HttpSource(
                    f"https://{self.server_host}:{port}/", self.cfg.token, self.install_stop, self.cfg.fingerprint
                )
            step("Install")
            plan = (resume or msg).get("plan") or {}
            what = " + ".join(
                x for x in ((plan.get("image") or {}).get("name"), (plan.get("content") or {}).get("list")) if x
            )
            log.info(
                "installing %s from the %s%s",
                what,
                "drive " + source.describe() if kind == "drive" else "server",
                " (resuming)" if resume else "",
            )
            shown = [0.0, None]
            last = [0.0]

            def progress(detail, fraction, eta, info):
                now = time.monotonic()
                if info.get("step") != shown[1] and info.get("step"):
                    out(f"step: {info['step']}")  # each step once in the task's messages
                # a line when a new step starts, then every 30 s
                if now - shown[0] >= 30 or info.get("step") != shown[1]:
                    shown[0] = now
                    shown[1] = info.get("step")
                    left = fmt.fmt_duration(eta)
                    pct = "" if fraction is None else f" {fraction * 100:.0f} %"
                    log.info("install:%s %s%s", pct, detail, f", {left} left" if left else "")
                if now - last[0] < 2 and info.get("step") != "done":
                    return
                last[0] = now
                self.set_stage(
                    "installing",
                    detail,
                    None if fraction is None else round(fraction, 4),
                    quiet=True,
                    eta=eta,
                    install=info,
                )

            inst = install.Installer(
                msg, source, lambda st: self._checkpoint(cid, J.INSTALL, st), progress, out, self.install_stop
            )
            self.set_stage("installing", "starting", 0.0)
            try:
                inst.run()
            except install.Stopped:
                if (self.halt.get(J.INSTALL) or "cancel") == "pause":
                    self.set_stage("install_done", "paused, can be resumed")
                    state, error = J.PAUSED, None
                else:
                    self.set_stage("install_done", "cancelled")
                    state, error = J.CANCELLED, None
                return
            except Exception as exc:
                log.error("installation failed: %s", exc)
                log.debug("installation failed", exc_info=True)
                self.set_stage("install_done", f"failed: {exc}")
                state, error = J.FAILED, str(exc)
                return
            st = inst.state
            text = st.get("os") or "installed"
            lst = ((st.get("plan") or {}).get("content") or {}).get("list")
            self.set_stage("install_done", f"{text} ({lst})" if lst else text)
            state, error = J.DONE, None
        except install.InstallError as exc:
            self.set_stage("install_done", f"failed: {exc}")
            state, error = J.FAILED, str(exc)
        finally:
            self._end(cid, state, error)
        if msg.get("shutdown") and state == J.DONE:
            self.set_stage("shutting_down", "after installation")
            time.sleep(3)
            shred.power_off()

    def _cmd_power(self, msg, reboot):
        self.set_stage("shutting_down", "reboot" if reboot else "power off")
        self.send("cmd_done", id=msg["id"], rc=0, error=None)
        time.sleep(2)
        if not shred.power_off(reboot=reboot):
            self.send("cmd_output", id=msg["id"], text="power off command failed")

    def _cmd_play_sound(self, msg):
        cid = msg["id"]
        out = self._out(cid)
        log.info("speaker test: a chime on the left, then on the right speaker")
        ok, err = sound.speaker_test(lambda t: out(t + "\n"))
        if not ok:
            log.warning("speaker test: %s", err)
        self.send("cmd_done", id=cid, rc=0 if ok else 1, error=err)

    def _cmd_stop_tests(self, msg):
        job = self.jobs.of_kind(J.TESTS) or self.jobs.of_kind(J.INFO)
        if job is None:
            self.send("cmd_done", id=msg["id"], rc=None, error="no tests running")
            return
        self.checks_stop.set()
        # the stress test ends within 2 s, a drive self-test is aborted
        end = time.monotonic() + 30
        while self.jobs.get(job["id"]) and time.monotonic() < end:
            time.sleep(0.1)
        self.send("cmd_done", id=msg["id"], rc=0, error=None)

    def _cmd_recheck(self, msg):
        """Run all checks and tests; the answer comes when they end."""
        if not self.started:
            # started on the laptop before any server: the first connection
            # must not start the checks again
            self.started = True
            step("Hardware checks")
        try:
            self.start_checks(True, msg["id"], _origin(msg["id"]))
        except Busy as exc:
            self.send("cmd_done", id=msg["id"], rc=None, error=str(exc), busy=True)

    # ------------------------------------------------------------ console

    def run_local(self, action, params, emit):
        """A command typed in the console: runs like one from the server,
        answers go to emit(event) instead."""
        cid = self.jobs.new_id("local")
        self.local[cid] = emit
        self.handle_command(dict(params, action=action, id=cid))
        return cid

    def status(self):
        stage, detail, progress = self.stage
        jobs = self.jobs.kinds()
        return {
            "serial": self.serial,
            "version": __version__,
            "connected": self.ws is not None,
            "server": f"{self.server_host}:{self.server_port}" if self.server_host else None,
            "override": f"{self.override[0]}:{self.override[1]}" if self.override else None,
            "configured": bool(self.cfg.token),
            "stage": _stage_line(stage, detail),
            "progress": progress,
            "eta": self.stage_eta,
            "jobs": jobs,
            "activity": {j: self.activity.get(j) for j in jobs},
            "paused": (self.jobs.paused() or {}).get("kind"),
            "offline": self.offline,
            "tested": bool(self.report.get("checks_done")),
            "wiped": (self.report.get("shred") or {}).get("ok"),
            "wifi": self.wifi_iface,
            "addresses": _addresses(),
        }

    def drives(self):
        """Drives for the console's wipe questions."""
        exclude = self.cfg.shred_exclude_usb
        try:
            disks = storage.list_disks(exclude)
        except Exception as exc:
            return {"disks": [], "refused": f"drives could not be listed: {exc}"}
        try:
            targets = {d["name"] for d in shred.plan(exclude)}
            refused = None
        except shred.ShredRefused as exc:
            targets, refused = set(), str(exc)
        out = []
        for d in disks:
            why = None
            if d["is_boot_device"]:
                why = "boot drive"
            elif d["name"] not in targets:
                why = "USB drive" if d.get("transport") == "usb" else "not wiped"
            out.append(
                {k: d.get(k) for k in ("name", "size", "type", "model", "transport")}
                | {"target": why is None, "why": why}
            )
        return {"disks": out, "refused": refused}

    def media(self):
        """Drives on the laptop with Labdoo images or language packages."""
        return {"media": install.scan_media()}

    def scan_paths(self, image=None, package=None):
        """Install plan from paths typed in the console: an image folder
        and/or a language package list (wiki-archive/content_list/xx.txt)."""
        plan, roots = {"image": None, "content": None}, []
        if image:
            image = os.path.realpath(image)
            if not os.path.isdir(image):
                raise ValueError(f"no folder {image}")
            root = os.path.dirname(image)
            if os.path.basename(root) == install.content.IMAGES_DIR:
                root = os.path.dirname(root)
            found = [
                i for i in install.scan_root(root)["images"] if os.path.realpath(os.path.join(root, i["path"])) == image
            ]
            if not found:
                raise ValueError(f"no Clonezilla image that can be installed in {image}")
            plan["image"] = found[0]
            roots.append((root, "image"))
        if package:
            package = os.path.realpath(package)
            if not os.path.isfile(package):
                raise ValueError(f"no file {package}")
            lists_dir = os.path.dirname(package)
            root = os.path.dirname(os.path.dirname(lists_dir))
            if not lists_dir.endswith(os.path.join(*install.content.LISTS_DIR.split("/"))):
                raise ValueError(f"{package} is not in a {install.content.LISTS_DIR} folder")
            name = install.content.list_name(os.path.basename(package))
            found = [x for x in install.scan_root(root)["lists"] if x["list"] == name]
            if not found:
                raise ValueError(f"{os.path.basename(package)} names no content found next to it")
            x = found[0]
            plan["content"] = {"list": x["list"], "langs": x["langs"], "missing": x.get("missing") or []}
            roots.append((root, "content"))
        if not roots:
            raise ValueError("nothing to install")
        common = os.path.commonpath([r for r, _k in roots])
        for root, kind in roots:
            if root != common:  # paths in the plan are relative to the common folder
                prefix = os.path.relpath(root, common)
                if kind == "image":
                    plan["image"] = dict(plan["image"], path=f"{prefix}/{plan['image']['path']}")
                else:
                    plan["content"]["langs"] = [
                        dict(lang, items=[dict(i, path=f"{prefix}/{i['path']}") for i in lang["items"]])
                        for lang in plan["content"]["langs"]
                    ]
        return {"media": common, "plan": plan, "roots": [r for r, _k in roots]}

    def connect_to(self, host, port=None):
        """Console "connect": use this server from now on; empty or "auto"
        finds the server again. Called in the event loop."""
        if not self.cfg.token:
            raise ValueError(NOT_CONFIGURED_SHORT)
        host = (host or "").strip()
        if host in ("", "auto"):
            self.override = None
            text = "looking for the server on the network again"
        else:
            if any(c.isspace() for c in host) or "/" in host:
                raise ValueError(f"not an address: {host}")
            try:
                port = int(port or self.cfg.port)
            except (TypeError, ValueError):
                raise ValueError(f"not a port: {port}") from None
            if not 0 < port < 65536:
                raise ValueError(f"not a port: {port}")
            self.override = (host, port)
            text = f"connecting to {host}:{port}"
        log.info("console: %s", text)
        self.offline = False
        self._drop_connection()
        return text

    def disconnect(self):
        """Console "disconnect": leave the server until "reconnect"
        (called in the event loop)."""
        if self.offline:
            return "not connected to the server already (reconnect connects again)"
        self.offline = True
        log.info("console: disconnected from the server; reconnect connects again")
        self._drop_connection()
        return "disconnected from the server"

    def reconnect(self):
        """Console "reconnect": connect to the server again."""
        if not self.cfg.token:
            raise ValueError(NOT_CONFIGURED_SHORT)
        self.offline = False
        log.info("console: connecting to the server again")
        self._drop_connection()
        return "connecting to the server again"

    def _drop_connection(self):
        if self.ws is not None:
            asyncio.ensure_future(self.ws.close())
        if self.wake is not None:
            self.wake.set()

    async def _pause(self, seconds):
        """Wait, or less when the console asks for another server."""
        try:
            await asyncio.wait_for(self.wake.wait(), seconds)
        except asyncio.TimeoutError:
            pass

    # ------------------------------------------------------------ connection

    def resolve_server(self):
        """Server addresses to try, best first: [(host, port)]."""
        if self.override:
            return [self.override]
        configured = [(h, self.cfg.port) for h in self.cfg.hosts or [] if h]
        if self.cfg.discovery:
            info_once(
                log, "looking for the server on the network (mDNS and broadcast, %g s)", self.cfg.discovery_timeout
            )
            found = discovery.discover_all(self.cfg.discovery_timeout)
            if found:
                return found + [c for c in configured if c not in found]
            info_once(
                log,
                "server not announced on this network, using the configured %s",
                ", ".join(f"{h}:{p}" for h, p in configured),
            )
        return configured

    async def run(self):
        from websockets.asyncio.client import connect

        self.loop = asyncio.get_running_loop()
        self.queue = asyncio.Queue()
        self.wake = asyncio.Event()
        self.started = False
        if IS_LINUX:
            self.control, _path = await control.serve(self)
        if not self.cfg.token:
            # no server configuration: no token, so no server would accept us
            await asyncio.Event().wait()
        if self.cfg.fingerprint is None:
            log.error(
                "the server fingerprint in the configuration is not valid: write the configuration onto the USB drive again"
            )
            await asyncio.Event().wait()
        ssl_context = tls.client_context(self.cfg.fingerprint)
        if not self.cfg.fingerprint:
            info_once(log, "no server fingerprint configured: any server on the network is accepted")
        attempt = 0
        while True:
            attempt += 1
            if self.offline:
                while self.offline:
                    self.wake.clear()
                    await self.wake.wait()
                attempt = 1
            self.wake.clear()
            # section headers only once; a retry is a single line
            first = not self.started and attempt == 1
            if IS_LINUX and self.cfg.wifi_ssid:
                if first:
                    step("Wi-Fi")
                iface = await self.loop.run_in_executor(None, wifi.ensure_connected, self.cfg)
                if iface:
                    self.wifi_iface = iface
            if attempt == 1:
                await self.loop.run_in_executor(None, wait_for_network, 60)
            if first and self.cfg.discovery:
                step("Find server")
            candidates = await self.loop.run_in_executor(None, self.resolve_server)
            if first:
                step("Connect to server")
            # Try each address until one server accepts this laptop: the
            # discovered ones (best first), then the configured one. A server
            # that is unreachable, does not answer or rejects us (e.g. another
            # server with a different token) only means: try the next one.
            rejected = 0
            for host, port in candidates:
                if self.wake.is_set():
                    break  # the console asked for another server
                url = f"wss://{host}:{port}/ws"
                self.server_host, self.server_port = host, port
                log.info("connecting to %s (attempt %d)", url, attempt)
                ws = None
                try:
                    ws = await connect(
                        url,
                        proxy=None,
                        open_timeout=10,
                        ping_interval=10,
                        ping_timeout=20,
                        max_size=2**24,
                        ssl=ssl_context,
                    )
                    # the handshake checked it already; again here, so no Python
                    # version's asyncio can skip it before the token goes out
                    if self.cfg.fingerprint:
                        ssl_object = ws.transport.get_extra_info("ssl_object")
                        tls.check(
                            ssl_object.getpeercert(binary_form=True) if ssl_object else None, self.cfg.fingerprint
                        )
                except Exception as exc:
                    if ws is not None:
                        await ws.close()
                    if _wrong_server(exc):
                        log.warning("%s is not this USB drive's server (other certificate), skipped", url)
                        rejected += 1
                    else:
                        log.warning("connection to %s failed: %s", url, exc or type(exc).__name__)
                    continue
                self.registered = False
                outcome = None
                try:
                    async with ws:
                        outcome = await self._session(ws)
                except Exception as exc:
                    if self.registered:
                        log.warning("connection to %s ended: %s", url, exc or type(exc).__name__)
                    else:
                        log.warning("no valid answer from %s: %s", url, exc or type(exc).__name__)
                finally:
                    self.ws = None
                if outcome == "rejected":
                    rejected += 1
                if self.registered:
                    attempt = 0
                    break  # this server accepted us; reconnect to it first next time
            if rejected and rejected == len(candidates):
                # every server rejected the token: no point in hammering them
                await self._pause(max(30, self.cfg.retry_interval))
            if self.offline:
                continue
            log.debug("retrying in %g s", self.cfg.retry_interval)
            await self._pause(self.cfg.retry_interval)

    async def _session(self, ws):
        """Register with the server and serve commands until the connection
        ends. Returns "rejected" if the server refused this client (wrong
        token), "closed" after a registered connection ended."""
        await ws.send(
            protocol.encode(
                "hello",
                serial=self.serial,
                hostname=system.network_identity()["hostname"],
                version=__version__,
                protocol=protocol.PROTOCOL_VERSION,
                token=self.cfg.token,
                run=self.run_id,
            )
        )
        reply = protocol.decode(await asyncio.wait_for(ws.recv(), 15))
        if reply.get("type") == "reject":
            log.error("server rejected us: %s (check the token in the configuration)", reply.get("reason"))
            return "rejected"
        if reply.get("type") != "welcome":
            raise ValueError(f"unexpected answer {reply.get('type')!r}")
        self.registered = True
        log.info("registered with server as %s", self.serial)
        stress = reply.get("stress_seconds")
        if isinstance(stress, int) and not isinstance(stress, bool) and stress >= 0 and not self.cfg.stress_fixed:
            self.cfg.stress_seconds = stress
        srv = reply.get("version")
        if versions.compare(srv, __version__) not in (None, 0):
            log.warning(
                "server runs %s, this client %s; update the %s",
                srv,
                __version__,
                "client" if versions.compare(srv, __version__) > 0 else "server",
            )
        self.ws = ws
        self.queue = asyncio.Queue()
        # Resend everything we have; the server may have restarted
        with self.lock:
            snapshot = dict(self.report)
        if snapshot:
            await ws.send(protocol.encode("report", data=snapshot, full=True))
        await ws.send(protocol.encode("stage", stage=self.stage[0], detail=self.stage[1], progress=self.stage[2]))
        # what ran and runs: the server's task list follows it
        # (with each job's last checkpoint)
        await ws.send(protocol.encode("jobs", run=self.run_id, jobs=self.jobs.snapshot()))
        if not self.started:
            self.started = True
            step("Hardware checks")
            # a laptop the server has tested before only reads its information
            try:
                self.start_checks(tests=not reply.get("tested"))
            except Busy as exc:
                log.info("checks not started: %s", exc)
        await self._pump(ws)
        return "closed"

    async def _pump(self, ws):
        async def sender():
            while True:
                data = await self.queue.get()
                await ws.send(data)

        send_task = asyncio.create_task(sender())
        try:
            async for raw in ws:
                try:
                    msg = protocol.decode(raw)
                except ValueError:
                    continue
                if msg["type"] == "command":
                    try:
                        self.handle_command(msg)
                    except Exception:
                        log.exception("could not handle command from server")
        finally:
            send_task.cancel()


LOG_FILE = "/tmp/labdoo-rtk-client.log"  # shown in the log window: steps and results
DEBUG_LOG_FILE = "/tmp/labdoo-rtk-client-debug.log"  # everything, incl. each command run


# report parts not worth a line in the log window
QUIET_KEYS = ("client_version", "collected_at", "serial_source", "serial", "os", "network", "checks_done")
STAGE_LABELS = {
    "stress_test": "stress test",
    "shredding": "wiping",
    "shred_done": "wipe",
    "shutting_down": "shutting down",
    "installing": "installing",
    "install_done": "installation",
}


def _stage_line(stage, detail):
    """'collecting system information', 'stress test 0/60s', 'done: ...'."""
    if stage == "collecting":
        return detail or "collecting"
    label = STAGE_LABELS.get(stage, stage)
    return f"{label}: {detail}" if detail else label


JOB_OF_STAGE = {"collecting": J.TESTS, "stress_test": J.TESTS, "shredding": J.WIPE, "installing": J.INSTALL}


_HELD_LOCK = threading.Lock()


def _text(v):
    return v if isinstance(v, str) and v else None


def _origin(job_id):
    """Who started a job with this id: the console or the server."""
    return "laptop" if str(job_id).startswith("local:") else "server"


NOT_CONFIGURED_SHORT = "this USB drive is not set up for a server; the client works only on this laptop"
NOT_CONFIGURED = (
    "Not set up for a server: this client works only on this laptop.",
    "To use the server, set up the USB drive in the server: Prepare USB Boot Device,",
    'step 2 "Configure client".',
)


def _addresses():
    """{interface: [IPv4]} without loopback."""
    try:
        import socket

        import psutil

        return {
            name: [a.address for a in entries if a.family == socket.AF_INET]
            for name, entries in psutil.net_if_addrs().items()
            if name != "lo" and any(a.family == socket.AF_INET for a in entries)
        }
    except Exception:
        log.debug("network interfaces could not be read", exc_info=True)
        return {}


def _known(v):
    return "unknown" if v in (None, "") else v


def _summary(key, value):
    """One short line per report section for the log window."""
    v = value if isinstance(value, dict) else {}
    try:
        if key == "system":
            return f"model      {_known(v.get('model'))}"
        if key == "cpu":
            return f"CPU        {v.get('model')}, {v.get('max_ghz')} GHz, {v.get('cores')} cores"
        if key == "memory":
            return f"RAM        {v.get('installed_mb')} MB"
        if key == "storage":
            return "drives     " + ", ".join(
                f"{d['name']} {d['size']} {d['type']}{' (boot)' if d['is_boot_device'] else ''}"
                + (f" SMART {d['smart']['verdict']}" if (d.get("smart") or {}).get("verdict") else "")
                for d in v.get("disks", [])
            )
        if key == "battery":
            bats = [b for b in v.get("batteries", []) if b.get("present")]
            return "battery    " + (
                ", ".join(
                    f"{b.get('full_mah')} mAh" + (", reported defect" if b.get("reported_defect") else "") for b in bats
                )
                or "none"
            )
        if key in ("wifi", "bluetooth"):
            name = "Wi-Fi" if key == "wifi" else "Bluetooth"
            return f"{name:<10} {'works' if v.get('working') else 'not working'} ({v.get('detail')})"
        if key == "drive_selftest":
            if v.get("running"):
                return "self-test  started"
            return "self-test  " + (
                ", ".join(f"{d.get('disk')} {d.get('result')}" for d in v.get("disks", [])) or "none"
            )
        if key == "stress":
            return f"stress     {v.get('verdict')}"
        if key == "gpu":
            return f"GPU        {'dedicated' if v.get('dedicated') else 'integrated'}"
        if key == "keyboard":
            return f"keyboard   {_known(v.get('layout'))}"
        if key == "manufacture_year":
            return f"year       {_known(v.get('estimate'))}"
        if key == "shred":
            return f"wipe       {'done' if v.get('ok') else 'failed'}" + "".join(
                f", {d.get('disk')} {d.get('mb_per_s')} MB/s"
                + (f" {d['io_errors']} I/O errors" if d.get("io_errors") else "")
                for d in v.get("disks", [])
                if d.get("mb_per_s")
            )
    except Exception:
        log.debug("status line of %s: unexpected data", key, exc_info=True)
    return f"{key:<10} " + ("" if isinstance(value, dict) else str(value))


BANNER = r"""
    ____________________
   |  ________________  |     _          _         _
   | |                | |    | |    __ _| |__   __| | ___   ___
   | |   Remote       | |    | |   / _` | '_ \ / _` |/ _ \ / _ \
   | |     Toolkit    | |    | |__| (_| | |_) | (_| | (_) | (_) |
   | |________________| |    |_____\__,_|_.__/ \__,_|\___/ \___/
   |____________________|
  /  ::::::::::::::::::  \
 /________________________\
"""

# ANSI colours for the log window (lxterminal/xterm); the debug file stays plain
_ORANGE, _BOLD, _DIM, _YELLOW, _RED, _GREEN, _RESET = (
    "\033[38;5;202m",
    "\033[1m",
    "\033[2m",
    "\033[33m",
    "\033[31m",
    "\033[32m",
    "\033[0m",
)


class LogFormatter(logging.Formatter):
    """'12:03:04  message' with markers: '>' stage, '+' result, '!' warning."""

    def __init__(self, color):
        super().__init__()
        self.color = color

    def format(self, record):
        msg = record.getMessage()
        if record.exc_info:
            msg += "\n" + self.formatException(record.exc_info)
        kind = getattr(record, "kind", None)
        c = (lambda code, text: f"{code}{text}{_RESET}") if self.color else (lambda code, text: text)
        if kind == "banner":
            return c(_ORANGE, msg)
        if kind == "notice":
            return "\n" + c(_YELLOW + _BOLD, msg) + "\n"
        if kind == "heading":
            return "\n" + c(_BOLD + _ORANGE, msg)
        t = c(_DIM, self.formatTime(record, "%H:%M:%S"))
        if record.levelno >= logging.ERROR:
            return f"{t}  {c(_RED + _BOLD, '! ' + msg)}"
        if record.levelno >= logging.WARNING:
            return f"{t}  {c(_YELLOW, '! ' + msg)}"
        if record.levelno < logging.INFO:
            return f"{t}  {c(_DIM, '  ' + msg)}"
        if kind == "stage":
            return f"{t}  {c(_BOLD, '> ' + msg)}"
        if kind == "result":
            return f"{t}  {c(_GREEN, '+')} {msg}"
        return f"{t}    {msg}"


def step(name):
    log.info("%s", name, extra={"kind": "heading"})


def wait_for_network(timeout):
    """Wait until some interface other than loopback has an IPv4 address,
    and log all addresses."""
    import socket

    import psutil

    deadline = time.monotonic() + timeout
    while True:
        addrs = {
            name: [a.address for a in entries if a.family == socket.AF_INET]
            for name, entries in psutil.net_if_addrs().items()
            if name != "lo"
        }
        addrs = {k: v for k, v in addrs.items() if v}
        if addrs or time.monotonic() > deadline:
            break
        time.sleep(2)
    if addrs:
        log.info("network addresses: %s", ", ".join(f"{k} {' '.join(v)}" for k, v in sorted(addrs.items())))
    else:
        log.warning("no network address after %d s (no cable, Wi-Fi not connected)", timeout)


def setup_logging(verbose):
    """stderr: INFO (DEBUG with -v). Log window file: INFO. Debug file: all."""
    err = logging.StreamHandler(sys.stderr)
    err.setLevel(logging.DEBUG if verbose else logging.INFO)
    err.setFormatter(LogFormatter(color=sys.stderr.isatty() and os.environ.get("NO_COLOR") is None))
    handlers = [err]
    if IS_LINUX:
        for path, level, color in ((LOG_FILE, logging.INFO, True), (DEBUG_LOG_FILE, logging.DEBUG, False)):
            try:
                h = logging.FileHandler(path)
                h.setLevel(level)
                h.setFormatter(
                    LogFormatter(color)
                    if color
                    else logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
                )
                handlers.append(h)
                os.chmod(path, 0o644)  # the desktop log window reads it
            except OSError:
                pass
    logging.basicConfig(level=logging.DEBUG, handlers=handlers)
    for noisy in ("websockets", "zeroconf", "asyncio"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def wifi_test(cfg):
    """--wifi-test: run only the Wi-Fi step, with full logging."""
    iface = wifi.ensure_connected(cfg)
    if iface:
        print(f"OK: connected on {iface} ({wifi.current_ssid(iface)!r}, {wifi.ipv4_address(iface)})")
        return 0
    print("FAILED: not connected, see the log above")
    return 1


def main(argv=None):
    multiprocessing.freeze_support()
    ap = argparse.ArgumentParser(prog="labdoo-rtk-client", description="Labdoo Remote Toolkit Client")
    ap.add_argument("-c", "--config", help="path to labdoo-client.ini")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--report", action="store_true", help="run the checks locally, print JSON and exit")
    ap.add_argument("--no-stress", action="store_true", help="skip the stress test")
    ap.add_argument(
        "--wifi-test", action="store_true", help="only join the configured Wi-Fi, print the result and exit"
    )
    ap.add_argument(
        "--console", action="store_true", help="log window with an input line for commands to the running client"
    )
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    if args.console:
        from . import console

        return console.main()

    setup_logging(args.verbose)
    cfg = config.load(args.config)
    if args.no_stress:
        cfg.stress_seconds, cfg.stress_fixed = 0, True
    log.info("%s", BANNER.strip("\n"), extra={"kind": "banner"})
    step(f"Labdoo Remote Toolkit Client {__version__}")
    log.info("config     %s", cfg.source)
    local = args.report or args.wifi_test  # no server involved
    if not local and cfg.token:
        log.info(
            "server     %s, port %d, discovery %s", ", ".join(cfg.hosts), cfg.port, "on" if cfg.discovery else "off"
        )
    if not args.report:
        log.info("Wi-Fi      %s", repr(cfg.wifi_ssid) if cfg.wifi_ssid else "not configured")
    if not args.wifi_test:
        log.info("stress     %s", f"{cfg.stress_seconds} s" if cfg.stress_seconds else "off")
    if not cfg.token and not local:
        width = max(len(line) for line in NOT_CONFIGURED) + 4
        box = ["#" * width] + [f"# {line:<{width - 4}} #" for line in NOT_CONFIGURED] + ["#" * width]
        log.warning("%s", "\n".join(box), extra={"kind": "notice"})
    if IS_LINUX and os.geteuid() != 0:
        log.warning("not running as root: serial number, SMART and shred will not work")

    if args.wifi_test:
        return wifi_test(cfg)

    if args.report:
        report = {}
        checks.run_all(
            cfg,
            system.serial_number(),
            None,
            lambda s, d="": log.info("%s", _stage_line(s, d), extra={"kind": "stage"}),
            report.update,
        )
        print(json.dumps(report, indent=2, default=str))
        return 0

    client = Client(cfg)
    log.info("serial     %s (from %s)", client.serial, client.serial_info[1])
    threading.Thread(target=client.battery_watch, daemon=True).start()
    try:
        asyncio.run(client.run())
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
