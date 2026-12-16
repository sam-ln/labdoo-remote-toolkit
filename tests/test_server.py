import copy
import json

from sample_report import SAMPLE

from labdoo_rtk.common import protocol
from labdoo_rtk.server import present
from labdoo_rtk.server.db import Database


def test_protocol_roundtrip():
    raw = protocol.encode("stage", stage="done", detail="x")
    msg = protocol.decode(raw)
    assert msg == {"type": "stage", "stage": "done", "detail": "x"}


def test_db_merge_and_full_resend(tmp_path):
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("S1", "host", "10.0.0.5")
    db.update_report("S1", {"cpu": {"cores": 2}})
    db.update_report("S1", {"shred": {"ok": True}})
    db.update_report("S1", {"incidents": ["x"]})
    r = db.update_report("S1", {"cpu": {"cores": 4}}, replace=True)
    assert r == {"cpu": {"cores": 4}, "shred": {"ok": True}, "incidents": ["x"]}
    db.add_command("c1", "S1", "exec", {"cmd": "ls"})
    db.append_output("c1", "a\n")
    db.append_output("c1", "b\n")
    db.finish_command("c1", 0, None)
    c = db.commands("S1")[0]
    assert c["output"] == "a\nb\n" and c["status"] == "ok"
    db.delete("S1")
    assert db.get("S1") is None


def test_present_info_and_tests():
    dev = {"serial": "PF0ABCDE", "report": copy.deepcopy(SAMPLE), "stage": "done", "first_seen": 1, "last_seen": 0}
    secs = {title: {r["label"]: r for r in rows} for title, rows in present.info_sections(dev, True)}
    device = secs["Device"]
    assert "Keyboard layout" not in device and "Hostname" not in device
    assert device["Manufacturing year"]["value"] == "2017"
    assert "Details" not in device and "IP address" not in device and device["Date added"]["value"]
    dev["ip"] = "10.0.0.5"
    status = lambda online: {  # noqa: E731
        k: v for k, v, *_b in {r["label"]: r for r in present.info_sections(dev, online)[0][1]}["Status"]["children"]
    }
    assert status(True)["IP address"] == "10.0.0.5"
    assert status(False) == {}
    hw = secs["Hardware"]
    assert hw["CPU"]["value"] == "Intel Core i5-7200U (7th gen), 2 cores, 3.1 GHz"
    assert {k: v for k, v, *_b in hw["CPU"]["children"]}["Threads"] == "4"
    assert hw["RAM"]["value"] == "8192 MB"
    assert hw["GPU"]["value"] == "integrated"
    assert hw["Storage"]["value"] == "256.1 GB"
    assert "sdb" not in {k for k, *_r in hw["Storage"]["children"]}  # boot device hidden

    results = {t["key"]: t for t in present.tests(dev, True)}
    assert results["drives"]["state"] == present.PASS
    assert ("nvme0n1 SMART", "OK", False) in results["drives"]["details"]
    assert results["battery"]["state"] == present.PASS
    assert present.test_counts(list(results.values())) == (5, 5, 0, 0)
    s = present.summary(dev, True)
    assert s["status"] == "5/5 passed" and s["state"] == present.PASS
    row = present.csv_row(dev)
    assert row["ram_mb"] == 8192 and row["tests_passed"] == "5/5"
    assert set(row) == set(present.CSV_COLUMNS)
    assert "PF0ABCDE" in present.as_text(dev, True)
    json.dumps(row)


