"""The task list per laptop: order, conflicts, pause, cancel, resume,
failures, lost connections, the laptop's own jobs. A simulated laptop uses
the client's real job slots (client/jobs.py); a random walk over all actions
checks that no invalid state is reached; the real server and client run a
list over a WebSocket at the end."""

import random

import pytest

from labdoo_rtk.client.jobs import Busy, Jobs
from labdoo_rtk.common import jobs as J
from labdoo_rtk.server import tasks as T
from labdoo_rtk.server.db import Database
from labdoo_rtk.server.tasks import TaskQueue, TaskRefused


class FakeBackend:
    """What Backend keeps: who is online, the jobs the laptops reported.
    Commands go to the laptop's inbox."""

    def __init__(self):
        self.laptops = {}
        self.n = 0
        self.fail_send = False
        self.cfg = type("Cfg", (), {"start_tasks": True})()

    def is_online(self, s):
        return s in self.laptops and self.laptops[s].connected

    def running_jobs(self, s):
        lap = self.laptops.get(s)
        return list(lap.seen.values()) if lap and lap.connected else []

    def doing(self, s, kind):
        return any(j["kind"] == kind for j in self.running_jobs(s))

    def send_command(self, serial, action, command_id=None, **params):
        if not self.is_online(serial) or self.fail_send:
            return None
        self.n += 1
        cid = command_id or f"c{self.n}"
        self.laptops[serial].inbox.append((cid, action, params))
        return cid


class Laptop:
    """A client: real job slots, reports to the queue while connected."""

    def __init__(self, serial, be, q):
        self.serial, self.be, self.q = serial, be, q
        self.connected = False
        self.run = 0
        self.inbox = []
        self.seen = {}  # running jobs as the server knows them
        self.powered_off = False
        self.answers = []
        self.started = []  # (action, params) of the commands that started jobs
        self.restart()

    def restart(self):
        """A new start of the client: no jobs, a new run id."""
        if self.connected:
            self.disconnect()
        self.run += 1
        self.jobs = Jobs(self._report)
        self.powered_off = False

    @property
    def run_id(self):
        return f"{self.serial}-run{self.run}"

    def _report(self, job):
        if not self.connected:
            return  # dropped; the list of jobs goes out after connecting
        if job["state"] == J.RUNNING:
            self.seen[job["id"]] = job
        else:
            self.seen.pop(job["id"], None)
        self.q.event("job", self.serial, {"job": dict(job)})

    def connect(self, run=True):
        self.connected = True
        self.q.event("online", self.serial, {"run": self.run_id if run else None})
        if run:
            snap = self.jobs.snapshot()
            self.seen = {j["id"]: j for j in snap if j["state"] == J.RUNNING}
            self.q.event("jobs", self.serial, {"run": self.run_id, "jobs": snap})

    def disconnect(self):
        self.connected = False
        self.seen = {}
        self.inbox = []  # commands on the way are lost
        self.q.event("offline", self.serial)

    def process(self):
        """Take the commands the server sent."""
        while self.inbox:
            cid, action, params = self.inbox.pop(0)
            if action == "shutdown":
                self.powered_off = True
            elif action in ("pause", "cancel"):
                self.halt(cid, action, params.get("job"))
            else:
                kind = J.KIND_OF_ACTION[action]
                try:
                    self.jobs.start(cid, kind, "server", params=params, resume_of=params.get("resume_of"))
                    self.started.append((action, params))
                except Busy as exc:
                    self.answer(cid, None, str(exc), busy=True)

    def halt(self, cid, how, job_id):
        """What the client's pause/cancel does: the job ends paused or
        cancelled with its checkpoint, then the answer."""
        job = self.jobs.get(job_id) if job_id else None
        if job is None or job["kind"] not in J.EXCLUSIVE:
            paused = self.jobs.paused()
            if how == "cancel" and paused and job_id in (None, paused["id"]):
                self.jobs.cancel_paused(paused["id"])
                self.answer(cid, 0, None)
            else:
                self.answer(cid, None, "no wipe or installation running")
            return
        self.jobs.end(job["id"], J.PAUSED if how == "pause" else J.CANCELLED)
        self.answer(job["id"], 1, J.PAUSED if how == "pause" else J.CANCELLED)
        self.answer(cid, 0, None)

    def answer(self, cid, rc, error, busy=False):
        self.answers.append(cid)
        if self.connected:
            self.q.event("cmd_done", self.serial, {"id": cid, "rc": rc, "error": error, "busy": busy})

    def end(self, kind, state=J.DONE, error=None):
        job = self.jobs.of_kind(kind)
        assert job is not None, f"no {kind} job runs"
        self.jobs.end(job["id"], state, error)
        if job["origin"] != "auto":
            self.answer(job["id"], 0 if state == J.DONE else 1, error)
        return job["id"]

    def checkpoint(self, kind, state):
        job = self.jobs.of_kind(kind)
        self.jobs.checkpoint(job["id"], state)
        if self.connected:
            self.q.event("checkpoint", self.serial, {"id": job["id"], "state": state})

    def console(self, kind, params=None, resume_of=None):
        """A job started in the laptop's console."""
        return self.jobs.start(self.jobs.new_id("local"), kind, "laptop", params=params, resume_of=resume_of)["id"]

    def output(self, job_id, text):
        if self.connected:
            self.q.event("output", self.serial, {"id": job_id, "text": text})


