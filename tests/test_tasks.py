"""The task list per laptop: order, conflicts, failures, lost connections,
the laptop's own jobs. A simulated laptop uses the client's real job slots
(client/jobs.py); a random walk over all actions checks that no invalid
state is reached."""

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

    def connect(self, auto_tests=False, run=True):
        self.connected = True
        self.q.event("online", self.serial, {"run": self.run_id if run else None, "auto_tests": auto_tests})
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
                continue
            kind = J.KIND_OF_ACTION[action]
            try:
                self.jobs.start(cid, kind, "server")
            except Busy as exc:
                self.answer(cid, None, str(exc), busy=True)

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

    def console(self, kind):
        """A job started in the laptop's console."""
        return self.jobs.start(self.jobs.new_id("local"), kind, "laptop")["id"]

    def output(self, job_id, text):
        if self.connected:
            self.q.event("output", self.serial, {"id": job_id, "text": text})


@pytest.fixture
def env(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    be = FakeBackend()
    q = TaskQueue(db, be)
    for s in ("A", "B"):
        db.touch(s)
        be.laptops[s] = Laptop(s, be, q)
    return db, be, q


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
    sent = env[1].n
    assert sent == 1 and env[0].get("A")["tasks_shutdown"]
    assert lap(env).jobs.snapshot()[0]["kind"] == "wipe"


def test_wipe_waits_for_the_tests(env):
    lap(env).connect()
    add(env, J.TESTS)
    add(env, J.WIPE)
    assert states(env) == [("tests", "running"), ("wipe", "queued")]
    assert env[2].busy("A")
    lap(env).end(J.TESTS)
    step(env)
    assert states(env) == [("tests", "done"), ("wipe", "running")]
    assert lap(env).jobs.kinds() == ["wipe"]


def test_no_task_starts_before_the_laptop_said_what_it_does(env):
    """The list of jobs after connecting comes first: a wipe started in the
    console before must hold the planned installation."""
    db, be, q = env
    lap(env).connect()
    add(env, J.INSTALL, {"plan": {}})
    lap(env).end(J.INSTALL)
    lap(env).disconnect()
    lap(env).console(J.WIPE)  # while offline
    # online, but the list of jobs has not arrived yet: nothing is sent
    lap(env).connected = True
    q.event("online", "A", {"run": lap(env).run_id})
    q.add("A", J.TESTS)
    assert be.n == 1 and states(env)[-1] == ("tests", "queued")
    q.event("jobs", "A", {"run": lap(env).run_id, "jobs": lap(env).jobs.snapshot()})
    lap(env).seen = {j["id"]: j for j in lap(env).jobs.snapshot() if j["state"] == "running"}
    step(env)
    # the console wipe is a task now and holds the tests
    assert states(env) == [("install", "done"), ("tests", "queued"), ("wipe", "running")]
    assert db.tasks("A")[2]["origin"] == "laptop"
    lap(env).end(J.WIPE)
    step(env)
    assert states(env) == [("install", "done"), ("tests", "running"), ("wipe", "done")]


def test_information_read_is_no_task_but_waits(env):
    lap(env).connect()
    lap(env).jobs.start("auto:1", J.INFO, "auto")
    add(env, J.WIPE)
    assert states(env) == [("wipe", "queued")]  # the read is no task
    lap(env).jobs.end("auto:1", J.DONE)
    step(env)
    assert states(env) == [("wipe", "running")]


def test_one_installation_at_a_time(env):
    lap(env).connect()
    add(env, J.INSTALL, {"plan": {}})
    with pytest.raises(TaskRefused, match="installation"):
        env[2].add("A", J.INSTALL, {"plan": {}})
    lap(env).end(J.INSTALL)
    add(env, J.INSTALL, {"plan": {}})  # after it, another one is fine
    assert states(env) == [("install", "done"), ("install", "running")]


def test_no_installation_while_one_runs_from_the_console(env):
    lap(env).connect()
    lap(env).console(J.INSTALL)
    with pytest.raises(TaskRefused, match="installation"):
        env[2].add("A", J.INSTALL, {"plan": {}})


def test_no_second_tests(env):
    lap(env).connect()
    add(env, J.TESTS)
    with pytest.raises(TaskRefused, match="tests"):
        env[2].add("A", J.TESTS)
    lap(env).end(J.TESTS)
    lap(env).console(J.TESTS)
    with pytest.raises(TaskRefused, match="tests"):
        env[2].add("A", J.TESTS)


def test_two_wipes_may_be_planned(env):
    lap(env).connect()
    add(env, J.WIPE)
    add(env, J.WIPE)
    assert states(env) == [("wipe", "running"), ("wipe", "queued")]


def test_no_tasks_for_offline_laptops(env):
    with pytest.raises(TaskRefused, match="offline"):
        env[2].add("A", J.WIPE)
    assert env[0].tasks("A") == []


def test_unknown_kinds_are_refused(env):
    lap(env).connect()
    for kind in ("shred", "info", "exec"):
        with pytest.raises(TaskRefused):
            env[2].add("A", kind)


def test_laptops_do_not_mix(env):
    lap(env).connect()
    lap(env, "B").connect()
    add(env, J.WIPE)
    add(env, J.WIPE, s="B")
    lap(env, "B").end(J.WIPE, J.FAILED, "one or more drives failed")
    assert states(env) == [("wipe", "running")] and states(env, "B") == [("wipe", "failed")]
    assert env[2].needs_review("A") is None


# ---------------------------------------------------------------- failures and review


def test_failure_holds_the_list_until_looked_at(env):
    lap(env).connect()
    tid = add(env, J.WIPE)
    add(env, J.INSTALL, {"plan": {}})
    lap(env).end(J.WIPE, J.FAILED, "one or more drives failed")
    step(env)
    assert states(env) == [("wipe", "failed"), ("install", "queued")]
    assert env[2].needs_review("A")["id"] == tid and env[2].busy("A")
    assert "one or more drives failed" in env[0].task(tid)["error"]
    env[2].proceed(tid)
    step(env)
    assert states(env) == [("wipe", "failed"), ("install", "running")]
    assert env[0].task(tid)["reviewed"]
    env[2].proceed(tid)  # twice changes nothing
    assert "looked at" in env[0].task(tid)["log"]


def test_removing_the_failed_task_goes_on(env):
    lap(env).connect()
    tid = add(env, J.WIPE)
    add(env, J.TESTS)
    lap(env).end(J.WIPE, J.FAILED, "x")
    env[2].remove(tid)
    step(env)
    assert states(env) == [("tests", "running")]


def test_add_again_replaces_the_failed_task(env):
    lap(env).connect()
    tid = add(env, J.WIPE, {"passes": 7})
    add(env, J.TESTS)
    lap(env).end(J.WIPE, J.FAILED, "x")
    new = env[2].add_again(tid)
    step(env)
    # the failed one counts as looked at; the planned tests go first
    assert states(env) == [("wipe", "failed"), ("tests", "running"), ("wipe", "queued")]
    assert env[0].task(tid)["reviewed"] and env[0].task(new)["params"] == {"passes": 7}


def test_add_again_needs_an_ended_task(env):
    lap(env).connect()
    tid = add(env, J.WIPE)
    with pytest.raises(TaskRefused, match="not ended"):
        env[2].add_again(tid)
    with pytest.raises(TaskRefused, match="gone"):
        env[2].add_again(12345)


def test_add_again_refused_keeps_the_review(env):
    """An installation added again while another one is planned: refused,
    and the failed task still waits to be looked at."""
    lap(env).connect()
    tid = add(env, J.INSTALL, {"plan": {}})
    lap(env).end(J.INSTALL, J.FAILED, "disk too small")
    env[2].add("A", J.INSTALL, {"plan": {"x": 1}})
    with pytest.raises(TaskRefused):
        env[2].add_again(tid)
    assert not env[0].task(tid)["reviewed"]


def test_a_stopped_task_does_not_hold_the_list(env):
    lap(env).connect()
    add(env, J.WIPE)
    add(env, J.TESTS)
    lap(env).end(J.WIPE, J.STOPPED, "stopped")
    step(env)
    assert states(env) == [("wipe", "stopped"), ("tests", "running")]
    assert env[0].tasks("A")[0]["error"] == "stopped"


def test_command_failing_before_the_job_started(env):
    """The laptop answers with an error and reports no job: the answer ends the task."""
    lap(env).connect()
    env[2].add("A", J.INSTALL, {"plan": {}})
    cid = lap(env).inbox.pop()[0]
    lap(env).answer(cid, None, "unknown action install")
    assert states(env) == [("install", "failed")]
    assert env[0].tasks("A")[0]["error"] == "unknown action install"


# ---------------------------------------------------------------- busy answers


def test_busy_laptop_keeps_the_task_planned(env):
    """The laptop started a job whose report has not reached the server when
    the command arrives: the task waits and goes out when that job ends."""
    db, be, q = env
    lap(env).connect()
    lap(env).connected = False  # the report of the console wipe is on its way
    jid = lap(env).console(J.WIPE)
    lap(env).connected = True
    q.add("A", J.INSTALL, {"plan": {}})
    step(env)  # the laptop answers: busy
    t = db.tasks("A")[0]
    assert t["state"] == "queued" and t["job"] is None and "busy" in t["log"]
    # now the reports arrive: the wipe started and ended
    q.event("job", "A", {"job": {"id": jid, "kind": "wipe", "state": "running", "origin": "laptop"}})
    lap(env).end(J.WIPE)
    step(env)
    assert states(env) == [("install", "running"), ("wipe", "done")]


def test_busy_too_often_fails(env):
    db, be, q = env
    lap(env).connect()
    q.add("A", J.WIPE)
    for _ in range(T.MAX_BUSY):
        cid = lap(env).inbox.pop()[0]
        lap(env).answer(cid, None, "an installation is already running", busy=True)
        q.pump("A")
    assert states(env) == [("wipe", "failed")]


def test_send_failing_keeps_the_task_planned(env):
    lap(env).connect()
    env[1].fail_send = True
    env[2].add("A", J.WIPE)
    assert states(env) == [("wipe", "queued")]
    env[1].fail_send = False
    env[2].pump("A")
    step(env)
    assert states(env) == [("wipe", "running")]


# ---------------------------------------------------------------- connection


def test_lost_connection_and_back_while_still_at_it(env):
    lap(env).connect()
    tid = add(env, J.WIPE)
    lap(env).disconnect()
    assert states(env) == [("wipe", "lost")]
    lap(env).connect()
    assert states(env) == [("wipe", "running")]
    assert "still at it" in env[0].task(tid)["log"]
    lap(env).end(J.WIPE)
    assert states(env) == [("wipe", "done")]


def test_job_ended_while_offline(env):
    lap(env).connect()
    add(env, J.WIPE)
    add(env, J.TESTS)
    lap(env).disconnect()
    lap(env).end(J.WIPE, J.FAILED, "one or more drives failed")  # the report is lost
    lap(env).connect()
    step(env)
    assert states(env) == [("wipe", "failed"), ("tests", "queued")]
    assert env[0].tasks("A")[0]["error"] == "one or more drives failed"


def test_job_done_while_offline_goes_on(env):
    lap(env).connect()
    add(env, J.WIPE)
    add(env, J.TESTS)
    lap(env).disconnect()
    lap(env).end(J.WIPE)
    lap(env).connect()
    step(env)
    assert states(env) == [("wipe", "done"), ("tests", "running")]


def test_laptop_restarted_while_it_ran(env):
    lap(env).connect()
    tid = add(env, J.INSTALL, {"plan": {}})
    lap(env).restart()
    lap(env).connect()
    assert env[0].task(tid)["state"] == "failed"
    assert env[0].task(tid)["error"] == "the laptop was restarted while it ran"


def test_planned_tasks_wait_while_offline(env):
    lap(env).connect()
    add(env, J.TESTS)
    add(env, J.WIPE)
    lap(env).disconnect()
    lap(env).restart()
    lap(env).connect()
    step(env)
    # the tests failed with the restart and wait for review; the wipe waits
    assert states(env) == [("tests", "failed"), ("wipe", "queued")]
    env[2].proceed(env[0].tasks("A")[0]["id"])
    step(env)
    assert states(env) == [("tests", "failed"), ("wipe", "running")]


def test_server_restart_while_the_laptop_wipes(env):
    db, be, _q = env
    lap(env).connect()
    tid = add(env, J.WIPE)
    q2 = TaskQueue(db, be)  # the server started again
    lap(env).q = q2
    assert db.task(tid)["state"] == "lost"
    lap(env).connect()
    assert db.task(tid)["state"] == "running"
    lap(env).end(J.WIPE)
    assert db.task(tid)["state"] == "done"


def test_old_client_without_job_reports(env):
    """No run id: tasks start at once and end with the command's answer."""
    lap(env).connect(run=False)
    tid = env[2].add("A", J.WIPE)
    cid = lap(env).inbox.pop()[0]
    lap(env).answer(cid, 0, None)
    assert env[0].task(tid)["state"] == "done"


# ---------------------------------------------------------------- the laptop's own jobs


def test_job_started_in_the_console(env):
    lap(env).connect()
    jid = lap(env).console(J.WIPE)
    lap(env).output(jid, "sda: pass 1/1\n")
    t = env[0].tasks("A")[0]
    assert (t["kind"], t["state"], t["origin"], t["job"]) == ("wipe", "running", "laptop", jid)
    lap(env).end(J.WIPE, J.FAILED, "one or more drives failed")
    t = env[0].task(t["id"])
    assert t["state"] == "failed" and "pass 1/1" in t["log"]
    assert env[2].needs_review("A") is not None  # also a failure on the laptop holds the list


def test_console_ids_repeat_after_a_restart(env):
    lap(env).connect()
    lap(env).console(J.TESTS)
    lap(env).end(J.TESTS)
    lap(env).restart()
    lap(env).connect()
    jid = lap(env).console(J.TESTS)  # local:1 again
    assert jid == "local:1"
    assert states(env) == [("tests", "done"), ("tests", "running")]
    lap(env).end(J.TESTS, J.STOPPED, "stopped")
    assert states(env) == [("tests", "done"), ("tests", "stopped")]


def test_console_job_ended_while_offline_is_listed(env):
    lap(env).connect()
    lap(env).disconnect()
    lap(env).console(J.WIPE)
    lap(env).end(J.WIPE)
    lap(env).connect()
    assert states(env) == [("wipe", "done")]
    lap(env).disconnect()
    lap(env).connect()  # the same jobs again: no second entry
    assert states(env) == [("wipe", "done")]


def test_cleared_laptop_jobs_do_not_come_back(env):
    lap(env).connect()
    lap(env).console(J.TESTS)
    lap(env).end(J.TESTS)
    env[2].clear("A")
    lap(env).disconnect()
    lap(env).connect()  # the laptop sends its ended jobs again
    assert states(env) == []


def test_jobs_started_while_offline_are_all_listed(env):
    """A long wipe started first, tests started and ended after it: both
    become tasks, whatever order the list has."""
    lap(env).connect()
    lap(env).disconnect()
    lap(env).console(J.WIPE)
    lap(env).console(J.TESTS)
    lap(env).end(J.TESTS)
    lap(env).connect()
    assert sorted(states(env)) == [("tests", "done"), ("wipe", "running")]


def test_report_of_a_removed_task_is_ignored(env):
    lap(env).connect()
    add(env, J.TESTS)
    tid = add(env, J.WIPE)
    env[2].remove(tid)
    lap(env).end(J.TESTS)
    step(env)
    assert states(env) == [("tests", "done")]
    assert lap(env).jobs.kinds() == []


# ---------------------------------------------------------------- automatic tests


def test_untested_laptop_gets_tests_once_per_start(env):
    db = env[0]
    lap(env).connect(auto_tests=True)
    step(env)
    assert states(env) == [("tests", "running")] and db.tasks("A")[0]["origin"] == "auto"
    lap(env).end(J.TESTS, J.STOPPED, "stopped")
    lap(env).disconnect()
    lap(env).connect(auto_tests=True)  # same start of the client: not again
    step(env)
    assert states(env) == [("tests", "stopped")]
    lap(env).restart()
    lap(env).connect(auto_tests=True)
    step(env)
    assert states(env) == [("tests", "stopped"), ("tests", "running")]


def test_automatic_tests_go_before_planned_tasks(env):
    lap(env).connect()
    add(env, J.INSTALL, {"plan": {}})
    lap(env).end(J.INSTALL)
    add(env, J.WIPE)
    add(env, J.WIPE)
    lap(env).restart()  # the running wipe fails with the restart
    lap(env).connect(auto_tests=True)
    env[2].proceed(env[0].tasks("A")[1]["id"])
    step(env)
    assert states(env) == [("install", "done"), ("wipe", "failed"), ("tests", "running"), ("wipe", "queued")]


def test_no_automatic_tests_when_off_or_planned(env):
    lap(env).connect(auto_tests=False)
    assert states(env) == []
    add(env, J.WIPE)
    add(env, J.TESTS)
    lap(env).restart()
    lap(env).connect(auto_tests=True)
    # the planned tests stay the only ones
    assert states(env) == [("wipe", "failed"), ("tests", "queued")]


# ---------------------------------------------------------------- removing, clearing


def test_remove_and_clear(env):
    lap(env).connect()
    run = add(env, J.WIPE)
    add(env, J.TESTS)
    with pytest.raises(TaskRefused, match="running"):
        env[2].remove(run)
    env[2].clear("A")
    assert states(env) == [("wipe", "running")]
    env[2].remove(99999)  # gone already: nothing happens


def test_a_lost_task_can_be_removed(env):
    lap(env).connect()
    tid = add(env, J.WIPE)
    lap(env).disconnect()
    env[2].remove(tid)
    assert states(env) == []
    lap(env).connect()  # the laptop still wipes: listed as its own job? no, the server started it
    assert states(env) == []


def test_deleting_a_laptop_deletes_its_tasks(env):
    lap(env).connect()
    add(env, J.WIPE)
    env[0].delete("A")
    assert env[0].tasks("A") == []


# ---------------------------------------------------------------- shut down at the end


def test_shut_down_when_all_tasks_are_done(env):
    lap(env).connect()
    add(env, J.WIPE, {"shutdown": True})
    add(env, J.TESTS)
    lap(env).end(J.WIPE)
    step(env)
    assert not lap(env).powered_off  # tests still to come
    lap(env).end(J.TESTS)
    step(env)
    assert lap(env).powered_off and not env[0].get("A")["tasks_shutdown"]


def test_no_shut_down_after_a_failure_or_a_stop(env):
    lap(env).connect()
    add(env, J.WIPE, {"shutdown": True})
    lap(env).end(J.WIPE, J.FAILED, "x")
    step(env)
    assert not lap(env).powered_off
    env[2].proceed(env[0].tasks("A")[0]["id"])
    step(env)
    assert not lap(env).powered_off
    add(env, J.WIPE)
    lap(env).end(J.WIPE, J.STOPPED, "stopped")
    step(env)
    assert not lap(env).powered_off and env[0].get("A")["tasks_shutdown"]


def test_a_console_job_ending_last_shuts_down(env):
    lap(env).connect()
    lap(env).console(J.WIPE)
    env[2].set_shutdown("A", True)
    lap(env).end(J.WIPE)
    step(env)
    assert lap(env).powered_off


# ---------------------------------------------------------------- random walk


def check_invariants(env):
    db, be, q = env
    for s, laptop in be.laptops.items():
        tasks = db.tasks(s)
        running = [t for t in tasks if t["state"] == "running"]
        lost = [t for t in tasks if t["state"] == "lost"]
        if laptop.connected and s in q.synced:
            # every running task is a job running on the laptop, and back
            on_laptop = {j["id"] for j in laptop.jobs.snapshot() if j["state"] == "running" and j["kind"] in J.KINDS}
            assert {t["job"] for t in running} == on_laptop, (tasks, laptop.jobs.snapshot())
            assert not lost, lost
            # nothing waits without a reason
            idle = not laptop.jobs.kinds() and not laptop.inbox
            if idle and q.needs_review(s) is None:
                assert not [t for t in tasks if t["state"] == "queued"], tasks
        if not laptop.connected:
            assert not running, running
        # a wipe and an installation never run together
        assert sum(1 for t in running if t["kind"] in J.EXCLUSIVE) <= 1
        assert all(t["state"] in T.STATES for t in tasks)
        assert all(t["state"] in ("done", "failed", "stopped") or not t["reviewed"] for t in tasks)
        if laptop.powered_off:
            assert not q.busy(s)


@pytest.mark.parametrize("seed", range(40))
def test_random_walk_reaches_no_invalid_state(tmp_path, seed):
    rnd = random.Random(seed)
    db = Database(str(tmp_path / f"r{seed}.sqlite3"))
    be = FakeBackend()
    env = (db, be, TaskQueue(db, be))
    for s in ("A", "B"):
        db.touch(s)
        be.laptops[s] = Laptop(s, be, env[2])

    def act():
        q = env[2]
        s = rnd.choice("AB")
        laptop = be.laptops[s]
        tasks = db.tasks(s)
        r = rnd.random()
        if not laptop.connected:
            if r < 0.6:
                laptop.connect(auto_tests=rnd.random() < 0.5)
            elif r < 0.8:
                laptop.restart()
            elif laptop.jobs.kinds():
                laptop.end(rnd.choice(laptop.jobs.kinds()), rnd.choice(J.ENDED), "x")
            return
        if laptop.powered_off:
            laptop.disconnect()
            laptop.restart()
            return
        if r < 0.3:
            kind = rnd.choice(J.KINDS)
            params = {"shutdown": rnd.random() < 0.2}
            try:
                q.add(s, kind, params)
            except TaskRefused:
                pass
        elif r < 0.55 and laptop.jobs.kinds():
            kind = rnd.choice(laptop.jobs.kinds())
            laptop.end(kind, rnd.choice((J.DONE, J.DONE, J.FAILED, J.STOPPED)), "x")
        elif r < 0.6:
            try:
                laptop.console(rnd.choice(J.ALL_KINDS))
            except Busy:
                pass
        elif r < 0.65 and tasks:
            try:
                q.remove(rnd.choice(tasks)["id"])
            except TaskRefused:
                pass
        elif r < 0.68:
            q.clear(s)
        elif r < 0.78 and q.needs_review(s):
            q.proceed(q.needs_review(s)["id"])
        elif r < 0.83 and tasks:
            try:
                q.add_again(rnd.choice(tasks)["id"])
            except TaskRefused:
                pass
        elif r < 0.9:
            laptop.disconnect()
        elif r < 0.93:
            q.set_shutdown(s, rnd.random() < 0.5)
        elif r < 0.96:
            laptop.restart()
        else:
            env[2] = TaskQueue(db, be)  # the server restarts
            for x in be.laptops.values():
                x.q = env[2]
                if x.connected:
                    x.connect()

    env = list(env)
    for _ in range(250):
        act()
        step(env)
        check_invariants(env)


# ---------------------------------------------------------------- with the real server and client


def test_real_server_and_client(tmp_path, monkeypatch):
    """The real backend and the real client over a WebSocket: automatic
    tests, then a wipe and an installation planned meanwhile, a console job,
    a lost connection while installing, and the shutdown at the end."""
    import asyncio
    import threading
    import time

    from labdoo_rtk.client import config, main as cmain
    from labdoo_rtk.server.backend import Backend

    gates = {k: threading.Event() for k in ("tests", "wipe", "install")}
    powered = []

    def fake_checks(cfg, serial_info, wifi, set_stage, send_report, tests=True, stop=None):
        set_stage("collecting", "system information")
        if tests:
            set_stage("stress_test", "0/60s")
            assert gates["tests"].wait(20)
            send_report({"checks_done": "now"})
        set_stage("done", "all checks finished")
        return True

    def fake_shred_all(exclude, emit, o=None, on_progress=None, stop=None, only=None):
        emit("sda: pass 1/1")
        assert gates["wipe"].wait(20)
        return [{"ok": True, "disk": "sda"}]

    class FakeInstaller:
        def __init__(self, params, source, on_state, on_progress, out, stop):
            self.out, self.on_progress, self.state = out, on_progress, {"os": "Linux"}

        def run(self):
            self.on_progress("writing", 0.5, 10, {"step": "writing sda2"})
            assert gates["install"].wait(20)

    monkeypatch.setattr(cmain.checks, "run_all", fake_checks)
    monkeypatch.setattr(cmain.shred, "plan", lambda exclude: [{"name": "sda"}])
    monkeypatch.setattr(cmain.shred, "shred_all", fake_shred_all)
    monkeypatch.setattr(cmain.shred, "power_off", lambda reboot=False: powered.append(reboot) or True)
    monkeypatch.setattr(cmain.install, "Installer", FakeInstaller)
    monkeypatch.setattr(cmain.install, "HttpSource", lambda *a: type("S", (), {"describe": lambda self: "x"})())
    monkeypatch.setattr(cmain.time, "sleep", lambda s: None)
    monkeypatch.setattr(cmain, "IS_LINUX", False)
    monkeypatch.setattr(cmain, "wait_for_network", lambda t: None)

    class SCfg:
        bind, port, token, advertise, auto_test = "127.0.0.1", 47993, "tok", False, True

    db = Database(str(tmp_path / "d.sqlite3"))
    be = Backend(SCfg, db, lambda *a: None)
    be.start()
    cfg = config.load(str(tmp_path / "none.ini"))
    cfg.host, cfg.port, cfg.token, cfg.discovery, cfg.wifi_ssid, cfg.retry_interval = "127.0.0.1", 47993, "tok", False, None, 0.2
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
        return [(t["kind"], t["state"], t["origin"]) for t in db.tasks("E2E1")]

    try:
        wait(lambda: kinds() == [("tests", "running", "auto")], "the automatic tests")
        be.tasks.add("E2E1", "wipe", {"passes": 1, "shutdown": True})
        be.tasks.add("E2E1", "install", {"plan": {}, "port": 1})
        time.sleep(0.3)
        assert client.jobs.kinds() == ["tests"]  # the wipe waits for the tests
        gates["tests"].set()
        wait(lambda: client.jobs.kinds() == ["wipe"], "the wipe")
        assert kinds()[:2] == [("tests", "done", "auto"), ("wipe", "running", "server")], [t["log"] for t in db.tasks("E2E1")]
        gates["wipe"].set()
        wait(lambda: client.jobs.kinds() == ["install"], "the installation")
        wait(lambda: "step: writing sda2" in db.tasks("E2E1")[2]["log"], "the installer's step")
        # the connection drops while installing; the client connects again
        asyncio.run_coroutine_threadsafe(client.ws.close(), loop).result(5)
        wait(lambda: db.tasks("E2E1")[2]["state"] == "lost", "the lost task")
        wait(lambda: db.tasks("E2E1")[2]["state"] == "running", "the task back")
        gates["install"].set()
        wait(lambda: powered == [False], "the shutdown")
        tasks = db.tasks("E2E1")
        assert [(t["kind"], t["state"]) for t in tasks] == [("tests", "done"), ("wipe", "done"), ("install", "done")]
        assert "sda: pass 1/1" in tasks[1]["log"] and "step: writing sda2" in tasks[2]["log"]
        assert "connection lost" in tasks[2]["log"] and "still at it" in tasks[2]["log"]
        assert "stress test" in tasks[0]["log"]
        assert not db.get("E2E1")["tasks_shutdown"]
    finally:
        for g in gates.values():
            g.set()
        loop.call_soon_threadsafe(main.cancel)
        runner.join(10)
        be.stop()
