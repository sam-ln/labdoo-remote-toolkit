"""Put the Labtix ISO on a USB stick.

Step 1 of preparing a stick (step 2 is writing the client config, see
stick.py). The image comes from a local file or from the GitHub release
that matches this server's version. It is either written directly to the
stick (like dd / Etcher) or copied onto a Ventoy stick; Ventoy itself is
downloaded from its GitHub releases on demand and kept in the app data
folder.

Only USB disks are offered, never the system disk.
"""

import glob
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .. import __version__
from . import config

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
REPO = "sam-ln/labdoo-remote-toolkit"
VENTOY_REPO = "ventoy/Ventoy"
API = "https://api.github.com/repos/"
CHUNK = 4 * 1024 * 1024
SECTOR = 512
VENTOY_RESERVED = 64 * 1024 * 1024  # Ventoy's own partition and alignment
BIG_DISK = 128e9  # warn: looks more like an external hard disk or SSD than a stick
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class FlashError(Exception):
    pass


class Cancelled(FlashError):
    def __init__(self):
        super().__init__("cancelled")


def data_dir(*parts):
    d = os.path.join(config.config_dir(), *parts)
    os.makedirs(d, exist_ok=True)
    return d


def _check(cancel):
    if cancel is not None and cancel():
        raise Cancelled()


# ------------------------------------------------------------------ USB disks


@dataclass
class Disk:
    path: str  # \\.\PhysicalDriveN, /dev/sdX or /dev/rdiskN (macOS)
    number: int  # Windows disk number, -1 elsewhere
    name: str
    size: int
    ventoy: bool = False  # Ventoy is installed on it already
    mounts: tuple = ()  # where its partitions are mounted (E:\\, /media/x/Ventoy, ...)

    def describe(self):
        size = f"{self.size / 1e9:.1f} GB" if self.size else "? GB"
        dev = f"disk {self.number}" if self.number >= 0 else self.path
        return f"{dev}: {self.name or 'USB disk'}, {size}" + (" - Ventoy" if self.ventoy else "")

    @property
    def looks_like_hdd(self):
        return self.size > BIG_DISK


def ps(cmd, timeout=60):
    """Run a PowerShell command, return (rc, stdout, stderr)."""
    p = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd],
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=NO_WINDOW,
    )
    return p.returncode, p.stdout, p.stderr


def _json_list(out):
    data = json.loads(out) if out.strip() else []
    return [data] if isinstance(data, dict) else data


def is_ventoy(labels):
    """Ventoy sticks have a small FAT partition labelled VTOYEFI next to
    the data partition (labelled Ventoy unless renamed)."""
    labels = {str(x or "").strip().upper() for x in labels or []}
    return "VTOYEFI" in labels


def _linux_labels(dev):
    """Partition labels of an lsblk disk entry; blkid when udev has none."""
    labels = []
    for c in dev.get("children") or []:
        label = c.get("label")
        if not label and c.get("name"):
            try:
                label = subprocess.run(
                    ["blkid", "-p", "-s", "LABEL", "-o", "value", "/dev/" + c["name"]],
                    capture_output=True,
                    text=True,
                    timeout=10,
                ).stdout.strip()
            except (OSError, subprocess.TimeoutExpired):
                label = None
        labels.append(label)
    return labels


def has_ventoy(disk):
    """Check one disk for Ventoy (usb_disks does the same for all)."""
    try:
        if IS_WINDOWS:
            _, out, _ = ps(
                f"Get-Partition -DiskNumber {int(disk.number)} -ErrorAction SilentlyContinue | "
                "Get-Volume -ErrorAction SilentlyContinue | ForEach-Object { $_.FileSystemLabel }"
            )
            return is_ventoy(out.split())
        if IS_MAC:
            return any(d.ventoy for d in usb_disks() if d.path == disk.path)
        out = subprocess.run(
            ["lsblk", "-J", "-o", "NAME,LABEL", disk.path], capture_output=True, text=True, timeout=10
        ).stdout
        return any(is_ventoy(_linux_labels(d)) for d in json.loads(out).get("blockdevices", []))
    except Exception as exc:
        log.warning("checking for Ventoy failed: %s", exc)
        return False


def _sd_card(name):
    """Linux: an SD card (not the eMMC built into some laptops)."""
    try:
        with open(f"/sys/block/{name}/device/type") as f:
            return f.read().strip() == "SD"
    except OSError:
        return False


