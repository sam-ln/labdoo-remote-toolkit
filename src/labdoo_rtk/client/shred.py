"""Wipe all internal drives except the boot device.

Default: overwrite every drive with random data, 3 passes (shred, as
Labdoo's Labtix does). The
server can change the number of passes, write zeros instead of random
data, add a final zero pass, and ask for the drive's built-in erase on
SSDs:

  NVMe      nvme format (crypto erase if supported, else user data erase)
  SATA SSD  ATA Secure Erase (hdparm), enhanced if supported
  eMMC      blkdiscard --secure

If the built-in erase is not available or fails, the drive is overwritten.
"""

import concurrent.futures
import json
import logging
import os
import re
import subprocess
import threading
import time

from .collectors import storage
from .util import IS_LINUX, clean_env, run, which

log = logging.getLogger(__name__)

DEFAULTS = {"passes": 3, "pattern": "random", "zero_pass": False, "secure_erase": False}
ATA_PASSWORD = "labdoo"


class ShredRefused(Exception):
    pass


def options(msg=None):
    """Shred options from a server command, with defaults for missing values."""
    msg = msg or {}
    o = dict(DEFAULTS)
    try:
        o["passes"] = max(1, min(35, int(msg.get("passes", o["passes"]))))
    except (TypeError, ValueError):
        pass
    if msg.get("pattern") in ("random", "zeros"):
        o["pattern"] = msg["pattern"]
    o["zero_pass"] = bool(msg.get("zero_pass", False)) and o["pattern"] == "random"
    o["secure_erase"] = bool(msg.get("secure_erase", False))
    return o


def describe(o):
    txt = f"{o['passes']}x {'random data' if o['pattern'] == 'random' else 'zeros'}"
    if o["zero_pass"]:
        txt += " + zero pass"
    if o["secure_erase"]:
        txt += ", built-in erase on SSDs"
    return txt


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


def select(targets, only=None):
    """The planned targets, or only the named ones (sda, /dev/sda)."""
    if not only:
        return targets
    names = {os.path.basename(str(n)) for n in only}
    unknown = names - {d["name"] for d in targets}
    if unknown:
        raise ShredRefused("not a drive to wipe: " + ", ".join(sorted(unknown)))
    return [d for d in targets if d["name"] in names]


def _on_disk(dev, name):
    """True for the disk itself and its partitions (sda, sda1, nvme0n1p2), not sdaa."""
    part = r"(p\d+)?" if name[-1:].isdigit() else r"(\d+)?"
    return re.fullmatch(re.escape(name) + part, os.path.basename(dev)) is not None


def _release(disk, emit):
    """Unmount partitions and disable swap on the target disk."""
    swaps = (open("/proc/swaps").read() if os.path.exists("/proc/swaps") else "").splitlines()[1:]
    for line in swaps:
        dev = line.split()[0]
        if _on_disk(dev, disk["name"]):
            emit(f"swapoff {dev}")
            run(["swapoff", dev])
    with open("/proc/mounts") as f:
        mounts = [ln.split() for ln in f]
    for m in mounts:
        dev = os.path.realpath(m[0]) if m[0].startswith("/dev/") else m[0]
        if dev.startswith("/dev/") and _on_disk(dev, disk["name"]):
            emit(f"umount {m[1]}")
            rc, _, err = run(["umount", m[1]])
            if rc != 0:
                run(["umount", "-l", m[1]])


def _stream(cmd, emit, on_line=None, estimate_s=None, on_time=None, throttle=10.0, stop=None):
    """Run cmd, forward output lines to emit (rate limited) and to on_line.
    With estimate_s, on_time(elapsed/estimate) is called every 2 s while
    the command runs (for commands that print no progress). When the
    stop event is set, the command is terminated. Return rc."""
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
    done = threading.Event()
    if estimate_s and on_time:
        start = time.monotonic()

        def tick():
            while not done.wait(2):
                on_time(min(0.99, (time.monotonic() - start) / estimate_s))

        threading.Thread(target=tick, daemon=True).start()
    if stop is not None:

        def watch():
            while not done.is_set():
                if stop.wait(0.5):
                    if p.poll() is None:
                        emit("stopping")
                        p.terminate()
                    return

        threading.Thread(target=watch, daemon=True).start()
    last = 0.0
    pending = None
    for line in p.stdout:
        line = line.rstrip()
        if not line:
            continue
        if on_line:
            on_line(line)
        now = time.monotonic()
        if now - last >= throttle or not re.search(r"\d+%|pass \d", line):
            emit(line)
            last = now
            pending = None
        else:
            pending = line
    p.wait()
    done.set()
    if pending:
        emit(pending)
    return p.returncode


