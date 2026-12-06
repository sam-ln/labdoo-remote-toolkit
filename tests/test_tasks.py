"""The task list per laptop: order, conflicts, failures, the laptop's own jobs."""

import pytest

from labdoo_rtk.server.db import Database
from labdoo_rtk.server.tasks import TaskQueue, TaskRefused


class FakeBackend:
    """Live state as Backend keeps it; commands are recorded."""

    def __init__(self):
        self.on = set()
        self.stages = {}
        self.testing = set()
        self.sent = []
        self.n = 0
        self.refuse = False  # send_command fails (went offline)

    def is_online(self, s):
        return s in self.on

    def send_command(self, serial, action, **params):
        if serial not in self.on or self.refuse:
            return None
        self.n += 1
        cid = f"c{self.n}"
        self.sent.append((serial, action, params, cid))
        return cid


@pytest.fixture
def env(tmp_path):
    db = Database(str(tmp_path / "t.sqlite3"))
    be = FakeBackend()
    changed = []
    q = TaskQueue(db, be, lambda kind, serial, payload: changed.append(serial))
    q.connect_delay = 0
    q.retry_delay = 0.01
    for s in ("A", "B"):
        db.touch(s)
    return db, be, q


def connect(env, s="A", tests=True):
    db, be, q = env
    be.on.add(s)
    q.event("online", s, {"tests": tests})


def disconnect(env, s="A"):
    db, be, q = env
    be.on.discard(s)
    be.stages.pop(s, None)
    be.testing.discard(s)
    q.event("offline", s)


def stage(env, st, detail="", s="A", install=None):
    """What Backend._dispatch does with a stage message."""
    db, be, q = env
    if st in ("collecting", "stress_test"):
        be.testing.add(s)
    elif st in ("done", "connected"):
        be.testing.discard(s)
    if not (be.stages.get(s) in ("shredding", "installing") and st in ("collecting", "stress_test", "done")):
        be.stages[s] = st
    q.event("stage", s, {"stage": st, "detail": detail, "install": install})


def done(env, cid, rc=0, error=None, s="A"):
    env[2].event("cmd_done", s, {"id": cid, "rc": rc, "error": error})


def states(env, s="A"):
    return [(t["kind"], t["state"]) for t in env[0].tasks(s)]


def last_cmd(env):
    return env[1].sent[-1]


def test_idle_laptop_runs_a_task_at_once(env):
    connect(env)
    tid = env[2].add("A", "shred", {"passes": 3, "shutdown": False})
    assert states(env) == [("shred", "running")]
    serial, action, params, cid = last_cmd(env)
    assert (serial, action, params["passes"], params["shutdown"]) == ("A", "shred", 3, False)
    stage(env, "shredding", "sda")
    env[2].event("cmd_output", "A", {"id": cid, "text": "pass 1/3\n"})
    stage(env, "shred_done", "all drives wiped")
    done(env, cid)
    t = env[0].task(tid)
    assert t["state"] == "done" and "pass 1/3" in t["log"] and t["finished"]
    assert states(env) == [("shred", "done")]  # no second task from the stage


def test_wipe_waits_for_the_tests(env):
    connect(env, tests=True)
    stage(env, "collecting", "system information")
    assert states(env) == [("tests", "running")]  # tests started by the laptop show as a task
    env[2].add("A", "shred", {})
    assert states(env) == [("tests", "running"), ("shred", "queued")]
    assert env[1].sent == []
    assert env[2].busy("A")
    stage(env, "stress_test", "10/60s")
    stage(env, "done", "all checks finished")
    assert states(env) == [("tests", "done"), ("shred", "running")]
    assert last_cmd(env)[1] == "shred"
    assert "stress test: 10/60s" in env[0].tasks("A")[0]["log"]


