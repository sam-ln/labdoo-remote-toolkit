import json

from labdoo_rtk.server import transfer
from labdoo_rtk.server.db import Database


def test_export_import_roundtrip(tmp_path):
    a = Database(str(tmp_path / "a.sqlite3"))
    a.touch("S1", "host", "10.0.0.5")
    a.update_report("S1", {"system": {"model": "ThinkPad"}})
    a.set_labdoo("S1", "000067212", "S2")
    a.set_notes("S1", "keyboard sticky")
    a.set_manual("S1", "speakers", {"result": "ok"})
    m = a.add_marker("Needs power adapter", "#a7c7f2")
    a.add_marker("Unused", "#f4a6a6")
    a.set_device_markers("S1", [m])
    a.touch("S2")
    data = json.loads(json.dumps(transfer.export_devices(a, ["S1", "S2"])))
    assert data["format"] == transfer.FORMAT and [d["serial"] for d in data["devices"]] == ["S1", "S2"]
    assert data["markers"] == [{"name": "Needs power adapter", "color": "#a7c7f2"}]
    path = tmp_path / "x.json"
    path.write_text(json.dumps(data))

    b = Database(str(tmp_path / "b.sqlite3"))
    b.touch("S2")
    b.set_notes("S2", "mine")
    data = transfer.read(str(path))
    assert transfer.existing(b, data) == ["S2"]
    assert transfer.import_devices(b, data, overwrite=False) == (1, 0, 1)
    d = b.get("S1")
    assert (
        d["report"]["system"]["model"] == "ThinkPad"
        and d["labdoo_id"] == "000067212"
        and d["notes"] == "keyboard sticky"
    )
    assert d["manual"]["speakers"]["result"] == "ok"
    assert [x["name"] for x in b.markers()] == ["Needs power adapter"] and d["markers"] == [b.markers()[0]["id"]]
    assert b.get("S2")["notes"] == "mine"
    assert transfer.import_devices(b, data, overwrite=True) == (0, 2, 0)
    assert b.get("S2")["notes"] is None and len(b.markers()) == 1


def test_import_rejects_other_files(tmp_path):
    p = tmp_path / "x.json"
    p.write_text('{"devices": []}')
    try:
        transfer.read(str(p))
        raise AssertionError
    except transfer.ImportError_:
        pass


def test_import_ignores_wrong_types(tmp_path):
    db = Database(str(tmp_path / "a.sqlite3"))
    data = {
        "format": transfer.FORMAT,
        "markers": "x",
        "devices": [
            {
                "serial": "S1",
                "report": [1, 2],
                "manual": "ok",
                "first_seen": "yesterday",
                "notes": 5,
                "markers": "Broken",
            },
            {"serial": "S2", "markers": ["Ok", 3, ""], "labdoo_id": "000000001"},
            {"serial": "  "},
            "S3",
        ],
    }
    assert transfer.import_devices(db, data, overwrite=False) == (2, 0, 2)
    d = db.get("S1")
    assert d["report"] == {} and d["manual"] in (None, {}) and d["notes"] is None and d["markers"] == []
    assert isinstance(d["first_seen"], (int, float))
    assert [m["name"] for m in db.markers()] == ["Ok"] and db.get("S2")["labdoo_id"] == "000000001"
    from labdoo_rtk.server import present

    present.summary(d, False)  # shows without errors


def test_import_odd_values(tmp_path):
    db = Database(str(tmp_path / "a.sqlite3"))
    data = {
        "format": transfer.FORMAT,
        "markers": [{"name": "Bad", "color": "red; x"}],
        "devices": [{"serial": " S9 ", "markers": ["Bad", "bad", "Bad"]}, {"serial": "S9"}],
    }
    assert transfer.import_devices(db, data, overwrite=False) == (1, 0, 1)
    assert db.get("S9") and transfer.existing(db, data) == ["S9"]
    (marker,) = db.markers()
    assert marker["color"] == "#c9ced6" and db.get("S9")["markers"] == [marker["id"]]
