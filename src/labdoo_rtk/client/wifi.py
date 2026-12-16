"""Join the configured Wi-Fi through connman.

antiX/Labtix manages networks with connman, which runs its own
wpa_supplicant. All Wi-Fi handling goes through connmanctl; the client never
starts a wpa_supplicant of its own (a second one on the same interface takes
it away from connman, which then shows an empty network list).

Steps, each logged:
  1. wait until the Wi-Fi hardware is there (drivers/firmware load late)
  2. check rfkill (soft block is lifted, hard block = switch is off)
  3. wait until connman runs and its wifi technology is powered
  4. hand the credentials to connman as a provisioning file
  5. scan until the network shows up, then connect
  6. follow the connection state until there is an IPv4 address
"""

import glob
import logging
import os
import re
import time

from .util import IS_LINUX, info_once, read_file, run, which

log = logging.getLogger("labdoo_rtk.wifi")

CONNMAN_CONFIG = "/var/lib/connman/labdoo-rtk.config"


class WifiError(Exception):
    pass


# ------------------------------------------------------------------ hardware


def wireless_interfaces():
    if not IS_LINUX:
        return []
    out = []
    for path in sorted(glob.glob("/sys/class/net/*")):
        if os.path.isdir(os.path.join(path, "wireless")) or os.path.exists(os.path.join(path, "phy80211")):
            out.append(os.path.basename(path))
    return out


def interface_info(iface):
    drv = f"/sys/class/net/{iface}/device/driver"
    return {
        "interface": iface,
        "driver": os.path.basename(os.path.realpath(drv)) if os.path.exists(drv) else None,
        "mac": read_file(f"/sys/class/net/{iface}/address"),
    }


def ipv4_address(iface):
    rc, out, _ = run(["ip", "-4", "-o", "addr", "show", "dev", iface])
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", out) if rc == 0 else None
    return m.group(1) if m else None


def current_ssid(iface):
    rc, out, _ = run(["iw", "dev", iface, "link"])
    if rc == 0:
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("SSID:"):
                return line[5:].strip()
    return None


def rfkill_state():
    """{'soft': bool, 'hard': bool} over all wlan rfkill switches."""
    soft = hard = False
    for dev in glob.glob("/sys/class/rfkill/rfkill*"):
        if read_file(os.path.join(dev, "type")) != "wlan":
            continue
        soft |= read_file(os.path.join(dev, "soft")) == "1"
        hard |= read_file(os.path.join(dev, "hard")) == "1"
    return {"soft": soft, "hard": hard}


def rfkill_unblock():
    if which("rfkill"):
        run(["rfkill", "unblock", "wifi"])
        return
    for dev in glob.glob("/sys/class/rfkill/rfkill*"):
        if read_file(os.path.join(dev, "type")) == "wlan":
            try:
                with open(os.path.join(dev, "soft"), "w") as f:
                    f.write("0")
            except OSError:
                pass


def _wifi_pci_devices():
    rc, out, _ = run(["lspci", "-nn"])
    return [
        ln.split(": ", 1)[-1]
        for ln in out.splitlines()
        if re.search(r"network controller|wireless|802\.11", ln, re.IGNORECASE)
    ]


def build_wl():
    """Build the Broadcom wl module here with DKMS. The image ships only the
    source and the kernel headers: a prebuilt wl.ko may not be redistributed."""
    srcs = sorted(glob.glob("/usr/src/broadcom-sta-*"))
    if not srcs or not which("dkms"):
        return False
    ver = os.path.basename(srcs[-1])[len("broadcom-sta-") :]
    kernel = os.uname().release
    log.info("building the wl driver for kernel %s (takes a minute)", kernel)
    run(["dkms", "add", f"broadcom-sta/{ver}"], timeout=60)  # fails harmlessly when already added
    rc, out, err = run(["dkms", "install", f"broadcom-sta/{ver}", "-k", kernel], timeout=900)
    if rc != 0:
        log.warning("building wl failed: %s", " / ".join((out + err).strip().splitlines()[-5:]) or f"exit code {rc}")
        return False
    return True


