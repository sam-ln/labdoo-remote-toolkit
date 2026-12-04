import copy
import io
import json
import os
import struct
import subprocess
import sys

from labdoo_rtk import __version__
from labdoo_rtk.server import firefox
from labdoo_rtk.server.db import Database

from sample_report import SAMPLE

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db(tmp_path, report=None):
    db = Database(str(tmp_path / "devices.sqlite3"))
    db.touch("PF0ABCDE", "labtix", "10.0.0.5")
    db.update_report("PF0ABCDE", copy.deepcopy(report or SAMPLE), replace=True)
    return db


def test_form_values():
    dev = {"serial": "PF0ABCDE", "report": copy.deepcopy(SAMPLE)}
    v = firefox.form_values(dev)
    assert v == {
        "model": "Lenovo ThinkPad X1 Carbon 5th (20HRS0XX00)",
        "serial": "PF0ABCDE",
        "device_type": "laptop",
        "cpu_mhz": "3100",
        "cores": "2",
        "ram_mb": "8192",
        "hdd_gb": "256",
        "battery_minutes": "324",
        "volts": "16.2",
        "amp_hours": "3510",
        "os": "",
        "technical_note": "",
    }


def test_form_values_wiped_desktop_no_battery():
    r = copy.deepcopy(SAMPLE)
    r["shred"] = {"ok": True, "finished_at": "2026-01-01 10:00"}
    r["battery"] = {"installed": False, "batteries": []}
    r["system"]["chassis_type"] = "3"
    v = firefox.form_values({"serial": "X", "report": r})
    assert v["os"] == "none" and v["technical_note"] == firefox.WIPED_NOTE
    assert v["device_type"] == "desktop"
    assert v["battery_minutes"] == v["volts"] == v["amp_hours"] == ""

    r["shred"]["ok"] = False
    v = firefox.form_values({"serial": "X", "report": r})
    assert v["os"] == "" and v["technical_note"] == ""


def test_empty_report():
    v = firefox.form_values({"serial": "X", "report": {}})
    assert v["serial"] == "X" and v["device_type"] == "laptop"
    assert all(v[k] == "" for k in v if k not in ("serial", "device_type"))


def test_host_protocol(tmp_path):
    db = _db(tmp_path)
    db.update_report("PF0ABCDE", {"shred": {"ok": True}})
    out = io.BytesIO()
    inp = io.BytesIO()
    for m in ({"cmd": "ping"}, {"cmd": "list"}, {"cmd": "nope"}):
        data = json.dumps(m).encode()
        inp.write(struct.pack("=I", len(data)) + data)
    inp.seek(0)
    firefox.serve(inp, out, db.path)
    out.seek(0)
    answers = [firefox.read_message(out) for _ in range(3)]
    assert answers[0] == {"ok": True, "version": __version__}
    devs = answers[1]["devices"]
    assert len(devs) == 1 and devs[0]["serial"] == "PF0ABCDE" and devs[0]["wiped"] is True
    assert devs[0]["fields"]["os"] == "none"
    assert answers[2]["ok"] is False
    assert firefox.handle({"cmd": "list"}, str(tmp_path / "missing.sqlite3"))["ok"] is False


def test_fill_request(tmp_path):
    db = _db(tmp_path)
    assert firefox.handle({"cmd": "take_fill"}, db.path) == {"ok": True, "device": None}
    firefox.request_fill(db.path, "PF0ABCDE")
    r = firefox.handle({"cmd": "take_fill"}, db.path)
    assert r["ok"] and r["device"]["serial"] == "PF0ABCDE" and r["device"]["fields"]
    # handed over once only
    assert firefox.handle({"cmd": "take_fill"}, db.path)["device"] is None
    # too old
    firefox.request_fill(db.path, "PF0ABCDE", now=0)
    assert firefox.take_fill_request(db.path, now=firefox.FILL_REQUEST_MAX_AGE + 1) is None


def test_host_subprocess_reads_while_server_has_db_open(tmp_path):
    db = _db(tmp_path)  # connection stays open, like the running server
    settings = tmp_path / "native-host.json"
    settings.write_text(json.dumps({"database": db.path}))
    env = dict(os.environ, LABDOO_RTK_HOST_SETTINGS=str(settings), PYTHONPATH=os.path.join(ROOT, "src"))
    data = json.dumps({"cmd": "list"}).encode()
    p = subprocess.run(
        [sys.executable, "-m", "labdoo_rtk.server.firefox", "manifest.json", firefox.EXTENSION_ID],
        input=struct.pack("=I", len(data)) + data,
        capture_output=True,
        env=env,
        timeout=60,
    )
    assert p.returncode == 0, p.stderr
    msg = firefox.read_message(io.BytesIO(p.stdout))
    assert msg["ok"] and msg["devices"][0]["serial"] == "PF0ABCDE"


