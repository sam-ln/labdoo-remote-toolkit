from labdoo_rtk.client import wifi


class Cfg:
    wifi_ssid = "Labdoo"
    wifi_psk = "secret123"
    wifi_interface = ""


def _setup(monkeypatch, manager, calls):
    monkeypatch.setattr(wifi, "IS_LINUX", True)
    monkeypatch.setattr(wifi, "rfkill_unblock", lambda: None)
    monkeypatch.setattr(wifi, "wireless_interfaces", lambda: ["wlan0"])
    monkeypatch.setattr(wifi, "current_ssid", lambda i: None)
    monkeypatch.setattr(wifi, "has_ipv4", lambda i: False)
    monkeypatch.setattr(wifi, "network_manager", lambda: manager)
    monkeypatch.setattr(wifi, "stop_own_wpa_supplicant", lambda: calls.append("stop"))
    for name in ("_try_nmcli", "_try_connman", "_try_wpa_supplicant"):
        monkeypatch.setattr(wifi, name, lambda i, s, p, n=name: calls.append(n) or False)


def test_connman_never_starts_own_wpa_supplicant(monkeypatch):
    calls = []
    _setup(monkeypatch, "connman", calls)
    assert wifi.ensure_connected(Cfg) is None
    assert "_try_wpa_supplicant" not in calls
    assert calls == ["stop", "_try_connman"]


def test_networkmanager_only_nmcli(monkeypatch):
    calls = []
    _setup(monkeypatch, "networkmanager", calls)
    wifi.ensure_connected(Cfg)
    assert calls == ["stop", "_try_nmcli"]


def test_no_manager_uses_wpa_supplicant(monkeypatch):
    calls = []
    _setup(monkeypatch, None, calls)
    wifi.ensure_connected(Cfg)
    assert calls == ["_try_wpa_supplicant"]


def test_connman_services_parsing(monkeypatch):
    out = (
        "*AO Labdoo WLAN         wifi_001122334455_4c6162646f6f20574c414e_managed_psk\n"
        "    FRITZ!Box 7590 XY    wifi_001122334455_46524954_managed_psk\n"
        "*AR Wired                ethernet_525400123456_cable\n"
    )
    monkeypatch.setattr(wifi, "run", lambda *a, **k: (0, out, ""))
    s = wifi.connman_wifi_services()
    assert s["Labdoo WLAN"].startswith("wifi_") and "FRITZ!Box 7590 XY" in s and "Wired" not in s
