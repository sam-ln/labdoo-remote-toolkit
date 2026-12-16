import pytest

from labdoo_rtk.client import shred


def test_options_defaults_and_limits():
    assert shred.options({}) == {"passes": 3, "pattern": "random", "zero_pass": False, "secure_erase": False}
    o = shred.options({"passes": 99, "pattern": "zeros", "zero_pass": True, "secure_erase": True})
    assert o == {"passes": 35, "pattern": "zeros", "zero_pass": False, "secure_erase": True}
    assert shred.options({"passes": "x", "pattern": "bogus"})["passes"] == 3
    assert shred.describe(shred.options({})) == "3x random data"


def test_shred_progress():
    assert shred.shred_progress("shred: /dev/sda: pass 1/2 (random)...") == 0.0
    assert shred.shred_progress("shred: /dev/sda: pass 1/2 (random)...5.0GiB/10GiB 50%") == 0.25
    assert shred.shred_progress("shred: /dev/sda: pass 2/2 (random)...10GiB/10GiB 100%") == 1.0
    assert shred.shred_progress("shred: /dev/sda: pass 3/3 (000000)...1.0GiB/10GiB 10%") == (2 + 0.1) / 3
    assert shred.shred_progress("something else") is None


HDPARM = """
Security:
	Master password revision code = 65534
		supported
	not	enabled
	not	locked
	not	frozen
	not	expired: security count
		supported: enhanced erase
	2min for SECURITY ERASE UNIT. 4min for ENHANCED SECURITY ERASE UNIT.
Logical Unit WWN Device Identifier: 5002538d00000000
"""


def test_ata_security_parse(monkeypatch):
    monkeypatch.setattr(shred, "run", lambda *a, **k: (0, HDPARM, ""))
    s = shred.ata_security("/dev/sda")
    assert s == {
        "supported": True,
        "enabled": False,
        "frozen": False,
        "locked": False,
        "enhanced": True,
        "minutes": 2,
        "enhanced_minutes": 4,
    }
    monkeypatch.setattr(shred, "run", lambda *a, **k: (0, HDPARM.replace("not\tfrozen", "\tfrozen"), ""))
    assert shred.ata_security("/dev/sda")["frozen"] is True


def test_overwrite_progress(monkeypatch):
    seen = []

    def fake_stream(cmd, say, on_line=None, **kw):
        seen.append(cmd)
        for ln in ("shred: x: pass 1/1 (000000)...", "shred: x: pass 1/1 (000000)...1/2 50%"):
            on_line(ln)
        return 0

    monkeypatch.setattr(shred, "_stream", fake_stream)
    prog = []
    rc, method = shred.overwrite(
        {"path": "/dev/x"}, shred.options({"passes": 2, "pattern": "zeros"}), print, prog.append
    )
    assert rc == 0 and method == "overwrite 2x zeros"
    assert seen == [["shred", "-v", "-n", "0", "-z", "/dev/x"]] * 2
    assert prog == [0.0, 0.25, 0.5, 0.75]
    seen.clear()
    rc, method = shred.overwrite({"path": "/dev/x"}, shred.options({"zero_pass": True}), print, prog.append)
    assert seen == [["shred", "-v", "-n", "1", "/dev/x"]] * 3 + [["shred", "-v", "-n", "0", "-z", "/dev/x"]]
    assert method == "overwrite 3x random + zeros"


def test_written_bytes_is_a_safe_lower_bound():
    mib = 1024 * 1024
    assert shred.written_bytes("shred: /dev/sda: pass 1/1 (random)...4.0GiB/10GiB 40%") == int(3.9 * 1024) * mib
    assert shred.written_bytes("shred: /dev/sda: pass 1/1 (random)...512MiB/10GiB 5%") == 511 * mib
    assert shred.written_bytes("shred: /dev/sda: pass 1/1 (random)...") is None
    assert shred.written_bytes("shred: /dev/sda: pass 1/1 (000000)...0B/1.0GiB 0%") == 0


