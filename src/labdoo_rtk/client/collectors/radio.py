"""Wi-Fi and Bluetooth function checks."""

import glob
import os
import re
import time

from .. import wifi
from ..util import IS_LINUX, read_file, run, which


def _rfkill_state(kind):
    """Return dict with soft/hard block for rfkill devices of a kind."""
    res = {"soft_blocked": False, "hard_blocked": False}
    for dev in glob.glob("/sys/class/rfkill/rfkill*"):
        if read_file(os.path.join(dev, "type")) != kind:
            continue
        if read_file(os.path.join(dev, "soft")) == "1":
            res["soft_blocked"] = True
        if read_file(os.path.join(dev, "hard")) == "1":
            res["hard_blocked"] = True
    return res


def _pci_usb_wireless_present():
    """Wireless hardware present even if no driver is bound."""
    rc, out, _ = run(["lspci"])
    names = []
    if rc == 0:
        for line in out.splitlines():
            if re.search(r"network controller|wireless|wi-?fi|802\.11", line, re.IGNORECASE):
                names.append(line.split(": ", 1)[-1])
    return names


def check_wifi(connected_iface=None):
    if not IS_LINUX:
        return {"working": None}
    ifaces = wifi.wireless_interfaces()
    res = {
        "adapter_present": bool(ifaces),
        "interfaces": [wifi.interface_info(i) for i in ifaces],
        **_rfkill_state("wlan"),
    }
    if not ifaces:
        hw = _pci_usb_wireless_present()
        res["hardware_without_driver"] = hw
        res["working"] = False
        res["detail"] = "no wireless interface" + (" (hardware found, driver missing?)" if hw else "")
        return res
    if connected_iface:
        res["working"] = True
        res["connected_ssid"] = wifi.current_ssid(connected_iface)
        res["detail"] = f"connected via {connected_iface}"
        return res
    # Not used for the server connection: try a scan
    iface = ifaces[0]
    run(["ip", "link", "set", iface, "up"])
    networks = set()
    rc, out, _ = run(["iw", "dev", iface, "scan"], timeout=30)
    if rc == 0:
        networks = set(re.findall(r"^\s*SSID: (.+)$", out, re.MULTILINE))
    elif which("iwlist"):
        rc, out, _ = run(["iwlist", iface, "scan"], timeout=30)
        networks = set(re.findall(r'ESSID:"(.*)"', out))
    ssid = wifi.current_ssid(iface)
    res["networks_seen"] = len(networks)
    res["connected_ssid"] = ssid
    res["working"] = bool(networks) or bool(ssid)
    res["detail"] = f"scan found {len(networks)} networks" if networks else "scan found nothing"
    return res


def _bt_adapters():
    names = sorted(os.path.basename(p) for p in glob.glob("/sys/class/bluetooth/hci*"))
    return [a for a in names if ":" not in a]  # skip connection entries


def _usb_bluetooth():
    """USB Bluetooth interfaces as "vendor:product (driver)", with or without driver."""
    found = []
    for intf in sorted(glob.glob("/sys/bus/usb/devices/*:*")):
        cls = (
            read_file(os.path.join(intf, "bInterfaceClass")),
            read_file(os.path.join(intf, "bInterfaceSubClass")),
            read_file(os.path.join(intf, "bInterfaceProtocol")),
        )
        if cls != ("e0", "01", "01"):
            continue
        dev = os.path.join(os.path.dirname(intf), os.path.basename(intf).split(":")[0])
        ids = f"{read_file(os.path.join(dev, 'idVendor'))}:{read_file(os.path.join(dev, 'idProduct'))}"
        drv = (
            os.path.basename(os.path.realpath(os.path.join(intf, "driver")))
            if os.path.exists(os.path.join(intf, "driver"))
            else None
        )
        entry = f"{ids} ({drv or 'no driver'})"
        if entry not in found:
            found.append(entry)
    return found


def _kernel_bt_errors():
    """Bluetooth lines from the kernel log that point at a missing driver or firmware."""
    rc, out, _ = run(["dmesg"], timeout=10)
    if rc != 0:
        return []
    lines = [
        ln.split("] ", 1)[-1].strip()
        for ln in out.splitlines()
        if re.search(r"bluetooth|btusb|ath3k|hci\d", ln, re.IGNORECASE)
        and re.search(r"fail|error|not found|timeout|unable", ln, re.IGNORECASE)
    ]
    return lines[-5:]


def check_bluetooth(scan_seconds=8):
    if not IS_LINUX:
        return {"working": None}
    # A soft block (e.g. Sony and other vendor laptop drivers) can take the
    # adapter off the bus entirely, so lift it before looking
    if which("rfkill"):
        run(["rfkill", "unblock", "bluetooth"], timeout=10)
    adapters = _bt_adapters()
    if not adapters:
        run(["modprobe", "btusb"], timeout=20)
        deadline = time.monotonic() + 8
        while not adapters and time.monotonic() < deadline:
            time.sleep(1)
            adapters = _bt_adapters()
    res = {"adapter_present": bool(adapters), "adapters": adapters, **_rfkill_state("bluetooth")}
    if not adapters:
        res["working"] = False
        res["usb_devices"] = _usb_bluetooth()
        res["kernel_errors"] = _kernel_bt_errors()
        if res["hard_blocked"]:
            res["detail"] = "blocked by the wireless switch"
        elif res["usb_devices"] or res["kernel_errors"]:
            res["detail"] = "hardware found, driver or firmware missing"
        else:
            res["detail"] = "no bluetooth adapter"
        return res
    hci = adapters[0]
    res["address"] = None
    powered = False
    # Power up the adapter
    if which("btmgmt"):
        run(["btmgmt", "--index", hci[3:], "power", "on"], timeout=10)
    if which("hciconfig"):
        run(["hciconfig", hci, "up"], timeout=10)
        rc, out, _ = run(["hciconfig", hci])
        if rc == 0:
            powered = "UP RUNNING" in out
            m = re.search(r"BD Address: ([0-9A-F:]{17})", out)
            if m:
                res["address"] = m.group(1)
    if which("bluetoothctl"):
        run(["bluetoothctl", "power", "on"], timeout=10)
        rc, out, _ = run(["bluetoothctl", "show"], timeout=10)
        if rc == 0 and "Powered: yes" in out:
            powered = True
            m = re.search(r"Controller ([0-9A-F:]{17})", out)
            if m:
                res["address"] = m.group(1)
    res["powered"] = powered

    devices = None
    if which("bluetoothctl") and powered:
        rc, out, _ = run(
            ["bluetoothctl", "--timeout", str(scan_seconds), "scan", "on"],
            timeout=scan_seconds + 10,
        )
        if rc == 0:
            devices = len(set(re.findall(r"Device ([0-9A-F:]{17})", out)))
    if devices is None and which("hcitool") and powered:
        rc, out, _ = run(["timeout", str(scan_seconds), "hcitool", "-i", hci, "scan"], timeout=scan_seconds + 5)
        if rc in (0, 124):
            devices = len(re.findall(r"([0-9A-F:]{17})", out))
    res["devices_seen"] = devices
    res["working"] = powered
    if not powered:
        res["detail"] = "adapter did not power up"
    elif devices:
        res["detail"] = f"powered, {devices} devices seen"
    else:
        res["detail"] = "powered, no devices seen (none nearby or scan unavailable)"
    return res