def make_env(tmp_path, name="t"):
    db = Database(str(tmp_path / f"{name}.sqlite3"))
    be = FakeBackend()
    q = TaskQueue(db, be)
    for s in ("A", "B"):
        db.touch(s)
        be.laptops[s] = Laptop(s, be, q)
    return [db, be, q]


@pytest.fixture
def env(tmp_path):
    return make_env(tmp_path)


def lap(env, s="A"):
    return env[1].laptops[s]


def states(env, s="A"):
    return [(t["kind"], t["state"]) for t in env[0].tasks(s)]


def step(env):
    """The laptops take the commands sent so far."""
    for laptop in env[1].laptops.values():
        laptop.process()


def add(env, kind, params=None, s="A"):
    tid = env[2].add(s, kind, params)
    step(env)
    return tid


def server_restart(env):
    env[2] = TaskQueue(env[0], env[1])
    for x in env[1].laptops.values():
        x.q = env[2]
        if x.connected:
            x.connect()


# ---------------------------------------------------------------- order and conflicts


def test_idle_laptop_runs_a_task_at_once(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE, {"passes": 3, "shutdown": False})
    assert states(env) == [("wipe", "running")]
    assert lap(env).jobs.of_kind(J.WIPE)["id"] == db.task(tid)["job"]
    lap(env).output(db.task(tid)["job"], "pass 1/3\n")
    lap(env).end(J.WIPE)
    t = db.task(tid)
    assert t["state"] == "done" and "pass 1/3" in t["log"] and t["finished"]
    assert t["run"] == lap(env).run_id
    assert states(env) == [("wipe", "done")]  # the answer after the job report adds nothing


def test_the_command_carries_the_settings_without_shutdown(env):
    lap(env).connect()
    add(env, J.WIPE, {"passes": 1, "shutdown": True})
    assert lap(env).started == [("shred", {"passes": 1, "shutdown": False})]
    assert env[0].get("A")["tasks_shutdown"]


def test_tests_run_next_to_tasks_and_are_none(env):
    """The tests are no task: a wipe starts while they run, and they may
    start while a wipe runs."""
    lap(env).connect()
    lap(env).jobs.start("auto:1", J.TESTS, "auto")
    add(env, J.WIPE)
    assert states(env) == [("wipe", "running")]
    assert sorted(lap(env).jobs.kinds()) == ["tests", "wipe"]
    lap(env).jobs.end("auto:1", J.DONE)
    lap(env).jobs.start("c9", J.TESTS, "server")  # "Re-run checks" during the wipe
    assert states(env) == [("wipe", "running")]
    with pytest.raises(TaskRefused):
        env[2].add("A", J.TESTS)


def test_no_task_starts_before_the_laptop_said_what_it_does(env):
    """The list of jobs after connecting comes first: a wipe started in the
    console before must hold the planned installation."""
    db, be, q = env
    lap(env).connect()
    lap(env).disconnect()
    lap(env).console(J.WIPE, {"passes": 1})  # while offline
    lap(env).connected = True
    q.event("online", "A", {"run": lap(env).run_id})
    q.add("A", J.INSTALL, {"plan": {}})
    assert be.n == 0 and states(env) == [("install", "queued")]
    q.event("jobs", "A", {"run": lap(env).run_id, "jobs": lap(env).jobs.snapshot()})
    lap(env).seen = {j["id"]: j for j in lap(env).jobs.snapshot() if j["state"] == "running"}
    step(env)
    # the console wipe is a task now (with its settings) and holds the installation
    assert states(env) == [("install", "queued"), ("wipe", "running")]
    assert db.tasks("A")[1]["origin"] == "laptop" and db.tasks("A")[1]["params"] == {"passes": 1}
    lap(env).end(J.WIPE)
    step(env)
    assert states(env) == [("install", "running"), ("wipe", "done")]


def test_one_installation_open_at_a_time_but_wipes_may_repeat(env):
    lap(env).connect()
    add(env, J.INSTALL, {"plan": {}})
    with pytest.raises(TaskRefused, match="installation"):
        env[2].add("A", J.INSTALL, {"plan": {}})
    add(env, J.WIPE)
    add(env, J.WIPE)
    assert states(env) == [("install", "running"), ("wipe", "queued"), ("wipe", "queued")]
    lap(env).end(J.INSTALL)
    step(env)
    add(env, J.INSTALL, {"plan": {}})  # after it, another one is fine
    assert states(env)[-1] == ("install", "queued")


def test_no_installation_while_one_runs_from_the_console(env):
    lap(env).connect()
    lap(env).console(J.INSTALL)
    with pytest.raises(TaskRefused, match="installation"):
        env[2].add("A", J.INSTALL, {"plan": {}})


