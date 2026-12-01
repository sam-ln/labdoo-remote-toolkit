"""Server discovery on the local network.

The server announces itself in two ways:
  * mDNS / DNS-SD service (_labdoo-rtk._tcp) via python-zeroconf
  * a UDP broadcast beacon every few seconds on BEACON_PORT

The client listens for both and falls back to the configured address.
The beacon exists because mDNS is often blocked by the Windows firewall or
by access points with multicast filtering, while plain broadcast usually
gets through.
"""

import json
import logging
import socket
import threading
import time

from .protocol import BEACON_MAGIC, BEACON_PORT, SERVICE_TYPE

log = logging.getLogger(__name__)


def local_ipv4_addresses():
    addrs = set()
    try:
        import psutil  # optional

        for ifname, entries in psutil.net_if_addrs().items():
            for e in entries:
                if e.family == socket.AF_INET and not e.address.startswith("127."):
                    addrs.add(e.address)
    except Exception:
        pass
    if not addrs:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            addrs.add(s.getsockname()[0])
            s.close()
        except OSError:
            pass
    return sorted(addrs)


# ---------------------------------------------------------------- server side


class Advertiser:
    """Announce the server via mDNS and UDP broadcast."""

    def __init__(self, port, name="Labdoo RTK Server", interval=3.0):
        self.port = port
        self.name = name
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self._zc = None
        self._info = None

    def start(self):
        self._start_mdns()
        self._thread = threading.Thread(target=self._beacon_loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._zc is not None:
            try:
                self._zc.unregister_service(self._info)
                self._zc.close()
            except Exception:
                pass

    def _start_mdns(self):
        try:
            from zeroconf import ServiceInfo, Zeroconf

            addrs = [socket.inet_aton(a) for a in local_ipv4_addresses()]
            if not addrs:
                log.warning("mDNS: no IPv4 address found, not advertising")
                return
            host = socket.gethostname().split(".")[0]
            self._info = ServiceInfo(
                SERVICE_TYPE,
                f"{self.name} ({host}).{SERVICE_TYPE}",
                addresses=addrs,
                port=self.port,
                properties={"path": "/ws"},
                server=f"{host}.local.",
            )
            self._zc = Zeroconf()
            self._zc.register_service(self._info, allow_name_change=True)
            log.info("mDNS: advertising on %s port %d", local_ipv4_addresses(), self.port)
        except Exception as exc:
            log.warning("mDNS advertising failed: %s", exc)

    def _beacon_loop(self):
        payload = json.dumps({"magic": BEACON_MAGIC, "port": self.port}).encode()
        while not self._stop.is_set():
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    s.sendto(payload, ("255.255.255.255", BEACON_PORT))
                    # Also send to the directed broadcast of each interface;
                    # Windows sends 255.255.255.255 only on one interface.
                    for addr in local_ipv4_addresses():
                        parts = addr.split(".")
                        bcast = ".".join(parts[:3] + ["255"])
                        try:
                            s.sendto(payload, (bcast, BEACON_PORT))
                        except OSError:
                            pass
            except OSError as exc:
                log.debug("beacon send failed: %s", exc)
            self._stop.wait(self.interval)


# ---------------------------------------------------------------- client side


def _listen_beacon(timeout):
    deadline = time.monotonic() + timeout
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", BEACON_PORT))
    except OSError as exc:
        log.debug("cannot bind beacon port: %s", exc)
        return None
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            s.settimeout(remaining)
            try:
                data, (ip, _) = s.recvfrom(1024)
            except socket.timeout:
                return None
            try:
                msg = json.loads(data.decode())
                if msg.get("magic") == BEACON_MAGIC:
                    return ip, int(msg["port"])
            except (ValueError, KeyError, TypeError):
                continue
    finally:
        s.close()


def _browse_mdns(timeout):
    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError:
        return None
    found = {}
    event = threading.Event()

    class Listener:
        def add_service(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=2000)
            if info and info.parsed_addresses():
                found["addr"] = (info.parsed_addresses()[0], info.port)
                event.set()

        def update_service(self, zc, type_, name):
            pass

        def remove_service(self, zc, type_, name):
            pass

    zc = None
    try:
        zc = Zeroconf()
        ServiceBrowser(zc, SERVICE_TYPE, Listener())
        event.wait(timeout)
        return found.get("addr")
    except Exception as exc:
        log.debug("mDNS browse failed: %s", exc)
        return None
    finally:
        if zc is not None:
            try:
                zc.close()
            except Exception:
                pass


def discover(timeout=6.0):
    """Return (host, port) of a server, or None."""
    result = {}

    def run(name, fn):
        r = fn(timeout)
        if r and "addr" not in result:
            result["addr"] = r
            result["via"] = name

    threads = [
        threading.Thread(target=run, args=("beacon", _listen_beacon), daemon=True),
        threading.Thread(target=run, args=("mdns", _browse_mdns), daemon=True),
    ]
    for t in threads:
        t.start()
    end = time.monotonic() + timeout + 1
    while time.monotonic() < end and "addr" not in result:
        time.sleep(0.1)
    if "addr" in result:
        log.info("discovered server %s:%d via %s", *result["addr"], result["via"])
        return result["addr"]
    return None
