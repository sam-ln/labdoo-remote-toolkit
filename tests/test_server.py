import copy
import json

from labdoo_rtk.common import protocol
from labdoo_rtk.server import present
from labdoo_rtk.server.db import Database

from sample_report import SAMPLE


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
        k: v for k, v, *_b in {r["label"]: r for r in present.info_sections(dev, online)[0][1]}["Status"]["children"]}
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
    r["storage"]["disks"][0]["smart"]["verdict"] = "FAILED"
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
    assert status_row and status_row[0]["value"].startswith("offline · Connection lost")
    assert st["state"] == present.FAIL


def test_status_running_and_wiping():
    dev = {"serial": "X", "report": {"system": {"model": "M"}}, "stage": "collecting", "stage_detail": "drives and SMART"}
    st = present.status(dev, True)
    assert st["state"] == present.RUNNING and st["text"].startswith("testing: drives and SMART")
    dev["stage"] = "shredding"
    st = present.status(dev, True, 0.42)
    assert st["shredding"] and st["progress"] == 0.42 and st["text"].startswith("Wiping 42 % · ") and "passed" in st["text"]
    assert present.status(dev, True, None)["text"].startswith("Wiping · ")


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