def test_register_from_source(tmp_path, monkeypatch):
    if sys.platform == "win32":
        return
    monkeypatch.setenv("HOME", str(tmp_path))
    folder = tmp_path / "data" / "firefox"
    path = firefox.register(str(tmp_path / "devices.sqlite3"), folder=str(folder))
    assert path == os.path.join(firefox.manifest_dir(), "labdoo_rtk.json")
    assert path.startswith(str(tmp_path))
    manifest = json.loads(open(path).read())
    assert manifest["name"] == firefox.HOST_NAME
    assert manifest["allowed_extensions"] == [firefox.EXTENSION_ID]
    assert os.access(manifest["path"], os.X_OK)
    settings = json.loads((folder / firefox.SETTINGS_NAME).read_text())
    assert settings["database"] == str(tmp_path / "devices.sqlite3")


def test_extension_manifest_matches():
    with open(os.path.join(ROOT, "extension", "manifest.json"), encoding="utf-8") as f:
        m = json.load(f)
    assert m["version"] == __version__
    assert m["browser_specific_settings"]["gecko"]["id"] == firefox.EXTENSION_ID
    with open(os.path.join(ROOT, "extension", "popup.js"), encoding="utf-8") as f:
        assert f'const HOST = "{firefox.HOST_NAME}"' in f.read()


def test_register_copies_bundled_host(tmp_path, monkeypatch):
    if sys.platform == "win32":
        return
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / firefox.HOST_EXE).write_bytes(b"host")
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    path = firefox.register(str(tmp_path / "devices.sqlite3"), folder=str(tmp_path / "ff"))
    host = json.loads(open(path).read())["path"]
    assert host == str(tmp_path / "ff" / f"{firefox.HOST_EXE}-{__version__}")
    assert open(host, "rb").read() == b"host" and os.access(host, os.X_OK)


def test_defect_battery_gives_zero():
    r = copy.deepcopy(SAMPLE)
    b = r["battery"]["batteries"][0]
    b["full_wh"] = 4.2  # strong sign: very low capacity
    v = firefox.form_values({"serial": "X", "report": r})
    assert v["battery_minutes"] == "0" and v["amp_hours"] == "0"
    assert v["volts"] == "16.2"  # voltage stays

    r = copy.deepcopy(SAMPLE)
    r["battery"]["batteries"][0].update(reported_defect=True, defect_reasons=["health below 30 %"])
    v = firefox.form_values({"serial": "X", "report": r})
    assert v["battery_minutes"] == "0" and v["amp_hours"] == "0"


def test_volts_is_the_higher_battery_voltage():
    from labdoo_rtk.server import present

    def report(design, now, highest=None):
        return {"battery": {"batteries": [{"present": True, "voltage_design_v": design, "voltage_now_v": now, "voltage_max_v": highest}]}}

    assert present.labdoo_volts(report(14.4, 12.1, 16.6)) == 16.6  # measured while charging
    assert present.labdoo_volts(report(14.4, 12.1, 13.0)) == 14.4  # design is higher
    assert present.labdoo_volts(report(None, 11.9)) == 11.9  # older client: current voltage
    assert present.labdoo_volts({"battery": {"batteries": []}}) is None
    assert firefox.form_values({"serial": "X", "report": report(14.4, 12.1, 16.6)})["volts"] == "16.6"

    # both shown, the higher one highlighted
    rows = {k: (v, bold) for k, v, bold in present._battery_test({"report": report(14.4, 12.1, 16.6)}, True)["details"]}
    assert rows["Design voltage"] == ("14.4 V", False) and rows["Highest measured voltage"] == ("16.6 V", True)


def test_personal_notes_stay_local(tmp_path):
    db = _db(tmp_path)
    db.set_notes("PF0ABCDE", "SECRET-NOTE: keyboard sticky")
    assert db.get("PF0ABCDE")["notes"] == "SECRET-NOTE: keyboard sticky"
    assert "SECRET-NOTE" not in json.dumps(firefox.handle({"cmd": "list"}, db.path))
    firefox.request_fill(db.path, "PF0ABCDE")
    assert "SECRET-NOTE" not in json.dumps(firefox.handle({"cmd": "take_fill"}, db.path))