def test_overwrite_resumes_through_a_loop_device(monkeypatch):
    mib = 1024 * 1024
    seen, ran, points = [], [], []

    def fake_stream(cmd, say, on_line=None, **kw):
        seen.append(cmd)
        on_line("shred: x: pass 1/1 (random)...100MiB/1.0GiB 10%")
        return 0

    def fake_run(cmd, **kw):
        ran.append(cmd)
        return (0, "/dev/loop3\n", "") if cmd[:2] == ["losetup", "-f"] else (0, "", "")

    monkeypatch.setattr(shred, "_stream", fake_stream)
    monkeypatch.setattr(shred, "run", fake_run)
    o = shred.options({"passes": 2, "zero_pass": True})
    disk = {"path": "/dev/sda", "size_bytes": 1024 * mib}
    rc, method = shred.overwrite(
        disk, o, print, lambda f: None, start={"pass": 1, "offset": 300 * mib}, checkpoint=points.append
    )
    assert rc == 0 and method == "overwrite 2x random + zeros"
    assert seen == [["shred", "-v", "-n", "1", "/dev/loop3"], ["shred", "-v", "-n", "0", "-z", "/dev/sda"]]
    assert (
        ran[0] == ["losetup", "-f", "--show", "-o", str(300 * mib), "/dev/sda"]
        and ["losetup", "-d", "/dev/loop3"] in ran
    )
    # the loop device starts at 300 MiB: its 99 MiB are 399 MiB on the drive
    assert points[0] == {"pass": 1, "offset": 399 * mib} and points[1] == {"pass": 2, "offset": 0}
    assert points[-1] == {"pass": 3, "offset": 0}


def test_overwrite_starts_the_pass_again_without_a_loop_device(monkeypatch):
    seen = []
    monkeypatch.setattr(shred, "_stream", lambda cmd, say, **kw: seen.append(cmd) or 0)
    monkeypatch.setattr(shred, "run", lambda cmd, **kw: (1, "", "no loop"))
    rc, _ = shred.overwrite(
        {"path": "/dev/sda", "size_bytes": 10**9},
        shred.options({"passes": 1}),
        print,
        lambda f: None,
        start={"pass": 0, "offset": 5000},
    )
    assert rc == 0 and seen == [["shred", "-v", "-n", "1", "/dev/sda"]]


def test_resume_checks_the_drives(monkeypatch):
    disks = [{"name": "sda", "serial": "A", "size_bytes": 100, "type": "SSD", "size": "100 B", "path": "/dev/sda"}]
    monkeypatch.setattr(shred, "plan", lambda exclude: disks)
    state = shred.new_state(shred.options(), disks)
    assert shred.resume_targets(state) == disks
    state["disks"]["sda"]["serial"] = "B"
    with pytest.raises(shred.ShredRefused, match="not the drive"):
        shred.resume_targets(state)
    with pytest.raises(shred.ShredRefused):
        shred.resume_targets({"disks": {}})


def test_shred_all_resumes_and_reports_checkpoints(monkeypatch):
    disks = [
        {"name": "sda", "serial": "A", "size_bytes": 100, "type": "HDD", "size": "100 B", "path": "/dev/sda"},
        {"name": "sdb", "serial": "B", "size_bytes": 100, "type": "HDD", "size": "100 B", "path": "/dev/sdb"},
    ]
    monkeypatch.setattr(shred, "plan", lambda exclude: disks)
    got = {}

    def fake_wipe(disk, o, emit, progress, stop, resume=None, checkpoint=None):
        got[disk["name"]] = resume
        checkpoint({"done": True, "method": "m"})
        return {"ok": True, "disk": disk["name"]}

    monkeypatch.setattr(shred, "wipe_disk", fake_wipe)
    state = shred.new_state(shred.options({"passes": 1}), disks)
    state["disks"]["sda"].update(done=True, method="m")
    state["disks"]["sdb"].update({"pass": 0, "offset": 40})
    states = []
    shred.shred_all(True, print, resume=state, on_checkpoint=states.append)
    assert got["sda"]["done"] and got["sdb"]["offset"] == 40
    assert all(d["done"] for d in states[-1]["disks"].values())
    assert state["disks"]["sdb"]["done"] is False  # the given state is not changed
    assert shred.fraction(state, "sdb", 1) == 0.4


