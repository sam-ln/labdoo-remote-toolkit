"""Install Labdoo's base image and educational content on this laptop.

The steps follow Labdoo's Labtix installer ("Labdoo-Installer for UEFI",
zzzFM), which runs
    ocs-sr -e1 auto -e2 -r -icrc -icds -scr -j2 -k1 -p true restoredisk IMAGE DISK
and then sets the hostname, unpacks the content and fixes the permissions:

  1 partition table   Clonezilla's ocs-expand-gpt-pt (GPT) or
                      ocs-expand-mbr-pt (MBR, older images for legacy BIOS)
                      with the image's sda-pt.sf (-k1: partitions in
                      proportion, the last one to the end of the disk; the
                      EFI partition keeps its size); swap partitions get
                      mkswap with their UUID
  2 partitions        each partclone image is written by
                      common.clonezilla.Partclone (what partclone.restore
                      does, but it can stop and go on later)
  3 check             the written blocks are read back from the disk and
                      compared with the CRC32 taken while writing
  4 boot code         as Clonezilla: the first 446 bytes of sda-mbr, on MBR
                      disks also the hidden data between MBR and the first
                      partition (-j2)
  5 resize            Clonezilla's ocs-resize-part per partition (-r:
                      e2fsck -f, resize2fs)
  6 boot entry        Clonezilla's update-efi-nvram-boot-entry (GPT, UEFI)
  7 system            hostname (as the Labtix installer), new machine-id
  8 content           per language: unpack the collections (tar with pigz),
                      Firefox start pages, copy the Kiwix files
  9 permissions       the chmod/chown commands of the Labtix installer

Images added by hand (older Labdoo images, own Clonezilla images) go the
same way; the system steps are left out when the disk holds no Labdoo
system.

Data comes from the server (HTTP with ranges) or from a drive on the
laptop, in fragments: a fragment is downloaded into RAM while it is
written. After each fragment the data on the disk is synced and a
checkpoint goes to the server, which keeps it; "Resume" sends it back.
"""

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib

from ..common import clonezilla, content, fmt
from .util import IS_LINUX, clean_env, read_file, which

log = logging.getLogger(__name__)

MIN_FRAGMENT = 64 * 1024 * 1024
DEFAULT_FRAGMENT = 1024 * 1024 * 1024
RAM_RESERVE = 256 * 1024 * 1024  # left free next to the fragment
CHUNK = 1024 * 1024
TARGET_MOUNT = "/tmp/labdoo-rtk-target"
MEDIA_MOUNT = "/tmp/labdoo-rtk-media"
TOKEN_HEADER = "X-Labdoo-Token"


class InstallError(Exception):
    pass


class Stopped(Exception):
    pass


# ---------------------------------------------------------------- sources


class HttpSource:
    """Files from the server's content web server."""

    def __init__(self, base, token, stop):
        self.base = base.rstrip("/") + "/"
        self.token = token
        self.stop = stop
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def describe(self):
        return "server"

    def _open(self, rel, start=None, end=None):
        req = urllib.request.Request(self.base + urllib.parse.quote(rel), headers={TOKEN_HEADER: self.token})
        if start is not None:
            req.add_header("Range", f"bytes={start}-{end - 1}")
        return self.opener.open(req, timeout=30)

    def read(self, rel):
        with self._open(rel) as r:
            return r.read()

    def chunks(self, rel, start, end):
        """The bytes start..end of a file, in pieces. Network errors are
        retried from where the data stopped (Wi-Fi drops out at times)."""
        pos = start
        failures = 0
        while pos < end:
            if self.stop.is_set():
                raise Stopped()
            try:
                with self._open(rel, pos, end) as r:
                    if r.status != 206 and pos:
                        raise InstallError("the server does not send parts of files")
                    while pos < end:
                        b = r.read(min(CHUNK, end - pos))
                        if not b:
                            break
                        pos += len(b)
                        failures = 0
                        yield b
                        if self.stop.is_set():
                            raise Stopped()
            except urllib.error.HTTPError as exc:
                if exc.code in (403, 404):
                    raise InstallError(f"server: {rel}: {exc.code} {exc.reason}") from None
                if exc.code == 416:  # shorter than in the plan
                    raise InstallError(f"server: {rel} changed since the installation started") from None
                failures += 1
                self._wait(failures, exc)
            except (OSError, ValueError) as exc:
                failures += 1
                self._wait(failures, exc)

    def _wait(self, failures, exc):
        if failures > 10:
            raise InstallError(f"no data from the server: {exc}")
        delay = min(60, 2 ** failures)
        log.warning("download interrupted (%s), again in %d s", exc, delay)
        if self.stop.wait(delay):
            raise Stopped()


