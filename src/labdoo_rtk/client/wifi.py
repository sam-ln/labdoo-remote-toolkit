"""Bring up the Wi-Fi connection to the server network.

antiX ships connman on recent releases, older or customised installs may
use NetworkManager or plain wpa_supplicant/ceni. We try, in order:
nmcli, connman, wpa_supplicant + DHCP client.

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


def _try_nmcli(iface, ssid, psk):
    if not which("nmcli"):
        return False
    rc, out, _ = run(["nmcli", "-t", "-f", "RUNNING", "general"])
    if rc != 0 or "running" not in out:
        return False
    log.info("wifi: connecting with nmcli")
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
    rc, _, _ = run(["connmanctl", "state"], timeout=5)
    return rc == 0


def _try_connman(iface, ssid, psk):
    if not which("connmanctl") or not _connman_running():
        return False
    log.info("wifi: connecting with connman")
    run(["connmanctl", "enable", "wifi"])
    # Provisioning file: connman connects automatically to networks it has a
    # config for.
    try:
        os.makedirs("/var/lib/connman", exist_ok=True)
        with open("/var/lib/connman/labdoo-rtk.config", "w") as f:
            f.write("[global]\nName=labdoo-rtk\n\n[service_labdoo]\nType=wifi\n")
            f.write(f"Name={ssid}\n")
            if psk:
                f.write(f"Passphrase={psk}\n")
            f.write("IPv4=dhcp\n")
        os.chmod("/var/lib/connman/labdoo-rtk.config", 0o600)
    except OSError as exc:
        log.warning("connman: cannot write provisioning file: %s", exc)
    for _ in range(3):
        run(["connmanctl", "scan", "wifi"], timeout=20)
        rc, out, _ = run(["connmanctl", "services"])
        service = None
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].startswith("wifi_"):
                name = line[4:].rsplit(None, 1)[0].strip()
                if name == ssid:
                    service = parts[-1]
                    break
        if service:
            run(["connmanctl", "connect", service], timeout=40)
            for _ in range(20):
                if has_ipv4(iface):
                    return True
                time.sleep(1)
        time.sleep(3)
    return has_ipv4(iface)


def _try_wpa_supplicant(iface, ssid, psk):
    if not which("wpa_supplicant"):
        return False
    log.info("wifi: connecting with wpa_supplicant")
    run(["ip", "link", "set", iface, "up"])
    os.makedirs("/run/labdoo-rtk", exist_ok=True)
    conf = "/run/labdoo-rtk/wpa.conf"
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
    run(["pkill", "-f", f"wpa_supplicant.*{iface}"])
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
    for iface in ifaces:
        for method in (_try_nmcli, _try_connman, _try_wpa_supplicant):
            try:
                if method(iface, cfg.wifi_ssid, cfg.wifi_psk):
                    log.info("wifi: connected on %s", iface)
                    return iface
            except Exception as exc:
                log.warning("wifi: %s raised %s", method.__name__, exc)
    log.warning("wifi: could not connect to %s", cfg.wifi_ssid)
    return None


def interface_info(iface):
    return {
        "interface": iface,
        "driver": os.path.basename(os.path.realpath(f"/sys/class/net/{iface}/device/driver"))
        if os.path.exists(f"/sys/class/net/{iface}/device/driver")
        else None,
        "mac": read_file(f"/sys/class/net/{iface}/address"),
    }
