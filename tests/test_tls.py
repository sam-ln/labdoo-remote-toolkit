"""TLS between laptops and server: the certificate fingerprint on the stick,
authentication of the laptops by the token, no plain connections."""

import asyncio
import json
import os
import socket
import threading
import time

import pytest
from test_discovery import start_client

from labdoo_rtk.common import tls
from labdoo_rtk.server import clientconfig
from labdoo_rtk.server.tls import ServerCert


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_normalize():
    fp = "ab" * 32
    assert tls.normalize("") == ""
    assert tls.normalize(fp.upper()) == fp
    assert tls.normalize("sha256:" + ":".join(fp[i : i + 2] for i in range(0, 64, 2))) == fp
    for bad in ("abc", "zz" * 32, fp + "00"):
        with pytest.raises(ValueError):
            tls.normalize(bad)


def test_certificate_is_kept_and_key_private(tmp_path):
    a = ServerCert.load_or_create(str(tmp_path))
    b = ServerCert.load_or_create(str(tmp_path))
    assert a.fingerprint == b.fingerprint and len(a.fingerprint) == 64
    if os.name == "posix":
        assert os.stat(a.keyfile).st_mode & 0o077 == 0
    # a damaged certificate is set aside, not overwritten in place
    with open(a.certfile, "w") as f:
        f.write("broken")
    c = ServerCert.load_or_create(str(tmp_path))
    assert c.fingerprint != a.fingerprint and os.path.exists(a.certfile + ".broken")


def test_stick_config_carries_the_fingerprint(tmp_path):
    from labdoo_rtk.client import config

    fp = "cd" * 32
    for pin, expected in ((fp, fp), ("", "")):
        p = tmp_path / "labdoo-client.ini"
        p.write_text(clientconfig.render("10.0.0.1", 47810, "tok", "Lab", "secret123", fingerprint=pin))
        assert config.load(str(p)).fingerprint == expected
    p.write_text(clientconfig.render("10.0.0.1", 47810, "tok", "Lab", "secret123", fingerprint="nonsense"))
    assert config.load(str(p)).fingerprint is None  # unreadable: no connection at all


@pytest.fixture
def laptop(tmp_path, monkeypatch):
    """make(port, token, fingerprint) -> client running in a thread."""
    from labdoo_rtk.client import config
    from labdoo_rtk.client import main as cmain

    monkeypatch.setattr(cmain, "wait_for_network", lambda t: None)
    monkeypatch.setattr(cmain, "IS_LINUX", False)
    monkeypatch.setattr(cmain.Client, "start_checks", lambda self, *a, **k: None)
    stops = []

    def make(port, token, fingerprint, serial="TLS1"):
        cfg = config.load(str(tmp_path / "none.ini"))
        cfg.host, cfg.port, cfg.token, cfg.discovery, cfg.wifi_ssid, cfg.retry_interval = (
            "127.0.0.1",
            port,
            token,
            False,
            None,
            0.3,
        )
        cfg.fingerprint = fingerprint
        c = cmain.Client(cfg)
        c.serial = serial
        stops.append(start_client(c))
        return c

    def stop_all():
        while stops:
            stops.pop()()

    make.stop = stop_all
    yield make
    make.stop()


def server(tmp_path, token="tok", authenticate=True):
    from labdoo_rtk.server.backend import Backend
    from labdoo_rtk.server.db import Database

    port = free_port()
    cfg = type(
        "C", (), {"bind": "127.0.0.1", "port": port, "token": token, "advertise": False, "authenticate": authenticate}
    )
    be = Backend(cfg, Database(str(tmp_path / f"d{port}.sqlite3")), lambda *a: None)
    be.start()
    return be, port


def wait(cond, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def test_pinned_laptop_registers_with_its_server(tmp_path, laptop):
    be, port = server(tmp_path)
    try:
        laptop(port, "tok", be.cert.fingerprint)
        assert wait(lambda: be.is_online("TLS1"))
    finally:
        laptop.stop()
        be.stop()


def test_pinned_laptop_skips_another_server(tmp_path, laptop):
    """Another server (other certificate, even with the right token) never
    gets the laptop."""
    be, port = server(tmp_path)
    try:
        laptop(port, "tok", "ab" * 32)
        assert not wait(lambda: be.is_online("TLS1"), 3)
    finally:
        be.stop()


def test_fake_server_gets_nothing_from_a_pinned_laptop(tmp_path, laptop):
    """A fake server on the network that answers every laptop: with the
    fingerprint on the stick it sees no hello, so neither the token nor a
    chance to send commands."""
    from websockets.asyncio.server import serve

    fake = ServerCert.ephemeral()
    port = free_port()
    seen, ready = [], threading.Event()
    loop = asyncio.new_event_loop()

    async def handler(ws):
        seen.append(await ws.recv())
        await ws.send(json.dumps({"type": "welcome", "version": "0", "tested": True}))
        await ws.send(json.dumps({"type": "command", "id": "x", "action": "exec", "cmd": "true"}))
        await asyncio.sleep(1)

    async def main():
        async with serve(handler, "127.0.0.1", port, ssl=fake.context):
            ready.set()
            await asyncio.sleep(2)

    t = threading.Thread(target=lambda: loop.run_until_complete(main()), daemon=True)
    t.start()
    ready.wait(5)
    c = laptop(port, "secret-token", "ab" * 32)  # the stick names another server
    t.join(10)
    assert seen == [] and not getattr(c, "registered", False)

    # the same fake server without a fingerprint on the stick: it gets the
    # hello (this is what the checkbox protects against)
    port = free_port()
    ready.clear()
    loop = asyncio.new_event_loop()
    t = threading.Thread(target=lambda: loop.run_until_complete(main()), daemon=True)
    t.start()
    ready.wait(5)
    laptop(port, "secret-token", "", serial="TLS2")
    t.join(10)
    assert seen and json.loads(seen[0])["token"] == "secret-token"


def test_authentication_setting(tmp_path, laptop):
    strict, p1 = server(tmp_path, token="right")
    open_, p2 = server(tmp_path, token="right", authenticate=False)
    try:
        laptop(p1, "wrong", strict.cert.fingerprint, serial="TLS1")
        laptop(p2, "wrong", open_.cert.fingerprint, serial="TLS2")
        assert wait(lambda: open_.is_online("TLS2"))
        assert not strict.is_online("TLS1")
    finally:
        laptop.stop()
        strict.stop()
        open_.stop()


def test_server_refuses_plain_connections(tmp_path):
    from websockets.sync.client import connect

    be, port = server(tmp_path)
    try:
        with pytest.raises(Exception):
            with connect(f"ws://127.0.0.1:{port}/ws", open_timeout=5, proxy=None) as ws:
                ws.send(json.dumps({"type": "hello", "serial": "PLAIN", "token": "tok"}))
                ws.recv(timeout=5)
        assert not be.is_online("PLAIN")
    finally:
        be.stop()
