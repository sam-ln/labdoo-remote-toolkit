import os

import pytest

from labdoo_rtk.client.collectors import battery, keyboard, system
from labdoo_rtk.client.util import clean_dmi


def test_keyboard_hp_germany():
    r = keyboard.guess("HP", "HP EliteBook 840 G5", "3JX66EA#ABD")
    assert r["layout"] == "QWERTZ"
    assert r["country"] == "Germany"


def test_keyboard_hp_us():
    assert keyboard.guess("Hewlett-Packard", "HP ProBook", "X1Y23UT#ABA")["layout"] == "QWERTY"


def test_keyboard_lenovo_mtm():
    r = keyboard.guess("LENOVO", "20L5000UGE", "LENOVO_MT_20L5_BU_Think_FM_ThinkPad T480")
    assert r["layout"] == "QWERTZ"


def test_keyboard_unknown():
    assert keyboard.guess("Dell Inc.", "Latitude E7470", None)["layout"] == "unknown"


def test_clean_dmi():
    assert clean_dmi("To Be Filled By O.E.M.") is None
    assert clean_dmi("  0000000000 ") is None
    assert clean_dmi("PF0ABCDE\n") == "PF0ABCDE"


def test_compose_model():
    assert (
        system.compose_model("LENOVO", "20HRS0XX00", "ThinkPad X1 Carbon 5th")
        == "Lenovo ThinkPad X1 Carbon 5th (20HRS0XX00)"
    )
    assert system.compose_model("Acer", "Aspire V5-571", "V1.12") == "Acer Aspire V5-571"
    assert system.compose_model("Hewlett-Packard", "HP EliteBook 8470p", "A1029D1102") == "HP EliteBook 8470p"


def _write(d, **files):
    os.makedirs(d, exist_ok=True)
    for k, v in files.items():
        with open(os.path.join(d, k), "w") as f:
            f.write(str(v))


def test_battery_charge_units(tmp_path):
    d = str(tmp_path / "BAT0")
    _write(
        d,
        type="Battery",
        present=1,
        status="Discharging",
        charge_full=3510000,
        charge_full_design=3690000,
        charge_now=3000000,
        voltage_now=11800000,
        voltage_min_design=11100000,
        current_now=900000,
        capacity=85,
    )
    b = battery.read_battery(d, 10)
    assert b["full_mah"] == 3510
    assert b["design_mah"] == 3690
    assert b["voltage_now_v"] == 11.8
    assert b["reported_defect"] is False
    # 3.51 Ah * 11.1 V = 38.96 Wh / (0.9 A * 11.8 V = 10.62 W) = 3.7 h
    assert b["runtime_estimate_h"] == 3.7
    assert b["runtime_basis"].startswith("measured")


def test_battery_energy_units_and_defect(tmp_path):
    d = str(tmp_path / "BAT1")
    _write(
        d,
        type="Battery",
        present=1,
        status="Charging",
        energy_full=5000000,
        energy_full_design=48000000,
        energy_now=4000000,
        voltage_now=12000000,
        voltage_min_design=11400000,
        capacity=80,
    )
    b = battery.read_battery(d, 10)
    assert b["design_mah"] == 4211
    assert b["full_mah"] == 439
    assert b["reported_defect"] is False  # the capacity is judged on the server
    from labdoo_rtk.common import batteryeval

    assert batteryeval.evaluate(b)[0] == "defect"
    assert b["runtime_basis"].startswith("assumed")


def test_battery_absent(tmp_path):
    d = str(tmp_path / "BAT0")
    _write(d, type="Battery", present=0)
    b = battery.read_battery(d)
    assert b["present"] is False


def test_ventoy_stick_is_boot_disk(monkeypatch):
    from labdoo_rtk.client.collectors import storage

    devices = [
        {
            "name": "sda",
            "kname": "sda",
            "type": "disk",
            "tran": "sata",
            "children": [{"name": "sda1", "kname": "sda1", "type": "part", "label": "Windows"}],
        },
        {
            "name": "sdb",
            "kname": "sdb",
            "type": "disk",
            "tran": "usb",
            "children": [
                {"name": "sdb1", "kname": "sdb1", "type": "part", "fstype": "exfat", "label": "Ventoy"},
                {"name": "sdb2", "kname": "sdb2", "type": "part", "fstype": "vfat", "label": "VTOYEFI"},
            ],
        },
    ]
    monkeypatch.setattr(storage, "_mount_sources", lambda: {})
    assert storage.boot_disks(devices) == {"sdb"}


def _fake_smartctl(responses, calls):
    """run() stand-in: answers smartctl calls by their arguments."""
    import json as _json

    def run(cmd, timeout=None, **kw):
        calls.append(cmd)
        for key, (rc, data) in responses.items():
            if key in cmd:
                return rc, _json.dumps(data), ""
        return 0, _json.dumps({}), ""

    return run