def test_estimate_left_counts_from_where_it_resumed():
    # resumed at 50 %, 10 % more in 100 s: 40 % left are 400 s
    assert shred.estimate_left({"a": 0.6}, {"a": 0.0}, 100.0, base={"a": 0.5}) == 400


def test_partition_matching():
    from labdoo_rtk.client.shred import _on_disk

    assert _on_disk("/dev/sda1", "sda") and _on_disk("/dev/sda", "sda")
    assert not _on_disk("/dev/sdaa", "sda")
    assert _on_disk("/dev/nvme0n1p2", "nvme0n1") and not _on_disk("/dev/nvme0n10", "nvme0n1")
    assert _on_disk("/dev/mmcblk0p1", "mmcblk0") and not _on_disk("/dev/mmcblk0boot0", "mmcblk0")


def test_stream_stops_command():
    import threading
    import time

    from labdoo_rtk.client import shred

    stop = threading.Event()
    threading.Timer(0.3, stop.set).start()
    t = time.monotonic()
    rc = shred._stream(["sleep", "30"], lambda s: None, stop=stop)
    assert rc != 0 and time.monotonic() - t < 5


def test_wipe_disk_stopped(tmp_path):
    import shutil
    import threading

    import pytest

    from labdoo_rtk.client import shred

    if not shutil.which("shred"):
        pytest.skip("shred not installed")
    f = tmp_path / "disk.img"
    f.write_bytes(b"x" * 64 * 1024 * 1024)
    disk = {"name": "rtktestdisk", "path": str(f), "type": "HDD", "size": "64 MB", "size_bytes": f.stat().st_size}
    o = dict(shred.DEFAULTS, passes=35)
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    lines = []
    r = shred.wipe_disk(disk, o, lines.append, stop=stop)
    assert r["ok"] is False and r["stopped"] is True
    assert any("stopped" in x for x in lines)

    # a stop before the start leaves the disk alone
    r = shred.wipe_disk(disk, o, lines.append, stop=stop)
    assert r["stopped"] and "not started" in lines[-2]


def test_pause_and_cancel_need_a_wipe_or_installation():
    import threading

    from labdoo_rtk.client.jobs import Jobs
    from labdoo_rtk.client.main import Client

    c = Client.__new__(Client)
    c.jobs = Jobs()
    c.shred_stop, c.install_stop, c.halt = threading.Event(), threading.Event(), {}
    sent = []
    c.send = lambda t, **f: sent.append((t, f))
    c._cmd_halt({"id": "1"}, "pause")
    assert sent[-1][1]["error"] == "no wipe or installation running" and not c.shred_stop.is_set()
    c.jobs.start("t", "tests")  # tests are no wipe
    c._cmd_halt({"id": "2"}, "cancel")
    assert sent[-1][1]["error"] == "no wipe or installation running"
    c.jobs.start("w", "wipe")
    c._cmd_halt({"id": "3", "job": "other"}, "pause")  # another job id
    assert sent[-1][1]["error"] and not c.shred_stop.is_set()
    threading.Timer(0.2, lambda: c.jobs.end("w", "paused")).start()
    c._cmd_halt({"id": "4", "job": "w"}, "pause")  # answers when the job has ended
    assert c.shred_stop.is_set() and c.halt == {"wipe": "pause"}
    assert sent[-1] == ("cmd_done", {"id": "4", "rc": 0, "error": None, "job": "w", "state": "paused"})
    c._cmd_halt({"id": "5"}, "cancel")  # the paused job is dropped
    assert sent[-1][1]["state"] == "cancelled" and c.jobs.paused() is None


def test_stopped_wipe_shown():
    from labdoo_rtk.server import present

    dev = {"serial": "S", "report": {"shred": {"ok": False, "stopped": True, "disks": []}}}
    assert "WIPE CANCELLED" in present.status(dev, False)["text"]
    assert "wipe cancelled" in present.problems(dev)
    assert present.csv_row(dev)["wiped"].startswith("CANCELLED")
    dev["report"]["shred"]["paused"] = True
    assert "WIPE PAUSED" in present.status(dev, False)["text"]
    assert present.csv_row(dev)["wiped"].startswith("PAUSED")
