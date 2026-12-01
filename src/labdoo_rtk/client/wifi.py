"""Bring up the Wi-Fi connection to the server network.

antiX ships connman on recent releases, older or customised installs may
use NetworkManager or plain wpa_supplicant/ceni.

If connman or NetworkManager runs, only that is used. They drive their own
wpa_supplicant; starting a second one on the same interface takes the
interface away from them (connman then shows an empty network list).
Our own wpa_supplicant + DHCP client is only used when neither runs.

Nothing is written to persistent storage except the connman provisioning
file (connman only reads its config directory); the wpa_supplicant config
goes to /run which is a tmpfs.
"""

import glob
import hashlib
import logging
import os
import time

from .util import IS_LINUX, read_file, run, which

log = logging.getLogger(__name__)


def wireless_interfaces():
    if not IS_LINUX:
        return []
    out = []
    for path in sorted(glob.glob("/sys/class/net/*")):
        if os.path.isdir(os.path.join(path, "wireless")) or os.path.exists(
            os.path.join(path, "phy80211")
        ):
            out.append(os.path.basename(path))
    return out


def has_ipv4(iface):
    rc, out, _ = run(["ip", "-4", "-o", "addr", "show", "dev", iface])
    return rc == 0 and " inet " in out


def current_ssid(iface):
    rc, out, _ = run(["iw", "dev", iface, "link"])
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("SSID:"):
                return line[5:].strip()
    rc, out, _ = run(["iwgetid", "-r", iface])
    if rc == 0 and out.strip():
        return out.strip()
    return None


def rfkill_unblock():
    if which("rfkill"):
        run(["rfkill", "unblock", "wifi"])
        run(["rfkill", "unblock", "bluetooth"])
        return
    for state in glob.glob("/sys/class/rfkill/rfkill*/soft"):
        try:
            with open(state, "w") as f:
                f.write("0")
        except OSError:
            pass


def _nm_running():
    if not which("nmcli"):
        return False
    rc, out, _ = run(["nmcli", "-t", "-f", "RUNNING", "general"])
    return rc == 0 and "running" in out


def _try_nmcli(iface, ssid, psk):
    log.info("wifi: connecting to %r with nmcli", ssid)
    run(["nmcli", "radio", "wifi", "on"])
    run(["nmcli", "dev", "wifi", "rescan"], timeout=15)
    time.sleep(3)
    cmd = ["nmcli", "--wait", "40", "dev", "wifi", "connect", ssid, "ifname", iface]
    if psk:
        cmd += ["password", psk]
    rc, out, err = run(cmd, timeout=60)
    if rc != 0:
        log.warning("nmcli failed: %s", (err or out).strip())
    return rc == 0


def _connman_running():
    if not which("connmanctl"):
        return False
    rc, _, _ = run(["connmanctl", "state"], timeout=5)
    return rc == 0


def network_manager():
    """Which network manager owns the Wi-Fi: "networkmanager", "connman"
    or None."""
    if _nm_running():
        return "networkmanager"
    if _connman_running():
        return "connman"
    return None


CONNMAN_CONFIG = "/var/lib/connman/labdoo-rtk.config"
_last_scan = 0.0


def connman_wifi_services():
    """{ssid: service_id} of the Wi-Fi networks connman currently sees."""
    rc, out, _ = run(["connmanctl", "services"], timeout=15)
    found = {}
    if rc != 0:
        return found
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].startswith("wifi_"):
            # first 4 columns are flags (*AO etc.), the id is the last word
            name = line[4:].rsplit(None, 1)[0].strip() if len(parts) > 1 else ""
            found.setdefault(name, parts[-1])
    return found


def _write_connman_config(ssid, psk):
    # Provisioning file: connman connects on its own to networks it has a
    # config for. SSID in hex avoids problems with special characters.
    lines = ["[global]", "Name=labdoo-rtk", "", "[service_labdoo]", "Type=wifi", f"SSID={ssid.encode().hex()}"]
    if psk:
        lines.append(f"Passphrase={psk}")
    lines += ["IPv4=dhcp", ""]
    text = "\n".join(lines)
    try:
        if read_file(CONNMAN_CONFIG) == text.strip():
            return
        os.makedirs(os.path.dirname(CONNMAN_CONFIG), exist_ok=True)
        with open(CONNMAN_CONFIG, "w") as f:
            f.write(text)
        os.chmod(CONNMAN_CONFIG, 0o600)
    except OSError as exc:
        log.warning("connman: cannot write provisioning file: %s", exc)


