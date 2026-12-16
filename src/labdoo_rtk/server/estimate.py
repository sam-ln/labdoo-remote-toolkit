"""Estimate how long an installation takes, and what limits it.

The data goes   source -> (network) -> laptop: unpack -> disk
and the slowest of these sets the pace. The figures below are rough
real-world rates, not the nominal ones:

  cable             the link speed minus about 6 % (100 Mbit/s: 11.7 MB/s)
  Wi-Fi             about half the link rate the laptop reports; without
                    one: 2.4 GHz 3 MB/s, 5 GHz 12 MB/s
  both on Wi-Fi     every byte goes over the air twice: rates combine
                    like resistors in parallel
  several laptops   share the server's connection
  USB drive         USB 2 30 MB/s; USB 3 100 MB/s from a hard disk,
                    300 MB/s from an SSD
  laptop disk       the speed measured while wiping, else HDD 70 MB/s,
                    SSD 250 MB/s, NVMe 600 MB/s
  unpacking         about 60 MB/s per GHz of the laptop's CPU
After writing, the written data is read back once (check), and the file
systems are checked and resized (about 2 minutes).
"""

import logging

from ..common import fmt
from .i18n import _

log = logging.getLogger(__name__)

MB = 1_000_000
WIFI_BAND_RATE = {"2.4": 3 * MB, "5": 12 * MB, "6": 25 * MB}
DISK_RATE = {"HDD": 70 * MB, "SSD": 250 * MB, "NVMe SSD": 600 * MB, "eMMC": 60 * MB}
FIXED_SECONDS = 120


def link_rate(link):
    """(bytes/s, text) of one side's connection; link from the probe."""
    link = link or {}
    kind = link.get("kind")
    if kind == "ethernet":
        known = isinstance(link.get("speed_mbit"), (int, float)) and link["speed_mbit"] > 0  # -1: unknown
        mbit = link["speed_mbit"] if known else 1000
        return mbit * 0.94 / 8 * MB, _("cable {speed} Mbit/s", speed=mbit) if known else _("cable")
    if kind == "wifi":
        band = link.get("band")
        label = _("Wi-Fi {band} GHz", band=band) if band else _("Wi-Fi")
        if isinstance(link.get("bitrate_mbit"), (int, float)) and link["bitrate_mbit"] > 0:
            return link["bitrate_mbit"] * 0.5 / 8 * MB, f"{label} ({link['bitrate_mbit']:g} Mbit/s)"
        return WIFI_BAND_RATE.get(band, 3 * MB), label
    return None, _("unknown")


def network_rate(server_link, client_link, laptops=1):
    """(bytes/s, server text, laptop text) between server and laptop."""
    s_rate, s_text = link_rate(server_link)
    c_rate, c_text = link_rate(client_link)
    s_rate = s_rate or 117 * MB
    c_rate = c_rate or 3 * MB
    s_share = s_rate / max(1, laptops)
    if (server_link or {}).get("kind") == "wifi" and (client_link or {}).get("kind") == "wifi":
        rate = 1 / (1 / s_share + 1 / c_rate)
    else:
        rate = min(s_share, c_rate)
    return rate, s_text, c_text


def usb_rate(media):
    """(bytes/s, text) of a drive on the laptop."""
    mbit = media.get("usb_mbit")
    hdd = media.get("rotational")
    if mbit is None:
        return (100 * MB if hdd else 300 * MB), (_("internal hard disk") if hdd else _("internal SSD"))
    if mbit <= 480:
        return 30 * MB, _("USB 2") + " - " + (_("hard disk") if hdd else _("SSD or USB drive"))
    return (100 * MB if hdd else 300 * MB), _("USB 3") + " - " + (_("hard disk") if hdd else _("SSD or USB drive"))


def disk_rate(disk, report):
    """(bytes/s, text) the laptop's disk writes at."""
    name = (disk or {}).get("name")
    for d in ((report or {}).get("shred") or {}).get("disks") or []:
        if d.get("disk") == name and d.get("mb_per_s"):
            return d["mb_per_s"] * MB, _(
                "{type}, {speed} MB/s measured while wiping",
                type=(disk or {}).get("type") or _("disk"),
                speed=d["mb_per_s"],
            )
    kind = (disk or {}).get("type") or "HDD"
    return DISK_RATE.get(kind, 70 * MB), _(
        "{type}, about {speed} MB/s", type=kind, speed=int(DISK_RATE.get(kind, 70 * MB) / MB)
    )


def cpu_rate(report):
    ghz = (((report or {}).get("cpu") or {}).get("max_ghz")) or 2.0
    return max(40, min(400, 60 * ghz)) * MB