def test_no_tasks_for_offline_laptops_or_unknown_kinds(env):
    with pytest.raises(TaskRefused, match="offline"):
        env[2].add("A", J.WIPE)
    lap(env).connect()
    for kind in ("shred", "info", "exec", "tests"):
        with pytest.raises(TaskRefused):
            env[2].add("A", kind)
    assert env[0].tasks("A") == []


def test_laptops_do_not_mix(env):
    lap(env, "A").connect()
    lap(env, "B").connect()
    add(env, J.WIPE, s="A")
    add(env, J.WIPE, s="B")
    assert states(env, "A") == [("wipe", "running")] == states(env, "B")
    lap(env, "A").end(J.WIPE)
    assert states(env, "B") == [("wipe", "running")]


def test_reorder_planned_tasks(env):
    db, be, q = env
    lap(env).connect()
    add(env, J.WIPE, {"passes": 1})
    t2 = add(env, J.WIPE, {"passes": 2})
    t3 = add(env, J.INSTALL, {"plan": {}})
    q.move(t3, -1)
    assert states(env) == [("wipe", "running"), ("install", "queued"), ("wipe", "queued")]
    q.move(t3, -1)  # first of the planned ones already: stays
    q.move(t2, +1)  # last already
    with pytest.raises(TaskRefused):
        q.move(db.tasks("A")[0]["id"], +1)  # the running one
    lap(env).end(J.WIPE)
    step(env)
    assert lap(env).jobs.kinds() == ["install"]


# ---------------------------------------------------------------- pause and resume


def test_pause_waits_for_the_laptop_and_resume_goes_on(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE, {"passes": 3})
    add(env, J.INSTALL, {"plan": {}})
    lap(env).checkpoint(J.WIPE, {"disks": {"sda": {"pass": 1, "offset": 4096}}})
    q.pause(tid)
    t = db.task(tid)
    assert t["state"] == "running" and t["request"] == "pause"  # "pausing…" until the laptop has paused
    q.pause(tid)  # once is enough
    old_job = t["job"]
    step(env)
    t = db.task(tid)
    assert t["state"] == "paused" and t["request"] is None and not t["finished"]
    assert t["checkpoint"] == {"disks": {"sda": {"pass": 1, "offset": 4096}}}
    # a paused task holds the list
    assert states(env) == [("wipe", "paused"), ("install", "queued")] and not lap(env).jobs.kinds()
    assert q.current("A")["id"] == tid
    q.resume(tid)
    step(env)
    action, params = lap(env).started[-1]
    assert action == "shred" and params["resume"] == t["checkpoint"] and params["resume_of"] == old_job
    assert params["passes"] == 3
    assert states(env) == [("wipe", "running"), ("install", "queued")]
    assert "resumed" in db.task(tid)["log"]
    lap(env).end(J.WIPE)
    step(env)
    assert states(env) == [("wipe", "done"), ("install", "running")]


def test_resume_goes_before_the_planned_ones(env):
    db, be, q = env
    lap(env).connect()
    add(env, J.WIPE)
    q.pause(db.tasks("A")[0]["id"])
    step(env)
    add(env, J.INSTALL, {"plan": {}})
    q.resume(db.tasks("A")[0]["id"])
    step(env)
    assert lap(env).jobs.kinds() == ["wipe"]


def test_pause_only_a_running_task(env):
    db, be, q = env
    lap(env).connect()
    lap(env).console(J.WIPE)
    tid = add(env, J.INSTALL, {"plan": {}})
    with pytest.raises(TaskRefused):
        q.pause(tid)  # planned
    with pytest.raises(TaskRefused):
        q.resume(tid)


def test_pause_that_comes_too_late(env):
    """The job ended by itself before the pause arrived: the request goes."""
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    q.pause(tid)
    lap(env).end(J.WIPE)
    step(env)
    t = db.task(tid)
    assert t["state"] == "done" and t["request"] is None


def test_pause_without_answer_on_the_laptop_clears_the_request(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    q.pause(tid)
    lap(env).inbox.clear()
    cid = next(iter(q.halts))
    q.event("cmd_done", "A", {"id": cid, "rc": None, "error": "no wipe or installation running"})
    t = db.task(tid)
    assert t["state"] == "running" and t["request"] is None and "could not pause" in t["log"]


def test_laptop_restarted_while_it_ran_is_paused(env):
    """Switched off or restarted mid-task: the task is paused and resumes
    from the last checkpoint the server has."""
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.INSTALL, {"plan": {"image": {"name": "x"}}})
    lap(env).checkpoint(J.INSTALL, {"done": ["partition"]})
    lap(env).restart()
    assert db.task(tid)["state"] == "lost"
    lap(env).connect()
    t = db.task(tid)
    assert t["state"] == "paused" and "restarted" in t["log"]
    q.resume(tid)
    step(env)
    action, params = lap(env).started[-1]
    assert action == "install" and params["resume"] == {"done": ["partition"]}


