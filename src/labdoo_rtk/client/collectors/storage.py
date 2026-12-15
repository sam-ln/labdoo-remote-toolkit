"""Drives: size, type, SMART status, and detection of the boot device."""

import glob
import json
import logging
import os
import re
import time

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
    for m in re.finditer(r"^BOOT_DEV\w*=['\"]?(/dev/[A-Za-z0-9]+)", txt, re.MULTILINE):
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


def _smartctl(args, path, dtype=None):
    """Run smartctl -j with args; returns (rc, data dict or None, raw text)."""
    rc, out, err = run(["smartctl", "-j"] + (["-d", dtype] if dtype else []) + args + [path], timeout=60)
    try:
        return rc, json.loads(out), out
    except ValueError:
        return rc, None, (err or out)


def smart(path, is_nvme):
    """SMART health and the values the server judges."""
    # SATA: also the error log and the device statistics (wear of SSDs)
    extra = [] if is_nvme else ["-l", "error", "-l", "devstat"]
    rc, data, raw = _smartctl(["-H", "-A", "-i"] + extra, path)
    if rc == 127:
        return {"available": False, "error": "smartctl not installed"}
    if data is None:
        return {"available": False, "error": (raw or "").strip()[:200]}
    dtype = None
    if rc & 0b11 and "smart_status" not in data:
        # bit 0: command line, bit 1: device open failed; try USB bridges
        _rc2, data2, _ = _smartctl(["-H", "-A", "-i"] + extra, path, "sat")
        if data2 is not None:
            data, dtype = data2, "sat"
    res = {"available": "smart_status" in data}
    if dtype:
        res["device_type"] = dtype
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
        10: "spin_retries",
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
            if aid in (5, 10, 187, 197, 198) and raw:
                warn.append(f"{key}={raw}")
    for aid, a in attrs.items():
        if a.get("when_failed"):
            res.setdefault("failed_attributes", []).append(aid)
            warn.append(f"attribute {aid} failed ({a['when_failed']})")
    # Wear indicator on SATA SSDs (vendor specific)
    for aid in (177, 231, 233, 202, 169):
        if aid in attrs:
            res["wear_attribute"] = {
                "id": aid,
                "name": attrs[aid].get("name"),
                "normalized": attrs[aid].get("value"),
            }
            break

    # errors the drive logged itself (SATA)
    log_summary = (data.get("ata_smart_error_log") or {}).get("summary") or {}
    if isinstance(log_summary.get("count"), int):
        res["error_log_count"] = log_summary["count"]
    # standard wear indicator of SATA SSDs (device statistics)
    for page in (data.get("ata_device_statistics") or {}).get("pages") or []:
        for entry in page.get("table") or []:
            if entry.get("name") == "Percentage Used Endurance Indicator" and isinstance(entry.get("value"), int):
                res["percentage_used"] = entry["value"]

    nv = data.get("nvme_smart_health_information_log")
    if nv:
        res["percentage_used"] = nv.get("percentage_used")
        res["media_errors"] = nv.get("media_errors")
        res["critical_warning"] = nv.get("critical_warning")
        res["available_spare"] = nv.get("available_spare")
        res["error_log_entries"] = nv.get("num_err_log_entries")
        if nv.get("critical_warning"):
            warn.append(f"critical_warning={nv['critical_warning']}")
        if nv.get("media_errors"):
            warn.append(f"media_errors={nv['media_errors']}")
    if (res.get("percentage_used") or 0) >= 90:
        warn.append(f"wear {res['percentage_used']} %")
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
            d["smart"] = smart(d["path"], d["type"].startswith("NVMe"))
    boot = [d["name"] for d in disks if d["is_boot_device"]]
    internal = [d for d in disks if not d["is_boot_device"]]
    return {
        "disks": disks,
        "boot_device": ", ".join(boot) or None,
        "internal_total_bytes": sum(d["size_bytes"] for d in internal),
        "internal_total": human_size(sum(d["size_bytes"] for d in internal)),
    }


# ---------------------------------------------------------------- self-test

# ATA self-test status (upper 4 bits of the status byte)
ATA_SELFTEST = {
    0: "passed",
    1: "aborted",  # by the host
    2: "aborted",  # interrupted by a reset
    3: "failed",  # fatal error
    4: "failed",
    5: "failed",  # electrical
    6: "failed",  # servo/seek
    7: "failed",  # read failure
    8: "failed",  # handling damage
}
# NVMe self-test result codes
NVME_SELFTEST = {
    0: "passed",
    1: "aborted",
    2: "aborted",
    3: "aborted",
    4: "aborted",
    5: "failed",
    6: "failed",
    7: "failed",
    8: "aborted",
    9: "aborted",
}
SELFTEST_TIMEOUT_MIN = 15