class DirSource:
    """Files on a drive connected to the laptop (install-disk layout)."""

    def __init__(self, root, stop):
        self.root = root
        self.stop = stop

    def describe(self):
        return self.root

    def path(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    def read(self, rel):
        with open(self.path(rel), "rb") as f:
            return f.read()

    def chunks(self, rel, start, end):
        with open(self.path(rel), "rb") as f:
            f.seek(start)
            pos = start
            while pos < end:
                if self.stop.is_set():
                    raise Stopped()
                b = f.read(min(CHUNK, end - pos))
                if not b:
                    raise InstallError(f"{rel} is shorter than expected")
                pos += len(b)
                yield b


# ---------------------------------------------------------------- fragments in RAM


def mem_available():
    m = re.search(r"^MemAvailable:\s+(\d+) kB", read_file("/proc/meminfo", "") or "", re.M)
    return int(m.group(1)) * 1024 if m else None


def check_fragment_fits(fragment):
    """Error if a fragment of this size does not fit in the free RAM."""
    free = mem_available()
    if free is not None and fragment + RAM_RESERVE > free:
        raise InstallError(
            f"a fragment of {fmt_bytes(fragment)} does not fit in the free RAM ({fmt_bytes(free)}); "
            f"choose a smaller fragment size (at least {fmt_bytes(MIN_FRAGMENT)})"
        )


def auto_fragment():
    """Fragment size for an installation started on the laptop: up to
    DEFAULT_FRAGMENT, half of the free RAM, in steps of 64 MB."""
    free = mem_available()
    if not free:
        return DEFAULT_FRAGMENT
    step = 64 * 1024 * 1024
    return max(MIN_FRAGMENT, min(DEFAULT_FRAGMENT, (free - RAM_RESERVE) // 2 // step * step))


class Fragments:
    """One RAM buffer of the fragment size. A thread downloads a fragment
    into it while the installer reads what has arrived."""

    def __init__(self, size):
        check_fragment_fits(size)
        try:
            self.buf = bytearray(size)
        except MemoryError:
            raise InstallError(f"no RAM for a fragment of {fmt_bytes(size)}; choose a smaller fragment size") from None
        self.size = size

    def read(self, source, rel, start, end):
        """Yield the bytes start..end of a file (end - start <= size)."""
        n = end - start
        assert n <= self.size
        cond = threading.Condition()
        st = {"filled": 0, "done": False, "error": None, "cancel": False}

        def fill():
            try:
                for b in source.chunks(rel, start, end):
                    if st["cancel"]:
                        return
                    with cond:
                        f = st["filled"]
                        self.buf[f:f + len(b)] = b
                        st["filled"] = f + len(b)
                        cond.notify()
            except BaseException as exc:  # noqa: BLE001 - handed to the reader
                st["error"] = exc
            finally:
                with cond:
                    st["done"] = True
                    cond.notify()

        t = threading.Thread(target=fill, daemon=True)
        t.start()
        pos = 0
        view = memoryview(self.buf)
        try:
            while pos < n:
                with cond:
                    while st["filled"] == pos and not st["done"]:
                        cond.wait(1)
                    filled = st["filled"]
                    if filled == pos and st["done"]:
                        if st["error"]:
                            raise st["error"]
                        raise InstallError(f"{rel}: data ended early")
                yield view[pos:filled]
                pos = filled
        finally:
            st["cancel"] = True
            t.join(5)
            view.release()


# ---------------------------------------------------------------- helpers


def fmt_bytes(n):
    return fmt.fmt_bytes(n)


def sh(cmd, out, env=None, check=True, timeout=None, input_data=None):
    """Run a command, its output to out(line). Returns rc."""
    e = clean_env()
    e.update(env or {})
    e["LC_ALL"] = "C"
    out("$ " + (cmd if isinstance(cmd, str) else " ".join(cmd)))
    p = subprocess.Popen(
        cmd, shell=isinstance(cmd, str), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        stdin=subprocess.PIPE if input_data is not None else subprocess.DEVNULL, env=e, text=True, errors="replace",
    )
    if input_data is not None:
        p.stdin.write(input_data)
        p.stdin.close()
    for line in p.stdout:
        out(line.rstrip("\n"))
    rc = p.wait(timeout)
    if check and rc != 0:
        raise InstallError(f"{cmd if isinstance(cmd, str) else cmd[0]} failed (exit code {rc})")
    return rc


def block_size_bytes(dev):
    fd = os.open(dev, os.O_RDONLY)
    try:
        return os.lseek(fd, 0, os.SEEK_END)
    finally:
        os.close(fd)


def lsblk(dev=None):
    args = ["lsblk", "-J", "-b", "-o", "NAME,KNAME,PATH,TYPE,SIZE,FSTYPE,LABEL,MOUNTPOINT,TRAN,ROTA,MODEL,SERIAL,PKNAME"]
    if dev:
        args.append(dev)
    try:
        r = subprocess.run(args, capture_output=True, text=True, env=clean_env(), timeout=20)
        return json.loads(r.stdout or "{}").get("blockdevices") or []
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def _walk(devs):
    for d in devs:
        yield d
        yield from _walk(d.get("children") or [])


def mounts():
    out = {}
    for line in (read_file("/proc/mounts", "") or "").splitlines():
        f = line.split()
        if len(f) >= 2:
            out.setdefault(f[0], []).append(f[1].replace("\\040", " "))
    return out


def release_disk(disk, out):
    """Unmount everything on the disk and turn off its swap, as Clonezilla
    does before it writes a partition table."""
    m = mounts()
    swaps = read_file("/proc/swaps", "") or ""
    for d in _walk(lsblk(disk)):
        path = d.get("path") or f"/dev/{d.get('kname')}"
        if path == disk:
            continue
        if path in swaps:
            sh(["swapoff", path], out, check=False)
        for mp in m.get(path, []):
            sh(["umount", mp], out, check=False)


def source_on_disk(root, disk):
    """True when the folder root is on a partition of disk."""
    if not root:
        return False
    real = os.path.realpath(root)
    m = mounts()
    for d in _walk(lsblk(disk)):
        for mp in m.get(d.get("path") or f"/dev/{d.get('kname')}", []):
            if real == mp or real.startswith(mp.rstrip("/") + "/"):
                return True
    return False


def usb_speed(kname):
    """Mbit/s of the USB connection of a block device (480 = USB 2), or None."""
    try:
        p = os.path.realpath(f"/sys/block/{kname}/device")
    except OSError:
        return None
    while p and p != "/":
        v = read_file(os.path.join(p, "speed"))
        if v and os.path.exists(os.path.join(p, "idVendor")):
            try:
                return int(float(v))
            except ValueError:
                return None
        p = os.path.dirname(p)
    return None


def _child(parent, name):
    """The entry of parent named name in any letter case, or None."""
    try:
        return next((e for e in sorted(os.listdir(parent)) if e.lower() == name.lower()), None)
    except OSError:
        return None


VENDOR_ORDER = ("ubuntu", "debian")
FALLBACK_SKIP = ("bootx64.csv", "fbx64.efi")


def fallback_loader(esp_root, say=lambda text: None):
    """Put the system's loader at the firmware's fallback path
    EFI/BOOT/BOOTX64.EFI on a mounted EFI partition, unless one is there.

    The Labdoo image starts from EFI/ubuntu/shimx64.efi, which needs a boot
    entry in the firmware (NVRAM). Some laptops drop or ignore that entry and
    then find no bootable device. Shim at EFI/BOOT loads grubx64.efi from its
    own folder, and Ubuntu's signed GRUB reads /EFI/ubuntu/grub.cfg, so the
    system starts without a boot entry. Returns a text, or None if nothing
    was done."""
    efi_name = _child(esp_root, "EFI")
    if efi_name is None:
        say("no EFI folder on the EFI partition")
        return None
    efi = os.path.join(esp_root, efi_name)
    boot_name = _child(efi, "BOOT")
    if boot_name and _child(os.path.join(efi, boot_name), "BOOTX64.EFI"):
        say(f"UEFI fallback loader EFI/{boot_name}/{_child(os.path.join(efi, boot_name), 'BOOTX64.EFI')} is there already")
        return None
    vendors = [d for d in sorted(os.listdir(efi), key=str.lower)
               if os.path.isdir(os.path.join(efi, d)) and d.lower() != "boot"]
    vendors.sort(key=lambda d: (VENDOR_ORDER.index(d.lower()) if d.lower() in VENDOR_ORDER else len(VENDOR_ORDER),
                                d.lower()))
    for loader_name in ("shimx64.efi", "grubx64.efi"):
        for v in vendors:
            loader = _child(os.path.join(efi, v), loader_name)
            if loader:
                break
        else:
            continue
        break
    else:
        say("no shimx64.efi or grubx64.efi on the EFI partition: no fallback loader set")
        return None
    src = os.path.join(efi, v)
    boot_name = boot_name or "BOOT"
    boot = os.path.join(efi, boot_name)
    os.makedirs(boot, exist_ok=True)
    shutil.copyfile(os.path.join(src, loader), os.path.join(boot, "BOOTX64.EFI"))
    for name in sorted(os.listdir(src)):
        low = name.lower()
        if name == loader or low in FALLBACK_SKIP or not (low.endswith(".efi") or low == "grub.cfg"):
            continue
        if os.path.isfile(os.path.join(src, name)) and not _child(boot, name):
            shutil.copyfile(os.path.join(src, name), os.path.join(boot, name))
    text = f"UEFI fallback loader: EFI/{boot_name}/BOOTX64.EFI from EFI/{v}/{loader} (starts without a boot entry)"
    say(text)
    return text


def uefi():
    """Started in UEFI mode (the Labdoo image boots with UEFI)."""
    return os.path.isdir("/sys/firmware/efi")


def partition_starts(disk):
    """Start sectors (512 bytes) of the partitions of a disk, from sysfs."""
    name = os.path.basename(disk)
    out = []
    try:
        entries = os.listdir(f"/sys/block/{name}")
    except OSError:
        return out
    for e in entries:
        if e.startswith(name):
            v = read_file(f"/sys/block/{name}/{e}/start")
            if v and v.strip().isdigit():
                out.append(int(v))
    return out


def need_space(path, size, name):
    st = os.statvfs(path)
    free = st.f_bavail * st.f_frsize
    if free < size:
        raise InstallError(f"not enough space for {name}: {fmt_bytes(size)} needed, {fmt_bytes(free)} free")


def drop_cache(fd):
    try:
        os.fsync(fd)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    except (OSError, AttributeError):
        pass


# ---------------------------------------------------------------- the installation


class Installer:
    """One installation. state is the checkpoint the server keeps."""

    def __init__(self, params, source, on_state, on_progress, out, stop):
        self.p = params
        self.source = source
        self.on_state = on_state
        self.on_progress = on_progress
        self.out = out
        self.stop = stop
        self.fragment = max(MIN_FRAGMENT, int(params.get("fragment") or DEFAULT_FRAGMENT))
        resume = params.get("resume")
        if resume:
            self.state = resume
            self.plan = resume["plan"]
        else:
            self.plan = params["plan"]
            self.state = {
                "id": uuid.uuid4().hex[:12],
                "plan": self.plan,
                "disk": None,
                "options": {k: params.get(k) for k in ("hostname", "fragment", "source", "media")},
                "done": [],
                "part": None,
                "file": None,
                "data_crc": {},
                "os": None,
                "started_at": time.time(),
            }
        self.state["finished"] = False
        self.state["error"] = None
        opts = self.state.setdefault("options", {})
        if opts.get("verify") is None:
            opts["verify"] = params.get("verify") is not False
        self.verify = bool(opts["verify"])
        self.total_bytes = content.plan_bytes(self.plan)
        self.total_frags = content.plan_fragments(self.plan, self.fragment)
        image = self.plan.get("image") or {}
        # reading back counts as much work as writing the same part
        self.check_total = sum(self._part_bytes(p) for p in image.get("parts", [])) if self.verify else 0
        self.total_work = self.total_bytes + self.check_total
        self.steps = self._steps()
        self.rate = Rate()  # transfer: bytes of the plan
        self.check_rate = Rate()  # reading back: image bytes checked
        self.last_rate = {}
        self.phase = None
        self.meta_dir = None
        self.heads = {}
        self.frags = None

    # -- progress

    def _steps(self):
        steps = []
        if self.plan.get("image"):
            steps += ["partition", "write"] + (["check"] if self.verify else []) + ["boot", "system"]
        if self.plan.get("content"):
            steps.append("content")
        return steps + ["permissions"]

    @staticmethod
    def _part_bytes(p):
        return sum(s["size"] for s in p["slices"])

    def save(self):
        self.state["updated"] = time.time()
        self.on_state(self.state)

    def done(self, key):
        return key in self.state["done"]

    def mark(self, key):
        if key not in self.state["done"]:
            self.state["done"].append(key)
        self.save()

    def bytes_done(self, current=0):
        """Bytes of the plan transferred: finished items plus current (the
        bytes of the item being transferred)."""
        n = 0
        for p in (self.plan.get("image") or {}).get("parts", []):
            if self.done("data:" + p["part"]):
                n += self._part_bytes(p)
        for lang in (self.plan.get("content") or {}).get("langs", []):
            for i in lang["items"]:
                if self.done("content:" + i["path"]):
                    n += i["size"]
        return n + current

    def checked(self, current=0):
        """Image bytes read back: checked parts plus current."""
        if not self.verify:
            return 0
        n = sum(self._part_bytes(p) for p in (self.plan.get("image") or {}).get("parts", [])
                if self.done("verify:" + p["part"]))
        return n + current

    def frags_done(self, current_item_frags=0):
        n = 0
        for p in (self.plan.get("image") or {}).get("parts", []):
            if self.done("data:" + p["part"]):
                n += sum(content.fragments(s["size"], self.fragment) for s in p["slices"])
        for lang in (self.plan.get("content") or {}).get("langs", []):
            for i in lang["items"]:
                if self.done("content:" + i["path"]):
                    n += content.fragments(i["size"], self.fragment)
        return n + current_item_frags

    def _eta(self, xfer, check):
        """Seconds left: what is still to transfer at the transfer rate, what
        is still to read back at the reading rate (the transfer rate while
        that is not known yet: reading is not slower than writing)."""
        for key, r in (("xfer", self.rate.value()), ("check", self.check_rate.value())):
            if r:
                self.last_rate[key] = r
        xr = self.last_rate.get("xfer")
        cr = self.last_rate.get("check") or xr
        left_x = max(0, self.total_bytes - xfer)
        left_c = max(0, self.check_total - check)
        if (left_x and not xr) or (left_c and not cr):
            return None
        return (left_x / xr if left_x else 0) + (left_c / cr if left_c else 0)

    def report(self, step, item=None, current=0, frag=None, extra=None, phase=None, check=0, step_fraction=None):
        """Progress to the server. step: what happens ("writing sda2"),
        phase: which of self.steps; current: bytes of the item being
        transferred; check: bytes of the part being read back."""
        if phase:
            self.phase = phase
        xfer = min(self.total_bytes, self.bytes_done(current))
        checked = min(self.check_total, self.checked(check))
        if self.phase == "check":
            self.check_rate.add(checked)
            rate = self.check_rate.value()
        else:
            self.rate.add(xfer)
            rate = self.rate.value()
        finished = step == "done"
        eta = 0 if finished else self._eta(xfer, checked)
        work = self.total_bytes + self.check_total
        fraction = 1.0 if finished else (min(1.0, (xfer + checked) / work) if work else None)
        phase_no = self.steps.index(self.phase) + 1 if self.phase in self.steps else None
        info = {
            "step": step,
            "item": item,
            "phase": self.phase,
            "phase_no": phase_no,
            "phases": len(self.steps),
            "step_fraction": step_fraction,
            "fragment": frag,
            "fragments": self.total_frags,
            "fragments_left": None if frag is None else max(0, self.total_frags - frag + 1),
            "bytes_done": xfer,
            "bytes_total": self.total_bytes,
            "rate": rate,
        }
        info.update(extra or {})
        parts = []
        if phase_no and not finished:
            parts.append(f"step {phase_no}/{len(self.steps)}")
        parts.append(step + (f" {step_fraction * 100:.0f} %" if step_fraction is not None else ""))
        if item:
            parts.append(item)
        if frag is not None:
            parts.append(f"fragment {frag}/{self.total_frags}")
        if rate:
            parts.append(f"{rate / 1e6:.1f} MB/s")
        self.on_progress(" - ".join(parts), fraction, eta, info)

    def check_stop(self):
        if self.stop.is_set():
            raise Stopped()

    # -- main

    def run(self):
        try:
            self._run()
            self.state["finished"] = True
            self.save()
        except Stopped:
            self.state["error"] = "stopped"
            self.save()
            raise
        except Exception as exc:
            self.state["error"] = str(exc)
            self.save()
            raise
        finally:
            self._umount()
            if self.meta_dir:
                shutil.rmtree(self.meta_dir, ignore_errors=True)

    def _run(self):
        if not IS_LINUX or os.geteuid() != 0:
            raise InstallError("the installation needs Linux and root")
        disk = self._target_disk()
        image = self.plan.get("image")
        roots = self.p.get("media_roots") or [getattr(self.source, "root", None)]
        if image and any(source_on_disk(r, disk) for r in roots):
            raise InstallError("the content comes from the disk the image would be written to; choose another disk")
        self.frags = Fragments(self.fragment)
        if image:
            self._fetch_meta(image)
            boot = self.boot = self._boot()
            if not uefi() and not boot["bios"]:
                raise InstallError("the laptop started in legacy BIOS mode; this image needs UEFI (switch the BIOS to UEFI and start the stick again)")
            if uefi() and not boot["uefi"]:
                self.out("this image starts only in legacy BIOS mode: switch the BIOS to legacy mode (CSM) after the installation")
            if not uefi() and boot["uefi"]:
                self.out("the stick was started in legacy BIOS mode: no UEFI boot entry can be set; the system starts "
                         "through the fallback loader EFI/BOOT/BOOTX64.EFI. If the laptop does not start it, start the "
                         "stick in UEFI mode and resume or install again.")
            if not self.done("partition"):
                self.report("partition table", phase="partition")
                self._partition(disk)
                self.mark("partition")
            for p in image["parts"]:
                if not self.done("data:" + p["part"]):
                    self._write_part(disk, p)
            if self.verify:
                for p in image["parts"]:
                    if not self.done("verify:" + p["part"]):
                        self._verify_part(disk, p)
            elif not self.done("verify"):
                self.out("check of the written data left out")
                self.mark("verify")
            if not self.done("bootcode"):
                self.report("boot code", phase="boot")
                self._boot_code(disk)
                self.mark("bootcode")
            if not self.done("resize"):
                self.report("resize", phase="boot")
                for p in image["parts"]:
                    self._resize(self._part_dev(disk, p))
                self.mark("resize")
            if not self.done("efi"):
                if boot["table"] == "gpt" and boot["uefi"]:
                    self.report("boot entry", phase="boot")
                    self._fallback(disk)
                    if uefi():
                        self._efi(disk)
                self.mark("efi")
        cont = self.plan.get("content")
        root = self._mount_root(disk, need=bool(cont))
        labdoo = bool(root) and os.path.isdir(os.path.join(root, "home", "labdoo"))
        self.state["os"] = self._os_name(root) if root else None
        if image and root and not self.done("system"):
            self.report("system", phase="system")
            self._hostname(root)
            self.mark("system")
        if cont:
            for lang in cont["langs"]:
                for item in [i for i in lang["items"] if i["kind"] == "wiki"]:
                    if not self.done("content:" + item["path"]):
                        self._unpack(root, item)
                if not self.done("homepages:" + lang["lang"]):
                    self._homepages(root, lang["homepages"])
                    self.mark("homepages:" + lang["lang"])
                for item in [i for i in lang["items"] if i["kind"] == "kiwix"]:
                    if not self.done("content:" + item["path"]):
                        self._copy_kiwix(root, item)
        if (cont or image) and labdoo:
            if not self.done("permissions"):
                self.report("permissions", phase="permissions")
                self._permissions(root)
                self.mark("permissions")
        if image and root and os.path.isdir(os.path.join(root, "etc")) and not self.done("machine-id"):
            self._machine_id(root)
            self.mark("machine-id")
        if image and not labdoo:
            self.out("no Labdoo system on the disk: hostname and permissions left as they are" if root else
                     "no Linux system found on the disk: only the image was written")
        self.report("done", phase="permissions")

    # -- disk

    def _target_disk(self):
        """The disk to install on, the same one when resuming."""
        from .collectors import storage

        disks = {d["name"]: d for d in storage.list_disks(False)}
        if self.state.get("disk"):
            want = self.state["disk"]

            def same(d):
                return d and d.get("serial") == want.get("serial") and d.get("size_bytes") == want.get("size_bytes")

            d = disks.get(want["name"])
            if not same(d) and want.get("serial"):
                # the names can change after a restart (USB stick found first)
                found = [x for x in disks.values() if same(x) and not x.get("is_boot_device")]
                d = found[0] if len(found) == 1 else None
            if not same(d):
                raise InstallError(f"disk {want['name']} is not the one the installation started on")
            if d["name"] != want["name"]:
                self.out(f"the disk is now called {d['name']} (was {want['name']})")
                self.state["disk"] = dict(want, name=d["name"], path=d["path"])
                self.save()
            return d["path"]
        name = self.p.get("disk")
        d = disks.get(name)
        if not d:
            raise InstallError(f"disk {name} not found")
        if d["is_boot_device"]:
            raise InstallError(f"{name} is the boot device")
        self.state["disk"] = {"name": d["name"], "serial": d.get("serial"), "size_bytes": d["size_bytes"], "path": d["path"]}
        self.save()
        return d["path"]

    def _part_dev(self, disk, p):
        img_disk = (self.meta.get("disk") or "sda").strip().split()[0]
        return clonezilla.partition_device(disk, clonezilla.part_number(p["part"], img_disk))

    def _fetch_meta(self, image):
        """The small files of the image, with names converted to the target
        disk as Clonezilla does when the disk has another name."""
        self.meta_dir = tempfile.mkdtemp(prefix="labdoo-rtk-image-")
        self.meta = {}
        sums = {}
        for name in image["meta"]:
            data = self.source.read(f"{image['path']}/{name}")
            if name == "MD5SUM":
                sums = clonezilla.parse_md5sum(data.decode("utf-8", "replace"))
            with open(os.path.join(self.meta_dir, name), "wb") as f:
                f.write(data)
            if name in ("disk", "parts"):
                self.meta[name] = data.decode("utf-8", "replace")
        problem = content.image_problem(image["meta"] + [s["name"] for p in image["parts"] for s in p["slices"]])
        if problem in ("lvm", "compression", "old"):
            raise InstallError({"lvm": "images with LVM are not supported",
                                "compression": "only images compressed with gzip are supported",
                                "old": "images of old Clonezilla versions (without partclone) are not supported"}[problem])
        for name in image["meta"]:
            want = sums.get(name)
            if want and hashlib.md5(open(os.path.join(self.meta_dir, name), "rb").read()).hexdigest() != want:
                raise InstallError(f"{name} of the image is damaged (MD5)")

    def _partition(self, disk):
        out = self.out
        img_disk = (self.meta.get("disk") or "sda").strip().split()[0]
        tgt = os.path.basename(disk)
        sep = "p" if tgt[-1:].isdigit() else ""

        def conv(text):
            # /dev/sda1 -> /dev/nvme0n1p1, /dev/sda -> /dev/nvme0n1
            text = re.sub(rf"/dev/{img_disk}(\d+)", lambda m: f"/dev/{tgt}{sep}{m.group(1)}", text)
            return re.sub(rf"/dev/{img_disk}\b", f"/dev/{tgt}", text)

        for kind in ("pt.sf", "pt.parted"):
            src = os.path.join(self.meta_dir, f"{img_disk}-{kind}")
            if not os.path.exists(src):
                if kind == "pt.sf":
                    raise InstallError(f"{img_disk}-{kind} missing in the image")
                continue
            with open(src, encoding="utf-8", errors="replace") as f:
                text = f.read()
            with open(os.path.join(self.meta_dir, f"{tgt}-{kind}"), "w", encoding="utf-8") as f:
                f.write(conv(text))
        gpt = self.boot["table"] == "gpt"
        expand = "ocs-expand-gpt-pt" if gpt else "ocs-expand-mbr-pt"
        for tool in (expand, "sfdisk", "parted"):
            if not which(tool):
                raise InstallError(f"{tool} not found; start the laptop from the Labdoo RTK stick")
        release_disk(disk, out)
        # as Clonezilla: clean the MBR, a label of the image's kind, then the
        # proportional partition table (-k1, -icds)
        sh(["dd", "if=/dev/zero", f"of={disk}", "bs=512", "count=1"], out)
        if gpt:
            r = subprocess.run(["parted", "-s", disk, "print"], capture_output=True, text=True, env=clean_env())
            if re.search(r"Error:.*: unrecognised disk label", (r.stdout or "") + (r.stderr or "")):
                sh(["parted", "-s", disk, "mklabel", "gpt"], out)
        else:
            # also removes a GPT (with its copy at the end of the disk)
            sh(["parted", "-s", disk, "mklabel", "msdos"], out)
        sfdisk_help = subprocess.run(["sfdisk", "--help"], capture_output=True, text=True, env=clean_env()).stdout or ""
        extra = "--force" + (" --wipe always" if "--wipe" in sfdisk_help else "")
        sh([expand, "-icds", "--batch", os.path.join(self.meta_dir, f"{tgt}-pt.sf"), disk], out,
           env={"EXTRA_SFDISK_OPT": extra})
        sh(["partprobe", disk], out, check=False)
        sh(["udevadm", "settle"], out, check=False)
        image = self.plan["image"]
        for p in image["parts"]:
            dev = self._part_dev(disk, p)
            for _ in range(20):
                if os.path.exists(dev):
                    break
                time.sleep(0.5)
            else:
                raise InstallError(f"{dev} did not appear after creating the partition table")
        self._swap(disk)

    def _boot(self):
        img_disk = (self.meta.get("disk") or "sda").strip().split()[0]
        try:
            with open(os.path.join(self.meta_dir, f"{img_disk}-pt.sf"), encoding="utf-8", errors="replace") as f:
                boot = content.image_boot(f.read())
        except OSError:
            boot = None
        if not boot:
            raise InstallError(f"{img_disk}-pt.sf missing in the image")
        return boot

    def _swap(self, disk):
        """Swap partitions as Clonezilla makes them: mkswap with the UUID and
        label from swappt-<part>.info (the system's fstab may name them)."""
        img_disk = (self.meta.get("disk") or "sda").strip().split()[0]
        for name in sorted(os.listdir(self.meta_dir)):
            m = re.match(r"^swappt-(.+)\.info$", name)
            if not m:
                continue
            with open(os.path.join(self.meta_dir, name), encoding="utf-8", errors="replace") as f:
                text = f.read()
            dev = clonezilla.partition_device(disk, clonezilla.part_number(m.group(1), img_disk))
            cmd = ["mkswap"]
            u = re.search(r'^UUID="?([0-9A-Fa-f-]+)', text, re.M)
            lab = re.search(r'^LABEL="?([^"\n]*)', text, re.M)
            if u:
                cmd += ["-U", u.group(1)]
            if lab and lab.group(1):
                cmd += ["-L", lab.group(1)]
            sh(cmd + [dev], self.out, check=False)

    def _boot_code(self, disk):
        """As ocs-sr: on MBR disks the hidden data between the MBR and the
        first partition (when it fits), then the boot code (first 446
        bytes) from <disk>-mbr."""
        img_disk = (self.meta.get("disk") or "sda").strip().split()[0]
        hidden = os.path.join(self.meta_dir, f"{img_disk}-hidden-data-after-mbr")
        mbr = os.path.join(self.meta_dir, f"{img_disk}-mbr")
        fd = os.open(disk, os.O_RDWR)
        try:
            if self.boot["table"] == "dos" and os.path.exists(hidden):
                with open(hidden, "rb") as f:
                    data = f.read()
                sectors = len(data) // 512
                starts = partition_starts(disk)
                space = (min(starts) - 1) if starts else 0
                if sectors and sectors <= space:
                    os.pwrite(fd, data[:sectors * 512], 512)
                    self.out(f"hidden data after the MBR restored ({sectors} sectors)")
                else:
                    self.out(f"hidden data after the MBR ({sectors} sectors) does not fit before the first partition; left out")
            if os.path.exists(mbr):
                with open(mbr, "rb") as f:
                    code = f.read(446)
                if len(code) == 446:
                    os.pwrite(fd, code, 0)
            os.fsync(fd)
        finally:
            os.close(fd)

    # -- partition data

    def _slices(self, p):
        """[(name, start, size)] of the part's gzip stream."""
        out = []
        pos = 0
        for s in p["slices"]:
            out.append((s["name"], pos, s["size"]))
            pos += s["size"]
        return out

    def _read_head(self, image, p):
        """Header and bitmap of a partition image (decompressed from its start)."""
        class Enough(Exception):
            pass

        class Collect:
            def __init__(self):
                self.buf = bytearray()
                self.need = None

            def feed(self, data):
                self.buf += data
                if self.need is None and len(self.buf) >= clonezilla.HEADER_LEN:
                    self.need = clonezilla.Header(self.buf).data_start
                if self.need is not None and len(self.buf) >= self.need:
                    raise Enough()

            def state(self):
                return {}

        col = Collect()
        st = clonezilla.Stream(col)
        for name, _start, size in self._slices(p):
            try:
                for b in self.source.chunks(f"{image['path']}/{name}", 0, size):
                    st.feed(b)
            except Enough:
                return bytes(col.buf[:col.need])
        raise InstallError(f"{p['part']}: no partclone header")

    def _write_part(self, disk, p):
        try:
            self._write_part_data(disk, p)
        except clonezilla.ImageError as exc:
            # name the partition and file type, e.g. "sda1 (dd): not a partclone image"
            raise InstallError(f"{p['part']} ({p['fs']}): {exc}") from None

    def _write_part_data(self, disk, p):
        image = self.plan["image"]
        dev = self._part_dev(disk, p)
        size = block_size_bytes(dev)
        cur = self.state.get("part")
        resume = cur if cur and cur.get("part") == p["part"] and cur.get("stream") else None
        fd = os.open(dev, os.O_RDWR)
        try:
            write = lambda off, data: os.pwrite(fd, data, off)  # noqa: E731
            raw = p["fs"] == "dd"
            if resume:
                if raw:
                    pc = clonezilla.Raw(write, size=size, state=resume["stream"]["sink"])
                else:
                    head = self._read_head(image, p)
                    pc = clonezilla.Partclone(write, size=size, head=head, state=resume["stream"]["sink"])
                st = clonezilla.Stream(pc, resume=resume["stream"])
                self.out(f"{p['part']}: going on at {fmt_bytes(st.c)}")
            else:
                pc = clonezilla.Raw(write, size=size) if raw else clonezilla.Partclone(write, size=size)
                st = clonezilla.Stream(pc)
            frag_before = self.frags_done()
            total = self._part_bytes(p) or 1
            n_before = 0
            for name, start, ssize in self._slices(p):
                nfr = content.fragments(ssize, self.fragment)
                for j in range(nfr):
                    fstart = start + j * self.fragment
                    fend = min(start + ssize, fstart + self.fragment)
                    if fend <= st.c:
                        continue
                    a = max(fstart, st.c)
                    frag_no = frag_before + n_before + j + 1
                    self.report("writing " + p["part"], name, st.c, frag_no,
                                {"part": p["part"], "fs": p["fs"]}, phase="write", step_fraction=st.c / total)
                    last = [time.monotonic()]
                    for chunk in self.frags.read(self.source, f"{image['path']}/{name}", a - start, fend - start):
                        st.feed(chunk)
                        if time.monotonic() - last[0] > 2:
                            last[0] = time.monotonic()
                            self.report("writing " + p["part"], name, st.c, frag_no,
                                        {"part": p["part"], "fs": p["fs"]}, phase="write", step_fraction=st.c / total)
                        self.check_stop()
                    # on the disk, then the checkpoint
                    os.fsync(fd)
                    cp = st.checkpoint()
                    if cp and pc.header and cp["sink"]["u"] >= pc.header.data_start:
                        self.state["part"] = {"part": p["part"], "stream": cp}
                        self.save()
                n_before += nfr
            if not (st.finished and pc.done):
                raise InstallError(f"{p['part']}: the image data ends early")
            os.fsync(fd)
            self.heads[p["part"]] = pc.head_bytes()
            self.state["data_crc"][p["part"]] = pc.data_crc
            self.state.setdefault("data_len", {})[p["part"]] = pc.header.data_bytes
            self.state["part"] = None
            self.out(f"{p['part']}: {fmt_bytes(pc.header.data_bytes)} written ({pc.header.fs})")
            self.mark("data:" + p["part"])
        finally:
            os.close(fd)

    def _verify_part(self, disk, p):
        """Read the written blocks back and compare the CRC32."""
        if p["fs"] == "dd":
            block_size = 1
            runs = [(0, int((self.state.get("data_len") or {}).get(p["part"]) or 0))]
        else:
            head = self.heads.get(p["part"]) or self._read_head(self.plan["image"], p)
            h = clonezilla.Header(head)
            block_size = h.block_size
            runs = clonezilla.bitmap_runs(head[clonezilla.HEADER_LEN:clonezilla.HEADER_LEN + h.bitmap_len], h.total_blocks)
        dev = self._part_dev(disk, p)
        fd = os.open(dev, os.O_RDONLY)
        crc = 0
        done = 0
        total = sum(n for _f, n in runs) * block_size or 1
        weight = self._part_bytes(p)
        self.report("checking " + p["part"], None, phase="check", step_fraction=0.0,
                    extra={"part": p["part"], "read": 0, "read_total": total})
        last = time.monotonic()
        try:
            drop_cache(fd)  # read from the disk, not from the cache
            for first, count in runs:
                pos = first * block_size
                left = count * block_size
                while left:
                    b = os.pread(fd, min(8 * CHUNK, left), pos)
                    if not b:
                        raise InstallError(f"{dev}: read error while checking")
                    crc = zlib.crc32(b, crc)
                    pos += len(b)
                    left -= len(b)
                    done += len(b)
                    if time.monotonic() - last > 2:
                        last = time.monotonic()
                        self.report("checking " + p["part"], None, check=int(weight * done / total),
                                    phase="check", step_fraction=done / total,
                                    extra={"part": p["part"], "read": done, "read_total": total})
                    self.check_stop()
        finally:
            os.close(fd)
        if crc != self.state["data_crc"].get(p["part"]):
            raise InstallError(f"{p['part']}: the data on the disk differs from the image (read back after writing)")
        self.out(f"{p['part']}: checked, the data on the disk matches")
        self.mark("verify:" + p["part"])

    def _resize(self, dev):
        if which("ocs-resize-part"):
            sh(["ocs-resize-part", "--batch", dev], self.out, check=False)
            return
        # what ocs-resize-part does for ext4
        fs = next((d.get("fstype") for d in lsblk(dev)), None)
        if fs in ("ext2", "ext3", "ext4"):
            sh(["e2fsck", "-f", "-y", dev], self.out, check=False)
            sh(["resize2fs", "-p", "-f", dev], self.out)

    def _fallback(self, disk):
        """The fallback loader on the image's EFI partition (see
        fallback_loader); never stops the installation."""
        esp = next((p for p in (self.plan.get("image") or {}).get("parts") or []
                    if str(p.get("fs", "")).lower() == "vfat" or str(p.get("fs", "")).lower().startswith("fat")), None)
        if esp is None:
            self.out("no EFI partition in the image: no fallback loader set")
            return
        dev = self._part_dev(disk, esp)
        mnt = tempfile.mkdtemp(prefix="labdoo-rtk-esp-")
        mounted = False
        try:
            r = subprocess.run(["mount", "-t", "vfat", dev, mnt], capture_output=True, text=True, env=clean_env())
            if r.returncode != 0:
                self.out(f"cannot mount the EFI partition {dev}: {(r.stderr or r.stdout).strip()}; no fallback loader set")
                return
            mounted = True
            fallback_loader(mnt, self.out)
        except Exception as exc:
            self.out(f"fallback loader not set: {exc}")
        finally:
            if mounted:
                subprocess.run(["sync"], env=clean_env())
                subprocess.run(["umount", mnt], capture_output=True, env=clean_env())
            try:
                os.rmdir(mnt)
            except OSError:
                pass

    def _efi(self, disk):
        if not which("update-efi-nvram-boot-entry"):
            raise InstallError("update-efi-nvram-boot-entry not found; start the laptop from the Labdoo RTK stick")
        info = os.path.join(self.meta_dir, "efi_info")
        args = ["update-efi-nvram-boot-entry"]
        nvram = os.path.join(self.meta_dir, "efi-nvram.dat")
        if os.path.exists(nvram):
            args += ["-r", nvram]
        sh(args + ["-f", info, disk], self.out, check=False)
        # what the firmware now has, for the log
        if which("efibootmgr"):
            sh(["efibootmgr", "-v"], self.out, check=False)

    # -- system

    def _root_partition(self, disk):
        image = self.plan.get("image")
        if image:
            ext = [p for p in image["parts"] if p["fs"].startswith("ext")]
            if ext:
                return self._part_dev(disk, ext[-1])
        # as the Labtix installer: partition 3 if there is one, else 2
        p3 = clonezilla.partition_device(disk, 3)
        return p3 if os.path.exists(p3) else clonezilla.partition_device(disk, 2)

    def _mount_root(self, disk, need=True):
        """Mount the system partition. need: content goes on it, so it must
        be a Labdoo system; otherwise None when there is no Linux system."""
        dev = self._root_partition(disk)
        os.makedirs(TARGET_MOUNT, exist_ok=True)
        if TARGET_MOUNT in [mp for mps in mounts().values() for mp in mps]:
            sh(["umount", TARGET_MOUNT], self.out, check=False)
        if need:
            sh(["mount", dev, TARGET_MOUNT], self.out)
        else:
            r = subprocess.run(["mount", dev, TARGET_MOUNT], capture_output=True, text=True, env=clean_env())
            if r.returncode != 0:
                return None
        self.mounted = True
        if need and not os.path.isdir(os.path.join(TARGET_MOUNT, "home", "labdoo")):
            raise InstallError(f"{dev} holds no Labdoo system (/home/labdoo missing)")
        if not need and not os.path.isdir(os.path.join(TARGET_MOUNT, "etc")):
            self._umount()
            return None
        return TARGET_MOUNT

    def _umount(self):
        if getattr(self, "mounted", False):
            subprocess.run(["sync"], env=clean_env())
            subprocess.run(["umount", TARGET_MOUNT], env=clean_env(), capture_output=True)
            self.mounted = False

    def _os_name(self, root):
        rel = read_file(os.path.join(root, "etc", "os-release"), "") or ""
        m = re.search(r'^PRETTY_NAME="?([^"\n]+)', rel, re.M)
        name = m.group(1).strip() if m else None
        image = (self.plan.get("image") or {}).get("name") or self.state.get("image_name") or ""
        desktop = next((d for d in ("MATE", "XFCE", "Cinnamon", "KDE", "LXQt") if d.upper() in image.upper()), None)
        if name and desktop and desktop.lower() not in name.lower():
            name = f"{name} {desktop}"
        return name

    def _hostname(self, root):
        hostname = (self.state["options"].get("hostname") or "").strip()
        if not hostname or hostname == "labdoo-000xxxxx":
            return
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", hostname):
            self.out(f"hostname {hostname!r} is not valid; left as it is")
            return
        for rel in ("etc/hosts", "etc/hostname"):
            path = os.path.join(root, rel)
            try:
                with open(path, encoding="utf-8", errors="surrogateescape") as f:
                    text = f.read()
            except OSError:
                continue
            # the Labtix installer: sed -i "s/labdoo........./${hostname}/g", which
            # fits the images' 15-character labdoo-000xxxxx; the whole old name
            # is replaced here, so a longer one leaves nothing behind
            new, n = re.subn(r"\blabdoo[-_][0-9A-Za-z]+\b", lambda _m: hostname, text)
            if not n:
                new = re.sub(r"labdoo.........", lambda _m: hostname, text)
            with open(path, "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(new)
        self.out(f"hostname {hostname}")

    def _machine_id(self, root):
        for rel in ("etc/machine-id", "var/lib/dbus/machine-id"):
            try:
                os.remove(os.path.join(root, rel))
            except OSError:
                pass
        mid = None
        if which("dbus-uuidgen"):
            r = subprocess.run(["dbus-uuidgen"], capture_output=True, text=True, env=clean_env())
            mid = (r.stdout or "").strip() or None
        mid = mid or uuid.uuid4().hex
        with open(os.path.join(root, "etc", "machine-id"), "w") as f:
            f.write(mid + "\n")
        self.out(f"new machine-id {mid}")

    # -- content

    def _item_frags(self, item, offset):
        """[(start, end, global fragment number)] from offset on."""
        before = self.frags_done()
        out = []
        for j in range(content.fragments(item["size"], self.fragment)):
            a = j * self.fragment
            b = min(item["size"], a + self.fragment)
            if b > offset:
                out.append((max(a, offset), b, before + j + 1))
        return out

    def _unpack(self, root, item):
        """tar --use-compress-program="pigz -d" -xvf FILE -C Public/wikis/LANG,
        the file streamed into tar."""
        dest = os.path.join(root, "home", "labdoo", "Public", "wikis", item["lang"])
        os.makedirs(dest, exist_ok=True)
        need_space(dest, item["size"], item["name"])
        prog = "pigz -d" if which("pigz") else "gzip -d"
        cmd = ["tar", f"--use-compress-program={prog}", "-xvf", "-", "-C", dest]
        self.out("$ " + " ".join(cmd) + f" < {item['name']}")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=clean_env())
        names = []

        def collect():
            for line in proc.stdout:
                names.append(line.decode("utf-8", "surrogateescape").rstrip("\n"))

        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        pos = 0
        try:
            for a, b, frag_no in self._item_frags(item, 0):
                self.report("unpacking", item["name"], pos, frag_no, {"lang": item["lang"]}, phase="content",
                            step_fraction=pos / (item["size"] or 1))
                last = time.monotonic()
                for chunk in self.frags.read(self.source, item["path"], a, b):
                    proc.stdin.write(chunk)
                    pos += len(chunk)
                    if time.monotonic() - last > 2:
                        last = time.monotonic()
                        self.report("unpacking", item["name"], pos, frag_no, {"lang": item["lang"]},
                                    phase="content", step_fraction=pos / (item["size"] or 1))
                    self.check_stop()
            proc.stdin.close()
            rc = proc.wait()
        except BrokenPipeError:
            rc = proc.wait()  # tar stopped early; its message follows
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        reader.join(5)
        if rc != 0:
            raise InstallError(f"tar failed on {item['name']} (exit code {rc}): " + " / ".join(names[-3:]))
        # the archive's CRC was checked by pigz; every listed file is there
        missing = [n for n in names if n and not n.startswith(("tar:", "pigz:", "gzip:")) and not os.path.lexists(os.path.join(dest, n))]
        if missing:
            raise InstallError(f"{item['name']}: {len(missing)} files missing after unpacking, e.g. {missing[0]}")
        self.out(f"{item['name']}: {len(names)} files unpacked to Public/wikis/{item['lang']}")
        self.mark("content:" + item["path"])

    def _homepages(self, root, homepages):
        """Firefox start pages of labdoo and student, as the Labtix installer."""
        if not homepages:
            return
        for user in ("labdoo", "student"):
            base = os.path.join(root, "home", user, ".mozilla", "firefox-esr")
            for dirpath, dirnames, _files in os.walk(base):
                for d in dirnames:
                    if "default-esr" in d:
                        prefs = os.path.join(dirpath, d, "prefs.js")
                        if not os.path.exists(prefs):
                            continue
                        with open(prefs, encoding="utf-8", errors="surrogateescape") as f:
                            text = f.read()
                        line = 'user_pref("browser.startup.homepage", %s);' % json.dumps(homepages)
                        text, n = re.subn(r'user_pref\("browser\.startup\.homepage",.*', lambda _m: line, text)
                        if not n:
                            # a profile without its own start page yet
                            text = text + ("" if not text or text.endswith("\n") else "\n") + line + "\n"
                        with open(prefs, "w", encoding="utf-8", errors="surrogateescape") as f:
                            f.write(text)
        self.out("Firefox start pages set")

    def _copy_kiwix(self, root, item):
        dest_dir = os.path.join(root, "home", "labdoo", "Public", "kiwix", "wikis")
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, item["name"])
        cur = self.state.get("file")
        offset = cur["offset"] if cur and cur.get("path") == item["path"] and os.path.exists(dest) else 0
        need_space(dest_dir, item["size"] - offset, item["name"])
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT, 0o644)
        try:
            if offset == 0:
                os.ftruncate(fd, 0)
            pos = offset
            for a, b, frag_no in self._item_frags(item, offset):
                self.report("copying", item["name"], pos, frag_no, {"lang": item["lang"]}, phase="content",
                            step_fraction=pos / (item["size"] or 1))
                last = time.monotonic()
                for chunk in self.frags.read(self.source, item["path"], a, b):
                    os.pwrite(fd, chunk, pos)
                    pos += len(chunk)
                    if time.monotonic() - last > 2:
                        last = time.monotonic()
                        self.report("copying", item["name"], pos, frag_no, {"lang": item["lang"]},
                                    phase="content", step_fraction=pos / (item["size"] or 1))
                    self.check_stop()
                os.fsync(fd)
                self.state["file"] = {"path": item["path"], "offset": pos}
                self.save()
            os.ftruncate(fd, item["size"])
            drop_cache(fd)
        finally:
            os.close(fd)
        self.report("checking", item["name"], item["size"], phase="content", step_fraction=0.0)
        last = [time.monotonic()]

        def zim_progress(done, total):
            self.check_stop()
            if time.monotonic() - last[0] > 2:
                last[0] = time.monotonic()
                self.report("checking", item["name"], item["size"], phase="content", step_fraction=done / (total or 1))

        ok = content.zim_ok(dest, progress=zim_progress)
        if ok is False:
            raise InstallError(f"{item['name']}: the copy on the disk is damaged (MD5)")
        self.state["file"] = None
        self.out(f"{item['name']}: copied" + (" and checked" if ok else ""))
        self.mark("content:" + item["path"])

    def _permissions(self, root):
        """The permission commands of the Labtix installer."""
        pub = os.path.join(root, "home", "labdoo", "Public")
        if not os.path.isdir(pub):
            return
        owner = "labdoo:labdoo"
        # the ids of labdoo in the installed system
        for line in (read_file(os.path.join(root, "etc", "passwd"), "") or "").splitlines():
            f = line.split(":")
            if len(f) > 3 and f[0] == "labdoo":
                owner = f"{f[2]}:{f[3]}"
        out = self.out
        sh(["chmod", "ug+s", pub], out, check=False)
        sh(["chown", "--recursive", owner, pub], out, check=False)
        sh(["chmod", "--recursive", "a+rw,o-w", os.path.join(pub, "kiwix")], out, check=False)
        sh(["chmod", "--recursive", "a+rw,o-w", pub], out, check=False)
        for d in ("how-to-start", "manuals"):
            if os.path.exists(os.path.join(pub, d)):
                sh(["chmod", "--recursive", "a+rw,g-w,o-w", os.path.join(pub, d)], out, check=False)
        sh(["find", pub, "-type", "d", "-exec", "chmod", "u=rwx,g=rwx,o=rx", "{}", ";"], out, check=False)


class Rate:
    """Transfer rate over the last minute."""

    def __init__(self):
        self.points = []

    def add(self, done):
        now = time.monotonic()
        if self.points and done < self.points[-1][1]:
            self.points = []
        self.points.append((now, done))
        while len(self.points) > 2 and now - self.points[0][0] > 60:
            self.points.pop(0)

    def value(self):
        if len(self.points) < 2:
            return None
        (t0, d0), (t1, d1) = self.points[0], self.points[-1]
        return (d1 - d0) / (t1 - t0) if t1 - t0 >= 3 and d1 > d0 else None


# ---------------------------------------------------------------- probing (for the server's dialog)


def link_info(server_ip):
    """How this laptop reaches the server: Wi-Fi band or cable speed."""
    info = {"kind": None}
    try:
        r = subprocess.run(["ip", "route", "get", server_ip], capture_output=True, text=True, env=clean_env(), timeout=5)
        m = re.search(r"\bdev (\S+)", r.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        m = None
    if not m:
        return info
    dev = m.group(1)
    info["interface"] = dev
    if os.path.isdir(f"/sys/class/net/{dev}/wireless") or os.path.isdir(f"/sys/class/net/{dev}/phy80211"):
        info["kind"] = "wifi"
        try:
            r = subprocess.run(["iw", "dev", dev, "link"], capture_output=True, text=True, env=clean_env(), timeout=5)
            text = r.stdout or ""
        except (OSError, subprocess.TimeoutExpired):
            text = ""
        f = re.search(r"freq:\s*(\d+)", text)
        if f:
            mhz = int(f.group(1))
            info["freq_mhz"] = mhz
            info["band"] = "2.4" if mhz < 3000 else "5" if mhz < 5950 else "6"
        b = re.search(r"tx bitrate:\s*([\d.]+)\s*MBit/s", text)
        if b:
            info["bitrate_mbit"] = float(b.group(1))
        s = re.search(r"signal:\s*(-?\d+)", text)
        if s:
            info["signal_dbm"] = int(s.group(1))
    else:
        info["kind"] = "ethernet"
        sp = read_file(f"/sys/class/net/{dev}/speed")
        try:
            if sp and int(sp) > 0:
                info["speed_mbit"] = int(sp)
        except ValueError:
            pass
    return info


def find_roots(top, depth=3):
    """Install-disk roots below a directory: where GENERIC_images/<image>/
    or wiki-archive/content_list is."""
    roots = set()
    top = os.path.abspath(top)
    for dirpath, dirnames, filenames in os.walk(top):
        rel_depth = dirpath[len(top):].count(os.sep)
        if content.is_image_dir(filenames):
            # GENERIC_images/<image> as on Labdoo's install disk; an image put
            # elsewhere: the folder that holds it
            parent = os.path.dirname(dirpath)
            roots.add(os.path.dirname(parent) if os.path.basename(parent) == content.IMAGES_DIR else parent)
            dirnames[:] = []
            continue
        if dirpath.endswith(os.path.join("wiki-archive", "content_list")):
            roots.add(os.path.dirname(os.path.dirname(dirpath)))
        if rel_depth >= depth + 1:
            dirnames[:] = []
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("System Volume Information", "$RECYCLE.BIN", "lost+found")]
    return sorted(r for r in roots if r.startswith(top))


def scan_root(root):
    """Images and content lists of an install-disk root, as install plans."""
    def files_in(rel):
        d = os.path.join(root, *rel.split("/"))
        out = {}
        try:
            for name in os.listdir(d):
                p = os.path.join(d, name)
                if os.path.isfile(p):
                    out[name] = os.path.getsize(p)
        except OSError:
            pass
        return out

    def subdirs(rel):
        d = os.path.join(root, *rel.split("/"))
        try:
            return sorted(n for n in os.listdir(d) if os.path.isdir(os.path.join(d, n)))
        except OSError:
            return []

    images = []
    for rel in content.find_images(root):
        files = files_in(rel)
        if content.image_problem(files):
            continue
        try:
            images.append(content.image_plan(rel, files, content.read_boot(os.path.join(root, *rel.split("/")))))
        except clonezilla.ImageError:
            continue
    wikis = {lang: files_in(f"{content.WIKIS_DIR}/{lang}") for lang in subdirs(content.WIKIS_DIR)}
    kiwix = {lang: files_in(f"{content.KIWIX_DIR}/{lang}") for lang in subdirs(content.KIWIX_DIR)}
    lists = []
    for fname, _size in sorted(files_in(content.LISTS_DIR).items()):
        if not fname.endswith(".txt"):
            continue
        try:
            with open(os.path.join(root, *content.LISTS_DIR.split("/"), fname), encoding="utf-8", errors="replace") as f:
                parsed = content.parse_list(f.read())
        except OSError:
            continue
        if not parsed["langs"]:
            continue  # none.txt, the "no content" choice of Labdoo's installer
        langs, missing = content.resolve_list(parsed, wikis, kiwix)
        lists.append({"list": content.list_name(fname), "langs": langs, "missing": missing, "info": parsed["info"]})
    return {"root": root, "images": images, "lists": lists}


def scan_media(exclude_disk=None):
    """Drives on the laptop with Labdoo images or content (mounted read-only
    where needed)."""
    found = []
    m = mounts()
    for d in _walk(lsblk()):
        if d.get("type") not in ("part", "disk") or not d.get("fstype") or d.get("fstype") in ("swap", "LVM2_member", "crypto_LUKS", "squashfs", "iso9660"):
            continue
        path = d.get("path") or f"/dev/{d.get('kname')}"
        disk = d.get("pkname") or d.get("kname")
        if exclude_disk and disk == os.path.basename(exclude_disk):
            continue
        mps = [mp for mp in m.get(path, []) if mp not in ("/", "/live/boot-dev", "/live/to-ram")]
        if mps:
            mp = mps[0]
        else:
            mp = os.path.join(MEDIA_MOUNT, d.get("kname"))
            os.makedirs(mp, exist_ok=True)
            r = subprocess.run(["mount", "-o", "ro", path, mp], capture_output=True, text=True, env=clean_env())
            if r.returncode != 0:
                continue
        roots = find_roots(mp)
        seen = set()
        for root in roots:
            entry = scan_root(root)
            # a root inside another one: its images were found there already
            entry["images"] = [i for i in entry["images"] if os.path.join(root, i["path"]) not in seen]
            seen.update(os.path.join(root, i["path"]) for i in entry["images"])
            if not entry["images"] and not entry["lists"]:
                continue
            entry.update({
                "device": path,
                "disk": disk,
                "label": d.get("label"),
                "fstype": d.get("fstype"),
                "usb_mbit": usb_speed(disk),
                "rotational": read_file(f"/sys/block/{disk}/queue/rotational") == "1",
            })
            found.append(entry)
    return found


def probe(server_ip=None, media=False, exclude_disk=None):
    from .collectors import storage

    res = {
        "link": link_info(server_ip) if server_ip else {},
        "ram_free": mem_available(),
        "uefi": uefi(),
        "disks": [
            {k: d.get(k) for k in ("name", "size_bytes", "size", "type", "model", "serial", "is_boot_device", "transport")}
            for d in storage.list_disks(False)
        ],
    }
    if media:
        res["media"] = scan_media(exclude_disk)
    return res