def test_present_dedicated_gpu_and_failures():
    r = copy.deepcopy(SAMPLE)
    r["gpu"]["adapters"].append({"name": "NVIDIA GeForce GTX 970M", "dedicated": True})
    r["storage"]["disks"][0]["smart"]["passed"] = False
    r["bluetooth"] = {"working": False, "adapter_present": False, "detail": "no bluetooth adapter"}
    del r["stress"]
    dev = {"serial": "X", "report": r, "stage": "done", "lost_during": "stress_test"}
    dev["report"]["incidents"] = ["2026-12-02 10:00:00 connection lost during stress_test"]
    hw = {x["label"]: x for x in dict(present.info_sections(dev, False))["Hardware"]}
    assert hw["GPU"]["value"] == "NVIDIA GeForce GTX 970M"
    results = {t["key"]: t for t in present.tests(dev, False)}
    assert results["drives"]["state"] == present.FAIL
    assert results["bluetooth"]["state"] == present.NA
    assert results["stress"]["state"] == present.FAIL
    st = present.status(dev, False)
    assert st["text"].startswith("Connection lost during stress test") and "2/4 passed" in st["text"]
    assert "offline" not in st["text"]
    status_row = [x for x in dict(present.info_sections(dev, False))["Device"] if x["label"] == "Status"]
    assert status_row and status_row[0]["value"].startswith("offline - Connection lost")
    assert st["state"] == present.FAIL


def test_status_running_and_wiping():
    dev = {
        "serial": "X",
        "report": {"system": {"model": "M"}},
        "stage": "collecting",
        "stage_detail": "drives and SMART",
    }
    st = present.status(dev, True)
    assert st["state"] == present.RUNNING and st["text"].startswith("testing: drives and SMART")
    dev["stage"] = "shredding"
    st = present.status(dev, True, 0.42)
    assert (
        st["shredding"]
        and st["progress"] == 0.42
        and st["text"].startswith("Wiping 42 % - ")
        and "passed" in st["text"]
    )
    assert present.status(dev, True, None)["text"].startswith("Wiping - ")


def test_present_empty_report():
    dev = {"serial": "X", "report": {}}
    present.info_sections(dev, False)
    present.summary(dev, False)
    present.csv_row(dev)
    present.as_text(dev, False)
    assert present.problems(dev) == []


def test_report_after_delete_recreates_device(tmp_path):
    from labdoo_rtk.server.db import Database

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("X1")
    db.delete("X1")
    db.update_report("X1", {"cpu": {"cores": 2}})
    assert db.get("X1")["report"]["cpu"]["cores"] == 2


def test_cpu_name_and_generation():
    from labdoo_rtk.server.present import cpu_name

    assert cpu_name("Intel(R) Core(TM) i5-5200U CPU @ 2.20GHz") == "Intel Core i5-5200U (5th gen)"
    assert cpu_name("11th Gen Intel(R) Core(TM) i5-1135G7 @ 2.40GHz") == "Intel Core i5-1135G7 (11th gen)"
    assert cpu_name("Intel(R) Core(TM) i7-10510U CPU @ 1.80GHz") == "Intel Core i7-10510U (10th gen)"
    assert cpu_name("Intel(R) Core(TM) i5 CPU       M 520  @ 2.40GHz") == "Intel Core i5 M 520 (1st gen)"
    assert cpu_name("Intel(R) Core(TM) i3-2310M CPU @ 2.10GHz") == "Intel Core i3-2310M (2nd gen)"
    assert cpu_name("AMD Ryzen 5 3500U with Radeon Vega Mobile Gfx") == "AMD Ryzen 5 3500U"
    assert cpu_name(None) is None


def test_wipe_time_estimate():
    from labdoo_rtk.client.shred import estimate_left
    from labdoo_rtk.common.fmt import fmt_duration

    # sda half done after 10 min, sdb a quarter: sdb decides, 30 min left
    assert estimate_left({"sda": 0.5, "sdb": 0.25}, {"sda": 0, "sdb": 0}, 600) == 1800
    assert estimate_left({"sda": 0.5, "sdb": None}, {"sda": 0}, 600) is None  # sdb unknown
    assert estimate_left({"sda": 0.001}, {"sda": 0}, 600) is None  # too early
    assert estimate_left({"sda": 1.0, "sdb": 0.5}, {"sda": 0, "sdb": 0}, 600) == 600
    assert fmt_duration(30) == "<1 min" and fmt_duration(300) == "~5 min" and fmt_duration(4800) == "~1 h 20 min"
    dev = {"serial": "S", "stage": "shredding", "report": {}}
    assert "~1 h 20 min left" in present.status(dev, True, 0.4, 4800)["text"]