def _try_connman(iface, ssid, psk, wait=45):
    global _last_scan
    log.info("wifi: connecting to %r with connman", ssid)
    run(["connmanctl", "enable", "wifi"])
    _write_connman_config(ssid, psk)
    deadline = time.monotonic() + wait
    tried = set()
    while True:
        # connman scans by itself; an explicit scan at most every 30 s
        if time.monotonic() - _last_scan > 30:
            _last_scan = time.monotonic()
            run(["connmanctl", "scan", "wifi"], timeout=30)
        services = connman_wifi_services()
        service = services.get(ssid)
        if service and service not in tried:
            tried.add(service)
            rc, out, err = run(["connmanctl", "connect", service], timeout=60)
            if rc != 0 and "Already connected" not in (out + err):
                log.warning("connman: connect failed: %s", (err or out).strip())
        if has_ipv4(iface) and current_ssid(iface) == ssid:
            return True
        if time.monotonic() > deadline:
            visible = ", ".join(sorted(n for n in services if n)) or "none"
            if service:
                log.warning("wifi: %r visible but not connected (wrong password?)", ssid)
            else:
                log.warning("wifi: %r not found by connman; visible: %s", ssid, visible)
            return False
        time.sleep(3)


WPA_CONF = "/run/labdoo-rtk/wpa.conf"


def stop_own_wpa_supplicant():
    """Stop a wpa_supplicant this client started (older versions did so
    even while connman was running)."""
    run(["pkill", "-f", WPA_CONF])


def _try_wpa_supplicant(iface, ssid, psk):
    if not which("wpa_supplicant"):
        return False
    log.info("wifi: connecting with wpa_supplicant")
    run(["ip", "link", "set", iface, "up"])
    os.makedirs("/run/labdoo-rtk", exist_ok=True)
    conf = WPA_CONF
    with open(conf, "w") as f:
        f.write("ctrl_interface=/run/labdoo-rtk/wpa_ctrl\n")
        f.write("network={\n")
        # hex forms: no quoting problems with special characters
        f.write(f"  ssid={ssid.encode().hex()}\n")
        if psk:
            raw = hashlib.pbkdf2_hmac("sha1", psk.encode(), ssid.encode(), 4096, 32)
            f.write(f"  psk={raw.hex()}\n")
        else:
            f.write("  key_mgmt=NONE\n")
        f.write("  scan_ssid=1\n}\n")
    os.chmod(conf, 0o600)
    stop_own_wpa_supplicant()
    rc, out, err = run(["wpa_supplicant", "-B", "-i", iface, "-c", conf], timeout=15)
    if rc != 0:
        log.warning("wpa_supplicant failed: %s", (err or out).strip())
        return False
    for _ in range(20):
        if current_ssid(iface) == ssid:
            break
        time.sleep(1)
    for dhcp in (["dhclient", "-1", iface], ["udhcpc", "-i", iface, "-n", "-q"], ["dhcpcd", "-w", iface]):
        if which(dhcp[0]):
            run(dhcp, timeout=40)
            if has_ipv4(iface):
                return True
    return has_ipv4(iface)


def ensure_connected(cfg):
    """Try to get onto the configured Wi-Fi. Returns the interface name or None.

    If no SSID is configured we assume the network is already handled by
    the system (or a cable is plugged in).
    """
    if not IS_LINUX or not cfg.wifi_ssid:
        return None
    rfkill_unblock()
    ifaces = [cfg.wifi_interface] if cfg.wifi_interface else wireless_interfaces()
    if not ifaces:
        log.warning("wifi: no wireless interface found")
        return None
    for iface in ifaces:
        if current_ssid(iface) == cfg.wifi_ssid and has_ipv4(iface):
            return iface
    manager = network_manager()
    if manager:
        # never fight the system's network manager for the interface
        stop_own_wpa_supplicant()
        method = _try_nmcli if manager == "networkmanager" else _try_connman
        methods = [method]
    else:
        methods = [_try_wpa_supplicant]
    for iface in ifaces:
        for method in methods:
            try:
                if method(iface, cfg.wifi_ssid, cfg.wifi_psk):
                    log.info("wifi: connected on %s", iface)
                    return iface
            except Exception as exc:
                log.warning("wifi: %s raised %s", method.__name__, exc)
        if manager == "connman":
            break  # connman handles all interfaces itself
    log.warning("wifi: could not connect to %r", cfg.wifi_ssid)
    return None


def interface_info(iface):
    return {
        "interface": iface,
        "driver": os.path.basename(os.path.realpath(f"/sys/class/net/{iface}/device/driver"))
        if os.path.exists(f"/sys/class/net/{iface}/device/driver")
        else None,
        "mac": read_file(f"/sys/class/net/{iface}/address"),
    }