def try_load_driver():
    """Wi-Fi hardware without an interface: try the driver that is known to
    be needed (Broadcom wl). Returns the interfaces afterwards."""
    devices = _wifi_pci_devices()
    if not any("[14e4:" in d for d in devices):
        return []
    log.info("Broadcom Wi-Fi chip without interface, loading the wl driver")
    rc, out, err = run(["modprobe", "wl"], timeout=60)
    msg = (out + err).strip()
    if rc != 0 and "not found" in msg.lower() and build_wl():
        rc, out, err = run(["modprobe", "wl"], timeout=60)
        msg = (out + err).strip()
    if rc != 0:
        log.warning("modprobe wl failed: %s", msg or f"exit code {rc}")
        if re.search(r"key was rejected|required key not available|operation not permitted", msg, re.IGNORECASE):
            log.warning("Secure Boot blocks the wl driver. Disable Secure Boot in the BIOS/UEFI setup.")
        elif "not found" in msg.lower():
            log.warning("this image has no wl driver for kernel %s", os.uname().release)
        return []
    for _ in range(15):
        ifaces = wireless_interfaces()
        if ifaces:
            log.info("wl driver loaded, interface %s", ", ".join(ifaces))
            return ifaces
        time.sleep(1)
    log.warning("wl driver loaded but no interface appeared")
    return []


def _log_missing_hardware():
    nets = _wifi_pci_devices()
    if nets:
        log.warning("Wi-Fi hardware present but no interface: %s", "; ".join(nets))
        rc, out, _ = run(["dmesg"])
        fw = [
            ln
            for ln in out.splitlines()
            if re.search(r"firmware|iwlwifi|ath\d|brcm|rtl8|b43|\bwl\b|secure ?boot", ln, re.IGNORECASE)
        ]
        for ln in fw[-8:]:
            log.warning("  dmesg: %s", ln.strip())
        log.warning("Likely a missing driver or firmware for this Wi-Fi chip.")
    else:
        log.warning("No Wi-Fi hardware found (no wireless PCI device, no USB adapter).")


def wait_for_interfaces(timeout):
    """Wait until wireless interfaces exist and the list stays the same for
    a few seconds (several drivers come up one after the other)."""
    if which("udevadm"):
        log.debug("waiting for udev to finish loading drivers")
        run(["udevadm", "settle", "--timeout=30"], timeout=40)
    deadline = time.monotonic() + timeout
    last, stable_since = None, time.monotonic()
    while True:
        ifaces = wireless_interfaces()
        if ifaces != last:
            if ifaces:
                info_once(
                    log,
                    "Wi-Fi interfaces: %s",
                    ", ".join(
                        f"{i} (driver {interface_info(i)['driver']}, MAC {interface_info(i)['mac']})" for i in ifaces
                    ),
                )
            last, stable_since = ifaces, time.monotonic()
        if ifaces and time.monotonic() - stable_since >= 5:
            return ifaces
        if time.monotonic() > deadline:
            return ifaces
        time.sleep(1)


# ------------------------------------------------------------------ connman


def connman_running():
    if not which("connmanctl"):
        return False
    rc, _, _ = run(["connmanctl", "state"], timeout=10)
    return rc == 0


def wait_for_connman(timeout):
    deadline = time.monotonic() + timeout
    tried_start = False
    while not connman_running():
        if not which("connmanctl"):
            raise WifiError("connman is not installed")
        if not tried_start and time.monotonic() > deadline - timeout / 2:
            tried_start = True
            log.info("connman is not running, starting it")
            for cmd in (["/etc/init.d/connman", "start"], ["service", "connman", "start"], ["sv", "up", "connman"]):
                if os.path.exists(cmd[0]) or which(cmd[0]):
                    run(cmd, timeout=30)
                    break
        if time.monotonic() > deadline:
            raise WifiError("connman did not start")
        time.sleep(2)
    rc, out, _ = run(["connmanctl", "state"])
    info_once(log, "connman is running")
    log.debug("connman state: %s", " ".join(out.split()))


