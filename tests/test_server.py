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


def test_present_sections():
    dev = {"serial": "PF0ABCDE", "report": copy.deepcopy(SAMPLE), "stage": "done", "last_seen": 0}
    secs = dict(present.sections(dev, True))
    device = dict(secs["Device"])
    assert device["Keyboard layout"] == "QWERTZ"
    assert device["Manufacturing year"] == "2017"
    bat = dict(secs["Battery"])
    assert bat["Capacity now (full)"] == "3510 mAh"
    drives = dict(secs["Drives"])
    assert "sdb" not in drives  # boot device hidden
    assert drives["nvme0n1 SMART"] == "OK"
    s = present.summary(dev, True)
    assert s["storage"] == "256.1 GB NVMe SSD"
    assert s["battery"] == "3510 mAh"
    row = present.csv_row(dev)
    assert row["ram_mb"] == 8192
    assert set(row) == set(present.CSV_COLUMNS)
    assert "PF0ABCDE" in present.as_text(dev, True)
    json.dumps(row)


def test_present_empty_report():
    dev = {"serial": "X", "report": {}}
    present.sections(dev, False)
    present.summary(dev, False)
    present.csv_row(dev)
    assert present.problems(dev) == []