def estimate(plan, disk, report, source, server_link=None, client_link=None, media=None, laptops=1, verify=True):
    """{"seconds", "bottleneck", "lines": [text]} for an install plan."""
    image = plan.get("image") or {}
    compressed = sum(s["size"] for p in image.get("parts", []) for s in p["slices"])
    written = image.get("data_bytes") or compressed * 2  # partclone data, from the image's headers
    items = [i for lang in (plan.get("content") or {}).get("langs", []) for i in lang["items"]]
    content_bytes = sum(i["size"] for i in items)
    zim_bytes = sum(i["size"] for i in items if i["kind"] == "kiwix")
    lines = []
    if source == "drive":
        src_rate, src_text = usb_rate(media or {})
        src_name = _("the drive")
        lines.append(_("Source: drive on the laptop ({what})", what=src_text))
    else:
        src_rate, s_text, c_text = network_rate(server_link, client_link, laptops)
        src_name = _("the network")
        lines.append(_("Network: server {server}, laptop {laptop}", server=s_text, laptop=c_text))
        if laptops > 1:
            lines.append(_("{n} laptops share the server's connection", n=laptops))
    d_rate, d_text = disk_rate(disk, report)
    lines.append(_("Laptop disk: {what}", what=d_text))
    c_rate = cpu_rate(report)

    t_src = (compressed + content_bytes) / src_rate
    t_disk = (written + content_bytes) / d_rate
    t_cpu = written / c_rate
    # the check reads the written image back once (if chosen); Kiwix files are always checked
    t_check = ((written if image and verify else 0) + zim_bytes) / (d_rate * 1.2)
    t = max(t_src, t_disk, t_cpu) + t_check + (FIXED_SECONDS if image else 30)
    slowest = max((t_src, src_name), (t_disk, _("the laptop's disk")), (t_cpu, _("the laptop's processor")))
    lines.append(
        _(
            "Transfer {size} at about {rate} MB/s; {what} sets the pace.",
            size=fmt.fmt_bytes(compressed + content_bytes),
            rate=f"{(compressed + content_bytes) / max(t_src, t_disk, t_cpu, 1e-9) / MB:.1f}",
            what=slowest[1],
        )
    )
    if source == "drive" and t_disk > t_src:
        lines.append(_("The laptop's disk is slower than the drive."))
    return {"seconds": t, "bottleneck": slowest[1], "lines": lines}


# ---------------------------------------------------------------- the server's own connection


def server_link(client_ip):
    """How this computer reaches a laptop: {"kind", "band", "speed_mbit", ...}."""
    import socket

    import psutil

    info = {"kind": None}
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((client_ip, 9))
        local_ip = s.getsockname()[0]
        s.close()
    except OSError:
        return info
    iface = None
    for name, addrs in psutil.net_if_addrs().items():
        if any(a.address == local_ip for a in addrs):
            iface = name
    if not iface:
        return info
    info["interface"] = iface
    stats = psutil.net_if_stats().get(iface)
    try:
        wifi = is_wifi(iface)
    except Exception:
        log.debug("Wi-Fi check of %s failed", iface, exc_info=True)
        wifi = None
    if wifi:
        info["kind"] = "wifi"
        try:
            info.update(wifi_details(iface) or {})
        except Exception:
            log.debug("Wi-Fi details of %s could not be read", iface, exc_info=True)
        if not info.get("bitrate_mbit") and stats and stats.speed:
            info["bitrate_mbit"] = float(stats.speed)  # the current Wi-Fi rate on Windows and Linux
    elif wifi is False:
        info["kind"] = "ethernet"
        if stats and stats.speed:
            info["speed_mbit"] = stats.speed
    return info


def is_wifi(iface):
    """True for a Wi-Fi adapter, False for another one, None when unknown.
    By the adapter type, not by the name or by netsh (which needs location
    permission on Windows 11 and answers in the system language)."""
    import os
    import sys

    if sys.platform.startswith("linux"):
        return os.path.isdir(f"/sys/class/net/{iface}/wireless") or os.path.exists(f"/sys/class/net/{iface}/phy80211")
    if sys.platform == "win32":
        kind = windows_adapters().get(iface)
        return None if kind is None else kind["type"] == IF_TYPE_IEEE80211
    if sys.platform == "darwin":
        ports = mac_hardware_ports()
        return None if not ports else ports.get(iface) == "wifi"
    return None


def wifi_details(iface):
    """Band and rate of a Wi-Fi adapter, as far as the system tells."""
    import sys

    if sys.platform.startswith("linux"):
        return _linux_wifi(iface)
    if sys.platform == "win32":
        out = _windows_wifi(iface) or {}
        rx = (windows_adapters().get(iface) or {}).get("rx")
        if rx and not out.get("bitrate_mbit"):
            out["bitrate_mbit"] = rx / 1e6
        return out
    if sys.platform == "darwin":
        return _mac_wifi(iface)
    return None


IF_TYPE_IEEE80211 = 71