def connman_technologies():
    """{'wifi': {'Powered': 'True', ...}, ...}"""
    rc, out, _ = run(["connmanctl", "technologies"], timeout=15)
    techs, cur = {}, None
    for line in out.splitlines():
        if line.startswith("/net/connman/technology/"):
            cur = techs.setdefault(line.rsplit("/", 1)[-1].strip(), {})
        elif cur is not None and "=" in line:
            k, v = line.split("=", 1)
            cur[k.strip()] = v.strip()
    return techs


def wait_for_wifi_technology(timeout):
    deadline = time.monotonic() + timeout
    enabled = False
    while True:
        wifi = connman_technologies().get("wifi")
        if wifi and wifi.get("Powered") == "True":
            info_once(log, "connman Wi-Fi technology is powered")
            return
        if wifi and not enabled:
            log.info("enabling Wi-Fi in connman")
            run(["connmanctl", "enable", "wifi"], timeout=20)
            enabled = True
        if time.monotonic() > deadline:
            if not wifi:
                raise WifiError("connman has no Wi-Fi technology (no usable Wi-Fi device)")
            raise WifiError("connman cannot power Wi-Fi")
        time.sleep(2)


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
            name = line[4:].rsplit(None, 1)[0].strip()
            found.setdefault(name, parts[-1])
    return found


def service_properties(service):
    rc, out, _ = run(["connmanctl", "services", service], timeout=15)
    props = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()
    return props


def service_interface(service):
    """Interface name of a connman wifi service (id contains the MAC)."""
    m = re.match(r"wifi_([0-9a-f]{12})_", service)
    if m:
        mac = ":".join(m.group(1)[i : i + 2] for i in range(0, 12, 2))
        for iface in wireless_interfaces():
            if (read_file(f"/sys/class/net/{iface}/address") or "").lower() == mac:
                return iface
    ifaces = wireless_interfaces()
    return ifaces[0] if ifaces else None


def keyfile_escape(value):
    """connman reads its files as GLib key files: a backslash starts an
    escape and spaces at the ends would be lost."""
    return value.replace("\\", "\\\\").replace(" ", "\\s").replace("\t", "\\t")


def write_connman_config(ssid, psk):
    # connman connects on its own to networks it has a provisioning file
    # for and re-reads the directory when the file changes. The SSID is
    # given in hex so special characters cannot break the file.
    lines = ["[global]", "Name=labdoo-rtk", "", "[service_labdoo]", "Type=wifi", f"SSID={ssid.encode().hex()}"]
    if psk:
        lines.append(f"Passphrase={keyfile_escape(psk)}")
    lines += ["IPv4=dhcp", ""]
    text = "\n".join(lines)
    if read_file(CONNMAN_CONFIG) == text.strip():
        log.debug("connman provisioning file %s unchanged", CONNMAN_CONFIG)
        return
    os.makedirs(os.path.dirname(CONNMAN_CONFIG), exist_ok=True)
    with open(CONNMAN_CONFIG, "w") as f:
        f.write(text)
    os.chmod(CONNMAN_CONFIG, 0o600)
    log.info("wrote connman provisioning file %s (password %s)", CONNMAN_CONFIG, "set" if psk else "none, open network")
    time.sleep(2)  # give connman time to pick it up


ERROR_HINTS = {
    "invalid-key": "wrong Wi-Fi password",
    "connect-failed": "the access point refused the connection",
    "dhcp-failed": "connected, but no IP address from DHCP",
    "auth-failed": "authentication failed (wrong password?)",
    "online-check-failed": "connected, but connman's internet check failed (not a problem for the server)",
}


def _short_ipv4(value):
    m = re.search(r"Address=([\d.]+)", value or "")
    return m.group(1) if m else None