PASS_RE = re.compile(r"pass (\d+)/(\d+)")
PCT_RE = re.compile(r"(\d+)%\s*$")


def shred_progress(line):
    """Fraction done from a `shred -v` line, e.g.
    'shred: /dev/sda: pass 2/3 (random)...4.0GiB/10GiB 40%'."""
    m = PASS_RE.search(line)
    if not m:
        return None
    done, total = int(m.group(1)) - 1, int(m.group(2))
    pct = PCT_RE.search(line)
    frac = int(pct.group(1)) / 100 if pct else 0.0
    return min(1.0, (done + frac) / total) if total else None


def overwrite(disk, o, say, progress, stop=None):
    """Overwrite the whole disk as configured. Returns (rc, method)."""
    path = disk["path"]
    if o["pattern"] == "zeros":
        for i in range(o["passes"]):
            n = o["passes"]
            if stop is not None and stop.is_set():
                return 1, None
            rc = _stream(
                ["shred", "-v", "-n", "0", "-z", path],
                say,
                on_line=lambda ln, i=i: _set(progress, shred_progress(ln), lambda f: (i + f) / n),
                stop=stop,
            )
            if rc != 0:
                return rc, None
        return 0, f"overwrite {o['passes']}x zeros"
    cmd = ["shred", "-v", "-n", str(o["passes"])] + (["-z"] if o["zero_pass"] else []) + [path]
    rc = _stream(cmd, say, on_line=lambda ln: _set(progress, shred_progress(ln)), stop=stop)
    method = f"overwrite {o['passes']}x random" + (" + zeros" if o["zero_pass"] else "")
    return rc, (method if rc == 0 else None)


def _set(progress, frac, scale=None):
    if frac is not None:
        progress(scale(frac) if scale else frac)


# ------------------------------------------------------------ built-in erase


def ata_security(path):
    """Parse the security section of `hdparm -I`."""
    rc, out, _ = run(["hdparm", "-I", path], timeout=30)
    if rc != 0 or "Security:" not in out:
        return None
    sec = out.split("Security:", 1)[1]
    sec = sec.split("Logical Unit WWN", 1)[0].split("Checksum", 1)[0]
    info = {
        "supported": bool(re.search(r"^\s*supported\s*$", sec, re.M)),
        "enabled": bool(re.search(r"^\s*enabled\s*$", sec, re.M)),
        "frozen": bool(re.search(r"^\s*frozen\s*$", sec, re.M)),
        "locked": bool(re.search(r"^\s*locked\s*$", sec, re.M)),
        "enhanced": bool(re.search(r"^\s*supported: enhanced erase", sec, re.M)),
    }
    m = re.search(r"(\d+)min for SECURITY ERASE UNIT", sec)
    info["minutes"] = int(m.group(1)) if m else None
    m = re.search(r"(\d+)min for ENHANCED SECURITY ERASE UNIT", sec)
    info["enhanced_minutes"] = int(m.group(1)) if m else None
    return info


def _ata_erase(disk, say, progress):
    if not which("hdparm"):
        say("hdparm not installed")
        return 1, None
    path = disk["path"]
    sec = ata_security(path)
    if not sec or not sec["supported"]:
        say("ATA Secure Erase not supported")
        return 1, None
    if sec["frozen"]:
        say("drive security is frozen by the BIOS, cannot use ATA Secure Erase")
        return 1, None
    if sec["locked"]:
        say("drive is locked with an unknown password")
        return 1, None
    enhanced = sec["enhanced"]
    minutes = (sec["enhanced_minutes"] if enhanced else sec["minutes"]) or 2
    rc = _stream(["hdparm", "--user-master", "u", "--security-set-pass", ATA_PASSWORD, path], say)
    if rc != 0:
        return rc, None
    flag = "--security-erase-enhanced" if enhanced else "--security-erase"
    rc = _stream(
        ["hdparm", "--user-master", "u", flag, ATA_PASSWORD, path],
        say,
        estimate_s=minutes * 60,
        on_time=progress,
    )
    if rc != 0:
        # never leave the drive locked with our password
        _stream(["hdparm", "--user-master", "u", "--security-disable", ATA_PASSWORD, path], say)
        return rc, None
    return 0, "ATA Secure Erase" + (" (enhanced)" if enhanced else "")


