"""Tasks per laptop: wipes and installations, one after the other.

A task is the server's record of a job (common/jobs.py). The server plans
tasks; when no wipe or installation runs on the laptop it sends the next
one as a command and the task follows the job from then on: the laptop
reports each job's start and end (`job`), its checkpoints (`checkpoint`)
and, after connecting, all its jobs (`jobs`). Wipes and installations
started on the laptop (console) become tasks when the server hears of
them. The tests are no tasks: they run next to a task and nothing waits
for them.

States
    queued     planned, waits for its turn
    running    sent to the laptop and not ended
    lost       running when the connection ended (or the server closed);
               the laptop's list of jobs after it connects again says how
               it went
    paused     halted on the laptop (or the laptop was restarted while it
               ran); resume goes on from the last checkpoint
    done | failed | cancelled

Rules
    - tasks only for connected laptops; one installation open at a time
      (a second wipe is allowed; the window warns)
    - a task starts when the laptop runs no wipe or installation, no task
      of it runs or is paused, and no failed task waits for review; with
      the setting "Start tasks immediately" off only after "Run tasks"
    - pause and cancel are sent to the laptop; the state changes when the
      laptop reports the job paused or cancelled ("pausing…" meanwhile)
    - cancelling a task that never ran removes it; a task that ran stays
      with its messages
    - "shut down when all tasks are done": only after a task ended well and
      nothing is planned, running, paused or waiting for review; the box
      is cleared when the last task fails or is cancelled

Events from the backend (any thread) go through event(); a worker thread
handles them in order. The GUI calls add/pause/... directly. One lock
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
PAUSED, DONE, FAILED, CANCELLED = J.PAUSED, J.DONE, J.FAILED, J.CANCELLED
STATES = (QUEUED, RUNNING, LOST, PAUSED, DONE, FAILED, CANCELLED)
OPEN = (QUEUED, RUNNING, LOST, PAUSED)  # not ended
ACTIVE = (RUNNING, LOST, PAUSED)  # started and not ended: the laptop's current task
ON_LAPTOP = (RUNNING, LOST)  # (maybe) running on the laptop
ENDED = (DONE, FAILED, CANCELLED)
MAX_BUSY = 5  # answers "already running" before the task fails


class TaskRefused(Exception):
    pass


def _stamp():
    return time.strftime("%H:%M:%S")


class TaskQueue:
    def __init__(self, db, backend, notify=None, recover=True):
        """recover=False: the owner calls recover() once it is sure to be the
        only server on this database (Backend: when it holds the port)."""
        self.db = db
        self.backend = backend
        self.notify = notify or (lambda kind, serial, payload: None)
        self.lock = threading.RLock()
        self.events = queue.Queue()
        self.worker = None
        self.synced = set()  # connected laptops whose list of jobs has arrived
        self.runs = {}  # serial -> run id of the connected client
        self.ended_unsynced = set()  # laptops with a task done while their list of jobs is read
        self.halts = {}  # command id of a pause/cancel -> (task id, "pause"|"cancel")
        self.seen = set()  # laptops with tasks in this session of the server (Tasks Monitor)
        if recover:
            self.recover()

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
        """From the backend: online, offline, jobs, job, output, checkpoint, cmd_done."""
        if self.worker is None:
            self.handle(kind, serial, payload or {})  # no worker (tests): at once
        else:
            self.events.put((kind, serial, payload or {}))

    def recover(self):
        """Tasks that ran when the server closed: the laptop tells how they
        went when it connects again."""
        for t in self.db.tasks_in_state(RUNNING):
            self.db.update_task(t["id"], state=LOST, request=None)
            self._log(t, "the server was closed while this ran")
        for state in (LOST, PAUSED, QUEUED):
            for t in self.db.tasks_in_state(state):
                if t.get("request"):
                    self.db.update_task(t["id"], request=None)
                self.seen.add(t["serial"])

    # ------------------------------------------------------------ reading

    def tasks(self, serial):
        return self.db.tasks(serial)

    def _of(self, serial, states, kind=None):
        return [t for t in self.db.tasks(serial) if t["state"] in states and (kind is None or t["kind"] == kind)]

    def running(self, serial, kind=None):
        return self._of(serial, (RUNNING,), kind)

    def planned(self, serial, kind=None):
        """Tasks not ended yet: queued, running, lost or paused."""
        return self._of(serial, OPEN, kind)

    def queued(self, serial):
        return self._of(serial, (QUEUED,))

    def current(self, serial):
        """The laptop's current task: running, lost, paused, or a failed one
        waiting for review; None."""
        return next(iter(self._of(serial, ACTIVE)), None) or self.needs_review(serial)

    def needs_review(self, serial):
        """The failed task that holds the list, or None."""
        return next((t for t in self.db.tasks(serial) if t["state"] == FAILED and not t["reviewed"]), None)

    def doing(self, serial, kind):
        """The laptop runs a job of this kind (task or not)."""
        return self.backend.doing(serial, kind)

    def laptop_busy(self, serial):
        """A wipe or installation runs on the laptop, or a task of it has not ended there."""
        exclusive = [j for j in self.backend.running_jobs(serial) if j.get("kind") in J.EXCLUSIVE]
        return bool(exclusive) or bool(self._of(serial, ON_LAPTOP))

    def blocked(self, serial):
        """The next task may not start: something runs, a task is paused or waits for review."""
        return self.laptop_busy(serial) or bool(self._of(serial, (PAUSED,))) or self.needs_review(serial) is not None

    def busy(self, serial):
        """A new task would wait."""
        return self.blocked(serial) or bool(self.queued(serial))

    def shutdown_planned(self, serial):
        return bool((self.db.get(serial) or {}).get("tasks_shutdown"))

    def autostart(self):
        return bool(getattr(getattr(self.backend, "cfg", None), "start_tasks", True))

    def waiting_for_run(self, serial):
        """Queued tasks wait for "Run tasks" (setting "Start tasks immediately" off)."""
        return not self.autostart() and not (self.db.get(serial) or {}).get("tasks_go") and bool(self.queued(serial))

    def monitor(self):
        """Rows for the Tasks Monitor: laptops with open tasks, or with tasks
        in this session of the server. [{serial, current, queued, open, last}]"""
        rows = []
        for serial in sorted(self.seen):
            tasks = self.db.tasks(serial)
            if not tasks:
                continue
            rows.append(
                {
                    "serial": serial,
                    "current": self.current(serial),
                    "queued": sum(t["state"] == QUEUED for t in tasks),
                    "open": any(t["state"] in OPEN for t in tasks),
                    "last": tasks[-1],
                }
            )
        return rows

    # ------------------------------------------------------------ the user's changes

    def check_add(self, serial, kind):
        """Raise TaskRefused when this task may not be added."""
        if kind not in J.KINDS:
            raise TaskRefused(f"unknown task {kind}")
        if not self.backend.is_online(serial):
            raise TaskRefused("offline")
        if kind == J.INSTALL and (self.planned(serial, J.INSTALL) or self.doing(serial, J.INSTALL)):
            raise TaskRefused("an installation is already planned or running")

    def add(self, serial, kind, params=None, checkpoint=None):
        """Plan a task; it starts at once when nothing else runs (and the
        setting allows). Returns its id."""
        params = dict(params or {})
        with self.lock:
            self.check_add(serial, kind)
            if params.pop("shutdown", False):
                # one switch-off when all tasks are done, not after this one
                self.db.set_tasks_shutdown(serial, True)
            tid = self.db.add_task(serial, kind, params, log=f"{_stamp()} planned\n", checkpoint=checkpoint)
            self.seen.add(serial)
            self._changed(serial)
            self.pump(serial)
            return tid

    def retry(self, task_id, params=None):
        """Plan an ended task once more with its settings ("Retry" after a
        failure or cancel, "Run again" after done). A failed installation
        goes on from its last state. A failed task waiting for review counts
        as looked at. Returns the new task's id."""
        with self.lock:
            t = self._get(task_id)
            if t["state"] in OPEN:
                raise TaskRefused("the task has not ended")
            self.check_add(t["serial"], t["kind"])
            if t["state"] == FAILED and not t["reviewed"]:
                self.db.update_task(task_id, reviewed=True)
            self._log(t, "planned again")
            resume = t["checkpoint"] if t["state"] == FAILED and t["kind"] == J.INSTALL else None
            return self.add(t["serial"], t["kind"], params if params is not None else t["params"], checkpoint=resume)

    def pause(self, task_id):
        """Ask the laptop to pause the running task; it becomes paused when
        the laptop has paused it."""
        with self.lock:
            t = self._get(task_id)
            if t["state"] != RUNNING:
                raise TaskRefused("only a running task can be paused")
            if t.get("request"):
                return
            self._halt(t, "pause")

    def resume(self, task_id):
        """Go on with a paused task: it starts next, from its last checkpoint."""
        with self.lock:
            t = self._get(task_id)
            if t["state"] != PAUSED:
                raise TaskRefused("the task is not paused")
            serial = t["serial"]
            if not self.backend.is_online(serial):
                raise TaskRefused("offline")
            first = min([q["seq"] for q in self.queued(serial)] + [t["seq"] + 1])
            self.db.update_task(t["id"], state=QUEUED, seq=min(t["seq"], first - 1), request=None, tries=0)
            self._log(t, "resumed")
            self.db.set_tasks_go(serial, True)  # resuming is running it
            self._changed(serial)
            self.pump(serial)

    def cancel(self, task_id):
        """Cancel a task: a planned one that never ran is removed, a running
        one is cancelled on the laptop (the next one starts then), a paused
        or lost one ends as cancelled."""
        with self.lock:
            t = self._get(task_id)
            serial = t["serial"]
            if t["state"] == QUEUED and not t["started"]:
                self.db.delete_task(t["id"])
                self._after_cancel(serial)
                self._changed(serial)
                self.pump(serial)
            elif t["state"] == RUNNING:
                if t.get("request") != "cancel":
                    self._halt(t, "cancel")
            elif t["state"] in (QUEUED, PAUSED, LOST):
                # a paused job on the laptop is dropped there too; a lost one
                # is cancelled when the laptop is back (see _jobs)
                if t["state"] == PAUSED and t["run"] and t["run"] == self.runs.get(serial):
                    self._send_halt(t, "cancel")
                self._finish(t, CANCELLED, request="cancel" if t["state"] == LOST else None)
            else:
                raise TaskRefused("the task has ended")

    def cancel_all(self, serials=None):
        """Cancel every open task (of these laptops, or all)."""
        with self.lock:
            for serial in list(serials if serials is not None else self.seen):
                for t in reversed(self.planned(serial)):  # the planned ones first: nothing starts in between
                    try:
                        self.cancel(t["id"])
                    except TaskRefused:
                        pass

    def clear_scheduled(self, serial):
        """Remove the planned tasks that have not started yet (a resumed one
        that waits ends as cancelled)."""
        with self.lock:
            for t in reversed(self.queued(serial)):
                self.cancel(t["id"])

    def remove(self, task_id):
        """Remove a task from the list: a planned one is cancelled, an ended
        one deleted with its messages."""
        with self.lock:
            t = self.db.task(task_id)
            if t is None:
                return
            if t["state"] == QUEUED:
                self.cancel(task_id)
                return
            if t["state"] in ACTIVE:
                raise TaskRefused("cancel the task first")
            self.db.delete_task(task_id)
            self._changed(t["serial"])
            self.pump(t["serial"])

    def clear(self, serial):
        """Remove the previous tasks (ended and looked at)."""
        with self.lock:
            for t in self._of(serial, ENDED):
                if t["state"] != FAILED or t["reviewed"]:
                    self.db.delete_task(t["id"])
            self._changed(serial)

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

    def move(self, task_id, step):
        """Move a planned task up (-1) or down (+1) among the planned ones."""
        with self.lock:
            t = self._get(task_id)
            if t["state"] != QUEUED:
                raise TaskRefused("only planned tasks can be moved")
            q = self.queued(t["serial"])
            i = next(i for i, x in enumerate(q) if x["id"] == t["id"])
            j = i + (1 if step > 0 else -1)
            if not 0 <= j < len(q):
                return
            self.db.update_task(q[i]["id"], seq=q[j]["seq"])
            self.db.update_task(q[j]["id"], seq=q[i]["seq"])
            self._changed(t["serial"])

    def run_tasks(self, serial):
        """ "Run tasks": start the planned tasks (setting "Start tasks immediately" off)."""
        with self.lock:
            self.db.set_tasks_go(serial, True)
            self._changed(serial)
            self.pump(serial)

    def set_shutdown(self, serial, on):
        with self.lock:
            if on and not self.planned(serial):
                raise TaskRefused("no task planned")
            self.db.set_tasks_shutdown(serial, on)
            self._changed(serial)

    def _get(self, task_id):
        t = self.db.task(task_id)
        if t is None:
            raise TaskRefused("the task is gone")
        return t

    def _halt(self, t, how):
        """Send pause/cancel for a running task."""
        if not self._send_halt(t, how):
            raise TaskRefused("offline")
        self.db.update_task(t["id"], request=how)
        self._log(t, "pausing" if how == "pause" else "cancelling")
        self._changed(t["serial"])

    def _send_halt(self, t, how):
        cid = uuid.uuid4().hex[:12]
        self.halts[cid] = (t["id"], how)
        if self.backend.send_command(t["serial"], how, command_id=cid, job=t["job"]) is None:
            self.halts.pop(cid, None)
            return False
        return True

    # ------------------------------------------------------------ running

    def pump(self, serial):
        """Send the next planned task if the laptop is free."""
        with self.lock:
            if not self.planned(serial):
                if (self.db.get(serial) or {}).get("tasks_go"):
                    self.db.set_tasks_go(serial, False)  # "Run tasks" counts for this list only
                return
            if serial not in self.synced or not self.backend.is_online(serial):
                return
            if self.blocked(serial) or self.waiting_for_run(serial):
                return
            nxt = next(iter(self.queued(serial)), None)
            if nxt is None:
                return
            # the list switches off at its end, not the job (see _maybe_shutdown)
            params = dict(nxt["params"], shutdown=False)
            if nxt["checkpoint"]:
                params["resume"] = nxt["checkpoint"]
            if nxt["job"]:
                params["resume_of"] = nxt["job"]  # a paused task goes on
            # recorded before it is sent: the laptop may start it at once
            cid = uuid.uuid4().hex[:12]
            self.db.update_task(
                nxt["id"],
                state=RUNNING,
                started=nxt["started"] or time.time(),
                finished=None,
                job=cid,
                run=self.runs.get(serial),
                error=None,
                request=None,
            )
            if self.backend.send_command(serial, J.ACTION[nxt["kind"]], command_id=cid, **params) is None:
                # offline now; it starts when the laptop is back
                self.db.update_task(nxt["id"], state=QUEUED, started=nxt["started"], job=nxt["job"], run=nxt["run"])
                return
            self._log(nxt, "resumed on the laptop" if nxt["job"] else "started")
            self._changed(serial)

    def _finish(self, t, state, error=None, checkpoint=None, request=None):
        if state in (DONE, PAUSED, CANCELLED):
            error = None
        fields = {"state": state, "error": error, "request": request}
        fields["finished"] = None if state == PAUSED else time.time()
        if checkpoint:
            fields["checkpoint"] = checkpoint
        self.db.update_task(t["id"], **fields)
        self._log(t, state + (f": {error}" if error and error != state else ""))
        serial = t["serial"]
        if state in (FAILED, CANCELLED):
            self._after_cancel(serial)
        self._changed(serial)
        if state in (FAILED, PAUSED):
            return  # the list waits for the user
        if serial not in self.synced:
            # reading the laptop's list of jobs: decide when all of it is read
            if state == DONE:
                self.ended_unsynced.add(serial)
            return
        self.pump(serial)
        if state == DONE:
            self._maybe_shutdown(serial)

    def _after_cancel(self, serial):
        """The last task failed or was cancelled: no switch-off."""
        if not self.planned(serial) and self.shutdown_planned(serial):
            self.db.set_tasks_shutdown(serial, False)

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

    # ------------------------------------------------------------ events

    def handle(self, kind, serial, payload):
        with self.lock:
            if kind == "online":
                self.runs[serial] = payload.get("run")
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
                    self.db.update_task(t["id"], state=LOST, request=None)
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
            elif kind == "checkpoint":
                t = self._task_of(serial, payload.get("id"))
                if t is not None and isinstance(payload.get("state"), dict):
                    self.db.update_task(t["id"], checkpoint=payload["state"])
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
        for t in self._of(serial, ON_LAPTOP):
            same_run = not t.get("run") or t["run"] == run
            job = by_id.get(t["job"]) if same_run else None
            if job is None and not same_run:
                # restarted or switched off while it ran: it goes on from the last checkpoint
                self._log(t, "the laptop was restarted while this ran; resume goes on from the last state")
                self._finish(t, PAUSED)
            elif job is None:
                self._finish(t, FAILED, "the laptop does not know this task")
            elif job["state"] == J.RUNNING:
                if job.get("checkpoint"):
                    self.db.update_task(t["id"], checkpoint=job["checkpoint"])
                if t["state"] == LOST:
                    self.db.update_task(t["id"], state=RUNNING)
                    self._log(t, "connected again, the laptop is still at it")
                    self._changed(serial)
            else:
                self._log(t, "connected again")
                self._end_by_job(t, job)
        # cancelled while the laptop was away, and still running there
        for t in self._of(serial, (CANCELLED,)):
            if t.get("request") == "cancel":
                job = by_id.get(t["job"]) if t.get("run") == run else None
                if job is not None and job["state"] == J.RUNNING:
                    self._send_halt(t, "cancel")
                self.db.update_task(t["id"], request=None)
        for job in sorted(jobs, key=_number):  # in start order: see _new_laptop_job
            self._job(serial, job, run)
        self.synced.add(serial)
        self._changed(serial)
        self.pump(serial)
        if serial in self.ended_unsynced:
            self.ended_unsynced.discard(serial)
            self._maybe_shutdown(serial)

    def _end_by_job(self, t, job):
        state = job["state"] if job["state"] in (DONE, FAILED, PAUSED, CANCELLED) else CANCELLED
        self._finish(t, state, job["error"], checkpoint=job.get("checkpoint"))

    def _job(self, serial, job, run=None):
        """A job started or ended on the laptop."""
        run = run or self.runs.get(serial)
        t = self._task_of(serial, job["id"], run)
        if t is None:
            if job["kind"] not in J.KINDS or job["origin"] == "server":
                return  # the tests or information read, or a task the user removed
            if not self._new_laptop_job(serial, job["id"], run):
                return  # listed before and removed by the user since
            paused = self._task_of(serial, job["resume_of"], run) if job.get("resume_of") else None
            if paused is not None and paused["state"] in (PAUSED, QUEUED):
                # "resume" on the laptop: the paused task goes on
                self.db.update_task(paused["id"], state=RUNNING, job=job["id"], run=run, finished=None, request=None)
                self._log(paused, "resumed on the laptop")
                t = self.db.task(paused["id"])
            else:
                # started on the laptop (console): a task for the list
                self.db.add_task(
                    serial,
                    job["kind"],
                    job.get("params") or {},
                    state=RUNNING,
                    origin=job["origin"],
                    job=job["id"],
                    run=run,
                    log=f"{_stamp()} started on the laptop\n",
                )
                t = self._task_of(serial, job["id"], run)
            self.seen.add(serial)
            self._changed(serial)
        if job.get("checkpoint"):
            self.db.update_task(t["id"], checkpoint=job["checkpoint"])
        if job["state"] == J.RUNNING:
            if t["state"] == LOST:
                self.db.update_task(t["id"], state=RUNNING)
                self._changed(serial)
        elif t["state"] in ON_LAPTOP:
            self._end_by_job(t, job)
        elif t["state"] == PAUSED and job["state"] == J.CANCELLED:
            self._finish(t, CANCELLED)  # dropped on the laptop ("cancel" in the console)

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
        halt = self.halts.pop(payload.get("id"), None)
        if halt is not None:
            # the answer to pause/cancel: the job's report changed the task already
            t = self.db.task(halt[0])
            if t is not None and t["state"] == RUNNING and t.get("request") == halt[1]:
                self.db.update_task(t["id"], request=None)
                self._log(t, f"could not {halt[1]}: {payload.get('error') or 'no answer'}")
                self._changed(serial)
            return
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
        # no job report (the command failed before the job started): the answer ends the task
        if rc == 0 and not error:
            self._finish(t, DONE)
        elif error in (PAUSED, CANCELLED):
            self._finish(t, error)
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
