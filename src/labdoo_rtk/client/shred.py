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

A wipe can be paused and resumed: every pass is its own `shred` run, the
progress lines give the bytes written, and a resumed pass starts at the
last position through a loop device that begins there (`losetup -o`).
The state ({"options", "disks": {name: {"serial", "size_bytes", "pass",
"offset", "done", "method"}}}) goes to the server as checkpoints.
"""

import concurrent.futures
import copy
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path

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
            raise ShredRefused("boot device could not be determined and USB drives are not excluded, refusing to shred")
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
    swaps = (Path("/proc/swaps").read_text() if os.path.exists("/proc/swaps") else "").splitlines()[1:]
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


SIZE_RE = re.compile(r"\.\.\.\s*(\d+(?:\.\d+)?)\s*([KMGTPE]i?B|B)/")
UNITS = {"B": 1}
for _i, _p in enumerate("KMGTPE", 1):
    UNITS[f"{_p}iB"] = 1024**_i
    UNITS[f"{_p}B"] = 1000**_i
MIB = 1024 * 1024


def written_bytes(line):
    """Bytes surely written, from a `shred -v` line ('...4.0GiB/10GiB 40%'),
    or None. The shown value is rounded: one step of its last digit is
    taken off, then it is rounded down to whole MiB."""
    m = SIZE_RE.search(line)
    if not m:
        return None
    value, unit = m.group(1), UNITS.get(m.group(2), 1)
    step = 0.1 if "." in value else 1.0
    safe = max(0.0, float(value) - step) * unit
    return int(safe) // MIB * MIB


def pass_list(o):
    """The passes as written: "random" or "zeros" each."""
    if o["pattern"] == "zeros":
        return ["zeros"] * o["passes"]
    return ["random"] * o["passes"] + (["zeros"] if o["zero_pass"] else [])


def method_text(o):
    if o["pattern"] == "zeros":
        return f"overwrite {o['passes']}x zeros"
    return f"overwrite {o['passes']}x random" + (" + zeros" if o["zero_pass"] else "")


def _loop_from(path, offset, say):
    """A loop device over the drive from offset on, or None."""
    rc, out, err = run(["losetup", "-f", "--show", "-o", str(offset), path], timeout=60)
    dev = out.strip() if rc == 0 else ""
    if not dev.startswith("/dev/loop"):
        say(f"cannot start at {offset // MIB} MiB ({(err or out).strip()}): this pass starts again from the beginning")
        return None
    return dev


def overwrite(disk, o, say, progress, stop=None, start=None, checkpoint=None):
    """Overwrite the whole disk as configured, one `shred` run per pass.
    start: {"pass", "offset"} to go on from; checkpoint({"pass", "offset"})
    is called as the passes go on. Returns (rc, method)."""
    path = disk["path"]
    size = disk.get("size_bytes") or 0
    passes = pass_list(o)
    n = len(passes)
    first = int((start or {}).get("pass") or 0)
    first_offset = int((start or {}).get("offset") or 0)
    checkpoint = checkpoint or (lambda pos: None)
    for i in range(first, n):
        if stop is not None and stop.is_set():
            return 1, None
        offset = first_offset if i == first else 0
        if offset and (not size or offset >= size):
            offset = 0
        target, loop = path, None
        if offset:
            loop = _loop_from(path, offset, say)
            if loop is None:
                offset = 0
            else:
                target = loop
                say(f"pass {i + 1}/{n} goes on at {offset // MIB} MiB")
        cmd = ["shred", "-v", "-n", "1", target] if passes[i] == "random" else ["shred", "-v", "-n", "0", "-z", target]

        def on_line(ln, i=i, offset=offset):
            w = written_bytes(ln)
            if w is not None:
                checkpoint({"pass": i, "offset": offset + w})
            f = shred_progress(ln)
            if f is not None:
                part = (offset + f * (size - offset)) / size if size else f
                progress((i + part) / n)

        try:
            rc = _stream(cmd, say, on_line=on_line, stop=stop)
        finally:
            if loop:
                run(["losetup", "-d", loop], timeout=60)
        if rc != 0:
            return rc, None
        checkpoint({"pass": i + 1, "offset": 0})
    return 0, method_text(o)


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
        "supported": bool(re.search(r"^\s*supported\s*$", sec, re.MULTILINE)),
        "enabled": bool(re.search(r"^\s*enabled\s*$", sec, re.MULTILINE)),
        "frozen": bool(re.search(r"^\s*frozen\s*$", sec, re.MULTILINE)),
        "locked": bool(re.search(r"^\s*locked\s*$", sec, re.MULTILINE)),
        "enhanced": bool(re.search(r"^\s*supported: enhanced erase", sec, re.MULTILINE)),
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


def wipe_disk(disk, o, emit, progress=lambda f: None, stop=None, resume=None, checkpoint=None):
    """Wipe one disk. resume: its state from a paused wipe ({"pass",
    "offset", "done", "method"}); checkpoint(state) gets the new state."""
    name = disk["name"]
    resume = resume or {}
    checkpoint = checkpoint or (lambda st: None)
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
    resumed = bool(resume.get("pass") or resume.get("offset"))
    if resume.get("done"):
        rc, method = 0, resume.get("method") or method_text(o)
        say("wiped already before the pause")
        began = False
    elif not began:
        say("not started, the wipe was stopped")
    else:
        say(f"start: {disk['type']} {disk.get('model') or ''} {disk['size']}")
        _release(disk, say)
        if o["secure_erase"] and disk["type"] != "HDD" and not resumed:
            # the built-in erase is not interrupted: a killed ATA erase can
            # leave the drive locked
            rc, method = secure_erase(disk, say, progress)
            if rc == 0:
                checkpoint({"done": True, "method": method})
            elif not stopped():
                say("built-in erase not possible, overwriting instead")
        if rc != 0 and not stopped():
            n = len(pass_list(o))
            progress(
                min(
                    1.0,
                    (int(resume.get("pass") or 0) + (resume.get("offset") or 0) / (disk.get("size_bytes") or 1)) / n,
                )
            )
            t0 = time.monotonic()
            done = {"pass": int(resume.get("pass") or 0), "offset": int(resume.get("offset") or 0)}
            before = dict(done)

            def at(pos):
                done.update(pos)
                checkpoint(dict(pos))

            rc, method = overwrite(disk, o, say, progress, stop, start=resume if resumed else None, checkpoint=at)
            if rc == 0:
                checkpoint({"done": True, "method": method})
            seconds = time.monotonic() - t0
            size = disk.get("size_bytes") or 0
            written = (n - before["pass"]) * size - before["offset"] if rc == 0 else 0
            if rc == 0 and seconds > 0 and written > 0:
                speed = round(written / seconds / 1e6, 1)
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
    if began and not result["stopped"]:
        kernel = kernel_io_errors(name, started_up)
        result["io_errors"] = max(len(kernel), write_errors[0])
        if kernel:
            result["io_error_lines"] = kernel[:5]
        # new bad sectors often show up only after everything was written once
        result["smart_after"] = storage.smart(disk["path"], disk["type"].startswith("NVMe"))
        say(
            f"SMART after the wipe: {result['smart_after'].get('verdict')}"
            + (f", {result['io_errors']} I/O errors" if result["io_errors"] else "")
            + (f", {speed} MB/s" if speed else "")
        )
    if rc == 0:
        progress(1.0)
    say("done: " + (method if rc == 0 else "stopped" if result["stopped"] else f"FAILED rc={rc}"))
    return result


def new_state(o, targets):
    """The state of a wipe that has not started yet."""
    return {
        "options": dict(o),
        "disks": {
            d["name"]: {
                "serial": d.get("serial"),
                "size_bytes": d.get("size_bytes"),
                "pass": 0,
                "offset": 0,
                "done": False,
                "method": None,
            }
            for d in targets
        },
    }


def resume_targets(state, exclude_usb=True):
    """The drives of a paused wipe, checked against what is there now."""
    disks = (state or {}).get("disks") or {}
    if not disks:
        raise ShredRefused("the paused wipe has no drives")
    targets = select(plan(exclude_usb), list(disks))
    for d in targets:
        was = disks[d["name"]]
        if (was.get("serial") or None) != (d.get("serial") or None) or (was.get("size_bytes") or 0) != (
            d.get("size_bytes") or 0
        ):
            raise ShredRefused(f"{d['name']} is not the drive of the paused wipe")
    return targets


def fraction(state, name, n):
    """How much of a drive's wipe is done (0..1) by its state."""
    d = state["disks"][name]
    if d.get("done"):
        return 1.0
    size = d.get("size_bytes") or 0
    return min(1.0, (d.get("pass", 0) + (d.get("offset", 0) / size if size else 0)) / n) if n else 0.0