def usb_disks():
    """USB disks and SD cards that may be overwritten. The disk holding
    the running system is never included."""
    disks = []
    try:
        if IS_WINDOWS:
            rc, out, _ = ps(
                "Get-Disk | Where-Object { $_.BusType -in 'USB','SD' -and -not $_.IsSystem -and -not $_.IsBoot } | "
                "ForEach-Object { $parts = @(Get-Partition -DiskNumber $_.Number -ErrorAction SilentlyContinue); "
                "[pscustomobject]@{ Number = $_.Number; FriendlyName = $_.FriendlyName; Size = $_.Size; "
                "Labels = @($parts | Get-Volume -ErrorAction SilentlyContinue | ForEach-Object { $_.FileSystemLabel }); "
                "Letters = @($parts | ForEach-Object { [string]$_.DriveLetter } | Where-Object { $_ -match '^[A-Za-z]$' }) } } | "
                "ConvertTo-Json -Compress -Depth 3",
                timeout=30,
            )
            for d in _json_list(out):
                labels, letters = ([v] if isinstance(v, str) else v or [] for v in (d.get("Labels"), d.get("Letters")))
                disks.append(
                    Disk(
                        rf"\\.\PhysicalDrive{d['Number']}",
                        int(d["Number"]),
                        (d.get("FriendlyName") or "").strip(),
                        int(d.get("Size") or 0),
                        is_ventoy(labels),
                        tuple(f"{x}:\\" for x in letters if x),
                    )
                )
        elif IS_MAC:
            disks = mac_usb_disks(
                _plist(["diskutil", "list", "-plist", "external", "physical"]),
                lambda ident: _plist(["diskutil", "info", "-plist", ident]),
                _mac_boot_disks(),
            )
        elif sys.platform.startswith("linux"):
            out = subprocess.run(
                ["lsblk", "-J", "-b", "-o", "NAME,TRAN,MODEL,VENDOR,SIZE,TYPE,MOUNTPOINT,LABEL"],
                capture_output=True,
                text=True,
                timeout=10,
            ).stdout
            for d in json.loads(out).get("blockdevices", []):
                if d.get("type") != "disk" or not (d.get("tran") == "usb" or _sd_card(d.get("name") or "")):
                    continue
                mounts = [c.get("mountpoint") for c in [d] + (d.get("children") or [])]
                if any(m in ("/", "/boot", "/boot/efi", "/usr", "/home") for m in mounts):
                    continue
                name = " ".join(x.strip() for x in (d.get("vendor") or "", d.get("model") or "") if x and x.strip())
                if not name and (d.get("name") or "").startswith("mmcblk"):
                    name = "SD card"
                disks.append(
                    Disk(
                        f"/dev/{d['name']}",
                        -1,
                        name,
                        int(d.get("size") or 0),
                        is_ventoy(_linux_labels(d)),
                        tuple(m for m in mounts if m),
                    )
                )
    except Exception as exc:
        log.warning("listing USB disks failed: %s", exc)
    return disks


# ------------------------------------------------------------------ macOS


def _plist(cmd):
    import plistlib

    out = subprocess.run(cmd, capture_output=True, timeout=30).stdout
    return plistlib.loads(out) if out.strip() else {}


def mac_whole_disk(path):
    """disk4 for /dev/rdisk4, /dev/disk4s1 or disk4s1."""
    m = re.search(r"disk(\d+)", path)
    return f"disk{m.group(1)}" if m else None


def _mac_boot_disks():
    """Whole disks the running system is on (APFS: its physical stores)."""
    info = _plist(["diskutil", "info", "-plist", "/"])
    names = [info.get("ParentWholeDisk"), info.get("DeviceIdentifier")]
    names += [s.get("APFSPhysicalStore") for s in info.get("APFSPhysicalStores") or []]
    return {mac_whole_disk(n) for n in names if n}


def mac_usb_disks(listing, info, boot=()):
    """USB disks from "diskutil list -plist external physical"; info(ident)
    returns "diskutil info -plist ident"."""
    disks = []
    for d in listing.get("AllDisksAndPartitions") or []:
        ident = d.get("DeviceIdentifier")
        if not ident or ident in boot:
            continue
        i = info(ident) or {}
        usb = i.get("BusProtocol") == "USB" and not i.get("Internal")
        if not (usb or i.get("BusProtocol") == "Secure Digital"):
            continue
        parts = [d] + list(d.get("Partitions") or [])
        labels = [p.get("VolumeName") for p in parts]
        size = int(i.get("TotalSize") or i.get("Size") or d.get("Size") or 0)
        mounts = tuple(p["MountPoint"] for p in parts if p.get("MountPoint"))
        disks.append(Disk(f"/dev/r{ident}", -1, (i.get("MediaName") or "").strip(), size, is_ventoy(labels), mounts))
    return disks


def _diskutil(*args, check=False):
    p = subprocess.run(["diskutil", *args], capture_output=True, text=True, timeout=120)
    if check and p.returncode != 0:
        raise FlashError((p.stderr or p.stdout).strip() or f"diskutil {args[0]} failed")
    return p.returncode == 0


def _authopen(path, flags):
    """Open a device through macOS's authopen, which asks for an
    administrator password, and return the file descriptor it passes back."""
    import socket

    parent, child = socket.socketpair()
    try:
        p = subprocess.Popen(["/usr/libexec/authopen", "-stdoutpipe", "-o", str(flags), path], stdout=child.fileno())
    finally:
        child.close()
    try:
        parent.settimeout(600)
        _msg, fds, _flags, _addr = socket.recv_fds(parent, 1024, 1)
    except OSError:
        fds = []
    finally:
        parent.close()
    try:
        p.wait(30)
    except subprocess.TimeoutExpired:
        p.kill()
    if not fds:
        raise FlashError("no access to the USB drive (password not entered)")
    return fds[0]


