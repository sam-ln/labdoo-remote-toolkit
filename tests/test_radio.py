from labdoo_rtk.client.collectors import radio
from labdoo_rtk.server import present


def _sysfs(tmp_path, driver=None):
    dev = tmp_path / "usb" / "1-1.4"
    intf = tmp_path / "usb" / "1-1.4:1.0"
    intf.mkdir(parents=True)
    dev.mkdir(exist_ok=True)
    (dev / "idVendor").write_text("0cf3\n")
    (dev / "idProduct").write_text("3004\n")
    for k, v in (("bInterfaceClass", "e0"), ("bInterfaceSubClass", "01"), ("bInterfaceProtocol", "01")):
        (intf / k).write_text(v + "\n")
    if driver:
        (tmp_path / driver).mkdir()
        (intf / "driver").symlink_to(tmp_path / driver)
    return str(tmp_path / "usb")


def test_bluetooth_hardware_without_adapter(monkeypatch, tmp_path):
    usb = _sysfs(tmp_path, "ath3k")
    real_glob = radio.glob.glob
    calls = []

    def fake_glob(p):
        if p.startswith("/sys/bus/usb/devices/"):
            return real_glob(usb + "/*:*")
        return []

    def fake_run(cmd, timeout=30, **kw):
        calls.append(cmd)
        if cmd == ["dmesg"]:
            return (
                0,
                "[ 5.1] ath3k 1-1.4:1.0: Direct firmware load for ar3k/AthrBT_0x31010000.dfu failed with error -2\n",
                "",
            )
        return 0, "", ""

    monkeypatch.setattr(radio, "IS_LINUX", True)
    monkeypatch.setattr(radio.glob, "glob", fake_glob)
    monkeypatch.setattr(radio, "run", fake_run)
    monkeypatch.setattr(radio, "which", lambda n: "/usr/sbin/" + n)
    monkeypatch.setattr(radio.time, "sleep", lambda s: None)
    t = [0]

    def mono():
        t[0] += 5
        return t[0]

    monkeypatch.setattr(radio.time, "monotonic", mono)
    bt = radio.check_bluetooth(1)
    assert ["rfkill", "unblock", "bluetooth"] in calls
    assert bt["usb_devices"] == ["0cf3:3004 (ath3k)"]
    assert "firmware" in bt["kernel_errors"][0]
    assert bt["detail"] == "hardware found, driver or firmware missing"

    test = present._bluetooth_test({"report": {"bluetooth": bt}}, False)
    assert test["state"] == present.FAIL


def test_no_bluetooth_hardware_does_not_count():
    bt = {
        "adapter_present": False,
        "adapters": [],
        "working": False,
        "usb_devices": [],
        "kernel_errors": [],
        "hard_blocked": False,
        "detail": "no bluetooth adapter",
    }
    assert present._bluetooth_test({"report": {"bluetooth": bt}}, False)["state"] == present.NA
