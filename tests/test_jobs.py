"""The laptop's jobs: slots, reports, and how the client's commands use them."""

import threading

import pytest

from labdoo_rtk.client import jobs as cj
from labdoo_rtk.client import main as cmain
from labdoo_rtk.common import jobs as J


def test_wipe_and_installation_never_together():
    jobs = cj.Jobs()
    jobs.start("a", J.WIPE)
    with pytest.raises(cj.Busy, match="a wipe is already running"):
        jobs.start("b", J.INSTALL)
    with pytest.raises(cj.Busy):
        jobs.start("c", J.WIPE)
    jobs.start("t", J.TESTS)  # tests may run next to it
    with pytest.raises(cj.Busy, match="the tests"):
        jobs.start("i", J.INFO)
    assert jobs.kinds() == ["wipe", "tests"]
    jobs.end("a", J.DONE)
    jobs.start("b", J.INSTALL)


def test_the_slot_is_free_when_the_end_is_reported():
    """The server sends the next task as soon as it hears of the end."""
    seen = []

    def report(job):
        if job["state"] != J.RUNNING:
            jobs.start("next", J.INSTALL)  # what the next command does
            seen.append("started next")

    jobs = cj.Jobs(report)
    jobs.start("a", J.WIPE)
    jobs.end("a", J.FAILED, "x")
    assert seen == ["started next"] and jobs.kinds() == ["install"]


def test_reports_and_snapshot():
    got = []
    jobs = cj.Jobs(got.append)
    jobs.start("a", J.TESTS, "auto")
    jobs.end("a", J.STOPPED, "stopped")
    jobs.end("a", J.DONE)  # ended already: nothing
    assert [(j["id"], j["state"]) for j in got] == [("a", "running"), ("a", "stopped")]
    for i in range(cj.KEEP_FINISHED + 5):
        jobs.start(f"x{i}", J.INFO)
        jobs.end(f"x{i}", J.DONE)
    jobs.start("run", J.WIPE)
    snap = jobs.snapshot()
    assert len(snap) == cj.KEEP_FINISHED + 1 and snap[-1]["id"] == "run" and snap[-1]["state"] == "running"
    assert all(J.valid(j) for j in snap)
    with pytest.raises(ValueError):
        jobs.end("run", "running")
    with pytest.raises(ValueError):
        jobs.start("y", "shred")


def test_new_ids_count_up():
    jobs = cj.Jobs()
    assert [jobs.new_id("local"), jobs.new_id("auto")] == ["local:1", "auto:2"]


def test_valid_cleans_foreign_jobs():
    assert J.valid({"id": "a", "kind": "wipe", "state": "done", "origin": "x", "error": 3}) == {
        "id": "a",
        "kind": "wipe",
        "state": "done",
        "origin": "laptop",
        "error": None,
        "detail": None,
        "params": None,
        "checkpoint": None,
        "resume_of": None,
    }
    for bad in (
        None,
        [],
        {"id": "", "kind": "wipe", "state": "done"},
        {"id": "a", "kind": "x", "state": "done"},
        {"id": "a", "kind": "wipe", "state": "lost"},
    ):
        assert J.valid(bad) is None


# ---------------------------------------------------------------- the client's commands


def client(monkeypatch):
    c = cmain.Client.__new__(cmain.Client)
    c.sent = []
    c.send = lambda t, **f: c.sent.append((t, f))
    c.jobs = cj.Jobs(lambda job: c.send("job", job=job))
    c.cfg = type("Cfg", (), {"shred_exclude_usb": True, "token": "t"})()
    c.shred_stop = threading.Event()
    c.install_stop = threading.Event()
    c.halt = {}
    c.checks_stop = threading.Event()
    c.stage = ("connected", "", None)
    c.stage_eta = None
    c.activity = {}
    c.local = {}
    c.report = {}
    c._reported = set()
    c.lock = threading.Lock()
    c.started = True
    c.serial_info = ("S", "dmi")
    c.wifi_iface = None
    monkeypatch.setattr(cmain, "step", lambda name: None)
    return c


def kinds_sent(c):
    return [
        (t, f["job"]["state"]) if t == "job" else (t, f.get("error")) for t, f in c.sent if t in ("job", "cmd_done")
    ]


def test_wipe_reports_the_job_before_the_answer(monkeypatch):
    c = client(monkeypatch)
    monkeypatch.setattr(cmain.shred, "plan", lambda exclude: [{"name": "sda"}])
    monkeypatch.setattr(cmain.shred, "shred_all", lambda *a, **k: [{"ok": False, "disk": "sda"}])
    c._cmd_shred({"id": "c1", "passes": 1})
    assert kinds_sent(c) == [("job", "running"), ("job", "failed"), ("cmd_done", "one or more drives failed")]
    assert c.jobs.kinds() == []


def test_refused_wipe_is_a_failed_job(monkeypatch):
    c = client(monkeypatch)

    def refuse(exclude):
        raise cmain.shred.ShredRefused("boot drive unknown")

    monkeypatch.setattr(cmain.shred, "plan", refuse)
    c._cmd_shred({"id": "c1"})
    assert kinds_sent(c) == [("job", "running"), ("job", "failed"), ("cmd_done", "refused: boot drive unknown")]
    assert any(t == "cmd_output" and "refused" in f["text"] for t, f in c.sent)