def test_information_read_after_start_is_no_task(env):
    connect(env, tests=False)
    env[2].add("A", "install", {"plan": {}})
    assert states(env) == [("install", "running")]  # nothing ran yet
    connect(env, "B", tests=False)
    stage(env, "collecting", "system information", s="B")
    assert states(env, "B") == []
    env[2].add("B", "shred", {})
    assert states(env, "B") == [("shred", "queued")]  # waits while the information is read
    stage(env, "done", "information read, no tests", s="B")
    assert states(env, "B") == [("shred", "running")]


def test_one_installation_at_a_time(env):
    connect(env)
    env[2].add("A", "install", {"plan": {}})
    with pytest.raises(TaskRefused):
        env[2].add("A", "install", {"plan": {}})
    # started on the laptop: also counts
    connect(env, "B")
    stage(env, "installing", "starting", s="B")
    assert states(env, "B") == [("install", "running")]
    with pytest.raises(TaskRefused):
        env[2].add("B", "install", {})


def test_no_tasks_for_offline_laptops(env):
    with pytest.raises(TaskRefused):
        env[2].add("A", "shred", {})
    assert states(env) == []


def test_no_second_tests(env):
    connect(env)
    stage(env, "collecting")
    with pytest.raises(TaskRefused):
        env[2].add("A", "tests")


def test_failure_holds_the_list_until_reviewed(env):
    connect(env)
    first = env[2].add("A", "shred", {})
    env[2].add("A", "install", {"plan": {}})
    cid = last_cmd(env)[3]
    stage(env, "shredding")
    stage(env, "shred_done", "errors, see log")
    done(env, cid, rc=1, error="one or more drives failed")
    assert states(env) == [("shred", "failed"), ("install", "queued")]
    assert env[2].needs_review("A")["id"] == first
    assert len(env[1].sent) == 1 and env[2].busy("A")
    env[2].proceed(first)
    assert states(env) == [("shred", "failed"), ("install", "running")]
    assert "reviewed" in env[0].task(first)["log"]


def test_removing_the_failed_task_also_goes_on(env):
    connect(env)
    first = env[2].add("A", "shred", {})
    env[2].add("A", "tests")
    done(env, last_cmd(env)[3], rc=None, error="refused: no drive")
    assert states(env) == [("shred", "failed"), ("tests", "queued")]
    env[2].remove(first)
    assert states(env) == [("tests", "running")] and last_cmd(env)[1] == "recheck"


def test_a_stopped_task_does_not_hold_the_list(env):
    connect(env)
    env[2].add("A", "shred", {})
    env[2].add("A", "tests")
    done(env, env[1].sent[0][3], rc=1, error="stopped")
    assert states(env) == [("shred", "stopped"), ("tests", "running")]


def test_connection_lost_fails_the_running_task(env):
    connect(env)
    env[2].add("A", "install", {"plan": {}})
    env[2].add("A", "shred", {})
    stage(env, "installing", "starting")
    disconnect(env)
    assert states(env) == [("install", "failed"), ("shred", "queued")]
    assert env[0].tasks("A")[0]["error"] == "connection lost"
    connect(env)
    assert states(env) == [("install", "failed"), ("shred", "queued")]  # waits for the review
    assert len(env[1].sent) == 1


def test_queued_tasks_wait_while_offline(env):
    connect(env)
    stage(env, "collecting")
    env[2].add("A", "shred", {})
    disconnect(env)
    assert states(env) == [("tests", "failed"), ("shred", "queued")]
    env[2].proceed(env[0].tasks("A")[0]["id"])
    assert env[1].sent == []  # offline
    connect(env)
    assert states(env)[-1] == ("shred", "running")


def test_remove_and_clear(env):
    connect(env)
    running = env[2].add("A", "shred", {})
    queued = env[2].add("A", "tests")
    with pytest.raises(TaskRefused):
        env[2].remove(running)
    env[2].remove(queued)
    assert states(env) == [("shred", "running")]
    env[2].add("A", "tests")
    done(env, env[1].sent[0][3])
    assert states(env) == [("shred", "done"), ("tests", "running")]
    env[2].add("A", "install", {"plan": {}})
    env[2].clear("A")
    assert states(env) == [("tests", "running")]


