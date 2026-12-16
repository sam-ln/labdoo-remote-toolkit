import asyncio
import ipaddress
import threading
import time

from labdoo_rtk.common import discovery


def start_client(c):
    """Run the client in a thread; returns a function that stops it."""
    loop = asyncio.new_event_loop()
    task = loop.create_task(c.run())

    def run():
        try:
            loop.run_until_complete(task)
        except asyncio.CancelledError:
            pass
        finally:
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.run_until_complete(loop.shutdown_default_executor())
            loop.close()

    t = threading.Thread(target=run, daemon=True)
    t.start()

    def stop():
        loop.call_soon_threadsafe(task.cancel)
        t.join(10)

    return stop


def test_rank_prefers_own_subnet_and_drops_link_local_to_the_end():
    nets = [ipaddress.IPv4Network("192.168.0.0/24")]
    got = discovery.rank(["169.254.14.52", "10.0.0.7", "192.168.0.20", "192.168.0.20"], nets)
    assert got == ["192.168.0.20", "10.0.0.7", "169.254.14.52"]


def test_only_reachable_adapters_advertised(monkeypatch):
    import socket
    import types

    import psutil

    e = lambda a, m="255.255.255.0": types.SimpleNamespace(family=socket.AF_INET, address=a, netmask=m)  # noqa: E731
    up = types.SimpleNamespace(isup=True)
    addrs = {
        "Ethernet": [e("169.254.14.52", "255.255.0.0")],  # unplugged, no DHCP
        "WLAN": [e("192.168.0.35")],
        "vEthernet (WSL)": [e("172.20.80.1", "255.255.240.0")],
        "VirtualBox Host-Only Network": [e("192.168.56.1")],
        "Tailscale": [e("100.101.1.2", "255.192.0.0")],
        "Ethernet 3": [e("10.0.5.4")],
        "lo": [e("127.0.0.1", "255.0.0.0")],
    }
    stats = {n: up for n in addrs}
    stats["Ethernet 3"] = types.SimpleNamespace(isup=False)
    monkeypatch.setattr(psutil, "net_if_addrs", lambda: addrs)
    monkeypatch.setattr(psutil, "net_if_stats", lambda: stats)
    monkeypatch.setattr(discovery, "_default_route_address", lambda: "192.168.0.35")
    assert discovery.local_ipv4_addresses() == ["192.168.0.35"]
    assert discovery.broadcast_address("10.1.2.3", "255.255.0.0") == "10.1.255.255"


def test_client_tries_next_address(tmp_path, monkeypatch):
    from labdoo_rtk.client import config
    from labdoo_rtk.client import main as cmain
    from labdoo_rtk.server.backend import Backend
    from labdoo_rtk.server.db import Database

    class Cfg:
        bind, port, token, advertise = "127.0.0.1", 47998, "tok", False

    be = Backend(Cfg, Database(str(tmp_path / "d.sqlite3")), lambda *a: None)
    be.start()
    cfg = config.load(str(tmp_path / "none.ini"))
    cfg.host, cfg.port, cfg.token, cfg.discovery, cfg.wifi_ssid, cfg.retry_interval = (
        "127.0.0.1",
        47998,
        "tok",
        True,
        None,
        1,
    )
    # first a dead address (nothing listens there), then the server
    monkeypatch.setattr(discovery, "discover_all", lambda t: [("127.0.0.1", 47997), ("127.0.0.1", 47998)])
    monkeypatch.setattr(cmain, "wait_for_network", lambda t: None)
    monkeypatch.setattr(cmain.Client, "start_checks", lambda self, *a, **k: None)
    c = cmain.Client(cfg)
    c.serial = "DISCOTEST"
    stop = start_client(c)
    end = time.monotonic() + 20
    while time.monotonic() < end and not be.is_online("DISCOTEST"):
        time.sleep(0.1)
    online = be.is_online("DISCOTEST")
    stop()
    be.stop()
    assert online