def test_busy_answer(monkeypatch):
    c = client(monkeypatch)
    c.jobs.start("w", J.WIPE)
    c.sent.clear()
    c._cmd_install({"id": "c2"})
    assert c.sent == [("cmd_done", {"id": "c2", "rc": None, "error": "a wipe is already running", "busy": True})]
    c.jobs.start("t", J.TESTS)
    c.sent.clear()
    c._cmd_recheck({"id": "c3"})
    assert c.sent == [("cmd_done", {"id": "c3", "rc": None, "error": "the tests are already running", "busy": True})]


def test_tests_answer_when_they_end(monkeypatch):
    c = client(monkeypatch)
    gate = threading.Event()

    def checks(cfg, serial_info, wifi, set_stage, send_report, tests=True, stop=None):
        set_stage("stress_test", "0/60s")
        gate.wait(5)
        return not stop.is_set()

    monkeypatch.setattr(cmain.checks, "run_all", checks)
    c._cmd_recheck({"id": "c4"})
    assert c.jobs.kinds() == ["tests"] and not any(t == "cmd_done" for t, _f in c.sent)
    c.checks_stop.set()  # what "stop tests" does: the checks end as stopped
    gate.set()
    for _ in range(100):
        if not c.jobs.kinds():
            break
        threading.Event().wait(0.02)
    assert kinds_sent(c)[-2:] == [("job", "stopped"), ("cmd_done", "stopped")]
    # the stage lines are the job's messages
    assert any(t == "cmd_output" and f["id"] == "c4" and "stress test" in f["text"] for t, f in c.sent)


def test_information_read_is_a_job_without_answer(monkeypatch):
    c = client(monkeypatch)
    monkeypatch.setattr(cmain.checks, "run_all", lambda *a, **k: True)
    job = c.start_checks(tests=False)
    for _ in range(100):
        if not c.jobs.kinds():
            break
        threading.Event().wait(0.02)
    assert job["kind"] == "info" and job["id"].startswith("auto:")
    assert kinds_sent(c) == [("job", "running"), ("job", "done")]


def test_console_job_output_goes_to_the_server_too(monkeypatch):
    c = client(monkeypatch)
    got = []
    c.send = cmain.Client.send.__get__(c)
    c.loop, c.queue = None, None  # not connected: server messages are dropped
    c.local["local:1"] = got.append
    c.jobs = cj.Jobs()
    c.jobs.start("local:1", J.WIPE, "laptop")
    sent = []
    orig = c.send

    def spy(t, **f):
        sent.append(t)
        orig(t, **f)

    c.send = spy
    c.send("cmd_output", id="local:1", text="pass 1/3\n")
    assert got[0]["text"] == "pass 1/3\n" and sent == ["cmd_output", "job_output"]


def test_wipe_paused_and_resumed_with_its_checkpoint(monkeypatch):
    c = client(monkeypatch)
    disks = [{"name": "sda", "serial": "A", "size_bytes": 100}]
    monkeypatch.setattr(cmain.shred, "plan", lambda exclude: disks)
    got = {}

    def shred_all(exclude, emit, o, on_progress, stop, only, resume=None, on_checkpoint=None):
        got["resume"] = resume
        on_checkpoint({"options": o, "disks": {"sda": {"serial": "A", "size_bytes": 100, "pass": 1, "offset": 50}}})
        if resume is None:
            c.halt["wipe"] = "pause"  # what "pause" does
            stop.set()
            return [{"ok": False, "stopped": True, "disk": "sda"}]
        return [{"ok": True, "disk": "sda"}]

    monkeypatch.setattr(cmain.shred, "shred_all", shred_all)
    c._cmd_shred({"id": "c1", "passes": 2})
    job = c.jobs.paused()
    assert job["id"] == "c1" and job["params"] == {"passes": 2}
    assert job["checkpoint"]["disks"]["sda"]["offset"] == 50
    assert [f["state"]["disks"] for t, f in c.sent if t == "checkpoint"][-1]["sda"]["pass"] == 1
    assert c.report["shred"]["paused"] is True
    assert kinds_sent(c)[-2:] == [("job", "paused"), ("cmd_done", "paused")]
    # "resume" in the console: a new job going on from the checkpoint
    monkeypatch.setattr(cmain.shred, "resume_targets", lambda state, exclude: disks)
    c._cmd_resume({"id": "local:2"})
    assert got["resume"]["disks"]["sda"]["offset"] == 50
    done = [f["job"] for t, f in c.sent if t == "job"][-1]
    assert done["id"] == "local:2" and done["state"] == "done" and done["resume_of"] == "c1"
    assert c.jobs.paused() is None
    c.sent.clear()
    c._cmd_resume({"id": "local:3"})
    assert c.sent[-1][1]["error"] == "nothing paused on this laptop"


def test_disconnect_and_reconnect(monkeypatch):
    c = client(monkeypatch)
    c.offline, c.ws, c.wake = False, None, None
    c.cfg.token = "t"
    assert c.disconnect() == "disconnected from the server" and c.offline
    assert "already" in c.disconnect()
    assert c.reconnect() == "connecting to the server again" and not c.offline
    c.cfg.token = ""
    with pytest.raises(ValueError):
        c.reconnect()