def test_shut_down_when_all_tasks_are_done(env):
    connect(env)
    env[2].add("A", "shred", {"shutdown": True})
    env[2].add("A", "install", {"plan": {}})
    assert env[2].shutdown_planned("A")
    assert env[1].sent[0][2]["shutdown"] is False  # not after the wipe
    done(env, env[1].sent[0][3])
    assert last_cmd(env)[1] == "install" and last_cmd(env)[2]["shutdown"] is False
    stage(env, "installing")
    stage(env, "install_done", "Linux Mint (EN_1)")
    done(env, last_cmd(env)[3])
    assert last_cmd(env)[1] == "shutdown"
    assert not env[2].shutdown_planned("A")


def test_no_shut_down_after_a_failure(env):
    connect(env)
    env[2].add("A", "shred", {"shutdown": True})
    done(env, env[1].sent[0][3], rc=1, error="one or more drives failed")
    assert [c[1] for c in env[1].sent] == ["shred"]
    assert env[2].shutdown_planned("A")  # still wanted after the review
    env[2].proceed(env[0].tasks("A")[0]["id"])
    # nothing left: proceeding does not switch off by itself either
    assert [c[1] for c in env[1].sent] == ["shred"]


def test_job_started_on_the_laptop(env):
    connect(env)
    stage(env, "shredding", "sda")
    assert env[0].tasks("A")[0]["origin"] == "laptop"
    env[2].add("A", "install", {"plan": {}})
    assert states(env) == [("shred", "running"), ("install", "queued")]
    stage(env, "shred_done", "all drives wiped")
    assert states(env) == [("shred", "done"), ("install", "running")]


def test_laptop_job_failing(env):
    connect(env)
    stage(env, "installing", "starting")
    stage(env, "install_done", "failed: disk sda not found")
    t = env[0].tasks("A")[0]
    assert t["state"] == "failed" and t["error"] == "failed: disk sda not found"
    assert env[2].needs_review("A")


def test_laptop_still_busy_is_tried_again(env):
    import time

    connect(env)
    env[2].add("A", "install", {"plan": {}})
    done(env, env[1].sent[0][3], rc=None, error="a wipe is already running")
    assert states(env) == [("install", "queued")]
    for _ in range(100):
        if len(env[1].sent) == 2:
            break
        time.sleep(0.01)
    assert states(env) == [("install", "running")] and len(env[1].sent) == 2


def test_tests_task_runs_until_the_checks_end(env):
    connect(env)
    tid = env[2].add("A", "tests")
    assert last_cmd(env)[1] == "recheck" and last_cmd(env)[2] == {}
    done(env, last_cmd(env)[3])  # started
    assert env[0].task(tid)["state"] == "running"
    stage(env, "collecting")
    stage(env, "done", "tests stopped")
    assert env[0].task(tid)["state"] == "stopped"
    assert len(env[0].tasks("A")) == 1


def test_tests_already_running_on_the_laptop(env):
    connect(env)
    tid = env[2].add("A", "tests")
    done(env, last_cmd(env)[3], rc=None, error="checks are already running")
    assert env[0].task(tid)["state"] == "running"
    stage(env, "done", "all checks finished")
    assert env[0].task(tid)["state"] == "done"


def test_install_steps_in_the_log(env):
    connect(env)
    tid = env[2].add("A", "install", {"plan": {}})
    for step in ("partition table", "writing sda1", "writing sda1", "checking sda1"):
        stage(env, "installing", "", install={"step": step})
    log = env[0].task(tid)["log"]
    assert log.count("writing sda1") == 1 and "checking sda1" in log


def test_tests_next_to_a_wipe_end_by_themselves(env):
    connect(env)
    env[2].add("A", "shred", {})
    stage(env, "shredding")
    stage(env, "collecting")  # from the laptop's console, next to the wipe
    assert states(env) == [("shred", "running"), ("tests", "running")]
    stage(env, "done", "all checks finished")
    assert states(env) == [("shred", "running"), ("tests", "done")]


