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
    assert "Date added" in device
    hw = secs["Hardware"]
    assert hw["CPU"]["value"] == "2 cores, 3.1 GHz"
    assert dict(hw["CPU"]["children"])["Threads"] == "4"
    assert hw["RAM"]["value"] == "8192 MB"
    assert hw["GPU"]["value"] == "integrated"
    assert hw["Storage"]["value"] == "256.1 GB"
    assert "sdb" not in dict(hw["Storage"]["children"])  # boot device hidden

    results = {t["key"]: t for t in present.tests(dev, True)}
    assert results["drives"]["state"] == present.PASS
    assert ("nvme0n1 SMART", "OK") in results["drives"]["details"]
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
    assert st["text"].startswith("OFFLINE, lost during stress test") and "2/4 passed" in st["text"]
    assert st["state"] == present.FAIL


def test_status_running_and_wiping():
    dev = {"serial": "X", "report": {"system": {"model": "M"}}, "stage": "collecting", "stage_detail": "drives and SMART"}
    st = present.status(dev, True)
    assert st["state"] == present.RUNNING and st["text"].startswith("testing: drives and SMART")
    dev["stage"] = "shredding"
    st = present.status(dev, True, 0.42)
    assert st["shredding"] and st["progress"] == 0.42 and st["text"] == "Wiping 42 %"
    assert present.status(dev, True, None)["text"] == "Wiping"


def test_present_empty_report():
    dev = {"serial": "X", "report": {}}
    present.info_sections(dev, False)
    present.summary(dev, False)
    present.csv_row(dev)
    present.as_text(dev, False)
    assert present.problems(dev) == []


def test_json_export(tmp_path):
    out = tmp_path / "devices"
    db = Database(str(tmp_path / "d.sqlite3"), str(out))
    db.touch("PF0/ABC", "h", "10.0.0.5")
    db.update_report("PF0/ABC", copy.deepcopy(SAMPLE))
    db.set_stage("PF0/ABC", "done", "")
    f = out / "PF0_ABC.json"
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data["serial"] == "PF0/ABC" and data["stage"] == "done"
    assert data["tests_passed"] == 5 and data["report"]["cpu"]["cores"] == 2
    assert {t["name"] for t in data["tests"]} >= {"Drives", "Battery"}
    db.delete("PF0/ABC")
    assert not f.exists()
