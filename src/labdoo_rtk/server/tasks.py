"""Tasks per laptop: tests, wipe, installation, one after the other.

The server keeps the list (table tasks). A planned task ("queued") is sent
to the laptop when nothing runs there: no task, no wipe, installation or
tests started on the laptop itself. Tests that start on their own (after
connecting) or from the laptop's console show up as running tasks too, so
the list always says what the laptop does.

States: queued -> running -> done | failed | stopped. A failed task stops
the list until the user has looked at it ("Continue", "Retry" or removing
it). A task the user stopped does not.

Events from the backend (any thread) go through event(); a worker thread
handles them in order. The GUI calls add/remove/clear/... directly. One
lock keeps the list consistent.
"""

import logging
import queue
import threading
import time

from ..common import fmt

log = logging.getLogger(__name__)

KINDS = ("tests", "shred", "install")
ACTION = {"tests": "recheck", "shred": "shred", "install": "install"}
JOB_STAGES = {"shredding": "shred", "installing": "install", "collecting": "tests", "stress_test": "tests"}
END_STAGES = {"shred_done": "shred", "install_done": "install", "done": "tests"}
OPEN = ("queued", "running")
LOST = ("connection lost", "the server was closed while it ran")
RETRY_SECONDS = 3
CONNECT_DELAY = 2
MAX_TRIES = 20


class TaskRefused(Exception):
    pass


def _stamp():
    return time.strftime("%H:%M:%S")