def test_send_failing_keeps_the_task_planned(env):
    connect(env)
    env[1].refuse = True
    env[2].add("A", "shred", {})
    assert states(env) == [("shred", "queued")]
    env[1].refuse = False
    env[2].event("retry", "A")
    assert states(env) == [("shred", "running")]


def test_server_restart_ends_running_tasks(env, tmp_path):
    connect(env)
    env[2].add("A", "shred", {})
    q2 = TaskQueue(env[0], env[1])
    t = env[0].tasks("A")[0]
    assert t["state"] == "failed" and "server was closed" in t["error"]
    assert q2.needs_review("A")


def test_unknown_command_answers_are_ignored(env):
    connect(env)
    env[2].event("cmd_done", "A", {"id": "nope", "rc": 0})
    env[2].event("cmd_output", "A", {"id": None, "text": "x"})
    assert states(env) == []


def test_deleting_a_laptop_deletes_its_tasks(env):
    connect(env)
    env[2].add("A", "shred", {})
    env[0].delete("A")
    assert env[0].tasks("A") == []


def test_no_shut_down_after_the_user_stopped_the_last_task(env):
    connect(env)
    env[2].add("A", "shred", {"shutdown": True})
    done(env, env[1].sent[0][3], rc=1, error="stopped")
    assert [c[1] for c in env[1].sent] == ["shred"]


def test_a_laptop_task_finishing_last_shuts_down(env):
    connect(env)
    env[2].set_shutdown("A", True)
    stage(env, "shredding")
    stage(env, "shred_done", "all drives wiped")
    assert last_cmd(env)[1] == "shutdown"


def test_tests_of_another_laptop_do_not_mix(env):
    connect(env)
    connect(env, "B")
    stage(env, "collecting", s="B")
    env[2].add("A", "shred", {})
    assert states(env) == [("shred", "running")] and states(env, "B") == [("tests", "running")]


def test_short_connection_loss_keeps_the_task(env):
    connect(env)
    tid = env[2].add("A", "shred", {})
    cid = env[1].sent[0][3]
    stage(env, "shredding", "sda 10%")
    disconnect(env)
    assert env[0].task(tid)["state"] == "failed"
    connect(env)
    stage(env, "shredding", "sda 12%")  # the laptop resends its stage
    t = env[0].task(tid)
    assert t["state"] == "running" and not t["error"] and "connected again" in t["log"]
    assert len(env[0].tasks("A")) == 1
    stage(env, "shred_done", "all drives wiped")
    done(env, cid)
    assert env[0].task(tid)["state"] == "done"


def test_after_a_restart_of_the_laptop_the_task_stays_failed(env):
    connect(env)
    tid = env[2].add("A", "install", {"plan": {}})
    stage(env, "installing")
    disconnect(env)
    connect(env)
    stage(env, "collecting")  # booted again: tests, no installation
    assert env[0].task(tid)["state"] == "failed"
    assert states(env) == [("install", "failed"), ("tests", "running")]


def test_server_restart_while_the_laptop_wipes(env):
    connect(env)
    tid = env[2].add("A", "shred", {})
    cid = env[1].sent[0][3]
    q2 = TaskQueue(env[0], env[1])  # the server started again
    q2.connect_delay = 0
    q2.event("online", "A", {"tests": True})
    env[1].stages["A"] = "shredding"
    q2.event("stage", "A", {"stage": "shredding", "detail": "sda"})
    assert env[0].task(tid)["state"] == "running"
    q2.event("cmd_done", "A", {"id": cid, "rc": 0})
    assert env[0].task(tid)["state"] == "done"


def test_a_reviewed_lost_task_is_not_revived(env):
    connect(env)
    tid = env[2].add("A", "shred", {})
    stage(env, "shredding")
    disconnect(env)
    env[2].proceed(tid)
    connect(env)
    stage(env, "shredding")
    assert env[0].task(tid)["state"] == "failed"
    assert states(env) == [("shred", "failed"), ("shred", "running")]