def windows_adapters():
    """{friendly name: {"type": IfType, "rx": receive link speed in bit/s}}
    from GetAdaptersAddresses (psutil uses the same friendly names)."""
    import ctypes
    from ctypes import wintypes

    class Adapter(ctypes.Structure):
        pass

    Adapter._fields_ = [
        ("Length", wintypes.ULONG),
        ("IfIndex", wintypes.DWORD),
        ("Next", ctypes.POINTER(Adapter)),
        ("AdapterName", ctypes.c_char_p),
        ("FirstUnicastAddress", ctypes.c_void_p),
        ("FirstAnycastAddress", ctypes.c_void_p),
        ("FirstMulticastAddress", ctypes.c_void_p),
        ("FirstDnsServerAddress", ctypes.c_void_p),
        ("DnsSuffix", ctypes.c_wchar_p),
        ("Description", ctypes.c_wchar_p),
        ("FriendlyName", ctypes.c_wchar_p),
        ("PhysicalAddress", ctypes.c_ubyte * 8),
        ("PhysicalAddressLength", wintypes.ULONG),
        ("Flags", wintypes.ULONG),
        ("Mtu", wintypes.ULONG),
        ("IfType", wintypes.ULONG),
        ("OperStatus", ctypes.c_int),
        ("Ipv6IfIndex", wintypes.ULONG),
        ("ZoneIndices", wintypes.ULONG * 16),
        ("FirstPrefix", ctypes.c_void_p),
        ("TransmitLinkSpeed", ctypes.c_uint64),
        ("ReceiveLinkSpeed", ctypes.c_uint64),
    ]
    get = ctypes.windll.iphlpapi.GetAdaptersAddresses
    size = wintypes.ULONG(16384)
    for _attempt in range(4):
        buf = ctypes.create_string_buffer(size.value)
        rc = get(0, 0, None, buf, ctypes.byref(size))  # AF_UNSPEC, no flags
        if rc == 111:  # ERROR_BUFFER_OVERFLOW: size holds the size needed
            continue
        if rc != 0:
            return {}
        break
    else:
        return {}
    out = {}
    p = ctypes.cast(buf, ctypes.POINTER(Adapter))
    while p:
        a = p.contents
        if a.FriendlyName:
            out[a.FriendlyName] = {"type": a.IfType, "rx": a.ReceiveLinkSpeed}
        p = a.Next
    return out


def mac_hardware_ports(text=None):
    """{device: "wifi" or "other"} from networksetup -listallhardwareports."""
    import re
    import subprocess

    if text is None:
        text = (
            subprocess.run(["networksetup", "-listallhardwareports"], capture_output=True, text=True, timeout=10).stdout
            or ""
        )
    out = {}
    for port, dev in re.findall(r"Hardware Port:\s*(.+?)\s*\n\s*Device:\s*(\S+)", text):
        out[dev] = "wifi" if port in ("Wi-Fi", "AirPort") else "other"
    return out


def _band(mhz=None, channel=None):
    if mhz:
        return "2.4" if mhz < 3000 else "5" if mhz < 5950 else "6"
    if channel:
        return "2.4" if channel <= 14 else "5"
    return None


def _linux_wifi(iface):
    import os
    import re
    import subprocess

    if not os.path.isdir(f"/sys/class/net/{iface}/wireless"):
        return None
    out = {}
    try:
        text = subprocess.run(["iw", "dev", iface, "link"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.TimeoutExpired):
        return out
    m = re.search(r"freq:\s*(\d+)", text)
    if m:
        out["band"] = _band(int(m.group(1)))
    m = re.search(r"tx bitrate:\s*([\d.]+)", text)
    if m:
        out["bitrate_mbit"] = float(m.group(1))
    return out


def _windows_wifi(iface):
    import re
    import subprocess

    text = (
        subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
        or ""
    )
    for block in re.split(r"\n\s*\n", text):
        m = re.search(r"^\s*Name\s*:\s*(.+)$", block, re.MULTILINE)
        if not m or m.group(1).strip() != iface:
            continue
        out = {}
        ch = re.search(r"^\s*Channel\s*:\s*(\d+)", block, re.MULTILINE)
        if ch:
            out["band"] = _band(channel=int(ch.group(1)))
        rate = re.search(r"^\s*Receive rate \(Mbps\)\s*:\s*([\d.]+)", block, re.MULTILINE)
        if rate:
            out["bitrate_mbit"] = float(rate.group(1))
        return out
    return None


def _mac_wifi(iface):
    import json
    import subprocess

    data = json.loads(
        subprocess.run(
            ["system_profiler", "SPAirPortDataType", "-json"], capture_output=True, text=True, timeout=20
        ).stdout
        or "{}"
    )
    for entry in data.get("SPAirPortDataType", []):
        for itf in entry.get("spairport_airport_interfaces", []):
            if itf.get("_name") != iface:
                continue
            cur = itf.get("spairport_current_network_information") or {}
            out = {}
            ch = str(cur.get("spairport_network_channel") or "")
            if "5GHz" in ch:
                out["band"] = "5"
            elif "2GHz" in ch or "2.4GHz" in ch:
                out["band"] = "2.4"
            elif "6GHz" in ch:
                out["band"] = "6"
            rate = cur.get("spairport_network_rate")
            if rate:
                out["bitrate_mbit"] = float(rate)
            return out
    return None