def test_checks_do_not_replace_the_wipe_stage(tmp_path):
    from labdoo_rtk.server.backend import Backend

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("S")
    be = Backend(type("C", (), {"advertise": False})(), db, lambda *a: None)
    be._dispatch("S", {"type": "stage", "stage": "shredding", "detail": "sda 10%", "progress": 0.1, "eta": 3600})
    be._dispatch("S", {"type": "stage", "stage": "collecting", "detail": "drives and SMART"})
    assert be.stages["S"] == "shredding" and be.progress["S"] == 0.1 and be.eta["S"] == 3600
    assert db.get("S")["stage"] == "shredding"
    be._dispatch("S", {"type": "stage", "stage": "shred_done", "detail": "all drives wiped"})
    assert be.stages["S"] == "shred_done" and "S" not in be.eta


def test_stress_labdoo_limits():
    import copy

    from sample_report import SAMPLE

    def state(peak, verdict="OK", passed=True):
        r = copy.deepcopy(SAMPLE)
        r["stress"].update(max_temp_c=peak, verdict=verdict, passed=passed)
        return {t["key"]: t for t in present.tests({"serial": "X", "report": r}, False)}["stress"]

    assert state(68)["state"] == present.PASS
    assert state(75)["state"] == present.PASS
    t = state(77)
    assert t["state"] == present.WARN and "more than 75" in t["summary"]
    # over Labdoo's 80 °C by up to 5 °C: tolerated with a warning
    t = state(83)
    assert t["state"] == present.WARN and "tolerance" in t["summary"]
    assert state(85)["state"] == present.WARN
    t = state(86)
    assert t["state"] == present.FAIL and "limit 80" in t["summary"]


def test_stress_client_limits(monkeypatch):
    from labdoo_rtk.client.collectors import stress

    assert stress.WARN_TEMP == 75 and stress.LIMIT_TEMP == 80 and stress.STOP_TEMP == 85
    assert stress._verdict(None, ["high temperature 77 C (over 75 C)"], True).startswith("WARNING")


def test_cpu_launch_year_and_age():
    from labdoo_rtk.common import age

    assert age.cpu_launch_year("Intel(R) Core(TM) i5-7300U CPU @ 2.60GHz") == 2016
    assert age.cpu_launch_year("Intel(R) Core(TM) i5 CPU       M 520  @ 2.40GHz") == 2010
    assert age.cpu_launch_year("Intel(R) Core(TM) i7-10510U CPU @ 1.80GHz") == 2019
    assert age.cpu_launch_year("AMD Ryzen 5 3500U with Radeon Vega Mobile Gfx") == 2019
    assert age.cpu_launch_year("Intel(R) Celeron(R) CPU  N2840  @ 2.16GHz") == 2013
    assert age.cpu_launch_year("Intel(R) Core(TM)2 Duo CPU     T7500  @ 2.20GHz") == 2006
    assert age.cpu_launch_year("Some unknown CPU") is None
    cpu = "Intel(R) Core(TM) i5-7300U CPU @ 2.60GHz"
    # the panel date is the best source
    assert age.estimate({"panel_edid": 2017, "bios_date": 2022}, cpu) == (2017, "panel_edid", 2016)
    # a panel date before the CPU existed is impossible: skipped
    assert age.estimate({"panel_edid": 2009, "battery": 2018}, cpu)[:2] == (2018, "battery")
    # only the BIOS date (updated in 2022): the CPU launch is a better bound
    assert age.estimate({"bios_date": 2022}, cpu)[:2] == (2016, "cpu")
    assert age.estimate({"bios_date": 2022}, None)[:2] == (2022, "bios_date")