def test_smart_wear_and_error_log(monkeypatch):
    from labdoo_rtk.client.collectors import storage

    data = {
        "smart_status": {"passed": True},
        "power_on_time": {"hours": 5000},
        "ata_smart_attributes": {
            "table": [
                {"id": 5, "name": "Reallocated_Sector_Ct", "value": 100, "raw": {"value": 0}},
                {"id": 10, "name": "Spin_Retry_Count", "value": 100, "raw": {"value": 2}},
                {"id": 177, "name": "Wear_Leveling_Count", "value": 5, "raw": {"value": 3000}},
            ]
        },
        "ata_smart_error_log": {"summary": {"count": 14}},
        "ata_device_statistics": {
            "pages": [
                {"number": 7, "table": [{"offset": 8, "name": "Percentage Used Endurance Indicator", "value": 95}]}
            ]
        },
    }
    calls = []
    monkeypatch.setattr(storage, "run", _fake_smartctl({"-H": (0, data)}, calls))
    s = storage.smart("/dev/sda", False)
    assert "-l" in calls[0] and "devstat" in calls[0]
    assert s["error_log_count"] == 14 and s["percentage_used"] == 95 and s["spin_retries"] == 2
    assert s["verdict"] == "WARNING" and "wear 95 %" in s["warnings"]


def test_selftest_start_and_wait(monkeypatch):
    from labdoo_rtk.client.collectors import storage

    progress = {"n": 0}
    calls = []

    def run(cmd, timeout=None, **kw):
        import json as _json

        calls.append(cmd)
        if "-t" in cmd:
            return 0, _json.dumps({}), ""
        progress["n"] += 1
        if progress["n"] == 1:  # still running, 30 % left
            return (
                0,
                _json.dumps({"ata_smart_data": {"self_test": {"status": {"value": 243, "remaining_percent": 30}}}}),
                "",
            )
        log = {
            "ata_smart_self_test_log": {
                "standard": {
                    "table": [
                        {
                            "type": {"value": 1},
                            "status": {"value": 0x73, "string": "Completed: read failure", "passed": False},
                            "lifetime_hours": 5001,
                            "lba": 123456,
                        }
                    ]
                }
            }
        }
        return 4, _json.dumps(log), ""

    monkeypatch.setattr(storage, "run", run)
    disks = [
        {
            "name": "sda",
            "path": "/dev/sda",
            "serial": "S1",
            "is_boot_device": False,
            "smart": {"available": True, "power_on_hours": 5000},
        },
        {"name": "sdb", "path": "/dev/sdb", "is_boot_device": True, "smart": {"available": True}},
    ]
    targets = storage.selftest_targets({"disks": disks})
    assert [d["name"] for d in targets] == ["sda"]
    running = storage.start_selftests(targets)
    assert calls[0][-3:] == ["-t", "short", "/dev/sda"]
    seen = []
    res = storage.wait_selftests(running, seen.append, sleep=lambda s: None)
    assert seen == [70]
    assert res == [
        {
            "disk": "sda",
            "serial": "S1",
            "result": "failed",
            "text": "Completed: read failure",
            "first_error_lba": 123456,
        }
    ]
    # a result from an earlier test is not taken for this one
    assert (
        storage._selftest_result(
            {"ata_smart_self_test_log": {"standard": {"table": [{"status": {"value": 0}, "lifetime_hours": 10}]}}}, 5000
        )
        is None
    )


def test_selftest_unsupported(monkeypatch):
    import json as _json

    from labdoo_rtk.client.collectors import storage

    monkeypatch.setattr(
        storage,
        "run",
        lambda cmd, **k: (4, _json.dumps({"smartctl": {"messages": [{"string": "Self-test not supported"}]}}), ""),
    )
    running = storage.start_selftests([{"name": "nvme0n1", "path": "/dev/nvme0n1", "smart": {}}])
    assert storage.wait_selftests(running, sleep=lambda s: None) == [
        {"disk": "nvme0n1", "result": "unsupported", "text": "Self-test not supported"}
    ]


def test_kernel_io_errors(monkeypatch):
    from labdoo_rtk.client import shred

    log = "\n".join(
        [
            "[  100.000000] blk_update_request: I/O error, dev sda, sector 1234 op 0x1:(WRITE)",
            "[  250.100000] blk_update_request: I/O error, dev sda, sector 99 op 0x1:(WRITE)",
            "[  251.000000] sd 0:0:0:0: [sda] tag#3 Sense Key : Medium Error [current]",
            "[  252.000000] I/O error, dev sdaa, sector 5",
            "[  253.000000] usb 1-1: new high-speed USB device",
        ]
    )
    monkeypatch.setattr(shred, "run", lambda *a, **k: (0, log, ""))
    lines = shred.kernel_io_errors("sda", 200.0)
    assert len(lines) == 2 and "sector 99" in lines[0]
    assert shred.kernel_io_errors("sda", None) == []