def open_device(path, mode, ask=True):
    """Open a raw disk unbuffered. On macOS without root, ask for the
    administrator password (ask=False raises PermissionError instead)."""
    try:
        return open(path, mode, buffering=0)
    except PermissionError:
        if not (IS_MAC and ask):
            raise
    flags = os.O_RDWR if "+" in mode or "w" in mode else os.O_RDONLY
    return os.fdopen(_authopen(path, flags), mode, buffering=0)


# ------------------------------------------------------------------ downloads


def _request(url, accept="application/vnd.github+json"):
    return urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"labdoo-rtk-server/{__version__}"})


def _get_json(url):
    with urllib.request.urlopen(_request(url), timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def release_tags(version=__version__):
    """Tags a release of this version may have: v0.5.0 and v0.5."""
    tags = [f"v{version}"]
    parts = version.split(".")
    while len(parts) > 2 and parts[-1] == "0":
        parts = parts[:-1]
        tags.append("v" + ".".join(parts))
    return tags


def iso_asset(release, version=__version__):
    """The Labtix ISO among a release's assets, named like the build
    output: Labtix_<labtix version>_labdoo-rtk-<version>.iso"""
    pat = re.compile(r"^Labtix_.+_labdoo-rtk-" + re.escape(version) + r"\.iso$", re.IGNORECASE)
    for a in release.get("assets") or []:
        if pat.match(a.get("name", "")):
            return a
    return None


def latest_release(get_json=_get_json):
    """(tag, page URL) of the latest published release."""
    try:
        rel = get_json(f"{API}{REPO}/releases/latest")
    except (urllib.error.URLError, OSError) as exc:
        raise FlashError(f"cannot reach GitHub: {exc}") from exc
    return rel.get("tag_name") or "", rel.get("html_url") or f"https://github.com/{REPO}/releases/latest"


def find_release_iso(version=__version__, get_json=_get_json):
    """Return (tag, asset dict) of the ISO matching this server version."""
    for tag in release_tags(version):
        try:
            rel = get_json(f"{API}{REPO}/releases/tags/{tag}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise FlashError(f"GitHub: {exc}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise FlashError(f"cannot reach GitHub: {exc}") from exc
        a = iso_asset(rel, version)
        if a:
            return tag, a
        raise FlashError(f"release {tag} has no Labtix ISO")
    raise FlashError(f"no release found for version {version} (looked for {', '.join(release_tags(version))})")


def _sha256(path, progress=None, cancel=None):
    h = hashlib.sha256()
    size = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            _check(cancel)
            buf = f.read(CHUNK)
            if not buf:
                break
            h.update(buf)
            done += len(buf)
            if progress:
                progress(done / size if size else 1.0)
    return h.hexdigest()


def download(url, dest, size=None, sha256=None, progress=None, cancel=None, on_bytes=None):
    """Download url to dest (via dest.part). Skips the download if dest
    already exists with the right size/checksum. An interrupted download
    (dest.part) goes on where it stopped. Returns dest.
    on_bytes(done, total) is called per chunk (for rate and time left)."""
    if os.path.isfile(dest) and (size is None or os.path.getsize(dest) == size):
        if not sha256 or _sha256(dest, cancel=cancel) == sha256:
            log.info("using cached %s", dest)
            if progress:
                progress(1.0)
            return dest
    part = dest + ".part"
    h = hashlib.sha256()
    have = os.path.getsize(part) if os.path.isfile(part) else 0
    if have and size and have >= size:
        have = 0  # cannot be the start of this file
    if have:
        with open(part, "rb") as f:  # the checksum covers the whole file
            while True:
                _check(cancel)
                buf = f.read(CHUNK)
                if not buf:
                    break
                h.update(buf)
    try:
        req = _request(url, "application/octet-stream")
        if have:
            req.add_header("Range", f"bytes={have}-")
        with urllib.request.urlopen(req, timeout=60) as r:
            if have and getattr(r, "status", None) != 206:
                have = 0  # the server sends the whole file
                h = hashlib.sha256()
            if have:
                log.info("going on with %s at %d bytes", part, have)
            with open(part, "ab" if have else "wb") as f:
                total = size or (have + int(r.headers.get("Content-Length") or 0))
                done = have
                while True:
                    _check(cancel)
                    buf = r.read(1024 * 1024)
                    if not buf:
                        break
                    f.write(buf)
                    h.update(buf)
                    done += len(buf)
                    if on_bytes:
                        on_bytes(done, total)
                    elif progress and total:
                        progress(min(1.0, done / total))
    except Cancelled:
        raise  # dest.part stays for the next try
    except (urllib.error.URLError, OSError) as exc:
        raise FlashError(f"download failed: {exc}") from exc
    if size and os.path.getsize(part) != size:
        if os.path.getsize(part) > size:
            _remove(part)
        raise FlashError("download incomplete")
    if sha256 and h.hexdigest() != sha256:
        _remove(part)
        raise FlashError("download is corrupt (checksum mismatch)")
    os.replace(part, dest)
    return dest


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _digest(asset):
    d = asset.get("digest") or ""
    return d[7:] if d.startswith("sha256:") else None


def _sudo_user():
    """(home, uid, gid) of the user who started the server with sudo, or None."""
    if IS_WINDOWS or IS_MAC or os.geteuid() != 0 or not os.environ.get("SUDO_USER"):
        return None
    try:
        import pwd

        pw = pwd.getpwnam(os.environ["SUDO_USER"])
    except (ImportError, KeyError):
        return None
    return pw.pw_dir, pw.pw_uid, pw.pw_gid


def iso_cache_dir():
    """Where downloaded ISOs are kept: the app data folder; under sudo the
    one of the user, so the ISO is not downloaded again for root."""
    sudo = _sudo_user()
    portable = getattr(sys, "frozen", False) and os.path.isfile(
        os.path.join(os.path.dirname(sys.executable), config.CONFIG_NAME)
    )
    if sudo and not portable:
        home, uid, gid = sudo
        d = os.path.join(home, ".config", "labdoo-rtk", "images")
        made = []
        p = d
        while not os.path.isdir(p):
            made.append(p)
            p = os.path.dirname(p)
        os.makedirs(d, exist_ok=True)
        for m in made:
            _chown(m, uid, gid)
        return d
    return data_dir("images")


def _chown(path, uid, gid):
    try:
        os.chown(path, uid, gid)
    except (OSError, AttributeError):
        pass


def _iso_pattern(version):
    return re.compile(r"^Labtix_.+_labdoo-rtk-" + re.escape(version) + r"\.iso$", re.IGNORECASE)


def _cache_dirs():
    dirs = [iso_cache_dir(), data_dir("images")]
    return list(dict.fromkeys(dirs))


def cached_iso(version=__version__):
    """A downloaded and checked ISO for this version, without asking GitHub."""
    pat = _iso_pattern(version)
    for d in _cache_dirs():
        try:
            names = sorted(os.listdir(d), reverse=True)
        except OSError:
            continue
        for name in names:
            path = os.path.join(d, name)
            if not pat.match(name) or not os.path.isfile(path):
                continue
            try:
                with open(path + ".sha256", encoding="utf-8") as f:
                    info = json.load(f)
                st = os.stat(path)
                if info.get("size") == st.st_size and info.get("mtime") == int(st.st_mtime):
                    return path
            except (OSError, ValueError, AttributeError):
                continue
    return None


def _remember(path, sha256):
    """Note that path was checked, so the next flash uses it without
    downloading or hashing it again."""
    st = os.stat(path)
    with open(path + ".sha256", "w", encoding="utf-8") as f:
        json.dump({"sha256": sha256, "size": st.st_size, "mtime": int(st.st_mtime)}, f)


def _prune(keep):
    """Remove the ISOs of other versions (about 1.5 GB each)."""
    d = os.path.dirname(keep)
    for name in os.listdir(d):
        path = os.path.join(d, name)
        base = name[: -len(".sha256")] if name.endswith(".sha256") else name.removesuffix(".part")
        if re.match(r"^Labtix_.+_labdoo-rtk-.+\.iso$", base, re.IGNORECASE) and base != os.path.basename(keep):
            _remove(path)


def download_release_iso(progress=None, cancel=None, version=__version__, on_bytes=None):
    """The Labtix ISO of this version: the one downloaded before, or from
    the GitHub release (going on with an interrupted download)."""
    cached = cached_iso(version)
    if cached:
        log.info("using cached %s", cached)
        if progress:
            progress(1.0)
        return cached
    tag, asset = find_release_iso(version)
    d = iso_cache_dir()
    dest = os.path.join(d, asset["name"])
    path = download(asset["browser_download_url"], dest, asset.get("size"), _digest(asset), progress, cancel, on_bytes)
    _remember(path, _digest(asset) or _sha256(path, cancel=cancel))
    _prune(path)
    sudo = _sudo_user()
    if sudo:
        for p in (path, path + ".sha256"):
            _chown(p, sudo[1], sudo[2])
    return path


class RateMeter:
    """Download rate (smoothed over a few seconds) and time left."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.samples = []  # (time, bytes)

    def update(self, done, total):
        """Returns (bytes per second, seconds left), each None until known."""
        now = self.clock()
        self.samples.append((now, done))
        while len(self.samples) > 2 and now - self.samples[0][0] > 5:
            self.samples.pop(0)
        t0, d0 = self.samples[0]
        if now - t0 < 1 or done <= d0:
            return None, None
        rate = (done - d0) / (now - t0)
        left = (total - done) / rate if total and total > done else None
        return rate, left


# ------------------------------------------------------------------ disk access


def _prepare(disk):
    """Make the whole disk writable: nothing mounted, no volumes Windows
    would hold open."""
    if IS_WINDOWS:
        n = disk.number
        # Remove the partition table so no volume is mounted, then take the
        # disk offline so Windows does not mount the new partitions while
        # the image is written. Raw access to an offline disk still works.
        ps(f"Clear-Disk -Number {n} -RemoveData -RemoveOEM -Confirm:$false -ErrorAction SilentlyContinue", 120)
        ps(f"Set-Disk -Number {n} -IsOffline $true -ErrorAction SilentlyContinue")
        ps(f"Set-Disk -Number {n} -IsReadOnly $false -ErrorAction SilentlyContinue")
    elif IS_MAC:
        _diskutil("unmountDisk", "force", "/dev/" + mac_whole_disk(disk.path), check=True)
    else:
        unmount_all(disk)


def _finish(disk):
    if IS_WINDOWS:
        ps(f"Set-Disk -Number {disk.number} -IsOffline $false -ErrorAction SilentlyContinue")
        ps("Update-HostStorageCache -ErrorAction SilentlyContinue")
    elif IS_MAC:
        # read the new partitions and mount the Labtix volume
        _diskutil("mountDisk", "/dev/" + mac_whole_disk(disk.path))
    else:
        subprocess.run(["sync"])
        for cmd in (["blockdev", "--rereadpt", disk.path], ["partprobe", disk.path]):
            try:
                if subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0:
                    break
            except (OSError, subprocess.TimeoutExpired):
                continue


# Asks Windows to eject the USB device the disk belongs to, like "Safely
# remove hardware". Prints "ok" or the reason Windows refused.
_EJECT_PS = r"""
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class LrtkEject {
  [DllImport("cfgmgr32.dll", CharSet = CharSet.Unicode)]
  static extern int CM_Locate_DevNodeW(out int inst, string id, int flags);
  [DllImport("cfgmgr32.dll")]
  static extern int CM_Get_Parent(out int parent, int inst, int flags);
  [DllImport("cfgmgr32.dll", CharSet = CharSet.Unicode)]
  static extern int CM_Request_Device_EjectW(int inst, out int veto, StringBuilder name, int len, int flags);
  public static string Eject(string id) {
    int inst, parent, veto;
    if (CM_Locate_DevNodeW(out inst, id, 0) != 0) return "device not found";
    var name = new StringBuilder(260);
    if (CM_Request_Device_EjectW(inst, out veto, name, 260, 0) == 0 && veto == 0) return "ok";
    if (CM_Get_Parent(out parent, inst, 0) == 0) {
      name.Clear();
      if (CM_Request_Device_EjectW(parent, out veto, name, 260, 0) == 0 && veto == 0) return "ok";
    }
    return "in use (" + veto + ") " + name.ToString();
  }
}
'@
$id = (Get-CimInstance Win32_DiskDrive | Where-Object { $_.Index -eq NUMBER }).PNPDeviceID
if (-not $id) { 'device not found' } else { [LrtkEject]::Eject($id) }
"""


def eject(disk):
    """Flush and eject the stick so it can be pulled out. Raises FlashError
    when the system refuses (a program still uses it)."""
    if IS_WINDOWS:
        rc, out, err = ps(_EJECT_PS.replace("NUMBER", str(int(disk.number))), 60)
        result = (out or "").strip().splitlines()[-1:] or [err.strip()]
        if result[0] != "ok":
            raise FlashError(
                f"Windows did not eject the USB drive: {result[0] or 'unknown error'}. Close programs and windows that use it and try again."
            )
        return
    if IS_MAC:
        if not _diskutil("eject", "/dev/" + mac_whole_disk(disk.path)):
            raise FlashError("macOS did not eject the USB drive. Close programs and windows that use it and try again.")
        return
    subprocess.run(["sync"])
    unmount_all(disk)
    for cmd in (["udisksctl", "power-off", "-b", disk.path], ["eject", disk.path]):
        try:
            if subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0:
                return
        except (OSError, subprocess.TimeoutExpired):
            continue
    raise FlashError("could not eject the USB drive; it is unmounted and can be removed")


def unmount_all(disk):
    if IS_MAC:
        _diskutil("unmountDisk", "/dev/" + mac_whole_disk(disk.path))
        return
    try:
        mounts = Path("/proc/mounts").read_text().splitlines()
    except OSError:
        return
    base = os.path.basename(disk.path)
    for line in mounts:
        src, mp = line.split()[:2]
        if src.startswith("/dev/") and os.path.basename(os.path.realpath(src)).startswith(base):
            mp = mp.replace("\\040", " ")
            subprocess.run(["umount", mp], capture_output=True)
            if mp in Path("/proc/mounts").read_text():
                subprocess.run(["umount", "-l", mp], capture_output=True)


def _open_disk(disk, mode):
    try:
        return open_device(disk.path, mode)
    except PermissionError as exc:
        raise FlashError(
            "no permission to write the USB drive: " + ("run as administrator" if IS_WINDOWS else "run as root")
        ) from exc


def too_small(room, size):
    return f"the image does not fit: {size / 1e9:.1f} GB, only {max(room, 0) / 1e9:.1f} GB free"


def write_image(iso, disk, progress=None, cancel=None, verify=True, prepare=True):
    """Write the ISO to the whole disk, then read it back and compare.
    progress(phase, fraction) with phase "writing" or "verifying"."""
    size = os.path.getsize(iso)
    if disk.size and size > disk.size:
        raise FlashError(too_small(disk.size, size))
    if prepare:
        _prepare(disk)
    try:
        h = hashlib.sha256()
        # one handle for writing and verifying: on macOS each open asks for
        # the password
        with open(iso, "rb") as src, _open_disk(disk, "r+b") as dst:
            done = 0
            while True:
                _check(cancel)
                buf = src.read(CHUNK)
                if not buf:
                    break
                h.update(buf)
                if len(buf) % SECTOR:
                    buf += b"\0" * (SECTOR - len(buf) % SECTOR)
                dst.write(buf)
                done += len(buf)
                if progress:
                    progress("writing", min(1.0, done / size))
            try:
                os.fsync(dst.fileno())
            except OSError:
                pass
            if verify:
                v = hashlib.sha256()
                dst.seek(0)
                done = 0
                while done < size:
                    _check(cancel)
                    n = min(CHUNK, size - done)
                    v.update(dst.read((n + SECTOR - 1) // SECTOR * SECTOR)[:n])
                    done += n
                    if progress:
                        progress("verifying", done / size)
                if v.digest() != h.digest():
                    raise FlashError(
                        "verification failed: the USB drive does not contain what was written (faulty drive?)"
                    )
    finally:
        if prepare:
            _finish(disk)


# ------------------------------------------------------------------ Ventoy


def can_install_ventoy():
    """Ventoy2Disk exists for Windows and Linux only."""
    return not IS_MAC


def ventoy_platform_suffix():
    return "-windows.zip" if IS_WINDOWS else "-linux.tar.gz"


def ventoy_asset(release):
    suffix = ventoy_platform_suffix()
    for a in release.get("assets") or []:
        n = a.get("name", "")
        if n.startswith("ventoy-") and n.endswith(suffix):
            return a
    return None


def parse_sha256_list(text):
    """Lines like '<hash>  <file name>' -> {name: hash}"""
    out = {}
    for line in text.splitlines():
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(\S+)\s*$", line.strip())
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


def ventoy_cached():
    """Path of an already downloaded Ventoy2Disk tool, or None."""
    exe = "Ventoy2Disk.exe" if IS_WINDOWS else "Ventoy2Disk.sh"
    found = sorted(glob.glob(os.path.join(config.config_dir(), "ventoy", "*", "ventoy-*", exe)))
    return found[-1] if found else None


def fetch_ventoy(progress=None, cancel=None, get_json=_get_json, on_bytes=None):
    """Download and unpack the latest Ventoy release for this platform.
    Returns the path of Ventoy2Disk.exe / Ventoy2Disk.sh."""
    try:
        rel = get_json(f"{API}{VENTOY_REPO}/releases/latest")
    except (urllib.error.URLError, OSError) as exc:
        raise FlashError(f"cannot reach GitHub: {exc}") from exc
    asset = ventoy_asset(rel)
    if not asset:
        raise FlashError("no Ventoy download for this system in the latest release")
    tag = re.sub(r"[^\w.-]", "_", rel.get("tag_name") or "latest")
    base = data_dir("ventoy", tag)
    sha = _digest(asset)
    if not sha:
        sums = next((a for a in rel.get("assets") or [] if a.get("name") == "sha256.txt"), None)
        if sums:
            with urllib.request.urlopen(
                _request(sums["browser_download_url"], "application/octet-stream"), timeout=30
            ) as r:
                sha = parse_sha256_list(r.read().decode("utf-8", "replace")).get(asset["name"])
    archive = download(
        asset["browser_download_url"],
        os.path.join(base, asset["name"]),
        asset.get("size"),
        sha,
        progress,
        cancel,
        on_bytes,
    )
    unpack(archive, base)
    exe = "Ventoy2Disk.exe" if IS_WINDOWS else "Ventoy2Disk.sh"
    found = glob.glob(os.path.join(base, "ventoy-*", exe))
    if not found:
        raise FlashError(f"{exe} not found in {asset['name']}")
    return found[0]


def unpack(archive, dest):
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for m in z.namelist():
                if m.startswith("/") or ".." in m.split("/"):
                    raise FlashError("unsafe path in archive")
            z.extractall(dest)
    else:
        import tarfile

        with tarfile.open(archive) as t:
            if hasattr(tarfile, "data_filter"):
                t.extractall(dest, filter="data")
            else:
                for m in t.getmembers():
                    if m.name.startswith("/") or ".." in m.name.split("/"):
                        raise FlashError("unsafe path in archive")
                t.extractall(dest)


def install_ventoy(tool, disk, progress=None, usb_check=True):
    """Install Ventoy on the disk (erases it)."""
    if IS_MAC:
        raise FlashError("Ventoy cannot be installed on macOS")
    tool_dir = os.path.dirname(tool)
    if IS_WINDOWS:
        for f in ("cli_percent.txt", "cli_done.txt", "cli_log.txt"):
            _remove(os.path.join(tool_dir, f))
        cmd = [tool, "VTOYCLI", "/I", f"/PhyDrive:{disk.number}"] + ([] if usb_check else ["/NOUSBCheck"])
        p = subprocess.Popen(cmd, cwd=tool_dir, creationflags=NO_WINDOW)
        done_file = os.path.join(tool_dir, "cli_done.txt")
        # not cancellable: stopping half way leaves a broken stick
        while p.poll() is None or not os.path.exists(done_file):
            try:
                pct = int(Path(tool_dir, "cli_percent.txt").read_text().strip() or 0)
                if progress:
                    progress(pct / 100)
            except (OSError, ValueError):
                pass
            if p.poll() is not None:
                # give it a moment to write the result file
                for _ in range(10):
                    if os.path.exists(done_file):
                        break
                    time.sleep(0.5)
                break
            time.sleep(0.5)
        try:
            ok = Path(done_file).read_text().strip() == "0"
        except OSError:
            ok = False
        if not ok:
            log_txt = ""
            try:
                log_txt = Path(tool_dir, "cli_log.txt").read_text(errors="replace")[-600:]
            except OSError:
                pass
            raise FlashError("Ventoy installation failed. " + log_txt.strip())
    else:
        unmount_all(disk)
        p = subprocess.run(
            ["sh", os.path.basename(tool), "-I", disk.path],
            cwd=tool_dir,
            input="y\ny\n",
            capture_output=True,
            text=True,
            timeout=600,
        )
        out = p.stdout + p.stderr
        if p.returncode != 0 or "successfully" not in out.lower():
            raise FlashError("Ventoy installation failed: " + out.strip()[-600:])
        subprocess.run(["sync"])
    if progress:
        progress(1.0)


def _partition1(disk):
    base = disk.path
    return base + ("p1" if base[-1].isdigit() else "1")


def ventoy_mount(disk, timeout=60):
    """Mount (or find) the Ventoy data partition. Returns (path, cleanup)."""
    deadline = time.monotonic() + timeout
    if IS_WINDOWS:
        n = disk.number
        while True:
            ps("Update-HostStorageCache -ErrorAction SilentlyContinue")
            rc, out, _ = ps(
                f"Get-Partition -DiskNumber {n} -PartitionNumber 1 -ErrorAction SilentlyContinue | "
                "Select-Object DriveLetter | ConvertTo-Json -Compress"
            )
            letter = None
            for d in _json_list(out):
                letter = d.get("DriveLetter")
                if isinstance(letter, int):
                    letter = chr(letter)
            if letter and str(letter).strip("\0 "):
                root = f"{letter}:\\"
                if os.path.isdir(root):
                    return root, lambda: None
            ps(
                f"Get-Partition -DiskNumber {n} -PartitionNumber 1 -ErrorAction SilentlyContinue | "
                "Add-PartitionAccessPath -AssignDriveLetter -ErrorAction SilentlyContinue"
            )
            if time.monotonic() > deadline:
                raise FlashError("the Ventoy partition did not get a drive letter")
            time.sleep(2)
    if IS_MAC:
        part = mac_whole_disk(disk.path) + "s1"
        while True:
            _diskutil("mount", part)
            mp = _plist(["diskutil", "info", "-plist", part]).get("MountPoint")
            if mp and os.path.isdir(mp):
                return mp, lambda: _diskutil("unmount", part)
            if time.monotonic() > deadline:
                raise FlashError(f"cannot mount the Ventoy partition ({part})")
            time.sleep(2)
    part = _partition1(disk)
    while not os.path.exists(part):
        if time.monotonic() > deadline:
            raise FlashError(f"{part} did not appear")
        subprocess.run(["partprobe", disk.path], capture_output=True)
        time.sleep(1)
    mp = tempfile.mkdtemp(prefix="labdoo-ventoy-")
    for cmd in (["mount", part, mp], ["mount.exfat-fuse", part, mp], ["mount", "-t", "ntfs3", part, mp]):
        if subprocess.run(cmd, capture_output=True).returncode == 0:
            break
    else:
        os.rmdir(mp)
        raise FlashError(f"cannot mount {part}: no exFAT support (install exfat-fuse)")

    def cleanup():
        subprocess.run(["sync"])
        subprocess.run(["umount", mp], capture_output=True)
        try:
            os.rmdir(mp)
        except OSError:
            pass

    return mp, cleanup


def labtix_isos(root, depth=3):
    """Labtix RTK ISOs on a Ventoy partition, as paths relative to root."""
    found = []
    root = os.path.abspath(root)
    for dirpath, dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        level = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = (
            []
            if level >= depth
            else [d for d in dirs if not d.startswith((".", "$")) and d.lower() != "system volume information"]
        )
        for f in files:
            if f.lower().endswith(".iso") and "labdoo-rtk" in f.lower():
                found.append(os.path.normpath(os.path.join(rel, f)))
    return sorted(found)


def ventoy_labtix_isos(disk):
    """Mount the Ventoy partition and list the Labtix RTK ISOs on it."""
    root, cleanup = ventoy_mount(disk)
    try:
        return labtix_isos(root)
    finally:
        cleanup()


def _free_name(dest_dir, name):
    base, ext = os.path.splitext(name)
    n = 2
    while os.path.exists(os.path.join(dest_dir, name)):
        name = f"{base}-{n}{ext}"
        n += 1
    return name


def copy_file(src, dest_dir, progress=None, cancel=None, name=None):
    dest = os.path.join(dest_dir, name or os.path.basename(src))
    size = os.path.getsize(src)
    done = 0
    with open(src, "rb") as s, open(dest + ".part", "wb") as d:
        while True:
            _check(cancel)
            buf = s.read(CHUNK)
            if not buf:
                break
            d.write(buf)
            done += len(buf)
            if progress:
                progress(done / size if size else 1.0)
        d.flush()
        os.fsync(d.fileno())
    os.replace(dest + ".part", dest)
    return dest


VENTOY_TIMEOUT = 5  # seconds until Ventoy starts the Labtix ISO by itself


def ventoy_autoboot(root, name, timeout=VENTOY_TIMEOUT):
    """Let Ventoy start the ISO root/name after timeout seconds: the control
    plugin in /ventoy/ventoy.json (VTOY_DEFAULT_IMAGE, VTOY_MENU_TIMEOUT,
    VTOY_SECONDARY_TIMEOUT for the "normal mode / grub2 mode" menu). Other
    settings in the file stay; an unreadable file is left alone."""
    path = os.path.join(root, "ventoy", "ventoy.json")
    data = {}
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError) as exc:
            log.warning("ventoy.json not changed (%s): %s", path, exc)
            return False
        if not isinstance(data, dict):
            log.warning("ventoy.json not changed: not a JSON object")
            return False
    want = {
        "VTOY_DEFAULT_IMAGE": "/" + name.replace(os.sep, "/").lstrip("/"),
        "VTOY_MENU_TIMEOUT": str(timeout),
        "VTOY_SECONDARY_TIMEOUT": str(timeout),
    }
    old = data.get("control") if isinstance(data.get("control"), list) else []
    control = [c for c in old if not (isinstance(c, dict) and set(c) & set(want))]
    data["control"] = control + [{k: v} for k, v in want.items()]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    os.replace(path + ".tmp", path)
    return True


def ventoy_flash(
    tool, iso, disk, progress=None, cancel=None, usb_check=True, keep_mounted=not IS_WINDOWS, install=True, replace=None
):
    """Install Ventoy (unless install is False: it is there already and
    the other ISOs stay), then copy the ISO onto it. replace: True deletes
    the Labtix RTK ISOs already on it, False keeps them (a new name is
    used if the file exists), None overwrites a file with the same name.
    Returns the path of the copied ISO. On Linux the partition stays
    mounted so the client config can be written into the ISO right after."""
    _check(cancel)
    size = os.path.getsize(iso)
    if install:
        if disk.size and size > disk.size - VENTOY_RESERVED:
            raise FlashError(too_small(disk.size - VENTOY_RESERVED, size))
        install_ventoy(tool, disk, (lambda f: progress("installing Ventoy", f)) if progress else None, usb_check)
    root, cleanup = ventoy_mount(disk)
    try:
        name = os.path.basename(iso)
        replaced = labtix_isos(root) if replace else []
        if replace is False:
            name = _free_name(root, name)
        elif os.path.isfile(os.path.join(root, name)):
            replaced.append(name)
        # nothing is deleted before it is clear that the new image fits
        free = shutil.disk_usage(root).free + sum(os.path.getsize(os.path.join(root, r)) for r in set(replaced))
        if free < size:
            raise FlashError(too_small(free, size))
        for rel in labtix_isos(root) if replace else []:
            os.remove(os.path.join(root, rel))
        dest = copy_file(iso, root, (lambda f: progress("copying ISO", f)) if progress else None, cancel, name)
        try:
            ventoy_autoboot(root, os.path.basename(dest))
        except OSError as exc:  # the stick works without it
            log.warning("could not write ventoy.json: %s", exc)
    except BaseException:
        cleanup()
        raise
    if keep_mounted:
        subprocess.run(["sync"])
    else:
        cleanup()
    return dest