def test_requirement_warnings():
    import copy

    from sample_report import SAMPLE

    r = copy.deepcopy(SAMPLE)
    assert present.requirement_warnings(r, now_year=2026) == {}
    r["memory"]["installed_mb"] = 2048
    r["cpu"].update(cores=1)
    r["storage"]["internal_total_bytes"] = 80 * 10**9
    r["manufacture_year"] = {"sources": {"panel_edid": 2010}, "windows_license": "SLIC"}
    r["cpu"]["model"] = "Intel(R) Core(TM) i5 CPU M 520 @ 2.40GHz"
    w = present.requirement_warnings(r, now_year=2026)
    assert set(w) == {"ram", "cpu", "storage", "year", "windows"}
    assert "16 years" in w["year"] and "3 GB" in w["ram"] and "120 GB" in w["storage"]
    # shown below the rows, no overall verdict
    rows = {x["label"]: x for x in dict(present.info_sections({"serial": "X", "report": r}, False))["Hardware"]}
    assert rows["RAM"]["warnings"] == [w["ram"]] and rows["CPU"]["warnings"] == [w["cpu"]]
    dev_rows = {x["label"]: x for x in dict(present.info_sections({"serial": "X", "report": r}, False))["Device"]}
    assert len(dev_rows["Manufacturing year"]["warnings"]) == 2
    r["cpu"].update(cores=2, flags_64bit=False)
    assert "32-bit" in present.requirement_warnings(r)["cpu"]


def test_speaker_test_is_optional(tmp_path):
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("A1", "h", "10.0.0.5")
    db.update_report("A1", copy.deepcopy(__import__("sample_report").SAMPLE))
    before = present.test_counts(present.tests(db.get("A1"), True))
    assert present.speaker_test(db.get("A1"))["state"] == present.MISSING
    db.set_manual("A1", "speakers", {"result": "fail", "time": 1})
    dev = db.get("A1")
    assert present.speaker_test(dev)["state"] == present.FAIL
    assert present.test_counts(present.tests(dev, True)) == before
    assert present.status(dev, True)["state"] == present.status(dict(dev, manual={}), True)["state"]
    assert present.csv_row(dev)["speakers"] == "FAILED"
    assert "Speakers: FAILED - Not audible" in present.as_text(dev, True)
    db.set_manual("A1", "speakers", None)
    assert db.get("A1")["manual"] == {}


def test_speaker_sound(tmp_path, monkeypatch):
    import wave

    from labdoo_rtk.client import sound

    p = str(tmp_path / "l.wav")
    sound.write_wav(p, "right")
    w = wave.open(p)
    assert w.getnchannels() == 2 and w.getframerate() == 44100 and 1.0 < w.getnframes() / 44100 < 2.5
    calls = []
    monkeypatch.setattr(sound, "which", lambda name: name in ("aplay", "amixer"))
    monkeypatch.setattr(sound, "run", lambda cmd, timeout=0: calls.append(cmd) or (0, "", ""))
    ok, err = sound.speaker_test(lambda t: None)
    assert ok and err is None
    assert ["amixer", "-q", "-M", "sset", "Master", "35%", "unmute"] in calls
    played = [c for c in calls if c[0] == "aplay"]
    assert [c[-1].endswith(s + ".wav") for c, s in zip(played, ("left", "right"))] == [True, True]


def _drives(r, online=False, stage="done"):
    t = {x["key"]: x for x in present.tests({"serial": "X", "report": r, "stage": stage}, online)}["drives"]
    return t, {k: v for k, v, *_b in t["details"]}


