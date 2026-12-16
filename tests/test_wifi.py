import logging

from labdoo_rtk.client import wifi


class Cfg:
    wifi_ssid = "Labdoo WLAN"
    wifi_psk = "secret123"


SERVICES = (
    "    FRITZ!Box 7590 XY    wifi_0011223344aa_46524954_managed_psk\n"
    "    Labdoo WLAN          wifi_0011223344aa_4c6162646f6f20574c414e_managed_psk\n"
    "*AR Wired                ethernet_525400123456_cable\n"
)


def fake_connman(state="ready", error=None, services=SERVICES):
    calls = []
    connected = [False]

    def run(cmd, timeout=30, **kw):
        calls.append(cmd)
        c = " ".join(cmd)
        if c == "connmanctl state":
            return 0, "  State = idle\n", ""
        if c == "connmanctl technologies":
            return 0, "/net/connman/technology/wifi\n  Name = WiFi\n  Type = wifi\n  Powered = True\n", ""
        if c == "connmanctl scan wifi":
            return 0, "Scan completed for wifi\n", ""
        if c == "connmanctl services":
            return 0, services, ""
        if c.startswith("connmanctl services wifi_"):
            st = state if connected[0] else "idle"
            out = f"  State = {st}\n"
            if error:
                out += f"  Error = {error}\n"
            if st == "ready":
                out += "  IPv4 = [ Method=dhcp, Address=10.77.0.123, Netmask=255.255.255.0 ]\n"
            return 0, out, ""
        if c.startswith("connmanctl connect"):
            connected[0] = True
            return 0, "Connected wifi_...\n", ""
        return 0, "", ""

    return run, calls


