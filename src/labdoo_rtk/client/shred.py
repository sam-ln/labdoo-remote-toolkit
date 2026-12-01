"""Wipe all internal drives except the boot device.

Method per drive type:
  NVMe      nvme format --ses=1 (user data erase), fallback shred
  SSD/eMMC  blkdiscard --secure, fallback shred -n 1 -z, then blkdiscard
  HDD       shred -n 1 -z (one random pass, then zeros)
"""

import logging
import os
import re
import subprocess
import time

from .collectors import storage
from .util import IS_LINUX, clean_env, run, which

log = logging.getLogger(__name__)


class ShredRefused(Exception):
    pass


def plan(exclude_usb=True):
    if not IS_LINUX:
        raise ShredRefused("shred is only supported on Linux")
    if os.geteuid() != 0:
        raise ShredRefused("client is not running as root")
    disks = storage.list_disks(exclude_usb)
    targets = [d for d in disks if d["shred_target"]]
    if not any(d["is_boot_device"] for d in disks):
        # After booting to RAM nothing from the stick may be mounted. That is
        # only safe if USB drives are excluded, so the stick cannot be among
        # the targets. Otherwise refuse rather than guess.
        unsafe = [d for d in targets if d["transport"] == "usb"]
        if not exclude_usb or unsafe:
            raise ShredRefused(
                "boot device could not be determined and USB drives are not "
                "excluded, refusing to shred"
            )
    if not targets:
        raise ShredRefused("no drives to shred")
    return targets


def _release(disk, emit):
    """Unmount partitions and disable swap on the target disk."""
    swaps = (open("/proc/swaps").read() if os.path.exists("/proc/swaps") else "").splitlines()[1:]
    for line in swaps:
        dev = line.split()[0]
        if os.path.basename(dev).startswith(disk["name"]):
            emit(f"swapoff {dev}")
            run(["swapoff", dev])
    with open("/proc/mounts") as f:
        mounts = [ln.split() for ln in f]
    for m in mounts:
        dev = os.path.realpath(m[0]) if m[0].startswith("/dev/") else m[0]
        if dev.startswith("/dev/") and os.path.basename(dev).startswith(disk["name"]):
            emit(f"umount {m[1]}")
            rc, _, err = run(["umount", m[1]])
            if rc != 0:
                run(["umount", "-l", m[1]])


def _stream(cmd, emit, throttle=10.0):
    """Run cmd, forward output lines to emit (rate limited). Return rc."""
    emit("$ " + " ".join(cmd))
    try:
        p = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=clean_env(),
            errors="replace",
        )
    except OSError as exc:
        emit(f"failed to start: {exc}")
        return 126
    last = 0.0
    pending = None
    for line in p.stdout:
        line = line.rstrip()
        if not line:
            continue
        now = time.monotonic()
        if now - last >= throttle or not re.search(r"\d+%|pass \d", line):
            emit(line)
            last = now
            pending = None
        else:
            pending = line
    p.wait()
    if pending:
        emit(pending)
    return p.returncode


def _shred(disk, emit):
    return _stream(["shred", "-v", "-n", "1", "-z", disk["path"]], emit)


def _is_zero_start(path):
    try:
        with open(path, "rb") as f:
            data = f.read(1024 * 1024)
        return not any(data)
    except OSError:
        return None


def wipe_disk(disk, emit):
    name = disk["name"]
    say = lambda s: emit(f"[{name}] {s}")  # noqa: E731
    say(f"start: {disk['type']} {disk.get('model') or ''} {disk['size']}")
    _release(disk, say)
    method = None
    rc = 1
    if disk["type"].startswith("NVMe") and which("nvme"):
        rc = _stream(["nvme", "format", disk["path"], "--ses=1", "--force"], say)
        if rc != 0:
            rc = _stream(["nvme", "format", disk["path"], "--ses=1"], say)
        if rc == 0:
            method = "nvme format (user data erase)"
    if rc != 0 and disk["type"] in ("SSD", "eMMC", "NVMe SSD") and which("blkdiscard"):
        rc = _stream(["blkdiscard", "-s", disk["path"]], say)
        if rc == 0:
            method = "blkdiscard --secure"
    if rc != 0:
        rc = _shred(disk, say)
        if rc == 0:
            method = "shred 1 random pass + zero pass"
            if disk["type"] != "HDD" and which("blkdiscard"):
                run(["blkdiscard", disk["path"]], timeout=3600)
    run(["sync"])
    zero = _is_zero_start(disk["path"]) if rc == 0 else None
    result = {
        "disk": name,
        "path": disk["path"],
        "type": disk["type"],
        "size": disk["size"],
        "serial": disk.get("serial"),
        "ok": rc == 0,
        "method": method,
        "first_mb_zero": zero,
    }
    say("done: " + (method if rc == 0 else f"FAILED rc={rc}"))
    return result


def shred_all(exclude_usb, emit):
    """Wipe all target disks in parallel. Returns list of results."""
    import concurrent.futures

    targets = plan(exclude_usb)
    emit("targets: " + ", ".join(f"{d['name']} ({d['type']}, {d['size']})" for d in targets))
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
        results = list(ex.map(lambda d: wipe_disk(d, emit), targets))
    return results


def power_off(reboot=False):
    run(["sync"])
    if reboot:
        cmds = [["reboot"], ["shutdown", "-r", "now"], ["systemctl", "reboot"]]
    else:
        cmds = [["poweroff"], ["shutdown", "-h", "now"], ["systemctl", "poweroff"], ["halt", "-p"]]
    if not IS_LINUX:
        cmds = [["shutdown", "/r" if reboot else "/s", "/t", "0"]]
    for c in cmds:
        rc, _, _ = run(c, timeout=30)
        if rc == 0:
            return True
    return False