def test_drive_findings():
    r = copy.deepcopy(SAMPLE)
    s = r["storage"]["disks"][0]["smart"]
    t, det = _drives(r)
    assert t["state"] == present.PASS and det["nvme0n1 wear used"] == "7 %"
    # SATA SSD without device statistics: wear from the vendor attribute
    del s["percentage_used"]
    s["wear_attribute"] = {"id": 177, "name": "Wear_Leveling_Count", "normalized": 8}
    t, _d = _drives(r)
    assert t["state"] == present.WARN and t["summary"] == "nvme0n1: 92 % of its rated life used"
    s["percentage_used"] = 100
    assert _drives(r)[0]["state"] == present.FAIL
    s["percentage_used"] = 3
    s.update(error_log_count=12, crc_errors=60, spin_retries=0)
    t, _d = _drives(r)
    assert t["state"] == present.WARN and "12 errors in the drive's error log" in t["summary"]
    assert "60 transfer errors" in t["summary"]
    s.update(error_log_count=2, crc_errors=3)
    assert _drives(r)[0]["state"] == present.PASS
    s["failed_attributes"] = [3]
    assert "SMART attribute 3 below its limit" in _drives(r)[0]["summary"]
    del s["failed_attributes"]


def test_drive_selftest_and_wipe():
    r = copy.deepcopy(SAMPLE)
    serial = r["storage"]["disks"][0].get("serial")
    r["drive_selftest"] = {"running": True}
    t, det = _drives(r, online=True, stage="collecting")
    assert t["state"] == present.RUNNING and det["nvme0n1 self-test"] == "running"
    t, det = _drives(r, online=False)
    assert t["state"] == present.PASS and det["nvme0n1 self-test"] == "not finished"
    r["drive_selftest"] = {
        "disks": [{"disk": "nvme0n1", "serial": serial, "result": "failed", "text": "Completed: read failure"}]
    }
    t, det = _drives(r)
    assert t["state"] == present.FAIL and t["summary"] == "nvme0n1: self-test failed"
    assert det["nvme0n1 self-test"] == "failed (Completed: read failure)"
    r["drive_selftest"]["disks"][0]["result"] = "unsupported"
    assert _drives(r)[0]["state"] == present.PASS

    # the wipe: slow, then I/O errors and new bad sectors
    disk = {
        "disk": "nvme0n1",
        "serial": serial,
        "ok": True,
        "mb_per_s": 12.5,
        "io_errors": 0,
        "smart_after": dict(r["storage"]["disks"][0]["smart"]),
    }
    r["shred"] = {"ok": True, "disks": [disk]}
    t, det = _drives(r)
    assert t["state"] == present.WARN and t["summary"] == "nvme0n1: very slow: 12.5 MB/s while wiping"
    assert det["nvme0n1 wipe speed"] == "12.5 MB/s"
    disk["mb_per_s"] = 180
    r["storage"]["disks"][0]["smart"]["reallocated_sectors"] = 2
    disk["smart_after"].update(reallocated_sectors=9, pending_sectors=0)
    t, det = _drives(r)
    assert t["summary"] == "nvme0n1: 9 reallocated sectors, 7 new during the wipe"
    assert det["nvme0n1 reallocated sectors"] == "9 (2 before the wipe)"
    disk["smart_after"]["pending_sectors"] = 4
    disk["io_errors"] = 3
    t, _d = _drives(r)
    assert t["state"] == present.FAIL
    assert t["summary"] == "nvme0n1: 3 I/O errors during the wipe, nvme0n1: 4 unreadable sectors left after the wipe"
    disk["smart_after"]["passed"] = False
    assert "SMART health check failed" in _drives(r)[0]["summary"]


def test_tested_before_and_kept_results(tmp_path):
    from labdoo_rtk.server.backend import Backend  # noqa: F401  (imports present)

    assert not present.tested_before({"report": {"cpu": {}}})
    assert present.tested_before({"report": {"checks_done": "2026-12-04 10:00:00"}})
    assert not present.tested_before({"report": dict(SAMPLE)})  # results, but no finished run
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("S1", "host", "10.0.0.5")
    db.update_report("S1", {"stress": {"passed": True}, "wifi": {"working": True}, "checks_done": "x"})
    r = db.update_report("S1", {"cpu": {"cores": 4}}, replace=True)
    assert r["stress"] == {"passed": True} and r["wifi"] and r["checks_done"] == "x"


