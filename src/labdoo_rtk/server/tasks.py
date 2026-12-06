"""Tasks per laptop: tests, wipe, installation, one after the other.

A task is the server's record of a job (common/jobs.py). The server plans
tasks; when nothing runs on the laptop it sends the next one as a command
and the task follows the job from then on: the laptop reports each job's
start and end (`job`) and, after connecting, all its jobs (`jobs`). Jobs
started on the laptop (console) become tasks when the server hears of them.

States
    queued   planned, waits for its turn
    running  sent to the laptop and not ended
    lost     running when the connection ended (or the server closed); the
             laptop's list of jobs after it connects again says how it went
    done | failed | stopped

Rules
    - tasks only for connected laptops; one installation and one test run
      at a time (planned or running)
    - a task starts when the laptop runs no job and no task of it runs
    - a failed task holds the laptop's list until the user has looked at it
      (proceed, add again or remove); a stopped one does not
    - "shut down when all tasks are done": after a task ended well and
      nothing is planned, running or waiting for review
    - untested laptops get a tests task once per start of the client
      (setting "Automatically test untested laptops"), before the others

Events from the backend (any thread) go through event(); a worker thread
handles them in order. The GUI calls add/remove/... directly. One lock
keeps the list consistent; commands are sent while holding it, so a job
report never finds its task half updated.
"""

import logging
import queue
import threading
import time
import uuid

from ..common import fmt
from ..common import jobs as J

log = logging.getLogger(__name__)