def test_server_restart_while_the_laptop_wipes(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    env[2] = TaskQueue(db, be)  # the old one is gone
    assert db.task(tid)["state"] == "lost"
    lap(env).q = env[2]
    lap(env).connect()
    assert db.task(tid)["state"] == "running"
    lap(env).end(J.WIPE)
    assert db.task(tid)["state"] == "done"


def test_paused_on_the_laptop_while_offline(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    lap(env).disconnect()
    lap(env).jobs.end(db.task(tid)["job"], J.PAUSED)  # "pause" in the console while offline
    lap(env).connect()
    assert db.task(tid)["state"] == "paused"


# ---------------------------------------------------------------- cancel


def test_cancel_of_a_task_that_never_ran_removes_it(env):
    db, be, q = env
    lap(env).connect()
    add(env, J.WIPE)
    tid = add(env, J.INSTALL, {"plan": {}})
    q.cancel(tid)
    assert db.task(tid) is None and states(env) == [("wipe", "running")]


def test_cancel_of_a_running_task_goes_on_with_the_next(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE, {"shutdown": True})
    add(env, J.INSTALL, {"plan": {}})
    lap(env).output(db.task(tid)["job"], "pass 1/3\n")
    q.cancel(tid)
    assert db.task(tid)["request"] == "cancel"
    step(env)
    t = db.task(tid)
    assert t["state"] == "cancelled" and "pass 1/3" in t["log"] and t["finished"]
    assert states(env) == [("wipe", "cancelled"), ("install", "running")]
    assert db.get("A")["tasks_shutdown"]  # not the last task: the switch-off stays
    lap(env).end(J.INSTALL)
    step(env)
    assert lap(env).powered_off


def test_cancel_of_the_last_task_does_not_shut_down(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE, {"shutdown": True})
    q.cancel(tid)
    step(env)
    assert db.task(tid)["state"] == "cancelled"
    assert not lap(env).powered_off and not db.get("A")["tasks_shutdown"]


def test_cancel_of_a_paused_task(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    q.pause(tid)
    step(env)
    q.cancel(tid)
    step(env)
    assert db.task(tid)["state"] == "cancelled"
    assert lap(env).jobs.paused() is None  # dropped on the laptop too


def test_cancel_while_the_laptop_is_away(env):
    """Cancelled while lost: when the laptop is back and still at it, the
    cancel goes to it."""
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    lap(env).disconnect()
    q.cancel(tid)
    assert db.task(tid)["state"] == "cancelled"
    lap(env).connect()
    step(env)
    assert lap(env).jobs.kinds() == [] and db.task(tid)["state"] == "cancelled"
    assert db.task(tid)["request"] is None


def test_cancel_all_and_clear_scheduled(env):
    db, be, q = env
    for s in "AB":
        lap(env, s).connect()
        add(env, J.WIPE, s=s)
        add(env, J.INSTALL, {"plan": {}}, s=s)
    q.set_shutdown("A", True)
    q.clear_scheduled("A")
    assert states(env, "A") == [("wipe", "running")]
    assert db.get("A")["tasks_shutdown"]  # the running wipe may still end the list
    q.cancel_all()
    step(env)
    assert states(env, "A") == [("wipe", "cancelled")] and states(env, "B") == [("wipe", "cancelled")]
    assert not lap(env, "B").jobs.kinds()


def test_console_cancel_of_a_paused_task(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    q.pause(tid)
    step(env)
    lap(env).jobs.cancel_paused(db.task(tid)["job"])
    assert db.task(tid)["state"] == "cancelled"


# ---------------------------------------------------------------- failures and review


def test_failure_holds_the_list_until_looked_at(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    add(env, J.INSTALL, {"plan": {}})
    lap(env).end(J.WIPE, J.FAILED, "sda failed")
    step(env)
    assert states(env) == [("wipe", "failed"), ("install", "queued")]
    assert q.needs_review("A")["id"] == tid and q.current("A")["id"] == tid
    q.proceed(tid)
    step(env)
    assert states(env) == [("wipe", "failed"), ("install", "running")]


def test_retry_and_run_again(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.INSTALL, {"plan": {"x": 1}})
    lap(env).checkpoint(J.INSTALL, {"done": ["partition"]})
    lap(env).end(J.INSTALL, J.FAILED, "disk error")
    with pytest.raises(TaskRefused):
        q.retry(q.add("A", J.WIPE))  # planned, not ended
    new = q.retry(tid)
    step(env)
    assert db.task(tid)["reviewed"]
    # the wipe planned before goes first; then the installation goes on from its last state
    lap(env).end(J.WIPE)
    step(env)
    action, params = lap(env).started[-1]
    assert db.task(new)["kind"] == "install" and action == "install" and params["plan"] == {"x": 1}
    assert params["resume"] == {"done": ["partition"]}
    lap(env).end(J.INSTALL)
    again = q.retry(new)  # "Run again" after done: from the start
    step(env)
    assert "resume" not in lap(env).started[-1][1] and db.task(again)["state"] == "running"


def test_retry_refused_keeps_the_review(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.INSTALL, {"plan": {}})
    lap(env).end(J.INSTALL, J.FAILED, "x")
    lap(env).disconnect()
    with pytest.raises(TaskRefused, match="offline"):
        q.retry(tid)
    assert not db.task(tid)["reviewed"]


def test_command_failing_before_the_job_started(env):
    db, be, q = env
    lap(env).connect()
    tid = q.add("A", J.WIPE)
    cid = db.task(tid)["job"]
    lap(env).inbox.clear()
    q.event("cmd_done", "A", {"id": cid, "rc": None, "error": "refused: boot drive unknown"})
    assert db.task(tid)["state"] == "failed" and db.task(tid)["error"] == "refused: boot drive unknown"


def test_busy_laptop_keeps_the_task_planned(env):
    db, be, q = env
    lap(env).connect()
    lap(env).connected = False  # the console job's report does not reach the server
    lap(env).console(J.WIPE)
    lap(env).connected = True
    tid = add(env, J.INSTALL, {"plan": {}})
    assert db.task(tid)["state"] == "queued" and "busy" in db.task(tid)["log"]


def test_busy_too_often_fails(env):
    db, be, q = env
    lap(env).connect()
    lap(env).connected = False
    lap(env).console(J.WIPE)
    lap(env).connected = True
    tid = add(env, J.INSTALL, {"plan": {}})
    for _ in range(T.MAX_BUSY):
        q.pump("A")
        step(env)
    assert db.task(tid)["state"] == "failed"


def test_send_failing_keeps_the_task_planned(env):
    db, be, q = env
    lap(env).connect()
    be.fail_send = True
    tid = q.add("A", J.WIPE)
    assert db.task(tid)["state"] == "queued" and db.task(tid)["job"] is None
    be.fail_send = False
    q.pump("A")
    assert db.task(tid)["state"] == "running"


# ---------------------------------------------------------------- lost connections


def test_lost_connection_and_back_while_still_at_it(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    lap(env).disconnect()
    assert db.task(tid)["state"] == "lost"
    lap(env).connect()
    assert db.task(tid)["state"] == "running" and "still at it" in db.task(tid)["log"]


def test_job_ended_while_offline_goes_on(env):
    db, be, q = env
    lap(env).connect()
    add(env, J.WIPE)
    add(env, J.INSTALL, {"plan": {}})
    lap(env).disconnect()
    assert states(env) == [("wipe", "lost"), ("install", "queued")]
    lap(env).end(J.WIPE)
    lap(env).connect()
    step(env)
    assert states(env) == [("wipe", "done"), ("install", "running")]


def test_old_client_without_job_reports(env):
    db, be, q = env
    lap(env).connect(run=False)
    tid = add(env, J.WIPE)
    cid = db.task(tid)["job"]
    q.event("cmd_done", "A", {"id": cid, "rc": 0, "error": None})
    assert db.task(tid)["state"] == "done"


# ---------------------------------------------------------------- the laptop's own jobs


def test_console_jobs_become_tasks_with_their_settings(env):
    db, be, q = env
    lap(env).connect()
    jid = lap(env).console(J.WIPE, {"passes": 2})
    lap(env).output(jid, "pass 1/2\n")
    t = db.tasks("A")[0]
    assert (t["kind"], t["state"], t["origin"], t["params"]) == ("wipe", "running", "laptop", {"passes": 2})
    assert "pass 1/2" in t["log"] and q.seen == {"A"}
    lap(env).end(J.WIPE, J.PAUSED)
    assert db.task(t["id"])["state"] == "paused"
    q.resume(t["id"])  # resumed from the server with the console's settings
    step(env)
    assert lap(env).started[-1][1]["passes"] == 2 and lap(env).started[-1][1]["resume_of"] == jid


def test_console_resume_continues_the_paused_task(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    q.pause(tid)
    step(env)
    old = db.task(tid)["job"]
    jid = lap(env).console(J.WIPE, resume_of=old)
    t = db.task(tid)
    assert t["state"] == "running" and t["job"] == jid and len(db.tasks("A")) == 1
    lap(env).end(J.WIPE)
    assert db.task(tid)["state"] == "done"


def test_console_ids_repeat_after_a_restart(env):
    db, be, q = env
    lap(env).connect()
    lap(env).console(J.WIPE)
    lap(env).end(J.WIPE)
    lap(env).restart()
    lap(env).connect()
    lap(env).console(J.INSTALL)  # local:1 again, another run
    assert states(env) == [("wipe", "done"), ("install", "running")]


def test_cleared_laptop_jobs_do_not_come_back(env):
    db, be, q = env
    lap(env).connect()
    lap(env).console(J.WIPE)
    lap(env).end(J.WIPE)
    q.clear("A")
    lap(env).disconnect()
    lap(env).connect()
    assert db.tasks("A") == []


def test_checkpoints_are_kept_per_task(env):
    db, be, q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    lap(env).checkpoint(J.WIPE, {"n": 1})
    lap(env).checkpoint(J.WIPE, {"n": 2})
    assert db.task(tid)["checkpoint"] == {"n": 2}
    q.event("checkpoint", "A", {"id": "unknown", "state": {"n": 3}})
    assert db.task(tid)["checkpoint"] == {"n": 2}


def test_tests_and_information_are_no_tasks(env):
    db, be, q = env
    lap(env).connect()
    lap(env).jobs.start("auto:1", J.INFO, "auto")
    lap(env).jobs.end("auto:1", J.DONE)
    lap(env).jobs.start("local:2", J.TESTS, "laptop")
    lap(env).jobs.end("local:2", J.STOPPED)
    assert db.tasks("A") == []


# ---------------------------------------------------------------- start tasks, shutdown, monitor


def test_without_start_immediately_tasks_wait_for_run_tasks(env):
    db, be, q = env
    be.cfg.start_tasks = False
    lap(env).connect()
    add(env, J.WIPE)
    add(env, J.INSTALL, {"plan": {}})
    assert states(env) == [("wipe", "queued"), ("install", "queued")] and q.waiting_for_run("A")
    q.run_tasks("A")
    step(env)
    assert states(env) == [("wipe", "running"), ("install", "queued")]
    lap(env).end(J.WIPE)
    step(env)
    lap(env).end(J.INSTALL)
    step(env)
    # the list is through: the next one waits for "Run tasks" again
    assert not db.get("A")["tasks_go"]
    add(env, J.WIPE)
    assert states(env)[-1] == ("wipe", "queued")


def test_shutdown_needs_a_task_and_happens_at_the_end(env):
    db, be, q = env
    lap(env).connect()
    with pytest.raises(TaskRefused):
        q.set_shutdown("A", True)
    add(env, J.WIPE)
    add(env, J.WIPE)
    q.set_shutdown("A", True)
    lap(env).end(J.WIPE)
    step(env)
    assert not lap(env).powered_off
    lap(env).end(J.WIPE)
    step(env)
    assert lap(env).powered_off and not db.get("A")["tasks_shutdown"]


def test_last_task_failing_clears_the_shutdown(env):
    db, be, q = env
    lap(env).connect()
    add(env, J.WIPE, {"shutdown": True})
    add(env, J.WIPE)
    lap(env).end(J.WIPE, J.FAILED, "x")
    assert db.get("A")["tasks_shutdown"]  # another one is planned
    q.proceed(db.tasks("A")[0]["id"])
    step(env)
    lap(env).end(J.WIPE, J.FAILED, "x")
    assert not db.get("A")["tasks_shutdown"]
    assert not lap(env).powered_off


def test_monitor_lists_laptops_with_tasks(env):
    db, be, q = env
    lap(env).connect()
    lap(env, "B").connect()
    add(env, J.WIPE)
    add(env, J.WIPE)
    add(env, J.INSTALL, {"plan": {}})
    rows = q.monitor()
    assert [(r["serial"], r["current"]["kind"], r["queued"], r["open"]) for r in rows] == [("A", "wipe", 2, True)]
    q.cancel_all(["A"])
    step(env)
    rows = q.monitor()
    assert rows[0]["serial"] == "A" and not rows[0]["open"] and rows[0]["current"] is None  # done in this session
    assert TaskQueue(db, be).monitor() == []  # a new session: nothing open


def test_deleting_a_laptop_deletes_its_tasks(env):
    db, be, q = env
    lap(env).connect()
    add(env, J.WIPE)
    db.delete("A")
    assert db.tasks("A") == []


def test_remove_and_clear(env):
    db, be, q = env
    lap(env).connect()
    t1 = add(env, J.WIPE)
    t2 = add(env, J.WIPE)
    with pytest.raises(TaskRefused):
        q.remove(t1)  # running
    q.remove(t2)  # planned: cancelled, it never ran
    assert db.task(t2) is None
    lap(env).end(J.WIPE)
    q.clear("A")
    assert db.tasks("A") == []


# ---------------------------------------------------------------- random walk


def check_invariants(env):
    db, be, q = env
    for s, laptop in be.laptops.items():
        tasks = db.tasks(s)
        running = [t for t in tasks if t["state"] == "running"]
        lost = [t for t in tasks if t["state"] == "lost"]
        paused = [t for t in tasks if t["state"] == "paused"]
        if laptop.connected and s in q.synced:
            # every running task is a job running on the laptop, and back
            on_laptop = {j["id"] for j in laptop.jobs.snapshot() if j["state"] == "running" and j["kind"] in J.KINDS}
            assert {t["job"] for t in running} == on_laptop, (tasks, laptop.jobs.snapshot())
            assert not lost, lost
            # nothing waits without a reason
            idle = not set(laptop.jobs.kinds()) & set(J.EXCLUSIVE) and not laptop.inbox
            if idle and q.needs_review(s) is None and not paused and not q.waiting_for_run(s):
                assert not [t for t in tasks if t["state"] == "queued"], tasks
        if not laptop.connected:
            assert not running, running
        # one task at a time on the laptop (a paused one may wait next to a
        # wipe or installation started in the laptop's console)
        assert len(running) + len(lost) <= 1, tasks
        assert all(t["state"] in T.STATES for t in tasks)
        assert all(t["state"] in ("done", "failed", "cancelled") or not t["reviewed"] for t in tasks)
        assert all(t["state"] != "queued" or not t["request"] for t in tasks)
        if laptop.powered_off:
            assert not q.busy(s)


@pytest.mark.parametrize("seed", range(40))
def test_random_walk_reaches_no_invalid_state(tmp_path, seed):
    rnd = random.Random(seed)
    env = make_env(tmp_path, f"r{seed}")
    db, be = env[0], env[1]
    be.cfg.start_tasks = seed % 3 != 0

    def pick(tasks, states=None):
        tasks = [t for t in tasks if states is None or t["state"] in states]
        return rnd.choice(tasks)["id"] if tasks else None

    def act():
        q = env[2]
        s = rnd.choice("AB")
        laptop = be.laptops[s]
        tasks = db.tasks(s)
        r = rnd.random()
        if not laptop.connected:
            if r < 0.6:
                laptop.connect()
            elif r < 0.8:
                laptop.restart()
            elif laptop.jobs.kinds():
                laptop.end(rnd.choice(laptop.jobs.kinds()), rnd.choice((J.DONE, J.FAILED, J.PAUSED, J.CANCELLED)), "x")
            return
        if laptop.powered_off:
            laptop.disconnect()
            laptop.restart()
            return
        calls = [
            (0.22, lambda: q.add(s, rnd.choice(J.KINDS), {"shutdown": rnd.random() < 0.2})),
            (
                0.15,
                lambda: (
                    laptop.end(rnd.choice(laptop.jobs.kinds()), rnd.choice((J.DONE, J.DONE, J.FAILED)), "x")
                    if laptop.jobs.kinds()
                    else None
                ),
            ),
            (0.04, lambda: laptop.console(rnd.choice(J.ALL_KINDS))),
            (0.04, lambda: laptop.checkpoint(J.WIPE, {"r": rnd.random()}) if laptop.jobs.of_kind(J.WIPE) else None),
            (0.06, lambda: q.pause(pick(tasks, ("running",)))),
            (0.06, lambda: q.resume(pick(tasks, ("paused",)))),
            (0.07, lambda: q.cancel(pick(tasks))),
            (0.02, lambda: q.cancel_all([s])),
            (0.02, lambda: q.clear_scheduled(s)),
            (0.03, lambda: q.move(pick(tasks, ("queued",)), rnd.choice((-1, 1)))),
            (0.03, lambda: q.remove(pick(tasks))),
            (0.02, lambda: q.clear(s)),
            (0.05, lambda: q.proceed(q.needs_review(s)["id"]) if q.needs_review(s) else None),
            (0.04, lambda: q.retry(pick(tasks))),
            (0.04, lambda: q.run_tasks(s)),
            (
                0.03,
                lambda: (
                    (lambda p: laptop.console(p["kind"], resume_of=p["id"]))(laptop.jobs.paused())
                    if laptop.jobs.paused()
                    else None
                ),
            ),
            (0.05, laptop.disconnect),
            (0.03, lambda: q.set_shutdown(s, rnd.random() < 0.5)),
            (0.03, laptop.restart),
            (0.02, lambda: server_restart(env)),
        ]
        x = r * sum(w for w, _f in calls)
        for w, f in calls:
            x -= w
            if x <= 0:
                try:
                    f()
                except (TaskRefused, Busy):
                    pass
                return

    for _ in range(250):
        act()
        step(env)
        check_invariants(env)


# ---------------------------------------------------------------- with the real server and client


def test_real_server_and_client(tmp_path, monkeypatch):
    """The real backend and the real client over a WebSocket: tests next to
    a wipe, the wipe paused and resumed from its checkpoint, a lost
    connection while installing, and the shutdown at the end."""
    import asyncio
    import threading
    import time

    from labdoo_rtk.client import config
    from labdoo_rtk.client import main as cmain
    from labdoo_rtk.server.backend import Backend

    gates = {k: threading.Event() for k in ("tests", "wipe", "install")}
    powered, resumed = [], []

    def fake_checks(cfg, serial_info, wifi, set_stage, send_report, tests=True, stop=None):
        set_stage("collecting", "system information")
        if tests:
            set_stage("stress_test", "0/60s")
            assert gates["tests"].wait(20)
            send_report({"checks_done": "now"})
        set_stage("done", "all checks finished")
        return True

    def fake_shred_all(exclude, emit, o=None, on_progress=None, stop=None, only=None, resume=None, on_checkpoint=None):
        resumed.append(resume)
        emit("sda: pass 1/1")
        on_checkpoint({"options": o, "disks": {"sda": {"pass": 0, "offset": 1 << 20}}})
        while not gates["wipe"].is_set():
            if stop.is_set():
                return [{"ok": False, "stopped": True, "disk": "sda"}]
            time.sleep(0.02)
        return [{"ok": True, "disk": "sda"}]

    class FakeInstaller:
        def __init__(self, params, source, on_state, on_progress, out, stop):
            self.out, self.on_progress, self.on_state, self.state = out, on_progress, on_state, {"os": "Linux"}

        def run(self):
            self.on_state({"done": ["partition"]})
            self.on_progress("writing", 0.5, 10, {"step": "writing sda2"})
            assert gates["install"].wait(20)

    monkeypatch.setattr(cmain.checks, "run_all", fake_checks)
    monkeypatch.setattr(cmain.shred, "plan", lambda exclude: [{"name": "sda"}])
    monkeypatch.setattr(cmain.shred, "new_state", lambda o, targets: {"options": o, "disks": {}})
    monkeypatch.setattr(cmain.shred, "resume_targets", lambda state, exclude: [{"name": "sda"}])
    monkeypatch.setattr(cmain.shred, "shred_all", fake_shred_all)
    monkeypatch.setattr(cmain.shred, "power_off", lambda reboot=False: powered.append(reboot) or True)
    monkeypatch.setattr(cmain.install, "Installer", FakeInstaller)
    monkeypatch.setattr(cmain.install, "HttpSource", lambda *a: type("S", (), {"describe": lambda self: "x"})())
    monkeypatch.setattr(cmain.time, "sleep", lambda s: threading.Event().wait(min(s, 0.05)))
    monkeypatch.setattr(cmain, "IS_LINUX", False)
    monkeypatch.setattr(cmain, "wait_for_network", lambda t: None)

    class SCfg:
        bind, port, token, advertise, auto_test, start_tasks = "127.0.0.1", 47993, "tok", False, True, True

    db = Database(str(tmp_path / "d.sqlite3"))
    be = Backend(SCfg, db, lambda *a: None)
    be.start()
    cfg = config.load(str(tmp_path / "none.ini"))
    cfg.host, cfg.port, cfg.token, cfg.discovery, cfg.wifi_ssid, cfg.retry_interval = (
        "127.0.0.1",
        47993,
        "tok",
        False,
        None,
        0.2,
    )
    client = cmain.Client(cfg)
    client.serial = "E2E1"
    loop = asyncio.new_event_loop()
    main = loop.create_task(client.run())

    def run():
        try:
            loop.run_until_complete(main)
        except asyncio.CancelledError:
            pass
        finally:
            loop.run_until_complete(loop.shutdown_default_executor())
            loop.close()

    runner = threading.Thread(target=run, daemon=True)
    runner.start()

    def wait(cond, what):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            if cond():
                return
            time.sleep(0.05)
        raise AssertionError(f"waited for {what}: {[(t['kind'], t['state']) for t in db.tasks('E2E1')]}")

    def kinds():
        return [(t["kind"], t["state"]) for t in db.tasks("E2E1")]

    try:
        wait(lambda: client.jobs.kinds() == ["tests"], "the automatic tests")
        be.tasks.add("E2E1", "wipe", {"passes": 1, "shutdown": True})
        be.tasks.add("E2E1", "install", {"plan": {}, "port": 1})
        # the wipe does not wait for the tests
        wait(lambda: sorted(client.jobs.kinds()) == ["tests", "wipe"], "the wipe next to the tests")
        assert db.tasks("E2E1")[0]["origin"] == "server" and kinds() == [("wipe", "running"), ("install", "queued")]
        gates["tests"].set()
        wait(lambda: db.tasks("E2E1")[0]["checkpoint"], "the wipe's checkpoint")
        wipe = db.tasks("E2E1")[0]
        be.tasks.pause(wipe["id"])
        wait(lambda: kinds()[0] == ("wipe", "paused"), "the paused wipe")
        assert client.jobs.kinds() == [] and kinds()[1] == ("install", "queued")  # the paused wipe holds the list
        be.tasks.resume(wipe["id"])
        wait(lambda: len(resumed) == 2, "the resumed wipe")
        assert resumed[-1]["disks"]["sda"]["offset"] == 1 << 20
        gates["wipe"].set()
        wait(lambda: client.jobs.kinds() == ["install"], "the installation")
        wait(lambda: "step: writing sda2" in db.tasks("E2E1")[1]["log"], "the installer's step")
        assert db.tasks("E2E1")[1]["checkpoint"] == {"done": ["partition"]}
        assert db.get("E2E1")["install_state"] == {"done": ["partition"]}
        # the connection drops while installing; the client connects again
        asyncio.run_coroutine_threadsafe(client.ws.close(), loop).result(5)
        wait(lambda: db.tasks("E2E1")[1]["state"] == "lost", "the lost task")
        wait(lambda: db.tasks("E2E1")[1]["state"] == "running", "the task back")
        gates["install"].set()
        wait(lambda: powered == [False], "the shutdown")
        tasks = db.tasks("E2E1")
        assert kinds() == [("wipe", "done"), ("install", "done")]
        assert "sda: pass 1/1" in tasks[0]["log"] and "pausing" in tasks[0]["log"] and "resumed" in tasks[0]["log"]
        assert "connection lost" in tasks[1]["log"] and "still at it" in tasks[1]["log"]
        assert not db.get("E2E1")["tasks_shutdown"]
    finally:
        for g in gates.values():
            g.set()
        loop.call_soon_threadsafe(main.cancel)
        runner.join(10)
        be.stop()
