"""Drives: size, type, SMART status, and detection of the boot device."""

import glob
import json
import logging
import os
import re

from ..util import IS_LINUX, read_file, run

log = logging.getLogger(__name__)

# Mount points used by live systems (antiX, Debian live, generic)
LIVE_MOUNTS = [
    "/live/boot-dev",
    "/live/linux",
    "/live/aufs",
    "/lib/live/mount/medium",
    "/run/live/medium",
    "/run/initramfs/live",
    "/cdrom",
    "/media/cdrom",
    "/",
    "/boot",
    "/boot/efi",
]


def _lsblk():
    rc, out, err = run(
        [
            "lsblk",
            "-J",
            "-b",
            "-o",
            "NAME,KNAME,PATH,SIZE,ROTA,TYPE,TRAN,MODEL,SERIAL,RM,HOTPLUG,MOUNTPOINT,PKNAME,FSTYPE,LABEL",
        ]
    )
    if rc != 0:
        # old util-linux without PATH column
        rc, out, err = run(
            [
                "lsblk",
                "-J",
                "-b",
                "-o",
                "NAME,KNAME,SIZE,ROTA,TYPE,TRAN,MODEL,SERIAL,RM,HOTPLUG,MOUNTPOINT,PKNAME,FSTYPE,LABEL",
            ]
        )
    if rc != 0:
        log.warning("lsblk failed: %s", err.strip())
        return []
    try:
        return json.loads(out).get("blockdevices", [])
    except ValueError:
        return []


def _walk(dev, top):
    yield dev, top
    for child in dev.get("children") or []:
        yield from _walk(child, top)


def _mount_sources():
    """Map mount point -> source device from /proc/mounts."""
    res = {}
    for line in (read_file("/proc/mounts", "") or "").splitlines():
        parts = line.split()
        if len(parts) >= 2:
            res[parts[1].replace("\\040", " ")] = parts[0]
    return res


def _boolish(v):
    return v in (True, 1, "1", "true")


VENTOY_LABELS = ("ventoy", "vtoyefi")


def ventoy_disks(devices):
    """Disks prepared with Ventoy.

    Ventoy creates a data partition labelled "Ventoy" and a small FAT
    partition labelled "VTOYEFI"; while an ISO is in use it is also mapped
    as the device-mapper target "ventoy".
    """
    found = set()
    for disk in devices:
        name = disk.get("kname", disk["name"])
        for node, _ in _walk(disk, disk):
            if node is disk:
                continue
            if (node.get("label") or "").lower() in VENTOY_LABELS:
                found.add(name)
    for dm in glob.glob("/sys/block/dm-*"):
        if (read_file(os.path.join(dm, "dm/name")) or "") != "ventoy":
            continue
        for slave in glob.glob(os.path.join(dm, "slaves", "*")):
            part = os.path.basename(slave)
            parent = os.path.basename(os.path.dirname(os.path.realpath(os.path.join("/sys/class/block", part))))
            found.add(parent if parent != "block" else part)
    return found


def boot_disks(devices=None):
    """Names of whole disks that hold the running system (the USB stick).

    Determined from live-system mount points, the root filesystem and any
    mounted partition on a removable device. Returns a set of kernel names
    like {"sdb"}.
    """
    if devices is None:
        devices = _lsblk()
    mounts = _mount_sources()
    sources = set()
    for mp in LIVE_MOUNTS:
        src = mounts.get(mp)
        if src and src.startswith("/dev/"):
            sources.add(os.path.realpath(src))
    # antiX writes the boot device name here
    txt = read_file("/live/config/initrd.out") or ""
    for m in re.finditer(r"^BOOT_DEV\w*=['\"]?(/dev/[A-Za-z0-9]+)", txt, re.M):
        sources.add(m.group(1))
    boot = set()
    for disk in devices:
        for node, top in _walk(disk, disk):
            path = "/dev/" + node.get("kname", node["name"])
            if path in sources or node.get("mountpoint") in LIVE_MOUNTS[:7]:
                boot.add(top.get("kname", top["name"]))
    # Ventoy sticks, also after booting to RAM when nothing is mounted
    boot |= ventoy_disks(devices)
    # Loop devices (squashfs) map back to a file on the stick, which is
    # already covered by /live/boot-dev. As a last resort, if nothing was
    # found treat removable USB disks with a mounted partition as boot.
    if not boot:
        for disk in devices:
            if disk.get("tran") == "usb":
                for node, top in _walk(disk, disk):
                    if node.get("mountpoint"):
                        boot.add(disk.get("kname", disk["name"]))
    return boot