def test_wipe_speed_errors_and_smart_after(monkeypatch):
    from labdoo_rtk.client import shred

    clock = iter([1000.0, 1100.0])
    monkeypatch.setattr(shred.time, "monotonic", lambda: next(clock, 1100.0))
    monkeypatch.setattr(shred, "_release", lambda disk, say: None)
    monkeypatch.setattr(shred, "run", lambda *a, **k: (0, "", ""))
    monkeypatch.setattr(shred, "uptime", lambda: 50.0)
    monkeypatch.setattr(shred, "kernel_io_errors", lambda name, since: [])
    monkeypatch.setattr(shred.storage, "smart", lambda path, nvme: {"available": True, "passed": True, "verdict": "OK"})

    def overwrite(disk, o, say, progress, stop=None, **kw):
        say("shred: /dev/sda: error writing at offset 4096: Input/output error")
        return 0, "overwrite 3x random"

    monkeypatch.setattr(shred, "overwrite", overwrite)
    disk = {"name": "sda", "path": "/dev/sda", "type": "HDD", "size": "500 GB", "size_bytes": 500 * 10**9}
    res = shred.wipe_disk(disk, shred.options(), lambda s: None)
    assert res["ok"] and res["mb_per_s"] == 15000.0  # 3 x 500 GB in 100 s
    assert res["io_errors"] == 1 and res["smart_after"]["verdict"] == "OK"


def test_checks_skip_tests_when_tested_before(monkeypatch):
    from labdoo_rtk.client import checks
    from labdoo_rtk.client.collectors import storage

    monkeypatch.setattr(storage, "collect", lambda *a: {"disks": []})
    started = []
    monkeypatch.setattr(storage, "start_selftests", lambda *a: started.append(1) or [])
    monkeypatch.setattr(checks.radio, "check_wifi", lambda *a: started.append("wifi"))
    cfg = type(
        "C",
        (),
        {
            "assumed_load_watts": 10,
            "shred_exclude_usb": True,
            "stress_seconds": 60,
            "critical_temp_c": 80,
            "bluetooth_scan_seconds": 1,
        },
    )()
    report, stages = {}, []
    checks.run_all(cfg, ("S", "dmi"), None, lambda s, d="": stages.append((s, d)), report.update, tests=False)
    assert not started and "stress" not in report and "checks_done" not in report
    assert stages[-1] == ("done", "information read, no tests")


def test_manufacture_year_imports():
    """Regression: a wrong relative import made the check fail on the laptop."""
    from labdoo_rtk.client.collectors import system

    r = system.manufacture_year("2017-03-01", None, "Intel(R) Core(TM) i5-7200U CPU @ 2.50GHz")
    assert r["estimate"] and r["sources"]["bios_date"] == 2017


def test_log_lines():
    from labdoo_rtk.client import main

    assert main._stage_line("collecting", "drives and SMART") == "drives and SMART"
    assert main._stage_line("stress_test", "0/60s") == "stress test: 0/60s"
    assert main._stage_line("done", "") == "done"
    assert main._summary("system", {"model": None}) == "model      unknown"
    assert main._summary("wifi", {"working": True, "detail": "wlan0"}) == "Wi-Fi      works (wlan0)"
    disks = {"disks": [{"name": "sda", "size": "128 GB", "type": "SSD", "is_boot_device": False, "smart": {}}]}
    assert main._summary("storage", disks) == "drives     sda 128 GB SSD"
    import logging

    rec = logging.LogRecord("x", logging.WARNING, "", 0, "no token", None, None)
    assert main.LogFormatter(color=False).format(rec).endswith("  ! no token")


def test_checks_stop_from_the_server(monkeypatch):
    import threading

    from labdoo_rtk.client import checks
    from labdoo_rtk.client.collectors import storage

    stop = threading.Event()
    monkeypatch.setattr(storage, "collect", lambda *a: {"disks": []})
    running = [{"path": "/dev/sda", "device_type": None}]
    monkeypatch.setattr(storage, "start_selftests", lambda *a: running)
    calls = []
    monkeypatch.setattr(storage, "_smartctl", lambda args, path, dtype=None: calls.append(args) or (0, {}, ""))
    monkeypatch.setattr(checks.radio, "check_wifi", lambda *a: stop.set() or {"working": True})
    cfg = type(
        "C",
        (),
        {
            "assumed_load_watts": 10,
            "shred_exclude_usb": True,
            "stress_seconds": 60,
            "critical_temp_c": 80,
            "bluetooth_scan_seconds": 1,
        },
    )()
    report, stages = {}, []
    checks.run_all(cfg, ("S", "dmi"), None, lambda s, d="": stages.append((s, d)), report.update, stop=stop)
    assert "checks_done" not in report and "stress" not in report
    assert stages[-1] == ("done", "tests stopped")
    assert ["-X"] in calls and running[0]["result"] == "aborted"


def test_wait_selftests_and_stress_stop():
    import threading

    from labdoo_rtk.client.collectors import storage, stress

    stop = threading.Event()
    stop.set()
    running = [{"path": "/dev/sda", "device_type": None}]
    storage.wait_selftests(running, sleep=lambda s: pytest.fail("waited"), stop=stop)
    r = stress.run_stress(seconds=60, stop=stop)
    assert r.get("aborted") == "stopped"