def _nvme_erase(disk, say, progress):
    if not which("nvme"):
        say("nvme-cli not installed")
        return 1, None
    ses = 1
    rc, out, _ = run(["nvme", "id-ctrl", "-o", "json", disk["path"]], timeout=30)
    try:
        if json.loads(out).get("fna", 0) & 0x4:
            ses = 2  # cryptographic erase supported
    except ValueError:
        pass
    progress(None)
    rc = _stream(["nvme", "format", disk["path"], f"--ses={ses}", "--force"], say)
    if rc != 0:
        rc = _stream(["nvme", "format", disk["path"], f"--ses={ses}"], say)
    if rc != 0 and ses == 2:
        ses = 1
        rc = _stream(["nvme", "format", disk["path"], "--ses=1", "--force"], say)
    return rc, ("nvme format (" + ("crypto erase" if ses == 2 else "user data erase") + ")") if rc == 0 else None


def _emmc_erase(disk, say, progress):
    if not which("blkdiscard"):
        return 1, None
    progress(None)
    rc = _stream(["blkdiscard", "-s", disk["path"]], say)
    return rc, ("blkdiscard --secure" if rc == 0 else None)


def secure_erase(disk, say, progress):
    t = disk["type"]
    if t.startswith("NVMe"):
        return _nvme_erase(disk, say, progress)
    if t == "eMMC":
        return _emmc_erase(disk, say, progress)
    if t == "SSD":
        return _ata_erase(disk, say, progress)
    return 1, None


def unfreeze(targets, emit):
    """BIOSes freeze ATA security at boot; a short suspend usually lifts
    it. Done once, only if a SATA SSD is frozen."""
    frozen = [d for d in targets if d["type"] == "SSD" and (ata_security(d["path"]) or {}).get("frozen")]
    if not frozen or not which("rtcwake"):
        return
    emit("ATA security frozen on " + ", ".join(d["name"] for d in frozen) + ": suspending for 5 s to unfreeze")
    run(["sync"])
    run(["rtcwake", "-m", "mem", "-s", "5"], timeout=120)
    time.sleep(5)


# ------------------------------------------------------------ main


def _is_zero_start(path):
    try:
        with open(path, "rb") as f:
            data = f.read(1024 * 1024)
        return not any(data)
    except OSError:
        return None