def find_network(ssid, timeout):
    """Scan until ssid is visible. Returns the service id or None."""
    deadline = time.monotonic() + timeout
    last_seen = None
    rounds = 0
    while True:
        rounds += 1
        log.info("scanning for Wi-Fi networks (round %d)", rounds)
        rc, out, err = run(["connmanctl", "scan", "wifi"], timeout=40)
        if rc != 0:
            log.warning("scan failed: %s", (err or out).strip())
        services = connman_wifi_services()
        seen = sorted(n for n in services if n)
        if seen != last_seen:
            log.info("networks in range (%d): %s", len(seen), ", ".join(repr(n) for n in seen) or "none")
            last_seen = seen
        if ssid in services:
            log.info("found %r as %s", ssid, services[ssid])
            return services[ssid]
        if time.monotonic() > deadline:
            return None
        time.sleep(5)


def connect_service(service, ssid, timeout):
    """Connect and follow the state until an IPv4 address exists."""
    props = service_properties(service)
    if props.get("State") in ("ready", "online"):
        log.info("%r is already connected", ssid)
    else:
        log.info("connecting to %r", ssid)
        rc, out, err = run(["connmanctl", "connect", service], timeout=90)
        msg = (out + err).strip()
        if msg:
            log.info("connmanctl: %s", msg)
    deadline = time.monotonic() + timeout
    last_state = None
    while True:
        props = service_properties(service)
        state, error = props.get("State"), props.get("Error")
        if (state, error) != last_state:
            log.info(
                "state of %r: %s%s",
                ssid,
                state,
                f" (error: {error} - {ERROR_HINTS.get(error, 'see connman')})" if error else "",
            )
            last_state = (state, error)
        addr = _short_ipv4(props.get("IPv4"))
        if state in ("ready", "online") and addr:
            iface = service_interface(service)
            log.info("Wi-Fi connected: %r on %s, IP address %s", ssid, iface, addr)
            return iface
        # connman may leave the state at idle with the error set
        if error in ("invalid-key", "auth-failed") and state not in ("association", "configuration"):
            raise WifiError(f"{ERROR_HINTS[error]} for {ssid!r}")
        if time.monotonic() > deadline:
            raise WifiError(f"no connection to {ssid!r} after {timeout} s (state {state}, error {error})")
        time.sleep(2)


# ------------------------------------------------------------------ main entry

_first_run = True


def ensure_connected(cfg):
    """Get onto the configured Wi-Fi. Returns the interface name or None.

    The first call waits generously for hardware and connman; later calls
    (reconnects) are quicker. Without a configured SSID nothing is done.
    """
    global _first_run
    if not IS_LINUX:
        return None
    if not cfg.wifi_ssid:
        info_once(log, "no Wi-Fi configured, using the existing network connection")
        return None
    first, _first_run = _first_run, False
    info_once(log, "Wi-Fi step: network %r", cfg.wifi_ssid)
    try:
        # 1. hardware
        ifaces = wait_for_interfaces(60 if first else 10)
        if not ifaces:
            ifaces = try_load_driver()
        if not ifaces:
            _log_missing_hardware()
            raise WifiError("no Wi-Fi interface")
        # 2. rfkill
        rf = rfkill_state()
        if rf["soft"]:
            log.info("Wi-Fi is soft-blocked, unblocking")
            rfkill_unblock()
        if rfkill_state()["hard"]:
            raise WifiError("Wi-Fi is switched off by hardware (switch or Fn key on the laptop)")
        # already there?
        for iface in ifaces:
            ssid, addr = current_ssid(iface), ipv4_address(iface)
            if ssid == cfg.wifi_ssid and addr:
                info_once(log, "connected to %r on %s (%s)", ssid, iface, addr)
                return iface
        # 3. connman
        wait_for_connman(60 if first else 15)
        wait_for_wifi_technology(30)
        # 4. credentials
        write_connman_config(cfg.wifi_ssid, cfg.wifi_psk)
        # 5. scan
        service = find_network(cfg.wifi_ssid, 90 if first else 30)
        if not service:
            raise WifiError(
                f"network {cfg.wifi_ssid!r} not in range (check the name, 2.4/5 GHz support of this laptop)"
            )
        # 6. connect
        return connect_service(service, cfg.wifi_ssid, 60)
    except WifiError as exc:
        log.warning("Wi-Fi step failed: %s", exc)
        return None