def _setup(monkeypatch, tmp_path, run):
    monkeypatch.setattr(wifi, "IS_LINUX", True)
    monkeypatch.setattr(wifi, "_first_run", False)
    monkeypatch.setattr(wifi, "run", run)
    monkeypatch.setattr(wifi, "which", lambda n: "/usr/bin/" + n)
    monkeypatch.setattr(wifi, "wireless_interfaces", lambda: ["wlan0"])
    monkeypatch.setattr(wifi, "interface_info", lambda i: {"driver": "iwlwifi", "mac": "00:11:22:33:44:aa"})
    monkeypatch.setattr(
        wifi,
        "read_file",
        lambda p, d=None: (
            "00:11:22:33:44:aa"
            if p.endswith("/address")
            else (open(p).read().strip() if p.startswith(str(tmp_path)) and __import__("os").path.exists(p) else d)
        ),
    )
    monkeypatch.setattr(wifi, "rfkill_state", lambda: {"soft": False, "hard": False})
    monkeypatch.setattr(wifi, "current_ssid", lambda i: None)
    monkeypatch.setattr(wifi, "ipv4_address", lambda i: None)
    monkeypatch.setattr(wifi, "CONNMAN_CONFIG", str(tmp_path / "labdoo-rtk.config"))
    clock = [0.0]
    monkeypatch.setattr(wifi.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(wifi.time, "monotonic", lambda: clock[0])


def test_connects_through_connman(monkeypatch, tmp_path):
    run, calls = fake_connman()
    _setup(monkeypatch, tmp_path, run)
    assert wifi.ensure_connected(Cfg) == "wlan0"
    assert ["connmanctl", "connect", "wifi_0011223344aa_4c6162646f6f20574c414e_managed_psk"] in calls
    assert not any("wpa_supplicant" in " ".join(c) for c in calls)
    conf = (tmp_path / "labdoo-rtk.config").read_text()
    assert "SSID=" + b"Labdoo WLAN".hex() in conf and "Passphrase=secret123" in conf


def test_wrong_password_is_reported(monkeypatch, tmp_path, caplog):
    run, _ = fake_connman(state="failure", error="invalid-key")
    _setup(monkeypatch, tmp_path, run)
    with caplog.at_level(logging.INFO):
        assert wifi.ensure_connected(Cfg) is None
    assert "wrong Wi-Fi password" in caplog.text


def test_wrong_password_with_idle_state(monkeypatch, tmp_path, caplog):
    # what connman really reports: state stays idle, Error = invalid-key
    run, calls = fake_connman(state="idle", error="invalid-key")
    _setup(monkeypatch, tmp_path, run)
    with caplog.at_level(logging.INFO):
        assert wifi.ensure_connected(Cfg) is None
    assert "wrong Wi-Fi password" in caplog.text
    # fails right away instead of waiting for the timeout
    assert sum(1 for c in calls if c[:2] == ["connmanctl", "services"] and len(c) == 3) <= 2


def test_network_not_in_range(monkeypatch, tmp_path, caplog):
    run, _ = fake_connman(services="    Other Net   wifi_0011223344aa_4f_managed_psk\n")
    _setup(monkeypatch, tmp_path, run)
    with caplog.at_level(logging.INFO):
        assert wifi.ensure_connected(Cfg) is None
    assert "'Other Net'" in caplog.text and "not in range" in caplog.text


def test_hard_block(monkeypatch, tmp_path, caplog):
    run, _ = fake_connman()
    _setup(monkeypatch, tmp_path, run)
    monkeypatch.setattr(wifi, "rfkill_state", lambda: {"soft": False, "hard": True})
    with caplog.at_level(logging.INFO):
        assert wifi.ensure_connected(Cfg) is None
    assert "switched off by hardware" in caplog.text


def test_no_ssid_does_nothing(monkeypatch, tmp_path):
    run, calls = fake_connman()
    _setup(monkeypatch, tmp_path, run)

    class NoWifi(Cfg):
        wifi_ssid = ""

    assert wifi.ensure_connected(NoWifi) is None and calls == []


def test_services_parsing(monkeypatch):
    monkeypatch.setattr(wifi, "run", lambda *a, **k: (0, SERVICES, ""))
    s = wifi.connman_wifi_services()
    assert s["Labdoo WLAN"].startswith("wifi_") and "FRITZ!Box 7590 XY" in s and "Wired" not in s


def test_broadcom_wl_loaded_when_no_interface(monkeypatch, tmp_path, caplog):
    run, calls = fake_connman()
    _setup(monkeypatch, tmp_path, run)
    ifaces = []

    def fake_run(cmd, timeout=30, **kw):
        if cmd[:2] == ["lspci", "-nn"]:
            return (
                0,
                "02:00.0 Network controller [0280]: Broadcom Inc. and subsidiaries BCM43142 802.11b/g/n [14e4:4365] (rev 01)\n",
                "",
            )
        if cmd == ["modprobe", "wl"]:
            ifaces.append("wlan0")
            return 0, "", ""
        return run(cmd, timeout, **kw)

    monkeypatch.setattr(wifi, "run", fake_run)
    monkeypatch.setattr(wifi, "wireless_interfaces", lambda: list(ifaces))
    with caplog.at_level(logging.INFO):
        assert wifi.ensure_connected(Cfg) == "wlan0"
    assert "loading the wl driver" in caplog.text


def test_secure_boot_hint(monkeypatch, tmp_path, caplog):
    run, _ = fake_connman()
    _setup(monkeypatch, tmp_path, run)

    def fake_run(cmd, timeout=30, **kw):
        if cmd[:2] == ["lspci", "-nn"]:
            return 0, "02:00.0 Network controller [0280]: Broadcom Inc. BCM43142 [14e4:4365]\n", ""
        if cmd == ["modprobe", "wl"]:
            return 1, "", "modprobe: ERROR: could not insert 'wl': Key was rejected by service\n"
        return 0, "", ""

    monkeypatch.setattr(wifi, "run", fake_run)
    monkeypatch.setattr(wifi, "wireless_interfaces", list)
    with caplog.at_level(logging.INFO):
        assert wifi.ensure_connected(Cfg) is None
    assert "Secure Boot blocks the wl driver" in caplog.text


def test_wl_built_on_the_laptop_when_missing(monkeypatch, tmp_path, caplog):
    run, _ = fake_connman()
    _setup(monkeypatch, tmp_path, run)
    ifaces, built = [], []

    def fake_run(cmd, timeout=30, **kw):
        if cmd[:2] == ["lspci", "-nn"]:
            return 0, "02:00.0 Network controller [0280]: Broadcom Inc. BCM43142 [14e4:4365]\n", ""
        if cmd == ["modprobe", "wl"]:
            if not built:
                return 1, "", "modprobe: FATAL: Module wl not found in directory /lib/modules/6.5.0\n"
            ifaces.append("wlan0")
            return 0, "", ""
        if cmd[:2] == ["dkms", "install"]:
            built.append(cmd)
            return 0, "", ""
        return run(cmd, timeout, **kw)

    monkeypatch.setattr(wifi, "run", fake_run)
    monkeypatch.setattr(wifi, "which", lambda n: "/usr/sbin/" + n)
    monkeypatch.setattr(wifi.glob, "glob", lambda p: ["/usr/src/broadcom-sta-6.30.223.271"] if "broadcom" in p else [])
    monkeypatch.setattr(wifi, "wireless_interfaces", lambda: list(ifaces))
    with caplog.at_level(logging.INFO):
        assert wifi.try_load_driver() == ["wlan0"]
    assert built and built[0][2] == "broadcom-sta/6.30.223.271"


def test_passphrase_survives_connman_key_file(tmp_path, monkeypatch):
    """Spaces at the ends and backslashes reach connman unchanged."""
    path = tmp_path / "labdoo-rtk.config"
    monkeypatch.setattr(wifi, "CONNMAN_CONFIG", str(path))
    monkeypatch.setattr(wifi.time, "sleep", lambda s: None)
    wifi.write_connman_config("Net", " pa\\ss word ")
    line = [x for x in path.read_text().splitlines() if x.startswith("Passphrase=")][0]
    assert line == "Passphrase=\\spa\\\\ss\\sword\\s"
    try:
        from gi.repository import GLib  # how connman reads it
    except ImportError:
        return
    kf = GLib.KeyFile()
    kf.load_from_file(str(path), GLib.KeyFileFlags.NONE)
    assert kf.get_string("service_labdoo", "Passphrase") == " pa\\ss word "