def test_rejected_by_discovered_server_falls_back_to_configured(tmp_path, monkeypatch):
    """Another server in the network (different token) answers first; the
    laptop goes on to the configured address and registers there."""
    from labdoo_rtk.client import config
    from labdoo_rtk.client import main as cmain
    from labdoo_rtk.server.backend import Backend
    from labdoo_rtk.server.db import Database

    def server(port, token, name):
        cfg = type("C", (), {"bind": "127.0.0.1", "port": port, "token": token, "advertise": False})
        b = Backend(cfg, Database(str(tmp_path / f"{name}.sqlite3")), lambda *a: None)
        b.start()
        return b

    from labdoo_rtk.common import protocol

    monkeypatch.setattr(protocol, "STRESS_SECONDS", 7)
    other = server(47994, "someone-else", "other")
    ours = server(47995, "tok", "ours")
    cfg = config.load(str(tmp_path / "none.ini"))
    cfg.host, cfg.port, cfg.token, cfg.discovery, cfg.wifi_ssid, cfg.retry_interval = (
        "127.0.0.1",
        47995,
        "tok",
        True,
        None,
        1,
    )
    monkeypatch.setattr(discovery, "discover_all", lambda t: [("127.0.0.1", 47994)])  # only the other one is announced
    monkeypatch.setattr(cmain, "wait_for_network", lambda t: None)
    monkeypatch.setattr(cmain.Client, "start_checks", lambda self, *a, **k: None)
    c = cmain.Client(cfg)
    c.serial = "FALLBACK1"
    assert c.resolve_server() == [("127.0.0.1", 47994), ("127.0.0.1", 47995)]
    stop = start_client(c)
    end = time.monotonic() + 20
    while time.monotonic() < end and not ours.is_online("FALLBACK1"):
        time.sleep(0.1)
    ok = ours.is_online("FALLBACK1") and not other.is_online("FALLBACK1")
    stress = c.cfg.stress_seconds  # the server's, not the stick's
    stop()
    other.stop()
    ours.stop()
    assert ok and stress == 7


def test_advertising_switched_while_running(tmp_path, monkeypatch):
    from labdoo_rtk.server.backend import Backend
    from labdoo_rtk.server.db import Database

    started = []

    class FakeAdvertiser:
        def __init__(self, port):
            self.on = False

        def start(self):
            self.on = True
            started.append(self)

        def stop(self):
            self.on = False

    monkeypatch.setattr("labdoo_rtk.server.backend.Advertiser", FakeAdvertiser)
    cfg = type("C", (), {"bind": "127.0.0.1", "port": 0, "token": "t", "advertise": True})
    be = Backend(cfg, Database(str(tmp_path / "d.sqlite3")), lambda *a: None)
    be.start()
    try:
        assert len(started) == 1 and started[0].on
        be.set_advertise(False)
        assert be.advertiser is None and not started[0].on and cfg.advertise is False
        be.set_advertise(True)
        assert len(started) == 2 and started[1].on
    finally:
        be.stop()


def test_all_configured_addresses_are_tried(tmp_path, monkeypatch):
    from labdoo_rtk.client import config
    from labdoo_rtk.client import main as cmain

    p = tmp_path / "c.ini"
    p.write_text("[server]\nhost = 10.0.0.1\nhosts = 10.0.0.1, 192.168.5.5\nport = 4000\ntoken = t\n")
    cfg = config.load(str(p))
    monkeypatch.setattr(discovery, "discover_all", lambda t: [("192.168.5.5", 4000), ("10.1.1.1", 4000)])
    assert cmain.Client(cfg).resolve_server() == [("192.168.5.5", 4000), ("10.1.1.1", 4000), ("10.0.0.1", 4000)]
    cfg.discovery = False
    assert cmain.Client(cfg).resolve_server() == [("10.0.0.1", 4000), ("192.168.5.5", 4000)]