def test_damaged_database_is_set_aside(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication, QMessageBox

    from labdoo_rtk.server import main

    QApplication.instance() or QApplication([])
    path = tmp_path / "labdoo.sqlite3"
    path.write_bytes(b"this is not a database" * 100)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    assert main.open_database(str(path)) is None and path.exists()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    db = main.open_database(str(path))
    assert db is not None and db.all() == []
    assert [p.name for p in tmp_path.glob("labdoo.sqlite3.damaged-*")]


def test_auto_test_setting(tmp_path):
    from labdoo_rtk.server import config
    from labdoo_rtk.server.backend import Backend

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("NEW")
    db.touch("OLD")
    db.update_report("OLD", {"checks_done": "2026-12-04 10:00:00"})
    cfg = type("C", (), {"advertise": False, "auto_test": True})()
    be = Backend(cfg, db, lambda *a: None)
    assert not be.skip_tests("NEW") and be.skip_tests("OLD")
    cfg.auto_test = False
    assert be.skip_tests("NEW")
    assert config.load(str(tmp_path / "s.ini")).auto_test  # on by default


def _free_port():
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_second_backend_leaves_the_running_tasks_alone(tmp_path):
    """A second server on the same database stops at the port before it
    touches the tasks of the first one."""
    import pytest

    from labdoo_rtk.server.backend import Backend, PortInUse

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("A")
    tid = db.add_task("A", "wipe", {}, state="running", job="j1")
    cfg = type("C", (), {"advertise": False, "bind": "127.0.0.1", "port": _free_port()})()
    first = Backend(cfg, db, lambda *a: None)
    first.start()
    try:
        assert db.task(tid)["state"] == "lost"  # the first server's own start: the laptop tells later
        db.update_task(tid, state="running")
        second = Backend(cfg, Database(str(tmp_path / "d.sqlite3")), lambda *a: None)
        second.BIND_ATTEMPTS = 1
        with pytest.raises(PortInUse) as err:
            second.start()
        assert err.value.port == cfg.port
        assert db.task(tid)["state"] == "running"
    finally:
        first.stop()


SECOND_START = """
import sys
from PySide6.QtWidgets import QMessageBox
from labdoo_rtk.server import backend, main

backend.Backend.BIND_ATTEMPTS = 1
QMessageBox.critical = staticmethod(lambda parent, title, text, *a, **k: print("DIALOG", text, flush=True))
rc = main.main(["-c", sys.argv[1]])
print("RC", rc, flush=True)
"""


def test_second_server_start(tmp_path):
    """The whole start of a second server while one runs: a plain message,
    exit code 1, and the running tasks keep their state."""
    import os
    import subprocess
    import sys

    from labdoo_rtk.server import config
    from labdoo_rtk.server.backend import Backend

    ini = tmp_path / "labdoo-server.ini"
    cfg = config.load(str(ini))
    port = _free_port()
    config.set_value(str(ini), "port", port)
    config.set_value(str(ini), "bind", "127.0.0.1")
    config.set_value(str(ini), "advertise", "no")
    config.set_value(str(ini), "content_dir", str(tmp_path / "content"))
    config.set_value(str(ini), "content_port", _free_port())
    cfg = config.load(str(ini))
    db = Database(cfg.db_path)
    first = Backend(cfg, db, lambda *a: None)
    first.start()
    try:
        tid = db.add_task("A", "wipe", {}, state="running", job="j1")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", HOME=str(tmp_path), XDG_CONFIG_HOME=str(tmp_path), LANG="C")
        env["PYTHONPATH"] = os.pathsep.join(p for p in sys.path if p)
        out = subprocess.run(
            [sys.executable, "-c", SECOND_START, str(ini)], env=env, capture_output=True, text=True, timeout=60
        ).stdout
        assert f"DIALOG Port {port} is in use. Is the server already running?" in out, out
        assert "RC 1" in out
        assert db.task(tid)["state"] == "running"
    finally:
        first.stop()