QUEUED, RUNNING, LOST = "queued", "running", "lost"
DONE, FAILED, STOPPED = J.DONE, J.FAILED, J.STOPPED
STATES = (QUEUED, RUNNING, LOST, DONE, FAILED, STOPPED)
OPEN = (QUEUED, RUNNING, LOST)  # not ended
ACTIVE = (RUNNING, LOST)  # sent to the laptop, not ended
MAX_BUSY = 5  # answers "already running" before the task fails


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
        self.worker = None
        self.synced = set()  # connected laptops whose list of jobs has arrived
        self.runs = {}  # serial -> run id of the connected client (None: client without job reports)
        self.auto_tests = {}  # serial -> plan tests when the list of jobs arrives
        self.ended_unsynced = set()  # laptops with a task done while their list of jobs is read
        self._lost_at_start()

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
        """From the backend: online, offline, jobs, job, output, cmd_done."""
        if self.worker is None:
            self.handle(kind, serial, payload or {})  # no worker (tests): at once
        else:
            self.events.put((kind, serial, payload or {}))

    def _lost_at_start(self):
        """Tasks that ran when the server closed: the laptop tells how they
        went when it connects again."""
        for t in self.db.tasks_in_state(RUNNING):
            self.db.update_task(t["id"], state=LOST)
            self._log(t, "the server was closed while this ran")

    # ------------------------------------------------------------ reading

    def tasks(self, serial):
        return self.db.tasks(serial)

    def _of(self, serial, states, kind=None):
        return [t for t in self.db.tasks(serial) if t["state"] in states and (kind is None or t["kind"] == kind)]

    def running(self, serial, kind=None):
        return self._of(serial, (RUNNING,), kind)

    def planned(self, serial, kind=None):
        """Tasks not ended yet: planned, running or lost."""
        return self._of(serial, OPEN, kind)

    def needs_review(self, serial):
        """The failed task that holds the list, or None."""
        return next((t for t in self.db.tasks(serial) if t["state"] == FAILED and not t["reviewed"]), None)

    def doing(self, serial, kind):
        """The laptop runs a job of this kind (task or not)."""
        return self.backend.doing(serial, kind)

    def laptop_busy(self, serial):
        """Something runs on the laptop, or a task of it has not ended there."""
        return bool(self.backend.running_jobs(serial)) or bool(self._of(serial, ACTIVE))

    def busy(self, serial):
        """A new task would wait: something runs, is planned or waits for review."""
        return self.laptop_busy(serial) or bool(self.planned(serial)) or self.needs_review(serial) is not None

    def shutdown_planned(self, serial):
        return bool((self.db.get(serial) or {}).get("tasks_shutdown"))

    # ------------------------------------------------------------ the user's changes

    def check_add(self, serial, kind):
        """Raise TaskRefused when this task may not be added."""
        if kind not in J.KINDS:
            raise TaskRefused(f"unknown task {kind}")
        if not self.backend.is_online(serial):
            raise TaskRefused("offline")
        if kind == J.INSTALL and (self.planned(serial, J.INSTALL) or self.doing(serial, J.INSTALL)):
            raise TaskRefused("an installation is already planned or running")
        if kind == J.TESTS and (self.planned(serial, J.TESTS) or self.doing(serial, J.TESTS)):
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

    def add_again(self, task_id, params=None):
        """Plan an ended task once more (params: other settings, e.g. to
        resume an installation). A failed task it replaces counts as looked
        at. Returns the new task's id."""
        with self.lock:
            t = self.db.task(task_id)
            if t is None:
                raise TaskRefused("the task is gone")
            if t["state"] in OPEN:
                raise TaskRefused("the task has not ended")
            if t["state"] == FAILED and not t["reviewed"]:
                self.check_add(t["serial"], t["kind"])  # before it counts as looked at
                self.db.update_task(task_id, reviewed=True)
                self._log(t, "added again")
            return self.add(t["serial"], t["kind"], params if params is not None else t["params"])

    def remove(self, task_id):
        with self.lock:
            t = self.db.task(task_id)
            if t is None:
                return
            if t["state"] == RUNNING:
                raise TaskRefused("a running task cannot be removed; stop it first")
            self.db.delete_task(task_id)
            self._changed(t["serial"])
            self.pump(t["serial"])

    def clear(self, serial):
        """Remove all but the running tasks."""
        with self.lock:
            for t in self.db.tasks(serial):
                if t["state"] != RUNNING:
                    self.db.delete_task(t["id"])
            self._changed(serial)
            self.pump(serial)

    def proceed(self, task_id):
        """The user has looked at a failed task: go on with the next ones."""
        with self.lock:
            t = self.db.task(task_id)
            if t is None or t["state"] != FAILED or t["reviewed"]:
                return
            self.db.update_task(task_id, reviewed=True)
            self._log(t, "looked at, going on with the next tasks")
            self._changed(t["serial"])
            self.pump(t["serial"])

    def set_shutdown(self, serial, on):
        with self.lock:
            self.db.set_tasks_shutdown(serial, on)
            self._changed(serial)

    # ------------------------------------------------------------ running

    def pump(self, serial):
        """Send the next planned task if the laptop is free."""
        with self.lock:
            if serial not in self.synced or not self.backend.is_online(serial):
                return
            if self.laptop_busy(serial) or self.needs_review(serial):
                return
            nxt = next((t for t in self.db.tasks(serial) if t["state"] == QUEUED), None)
            if nxt is None:
                return
            # the list switches off at its end, not the job (see _maybe_shutdown)
            params = dict(nxt["params"], shutdown=False) if nxt["kind"] != J.TESTS else {}
            # recorded before it is sent: the laptop may start it at once
            cid = uuid.uuid4().hex[:12]
            self.db.update_task(nxt["id"], state=RUNNING, started=time.time(), finished=None, job=cid,
                                run=self.runs.get(serial), error=None)
            if self.backend.send_command(serial, J.ACTION[nxt["kind"]], command_id=cid, **params) is None:
                # offline now; it starts when the laptop is back
                self.db.update_task(nxt["id"], state=QUEUED, started=None, job=None, run=None)
                return
            self._log(nxt, "started")
            self._changed(serial)

    def _finish(self, t, state, error=None):
        if state == DONE:
            error = None
        self.db.update_task(t["id"], state=state, finished=time.time(), error=error)
        self._log(t, state + (f": {error}" if error and error != state else ""))
        serial = t["serial"]
        self._changed(serial)
        if state == FAILED:
            return  # the list waits for the user
        if serial not in self.synced:
            # reading the laptop's list of jobs: decide when all of it is read
            if state == DONE:
                self.ended_unsynced.add(serial)
            return
        self.pump(serial)
        if state == DONE:
            self._maybe_shutdown(serial)

    def _maybe_shutdown(self, serial):
        """Switch off when the list is done and the user asked for it."""
        if serial not in self.synced or not self.shutdown_planned(serial) or not self.backend.is_online(serial):
            return
        if self.busy(serial):
            return
        self.db.set_tasks_shutdown(serial, False)
        if self.backend.send_command(serial, "shutdown") is not None:
            log.info("%s: all tasks done, shutting down", serial)
        self._changed(serial)

    def _plan_auto_tests(self, serial, run):
        """Untested laptop: tests first, once per start of the client."""
        if not run or (self.db.get(serial) or {}).get("auto_run") == run:
            return
        self.db.set_auto_run(serial, run)
        if self.planned(serial, J.TESTS) or self.doing(serial, J.TESTS):
            return
        self.db.add_task(serial, J.TESTS, {}, origin="auto", first=True,
                         log=f"{_stamp()} planned: the laptop has not been tested\n")

    # ------------------------------------------------------------ events

    def handle(self, kind, serial, payload):
        with self.lock:
            if kind == "online":
                self.runs[serial] = payload.get("run")
                self.auto_tests[serial] = bool(payload.get("auto_tests"))
                self.synced.discard(serial)
                if not payload.get("run"):
                    # a client without job reports: its tasks end with the command's answer
                    self.synced.add(serial)
                    self.pump(serial)
            elif kind == "offline":
                self.synced.discard(serial)
                self.ended_unsynced.discard(serial)
                self.runs.pop(serial, None)
                for t in self.running(serial):
                    self.db.update_task(t["id"], state=LOST)
                    self._log(t, "connection lost")
                    self._changed(serial)
            elif kind == "jobs":
                self._jobs(serial, payload)
            elif kind == "job":
                job = J.valid(payload.get("job"))
                if job is not None:
                    self._job(serial, job)
                    self.pump(serial)
            elif kind == "output":
                t = self._task_of(serial, payload.get("id"))
                if t is not None and payload.get("text"):
                    self.db.append_task_log(t["id"], payload["text"])
            elif kind == "cmd_done":
                self._cmd_done(serial, payload)

    def _task_of(self, serial, job_id, run=None):
        """The task of a job. Ids from the console repeat after the client
        restarted, so the run must match."""
        if not job_id:
            return None
        run = run or self.runs.get(serial)
        for t in reversed(self.db.tasks_by_job(serial, str(job_id))):
            if not t.get("run") or not run or t["run"] == run:
                return t
        return None

    def _jobs(self, serial, payload):
        """The laptop's jobs after connecting: tasks that were running learn
        how they went, jobs started on the laptop become tasks."""
        run = payload.get("run") or self.runs.get(serial)
        jobs = [j for j in (J.valid(x) for x in payload.get("jobs") or []) if j]
        by_id = {j["id"]: j for j in jobs}
        for t in self._of(serial, ACTIVE):
            same_run = not t.get("run") or t["run"] == run
            job = by_id.get(t["job"]) if same_run else None
            if job is None:
                self._finish(t, FAILED, "the laptop does not know this task" if same_run
                             else "the laptop was restarted while it ran")
            elif job["state"] == J.RUNNING:
                if t["state"] == LOST:
                    self.db.update_task(t["id"], state=RUNNING)
                    self._log(t, "connected again, the laptop is still at it")
                    self._changed(serial)
            else:
                self._log(t, "connected again")
                self._finish(t, job["state"], job["error"])
        for job in sorted(jobs, key=_number):  # in start order: see _new_laptop_job
            self._job(serial, job, run)
        if self.auto_tests.get(serial):
            self._plan_auto_tests(serial, run)
        self.synced.add(serial)
        self._changed(serial)
        self.pump(serial)
        if serial in self.ended_unsynced:
            self.ended_unsynced.discard(serial)
            self._maybe_shutdown(serial)

    def _job(self, serial, job, run=None):
        """A job started or ended on the laptop."""
        t = self._task_of(serial, job["id"], run)
        if t is None:
            if job["kind"] not in J.KINDS or job["origin"] == "server":
                return  # the information read, or a task the user removed
            if not self._new_laptop_job(serial, job["id"], run or self.runs.get(serial)):
                return  # listed before and removed by the user since
            # started on the laptop (console) or by itself: a task for the list
            self.db.add_task(serial, job["kind"], {}, state=RUNNING, origin=job["origin"], job=job["id"],
                             run=run or self.runs.get(serial), log=f"{_stamp()} started on the laptop\n")
            t = self._task_of(serial, job["id"], run)
            self._changed(serial)
        if job["state"] == J.RUNNING:
            if t["state"] == LOST:
                self.db.update_task(t["id"], state=RUNNING)
                self._changed(serial)
        elif t["state"] in ACTIVE:
            self._finish(t, job["state"], job["error"])

    def _new_laptop_job(self, serial, job_id, run):
        """True the first time the server hears of this job of the laptop.
        The laptop numbers its own jobs ("local:N"); after reconnecting it
        sends the ended ones again, also those the user removed from the list."""
        n = _number({"id": job_id})
        if not n:
            return True
        seen_run, seen_n = self.db.jobs_seen(serial)
        if run and seen_run == run and n <= seen_n:
            return False
        if run:
            self.db.set_jobs_seen(serial, run, n if seen_run != run else max(n, seen_n))
        return True

    def _cmd_done(self, serial, payload):
        t = self._task_of(serial, payload.get("id"))
        if t is None or t["state"] != RUNNING:
            return  # the job's report ended it already
        error, rc = payload.get("error"), payload.get("rc")
        if payload.get("busy"):
            # a job the server has not heard of yet holds the laptop: the
            # task waits; the end of that job sends it again
            n = int(t.get("tries") or 0) + 1
            if n < MAX_BUSY:
                self.db.update_task(t["id"], state=QUEUED, job=None, run=None, started=None, tries=n)
                self._log(t, f"the laptop is busy: {error}")
                self._changed(serial)
                return
        # no job report (the command failed before the job started, or a
        # client without job reports): the answer ends the task
        if rc == 0 and not error:
            self._finish(t, DONE)
        elif error == "stopped":
            self._finish(t, STOPPED, error)
        else:
            self._finish(t, FAILED, error or f"exit code {rc}")

    def _log(self, t, text):
        self.db.append_task_log(t["id"], f"{_stamp()} {text}\n")

    def _changed(self, serial):
        self.notify("tasks", serial, {})


def _number(job):
    """The number in a job id from the laptop ("local:7" -> 7), else 0."""
    try:
        return int(str(job["id"]).rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return 0


def duration(t):
    """How long a task ran (or runs), as text."""
    if not t.get("started"):
        return ""
    return fmt.fmt_duration((t.get("finished") or time.time()) - t["started"]) or ""