def selftest_targets(storage_report):
    """Internal drives whose SMART can be read (the stick is skipped)."""
    return [
        d
        for d in (storage_report or {}).get("disks") or []
        if not d.get("is_boot_device") and (d.get("smart") or {}).get("available")
    ]


def _selftest_state(path, dtype):
    """(running, remaining percent, data) from the drive's capabilities and self-test log."""
    _rc, data, _ = _smartctl(["-c", "-l", "selftest"], path, dtype)
    data = data or {}
    st = (data.get("ata_smart_data") or {}).get("self_test") or {}
    status = (st.get("status") or {}).get("value")
    if isinstance(status, int) and status >> 4 == 0xF:
        return True, st["status"].get("remaining_percent"), data
    nv = data.get("nvme_self_test_log") or {}
    if (nv.get("current_self_test_operation") or {}).get("value"):
        done = nv.get("current_self_test_completion_percent")
        return True, (100 - done) if isinstance(done, int) else None, data
    return False, None, data


def _selftest_result(data, start_hours):
    """Result of the newest short self-test in the log, if it is from this run."""
    ata = ((data.get("ata_smart_self_test_log") or {}).get("standard") or {}).get("table") or []
    if ata:
        e = ata[0]
        hours = e.get("lifetime_hours")
        if start_hours is not None and start_hours > 0xFFFF:
            start_hours &= 0xFFFF  # the ATA log keeps 16 bits of the hours
        if start_hours is not None and isinstance(hours, int) and hours < start_hours:
            return None
        status = e.get("status") or {}
        res = {"result": ATA_SELFTEST.get((status.get("value") or 0) >> 4, "failed"), "text": status.get("string")}
        if e.get("lba") is not None and res["result"] == "failed":
            res["first_error_lba"] = e["lba"]
        return res
    nv = (data.get("nvme_self_test_log") or {}).get("table") or []
    if nv:
        e = nv[0]
        hours = e.get("power_on_hours")
        if start_hours is not None and isinstance(hours, int) and hours < start_hours:
            return None
        code = (e.get("self_test_result") or {}).get("value")
        res = {"result": NVME_SELFTEST.get(code, "failed"), "text": (e.get("self_test_result") or {}).get("string")}
        if e.get("lba") is not None and res["result"] == "failed":
            res["first_error_lba"] = e["lba"]
        return res
    return None


def start_selftests(disks, say=lambda s: None):
    """Start the short SMART self-test on each drive. The drive tests
    itself (a read scan of part of the surface, 1-2 minutes); the
    computer can do other things meanwhile. Returns the running tests."""
    running = []
    for d in disks:
        s = d.get("smart") or {}
        dtype = s.get("device_type")
        rc, data, raw = _smartctl(["-t", "short"], d["path"], dtype)
        msgs = " ".join(m.get("string", "") for m in ((data or {}).get("smartctl") or {}).get("messages") or [])
        entry = {
            "disk": d["name"],
            "serial": d.get("serial"),
            "path": d["path"],
            "device_type": dtype,
            "start_hours": s.get("power_on_hours"),
            "started": time.monotonic(),
        }
        if rc & 0b111 or "not supported" in msgs.lower():
            entry.update(result="unsupported", text=(msgs or raw or f"smartctl rc={rc}").strip()[:200])
            say(f"{d['name']}: self-test not possible ({entry['text']})")
        else:
            say(f"{d['name']}: short self-test started")
        running.append(entry)
    return running


def abort_selftests(running):
    """Stop self-tests that are still running (smartctl -X)."""
    for e in running:
        if "result" not in e:
            _smartctl(["-X"], e["path"], e.get("device_type"))
            e.update(result="aborted", text="stopped")


def wait_selftests(
    running, progress=lambda pct: None, timeout_min=SELFTEST_TIMEOUT_MIN, poll_s=10, sleep=time.sleep, stop=None
):
    """Wait for the self-tests from start_selftests and return their results
    (list of dicts: disk, serial, result, text, first_error_lba)."""
    deadline = time.monotonic() + timeout_min * 60
    pending = [e for e in running if "result" not in e]
    while pending:
        if stop is not None and stop.is_set():
            break  # the caller aborts the tests
        remaining = []
        for e in pending:
            busy, left, data = _selftest_state(e["path"], e["device_type"])
            if busy:
                remaining.append(left if isinstance(left, int) else 100)
                continue
            res = _selftest_result(data, e.get("start_hours"))
            e.update(res or {"result": "aborted", "text": "no result in the self-test log"})
        pending = [e for e in pending if "result" not in e]
        if not pending:
            break
        if time.monotonic() > deadline:
            for e in pending:
                e.update(result="timeout", text=f"not finished after {timeout_min} min")
            break
        progress(100 - max(remaining) if remaining else None)
        if stop is not None:
            stop.wait(poll_s)
        else:
            sleep(poll_s)
    keep = ("disk", "serial", "result", "text", "first_error_lba")
    return [{k: e[k] for k in keep if e.get(k) is not None} for e in running]