def _smart(path, is_nvme):
    rc, out, err = run(["smartctl", "-j", "-H", "-A", "-i", path], timeout=60)
    if rc == 127:
        return {"available": False, "error": "smartctl not installed"}
    try:
        data = json.loads(out)
    except ValueError:
        return {"available": False, "error": (err or out).strip()[:200]}
    if rc & 0b11 and "smart_status" not in data:
        # bit 0: command line, bit 1: device open failed; try USB bridges
        rc2, out2, _ = run(["smartctl", "-j", "-d", "sat", "-H", "-A", "-i", path], timeout=60)
        try:
            data = json.loads(out2)
        except ValueError:
            pass
    res = {"available": "smart_status" in data}
    if "smart_status" in data:
        res["passed"] = bool(data["smart_status"].get("passed"))
    msgs = [m.get("string") for m in data.get("smartctl", {}).get("messages", []) if m.get("string")]
    if msgs:
        res["messages"] = msgs
    if data.get("power_on_time"):
        res["power_on_hours"] = data["power_on_time"].get("hours")
    if data.get("power_cycle_count") is not None:
        res["power_cycles"] = data["power_cycle_count"]
    if data.get("temperature"):
        res["temperature_c"] = data["temperature"].get("current")
    if data.get("rotation_rate") is not None:
        res["rotation_rate"] = data["rotation_rate"]

    attrs = {}
    for a in data.get("ata_smart_attributes", {}).get("table", []):
        attrs[a.get("id")] = a
    watch = {
        5: "reallocated_sectors",
        187: "reported_uncorrectable",
        188: "command_timeout",
        197: "pending_sectors",
        198: "offline_uncorrectable",
        199: "crc_errors",
    }
    warn = []
    for aid, key in watch.items():
        if aid in attrs:
            raw = attrs[aid].get("raw", {}).get("value", 0)
            res[key] = raw
            if aid in (5, 187, 197, 198) and raw:
                warn.append(f"{key}={raw}")
        if aid in attrs and attrs[aid].get("when_failed"):
            warn.append(f"attribute {aid} failed ({attrs[aid]['when_failed']})")
    # Wear indicator on SATA SSDs (vendor specific)
    for aid in (177, 231, 233, 202, 169):
        if aid in attrs:
            res["wear_attribute"] = {
                "id": aid,
                "name": attrs[aid].get("name"),
                "normalized": attrs[aid].get("value"),
            }
            break

    nv = data.get("nvme_smart_health_information_log")
    if nv:
        res["percentage_used"] = nv.get("percentage_used")
        res["media_errors"] = nv.get("media_errors")
        res["critical_warning"] = nv.get("critical_warning")
        res["available_spare"] = nv.get("available_spare")
        if nv.get("critical_warning"):
            warn.append(f"critical_warning={nv['critical_warning']}")
        if nv.get("media_errors"):
            warn.append(f"media_errors={nv['media_errors']}")
        if (nv.get("percentage_used") or 0) >= 100:
            warn.append("NVMe wear >= 100%")
    res["warnings"] = warn
    if res.get("available"):
        res["verdict"] = "FAILED" if not res.get("passed") else ("WARNING" if warn else "OK")
    else:
        res["verdict"] = "unavailable"
    return res


def _kind(dev):
    name = dev.get("kname", dev["name"])
    if name.startswith("nvme"):
        return "NVMe SSD"
    if name.startswith("mmcblk"):
        return "eMMC"
    if _boolish(dev.get("rota")):
        return "HDD"
    return "SSD"


def human_size(n):
    if n is None:
        return None
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000


def list_disks(exclude_usb=False):
    """All whole disks with boot/target flags (no SMART)."""
    if not IS_LINUX:
        return []
    devices = _lsblk()
    boot = boot_disks(devices)
    disks = []
    for d in devices:
        if d.get("type") != "disk":
            continue
        kname = d.get("kname", d["name"])
        if kname.startswith(("loop", "ram", "zram", "sr", "fd", "dm-", "md")):
            continue
        if kname.startswith("mmcblk") and re.search(r"boot\d|rpmb", kname):
            continue
        size = int(d["size"]) if d.get("size") is not None else 0
        if size == 0:
            continue  # card reader without card
        tran = d.get("tran")
        is_boot = kname in boot
        disks.append(
            {
                "name": kname,
                "path": d.get("path") or f"/dev/{kname}",
                "model": (d.get("model") or "").strip() or None,
                "serial": (d.get("serial") or "").strip() or None,
                "size_bytes": size,
                "size": human_size(size),
                "type": _kind(d),
                "transport": tran,
                "removable": _boolish(d.get("rm")) or _boolish(d.get("hotplug")),
                "is_boot_device": is_boot,
                "shred_target": not is_boot and not (exclude_usb and tran == "usb"),
                "partitions": [
                    {
                        "name": c.get("kname", c["name"]),
                        "fstype": c.get("fstype"),
                        "label": c.get("label"),
                        "mountpoint": c.get("mountpoint"),
                    }
                    for c in (d.get("children") or [])
                ],
            }
        )
    return disks


def collect(exclude_usb=False):
    if not IS_LINUX:
        return {"disks": [], "boot_device": None}
    disks = list_disks(exclude_usb)
    for d in disks:
        if d["is_boot_device"]:
            d["smart"] = {"verdict": "skipped (boot device)"}
        else:
            d["smart"] = _smart(d["path"], d["type"].startswith("NVMe"))
    boot = [d["name"] for d in disks if d["is_boot_device"]]
    internal = [d for d in disks if not d["is_boot_device"]]
    return {
        "disks": disks,
        "boot_device": ", ".join(boot) or None,
        "internal_total_bytes": sum(d["size_bytes"] for d in internal),
        "internal_total": human_size(sum(d["size_bytes"] for d in internal)),
    }