class TaskQueue:
    def __init__(self, db, backend, notify=None):
        self.db = db
        self.backend = backend
        self.notify = notify or (lambda kind, serial, payload: None)
        self.lock = threading.RLock()
        self.events = queue.Queue()
        self.reading = set()  # laptops that only read their information after connecting (no tests)
        self.last_step = {}  # serial -> last installer step written to the log
        self.worker = None
        self.connect_delay = CONNECT_DELAY
        self.retry_delay = RETRY_SECONDS
        self._interrupted_at_start()

    # ------------------------------------------------------------ worker

    def start(self):
        self.worker = threading.Thread(target=self._work, name="tasks", daemon=True)
        self.worker.start()

    def _work(self):
        while True:
            kind, serial, payload = self.events.get()
            try:
                self.handle(kind, serial, payload)
            except Exception:
                log.exception("task event %s for %s failed", kind, serial)

    def event(self, kind, serial, payload=None):
        """From the backend: online, offline, stage, cmd_output, cmd_done."""
        if self.worker is None:
            self.handle(kind, serial, payload or {})  # no worker (tests): at once
        else:
            self.events.put((kind, serial, payload or {}))

    def _interrupted_at_start(self):
        """Tasks that ran while the server was closed: their end is unknown."""
        with self.db.lock:
            rows = self.db.conn.execute("SELECT id FROM tasks WHERE state='running'").fetchall()
        for r in rows:
            self.db.append_task_log(r["id"], f"{_stamp()} the server was closed while this ran\n")
            self.db.update_task(r["id"], state="failed", finished=time.time(), error="the server was closed while it ran")

    # ------------------------------------------------------------ reading

    def tasks(self, serial):
        return self.db.tasks(serial)

    def running(self, serial, kind=None):
        return [t for t in self.db.tasks(serial) if t["state"] == "running" and (kind is None or t["kind"] == kind)]

    def planned(self, serial, kind=None):
        return [t for t in self.db.tasks(serial) if t["state"] in OPEN and (kind is None or t["kind"] == kind)]

    def needs_review(self, serial):
        """The failed task that holds the list, or None."""
        return next((t for t in self.db.tasks(serial) if t["state"] == "failed" and not t["reviewed"]), None)

    def testing(self, serial):
        """The laptop's checks run (also next to a wipe or installation)."""
        return serial in getattr(self.backend, "testing", set()) or self.backend.stages.get(serial) in ("collecting", "stress_test")

    def laptop_busy(self, serial):
        """Something runs on the laptop, task or not."""
        stage = self.backend.stages.get(serial)
        return stage in ("shredding", "installing") or self.testing(serial) or bool(self.running(serial))

    def busy(self, serial):
        """A new task would wait: something runs, is planned or waits for review."""
        return self.laptop_busy(serial) or bool(self.planned(serial)) or self.needs_review(serial) is not None

    # ------------------------------------------------------------ the user's changes

    def check_add(self, serial, kind):
        """Raise TaskRefused when this task may not be added."""
        if kind not in KINDS:
            raise TaskRefused(f"unknown task {kind}")
        if not self.backend.is_online(serial):
            raise TaskRefused("offline")
        if kind == "install" and (self.planned(serial, "install") or self.backend.stages.get(serial) == "installing"):
            raise TaskRefused("an installation is already planned or running")
        if kind == "tests" and (self.planned(serial, "tests") or self.testing(serial)):
            raise TaskRefused("tests are already planned or running")

    def add(self, serial, kind, params=None):
        """Plan a task; it starts at once when nothing else runs. Returns its id."""
        params = dict(params or {})
        with self.lock:
            self.check_add(serial, kind)
            if params.pop("shutdown", False):
                # one switch-off when all tasks are done, not after this one
                self.db.set_tasks_shutdown(serial, True)
            tid = self.db.add_task(serial, kind, params, log=f"{_stamp()} planned\n")
            self._changed(serial)
            self.pump(serial)
            return tid

    def remove(self, task_id):
        with self.lock:
            t = self.db.task(task_id)
            if t is None:
                return
            if t["state"] == "running":
                raise TaskRefused("a running task cannot be removed; stop it first")
            self.db.delete_task(task_id)
            self._changed(t["serial"])
            self.pump(t["serial"])

    def clear(self, serial):
        """Remove all but the running tasks."""
        with self.lock:
            for t in self.db.tasks(serial):
                if t["state"] != "running":
                    self.db.delete_task(t["id"])
            self._changed(serial)
            self.pump(serial)

    def proceed(self, task_id):
        """The user has looked at a failed task: go on with the next ones."""
        with self.lock:
            t = self.db.task(task_id)
            if t is None or t["state"] != "failed":
                return
            self.db.update_task(task_id, reviewed=True)
            self.db.append_task_log(task_id, f"{_stamp()} reviewed, going on with the next tasks\n")
            self._changed(t["serial"])
            self.pump(t["serial"])

    def set_shutdown(self, serial, on):
        with self.lock:
            self.db.set_tasks_shutdown(serial, on)
            self._changed(serial)

    def shutdown_planned(self, serial):
        return bool((self.db.get(serial) or {}).get("tasks_shutdown"))

    # ------------------------------------------------------------ running

    def pump(self, serial):
        """Start the next planned task if the laptop is free."""
        with self.lock:
            if not self.backend.is_online(serial) or self.laptop_busy(serial) or self.needs_review(serial):
                return
            nxt = next((t for t in self.db.tasks(serial) if t["state"] == "queued"), None)
            if nxt is None:
                return
            params = dict(nxt["params"], shutdown=False)  # the list switches off at the end, see _finish
            if nxt["kind"] == "tests":
                params = {}
                self.reading.discard(serial)  # real tests from now on
            cid = self.backend.send_command(serial, ACTION[nxt["kind"]], **params)
            if cid is None:
                return  # offline now; it starts when the laptop is back
            self.db.update_task(nxt["id"], state="running", started=time.time(), cmd_id=cid, error=None,
                                tries=nxt["tries"] + 1)
            self.db.append_task_log(nxt["id"], f"{_stamp()} started\n")
            self._changed(serial)

    def _finish(self, t, state, error=None):
        self.db.update_task(t["id"], state=state, finished=time.time(), error=error)
        text = {"done": "done", "stopped": "stopped", "failed": "failed"}[state]
        self.db.append_task_log(t["id"], f"{_stamp()} {text}{': ' + error if error else ''}\n")
        serial = t["serial"]
        self.last_step.pop(serial, None)
        self._changed(serial)
        if state == "failed":
            return  # the list waits for the user
        self.pump(serial)
        if state == "done":
            self._maybe_shutdown(serial)

    def _maybe_shutdown(self, serial):
        """Switch off when the list is done and the user asked for it."""
        if not self.shutdown_planned(serial) or not self.backend.is_online(serial):
            return
        if self.laptop_busy(serial) or self.planned(serial) or self.needs_review(serial):
            return
        self.db.set_tasks_shutdown(serial, False)
        if self.backend.send_command(serial, "shutdown") is not None:
            log.info("%s: all tasks done, shutting down", serial)
        self._changed(serial)

    def _revive(self, serial, kind):
        """After a lost connection the laptop says it is still at the job:
        the task that lost the connection runs again (its answer comes
        with the same command id)."""
        last = next((t for t in reversed(self.db.tasks(serial)) if t["kind"] == kind), None)
        if last is None or last["state"] != "failed" or last["reviewed"] or last["error"] not in LOST:
            return None
        self.db.update_task(last["id"], state="running", finished=None, error=None)
        self.db.append_task_log(last["id"], f"{_stamp()} connected again, the laptop is still at it\n")
        self._changed(serial)
        return self.db.task(last["id"])

    def _laptop_task(self, serial, kind):
        """A job started on the laptop itself (console, automatic tests)."""
        origin = "auto" if kind == "tests" else "laptop"
        tid = self.db.add_task(serial, kind, {}, state="running", origin=origin, log=f"{_stamp()} started on the laptop\n")
        self._changed(serial)
        return self.db.task(tid)

    # ------------------------------------------------------------ events

    def handle(self, kind, serial, payload):
        with self.lock:
            if kind == "online":
                self.reading.discard(serial)
                if not payload.get("tests"):
                    self.reading.add(serial)  # after starting it reads its information only
                # the laptop says what it does right after connecting (tests
                # starting by themselves show up as a task): wait for that
                if self.connect_delay:
                    timer = threading.Timer(self.connect_delay, lambda: self.event("retry", serial))
                    timer.daemon = True
                    timer.start()
                else:
                    self.pump(serial)
            elif kind == "offline":
                self.reading.discard(serial)
                for t in self.running(serial):
                    self._finish(t, "failed", LOST[0])
            elif kind == "stage":
                self._stage(serial, payload)
            elif kind == "cmd_output":
                t = self.db.task_by_cmd(payload.get("id"))
                if t is not None:
                    self.db.append_task_log(t["id"], payload.get("text") or "")
            elif kind == "cmd_done":
                self._cmd_done(serial, payload)
            elif kind == "retry":
                self.pump(serial)

    def _stage(self, serial, payload):
        stage = payload.get("stage")
        detail = payload.get("detail") or ""
        job = JOB_STAGES.get(stage)
        if job == "tests" and serial in self.reading and not self.running(serial, "tests"):
            return
        if job:
            running = self.running(serial, job)
            t = running[0] if running else (self._revive(serial, job) or self._laptop_task(serial, job))
            if job == "install":
                step = (payload.get("install") or {}).get("step")
                if step and step != self.last_step.get(serial):
                    self.last_step[serial] = step
                    self.db.append_task_log(t["id"], f"{_stamp()} {step}\n")
            elif job == "tests":
                self.db.append_task_log(t["id"], f"{_stamp()} {stage.replace('_', ' ')}{': ' + detail if detail else ''}\n")
            return
        end = END_STAGES.get(stage)
        if end == "tests" and serial in self.reading:
            self.reading.discard(serial)
            if not self.running(serial, "tests"):
                self.pump(serial)
                return
        if end:
            for t in self.running(serial, end):
                if t["kind"] == "tests" or not t["cmd_id"] or t["origin"] != "server":
                    # tests end with their stage; a job from the laptop has no command here
                    state, error = _result(end, detail)
                    self.db.append_task_log(t["id"], f"{_stamp()} {detail}\n" if detail and state == "done" else "")
                    self._finish(t, state, error)
            self.pump(serial)

    def _cmd_done(self, serial, payload):
        t = self.db.task_by_cmd(payload.get("id"))
        if t is None or t["state"] != "running":
            return
        rc, error = payload.get("rc"), payload.get("error")
        if error and "already running" in error:
            if t["kind"] == "tests":
                return  # they run; their stage ends the task
            # the laptop has not let go of the last job yet: try again shortly
            if t["tries"] < MAX_TRIES:
                self.db.update_task(t["id"], state="queued", cmd_id=None)
                self.db.append_task_log(t["id"], f"{_stamp()} the laptop is still busy, trying again\n")
                self._changed(serial)
                timer = threading.Timer(self.retry_delay, lambda: self.event("retry", serial))
                timer.daemon = True
                timer.start()
                return
        if t["kind"] == "tests":
            if rc == 0 and not error:
                return  # started; ends with the stage "done"
            self._finish(t, "failed", error or f"exit code {rc}")
            return
        if rc == 0 and not error:
            self._finish(t, "done")
        elif error == "stopped":
            self._finish(t, "stopped")
        else:
            self._finish(t, "failed", error or f"exit code {rc}")

    def _changed(self, serial):
        self.notify("tasks", serial, {})


def _result(kind, detail):
    """(state, error) from the stage text that ends a job."""
    d = (detail or "").lower()
    if "stopped" in d:
        return "stopped", None
    if kind == "tests":
        return ("failed", detail) if d.startswith("checks aborted") else ("done", None)
    if kind == "shred":
        return ("done", None) if d.startswith("all drives wiped") else ("failed", detail or "wipe failed")
    return ("failed", detail) if d.startswith("failed") else ("done", None)


def duration(t):
    """How long a task ran (or runs), as text."""
    if not t.get("started"):
        return ""
    return fmt.fmt_duration((t.get("finished") or time.time()) - t["started"]) or ""