def uptime():
    try:
        with open("/proc/uptime") as f:
            return float(f.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


KERNEL_TS = re.compile(r"^\[\s*(\d+\.\d+)\]")
KERNEL_IO_ERROR = re.compile(r"I/O error|Medium Error|medium error|Unrecovered (read|write) error")


def kernel_io_errors(name, since):
    """Kernel log lines about I/O errors on this disk since the given uptime."""
    if since is None:
        return []
    rc, out, _err = run(["dmesg"], timeout=30)
    if rc != 0:
        return []
    word = re.compile(r"\b" + re.escape(name) + r"\b")
    lines = []
    for line in out.splitlines():
        m = KERNEL_TS.match(line)
        if m and float(m.group(1)) >= since and word.search(line) and KERNEL_IO_ERROR.search(line):
            lines.append(line.strip())
    return lines


SHRED_ERROR = re.compile(r"error writing at offset|Input/output error")


def wipe_disk(disk, o, emit, progress=lambda f: None, stop=None):
    name = disk["name"]
    write_errors = [0]

    def say(text):
        if SHRED_ERROR.search(text):
            write_errors[0] += 1
        emit(f"[{name}] {text}")

    stopped = lambda: stop is not None and stop.is_set()  # noqa: E731
    rc, method = 1, None
    speed = None
    started_up = uptime()
    began = not stopped()
    if not began:
        say("not started, the wipe was stopped")
    else:
        say(f"start: {disk['type']} {disk.get('model') or ''} {disk['size']}")
        _release(disk, say)
        if o["secure_erase"] and disk["type"] != "HDD":
            # the built-in erase is not interrupted: a killed ATA erase can
            # leave the drive locked
            rc, method = secure_erase(disk, say, progress)
            if rc != 0 and not stopped():
                say("built-in erase not possible, overwriting instead")
        if rc != 0 and not stopped():
            progress(0.0)
            t0 = time.monotonic()
            rc, method = overwrite(disk, o, say, progress, stop)
            seconds = time.monotonic() - t0
            if rc == 0 and seconds > 0 and disk.get("size_bytes"):
                passes = o["passes"] + (1 if o["zero_pass"] else 0)
                speed = round(disk["size_bytes"] * passes / seconds / 1e6, 1)
    run(["sync"])
    zero_last = o["pattern"] == "zeros" or o["zero_pass"]
    result = {
        "disk": name,
        "path": disk["path"],
        "type": disk["type"],
        "size": disk["size"],
        "serial": disk.get("serial"),
        "ok": rc == 0,
        "stopped": rc != 0 and stopped(),
        "method": method,
        "first_mb_zero": _is_zero_start(disk["path"]) if rc == 0 and zero_last else None,
    }
    if speed:
        result["mb_per_s"] = speed
    if began:
        kernel = kernel_io_errors(name, started_up)
        result["io_errors"] = max(len(kernel), write_errors[0])
        if kernel:
            result["io_error_lines"] = kernel[:5]
        # new bad sectors often show up only after everything was written once
        result["smart_after"] = storage.smart(disk["path"], disk["type"].startswith("NVMe"))
        say(f"SMART after the wipe: {result['smart_after'].get('verdict')}"
            + (f", {result['io_errors']} I/O errors" if result["io_errors"] else "")
            + (f", {speed} MB/s" if speed else ""))
    if rc == 0:
        progress(1.0)
    say("done: " + (method if rc == 0 else "stopped" if result["stopped"] else f"FAILED rc={rc}"))
    return result


def shred_all(exclude_usb, emit, o=None, on_progress=None, stop=None, only=None):
    """Wipe all target disks (or only the named ones) in parallel.
    on_progress(fraction, detail, eta) is called on every change (fraction
    None while unknown, eta = estimated seconds left or None). Returns the
    list of results."""
    o = o or options()
    targets = select(plan(exclude_usb), only)
    emit("targets: " + ", ".join(f"{d['name']} ({d['type']}, {d['size']})" for d in targets))
    emit("method: " + describe(o))
    if o["secure_erase"]:
        unfreeze(targets, emit)
    state = {d["name"]: 0.0 for d in targets}
    started = {}
    sizes = {d["name"]: d["size_bytes"] or 1 for d in targets}
    lock = threading.Lock()

    def progress_for(name):
        def set_(frac):
            with lock:
                now = time.monotonic()
                if frac is not None and frac > 0 and name not in started:
                    started[name] = now
                state[name] = frac
                known = [n for n, f in state.items() if f is not None]
                total = sum(sizes[n] for n in known)
                overall = sum(sizes[n] * state[n] for n in known) / total if known else None
                detail = ", ".join(f"{n} {'…' if f is None else f'{f * 100:.0f}%'}" for n, f in state.items())
                eta = estimate_left(state, started, now)
            if on_progress:
                on_progress(overall, detail, eta)

        return set_

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
        results = list(ex.map(lambda d: wipe_disk(d, o, emit, progress_for(d["name"]), stop), targets))
    return results


def estimate_left(state, started, now, min_elapsed=20):
    """Seconds until the last drive is done, from each drive's speed so far.
    None while a drive's progress is unknown or too little is done yet."""
    left = 0.0
    for name, f in state.items():
        if f is None:
            return None
        if f >= 1:
            continue
        t0 = started.get(name)
        if t0 is None or f < 0.002 or now - t0 < min_elapsed:
            return None
        left = max(left, (now - t0) * (1 - f) / f)
    return round(left)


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
