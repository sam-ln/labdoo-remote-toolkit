"""Server discovery on the local network.

The server announces itself in two ways:
  * mDNS / DNS-SD service (_labdoo-rtk._tcp) via python-zeroconf
  * a UDP broadcast beacon every few seconds on BEACON_PORT

The client listens for both and falls back to the configured address.
The beacon exists because mDNS is often blocked by the Windows firewall or
by access points with multicast filtering, while plain broadcast usually
gets through.
"""

import ipaddress
import json
import logging
import socket
import threading
import time

from .protocol import BEACON_MAGIC, BEACON_PORT, SERVICE_TYPE

log = logging.getLogger(__name__)


def _usable(addr):
    """Not loopback and not link-local (169.254.x.x: an adapter without DHCP)."""
    try:
        ip = ipaddress.IPv4Address(addr)
    except ValueError:
        return False
    return not (ip.is_loopback or ip.is_link_local or ip.is_unspecified)


def local_networks():
    """IPv4 networks of this machine's interfaces (needs psutil)."""
    nets = []
    try:
        import psutil

        for entries in psutil.net_if_addrs().values():
            for e in entries:
                if e.family == socket.AF_INET and e.netmask and _usable(e.address):
                    try:
                        nets.append(ipaddress.IPv4Network(f"{e.address}/{e.netmask}", strict=False))
                    except ValueError:
                        pass
    except Exception:
        log.debug("local networks could not be read", exc_info=True)
    return nets


def rank(addresses, networks=None):
    """Order server addresses: same subnet as this machine first, link-local last."""
    nets = local_networks() if networks is None else networks
    seen, out = set(), []
    for a in addresses:
        if a not in seen:
            seen.add(a)
            out.append(a)

    def key(a):
        try:
            ip = ipaddress.IPv4Address(a)
        except ValueError:
            return (2, 0)
        same = any(ip in n for n in nets)
        return (1 if not _usable(a) else 0, 0 if same else 1)

    return sorted(out, key=key)


# Adapters a laptop in the same Wi-Fi cannot reach the server through:
# virtual machines and containers, VPN tunnels, Bluetooth networking.
VIRTUAL_PATTERNS = (
    "vethernet",
    "hyper-v",
    "wsl",
    "virtualbox",
    "vbox",
    "vmware",
    "vmnet",
    "docker",
    "podman",
    "virbr",
    "lxc",
    "lxd",
    "veth",
    "br-",
    "cni",
    "flannel",
    "kube",
    "tailscale",
    "zerotier",
    "wireguard",
    "openvpn",
    "nordlynx",
    "hamachi",
    "radmin",
    "vpn",
    "tap-",
    "bluetooth",
    "loopback",
    "npcap",
    "teredo",
    "isatap",
)
VIRTUAL_PREFIXES = ("tun", "tap", "wg", "zt", "ppp", "utun", "lo")


def is_virtual(name):
    n = (name or "").lower()
    return any(p in n for p in VIRTUAL_PATTERNS) or n.startswith(VIRTUAL_PREFIXES)


def _default_route_address():
    """Local address of the interface with the default route (sends nothing)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            return s.getsockname()[0]
    except OSError:
        return None


def server_interfaces():
    """[(address, netmask)] the laptops can reach: connected physical
    adapters with a real address, the one with the default route first.
    Falls back to every usable address when the filter leaves nothing."""
    found, fallback = [], []
    try:
        import psutil

        stats = psutil.net_if_stats()
        for name, entries in psutil.net_if_addrs().items():
            st = stats.get(name)
            for e in entries:
                if e.family != socket.AF_INET or not _usable(e.address):
                    continue
                item = (e.address, e.netmask or "255.255.255.0")
                fallback.append(item)
                if (st is None or st.isup) and not is_virtual(name):
                    found.append(item)
    except Exception:
        log.debug("network interfaces could not be read", exc_info=True)
    result = found or fallback
    if not result:
        addr = _default_route_address()
        if addr and _usable(addr):
            result = [(addr, "255.255.255.0")]
    primary = _default_route_address()
    result.sort(key=lambda x: x[0] != primary)
    return result


def local_ipv4_addresses():
    """Addresses the server announces, best first."""
    return [a for a, _ in server_interfaces()]


def broadcast_address(addr, netmask):
    try:
        return str(ipaddress.IPv4Network(f"{addr}/{netmask}", strict=False).broadcast_address)
    except ValueError:
        return ".".join(addr.split(".")[:3] + ["255"])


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
                    for addr, mask in server_interfaces():
                        try:
                            s.sendto(payload, (broadcast_address(addr, mask), BEACON_PORT))
                        except OSError:
                            pass
            except OSError as exc:
                log.debug("beacon send failed: %s", exc)
            self._stop.wait(self.interval)


# ---------------------------------------------------------------- client side


def _listen_beacon(timeout, found):
    deadline = time.monotonic() + timeout
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("", BEACON_PORT))
    except OSError as exc:
        log.debug("cannot bind beacon port: %s", exc)
        return
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            s.settimeout(remaining)
            try:
                data, (ip, _) = s.recvfrom(1024)
            except socket.timeout:
                return
            try:
                msg = json.loads(data.decode())
                if msg.get("magic") == BEACON_MAGIC:
                    found("beacon", [ip], int(msg["port"]))
                    return
            except (ValueError, KeyError, TypeError):
                continue
    finally:
        s.close()


def _browse_mdns(timeout, found):
    try:
        from zeroconf import ServiceBrowser, Zeroconf
    except ImportError:
        return
    event = threading.Event()

    class Listener:
        def add_service(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=2000)
            if info and info.parsed_addresses():
                found("mdns", [a for a in info.parsed_addresses() if ":" not in a], info.port)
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
    except Exception as exc:
        log.debug("mDNS browse failed: %s", exc)
        return
    finally:
        if zc is not None:
            try:
                zc.close()
            except Exception:
                pass


_last_found = [None]


def discover_all(timeout=6.0):
    """Server addresses found on the network, best first: [(host, port)].

    A server announces every address it has; one of them can be on a
    network this laptop cannot reach (e.g. 169.254.x.x of an unplugged
    adapter), so all of them are returned, ranked."""
    found = {}
    lock = threading.Lock()
    done = threading.Event()

    def add(via, addrs, port):
        with lock:
            for a in addrs:
                found.setdefault((a, port), via)
        done.set()

    threads = [
        threading.Thread(target=_listen_beacon, args=(timeout, add), daemon=True),
        threading.Thread(target=_browse_mdns, args=(timeout, add), daemon=True),
    ]
    for t in threads:
        t.start()
    if done.wait(timeout + 1):
        # give the other method a moment to add its addresses
        time.sleep(1.0)
    with lock:
        items = dict(found)
    if not items:
        return []
    ports = {}
    for a, port in items:
        ports.setdefault(a, port)
    ordered = [(a, ports[a]) for a in rank(list(ports))]
    text = ", ".join(f"{a}:{p}" for a, p in ordered)
    if text != _last_found[0]:
        _last_found[0] = text
        log.info("discovered server at %s", ", ".join(f"{a}:{p} ({items[(a, p)]})" for a, p in ordered))
    else:
        log.debug("discovered server at %s", text)
    return ordered


def discover(timeout=6.0):
    """Return (host, port) of a server, or None."""
    found = discover_all(timeout)
    return found[0] if found else None