def test_backend_runs_the_list_with_a_laptop(tmp_path):
    """Real backend, a scripted laptop over the WebSocket: tests, then the
    wipe, then the installation (refused once: still busy), then off."""
    import asyncio
    import threading
    import time

    from websockets.asyncio.client import connect as ws_connect

    from labdoo_rtk.common import protocol
    from labdoo_rtk.server.backend import Backend

    class Cfg:
        bind, port, token, advertise = "127.0.0.1", 47993, "tok", False

    db = Database(str(tmp_path / "d.sqlite3"))
    be = Backend(Cfg, db, lambda *a: None)
    be.tasks.retry_delay = 0.2
    be.start()
    got = []
    ready = threading.Event()
    stop = threading.Event()
    end_tests = threading.Event()

    async def laptop():
        async with ws_connect("ws://127.0.0.1:47993") as ws:
            await ws.send(protocol.encode("hello", serial="E2E1", token="tok", version="9.9", hostname="x"))
            welcome = protocol.decode(await ws.recv())
            assert welcome["type"] == "welcome" and welcome["tested"] is False
            await ws.send(protocol.encode("stage", stage="collecting", detail="system information"))
            ready.set()
            refused = False
            while not stop.is_set():
                if end_tests.is_set():
                    end_tests.clear()
                    await ws.send(protocol.encode("stage", stage="done", detail="all checks finished"))
                try:
                    msg = protocol.decode(await asyncio.wait_for(ws.recv(), 0.2))
                except asyncio.TimeoutError:
                    continue
                if msg.get("type") != "command":
                    continue
                got.append(msg["action"])
                cid = msg["id"]
                if msg["action"] == "shred":
                    await ws.send(protocol.encode("stage", stage="shredding", detail="sda", progress=0.5))
                    await ws.send(protocol.encode("cmd_output", id=cid, text="pass 1/1\n"))
                    await ws.send(protocol.encode("stage", stage="shred_done", detail="all drives wiped"))
                    await ws.send(protocol.encode("cmd_done", id=cid, rc=0))
                elif msg["action"] == "install" and not refused:
                    refused = True
                    await ws.send(protocol.encode("cmd_done", id=cid, rc=None, error="a wipe is already running"))
                elif msg["action"] == "install":
                    await ws.send(protocol.encode("stage", stage="installing", detail="starting", install={"step": "writing sda1"}))
                    await ws.send(protocol.encode("stage", stage="install_done", detail="Linux Mint"))
                    await ws.send(protocol.encode("cmd_done", id=cid, rc=0))
                elif msg["action"] == "shutdown":
                    await ws.send(protocol.encode("cmd_done", id=cid, rc=0))
                    return

    t = threading.Thread(target=lambda: asyncio.run(laptop()), daemon=True)
    t.start()
    try:
        assert ready.wait(10)
        end = time.monotonic() + 10
        while time.monotonic() < end and not be.tasks.running("E2E1", "tests"):
            time.sleep(0.05)
        assert [x["kind"] for x in be.tasks.running("E2E1")] == ["tests"]
        be.tasks.add("E2E1", "shred", {"passes": 1, "shutdown": True})
        be.tasks.add("E2E1", "install", {"plan": {}})
        time.sleep(0.5)
        assert got == []  # waits for the tests
        end_tests.set()  # the laptop's tests end
        t.join(15)
        assert got == ["shred", "install", "install", "shutdown"]
        tasks = db.tasks("E2E1")
        assert [(x["kind"], x["state"]) for x in tasks] == [("tests", "done"), ("shred", "done"), ("install", "done")]
        assert "pass 1/1" in tasks[1]["log"] and "trying again" in tasks[2]["log"] and "writing sda1" in tasks[2]["log"]
        assert not db.get("E2E1")["tasks_shutdown"]
    finally:
        stop.set()
        be.stop()