def shred_all(exclude_usb, emit, o=None, on_progress=None, stop=None, only=None, resume=None, on_checkpoint=None):
    """Wipe all target disks (or only the named ones) in parallel.
    on_progress(fraction, detail, eta) is called on every change (fraction
    None while unknown, eta = estimated seconds left or None).
    resume: the state of a paused wipe (its options and drives are used);
    on_checkpoint(state) gets the state as the wipe goes on. Returns the
    list of results."""
    if resume:
        o = options(resume.get("options") or {})
        targets = resume_targets(resume, exclude_usb)
        state = copy.deepcopy(resume)
        emit("resuming the paused wipe")
    else:
        o = o or options()
        targets = select(plan(exclude_usb), only)
        state = new_state(o, targets)
    emit("targets: " + ", ".join(f"{d['name']} ({d['type']}, {d['size']})" for d in targets))
    emit("method: " + describe(o))
    if o["secure_erase"] and not resume:
        unfreeze(targets, emit)
    n = len(pass_list(o))
    lock = threading.Lock()
    frac = {d["name"]: fraction(state, d["name"], n) for d in targets}
    base = dict(frac)  # where each drive started in this run, for the time left
    started = {}
    sizes = {d["name"]: d["size_bytes"] or 1 for d in targets}

    def progress_for(name):
        def set_(f):
            with lock:
                now = time.monotonic()
                if f is not None and f > base[name] and name not in started:
                    started[name] = now
                frac[name] = f
                known = [x for x, v in frac.items() if v is not None]
                total = sum(sizes[x] for x in known)
                overall = sum(sizes[x] * frac[x] for x in known) / total if known else None
                detail = ", ".join(f"{x} {'…' if v is None else f'{v * 100:.0f}%'}" for x, v in frac.items())
                eta = estimate_left(frac, started, now, base=base)
            if on_progress:
                on_progress(overall, detail, eta)

        return set_

    def checkpoint_for(name):
        def set_(st):
            with lock:
                state["disks"][name].update(st)
                snap = copy.deepcopy(state)
            if on_checkpoint:
                on_checkpoint(snap)

        return set_

    def one(d):
        return wipe_disk(
            d,
            o,
            emit,
            progress_for(d["name"]),
            stop,
            resume=state["disks"][d["name"]] if resume else None,
            checkpoint=checkpoint_for(d["name"]),
        )

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(targets)) as ex:
        results = list(ex.map(one, targets))
    return results


def estimate_left(state, started, now, min_elapsed=20, base=None):
    """Seconds until the last drive is done, from each drive's speed so far.
    base: where each drive started in this run (a resumed wipe). None while
    a drive's progress is unknown or too little is done yet."""
    left = 0.0
    for name, f in state.items():
        if f is None:
            return None
        if f >= 1:
            continue
        t0 = started.get(name)
        f0 = (base or {}).get(name) or 0.0
        done = f - f0
        if t0 is None or done < 0.002 or now - t0 < min_elapsed:
            return None
        left = max(left, (now - t0) * (1 - f) / done)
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
