import os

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
    assert system.compose_model("LENOVO", "20HRS0XX00", "ThinkPad X1 Carbon 5th") == "Lenovo ThinkPad X1 Carbon 5th (20HRS0XX00)"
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
    assert b["reported_defect"] is True
    assert b["runtime_basis"].startswith("assumed")


def test_battery_absent(tmp_path):
    d = str(tmp_path / "BAT0")
    _write(d, type="Battery", present=0)
    b = battery.read_battery(d)
    assert b["present"] is False


def test_ventoy_stick_is_boot_disk(monkeypatch):
    from labdoo_rtk.client.collectors import storage

    devices = [
        {"name": "sda", "kname": "sda", "type": "disk", "tran": "sata", "children": [
            {"name": "sda1", "kname": "sda1", "type": "part", "label": "Windows"}]},
        {"name": "sdb", "kname": "sdb", "type": "disk", "tran": "usb", "children": [
            {"name": "sdb1", "kname": "sdb1", "type": "part", "fstype": "exfat", "label": "Ventoy"},
            {"name": "sdb2", "kname": "sdb2", "type": "part", "fstype": "vfat", "label": "VTOYEFI"}]},
    ]
    monkeypatch.setattr(storage, "_mount_sources", lambda: {})
    assert storage.boot_disks(devices) == {"sdb"}
