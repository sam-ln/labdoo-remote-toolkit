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

from .. import __version__
from . import config

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
REPO = "sam-ln/labdoo-remote-toolkit"
VENTOY_REPO = "ventoy/Ventoy"
API = "https://api.github.com/repos/"
CHUNK = 4 * 1024 * 1024
SECTOR = 512
BIG_DISK = 256e9  # warn: looks more like an external hard disk than a stick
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
    path: str  # \\.\PhysicalDriveN or /dev/sdX
    number: int  # Windows disk number, -1 elsewhere
    name: str
    size: int

    def describe(self):
        size = f"{self.size / 1e9:.1f} GB" if self.size else "? GB"
        dev = f"disk {self.number}" if self.number >= 0 else self.path
        return f"{dev}: {self.name or 'USB disk'}, {size}"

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


def usb_disks():
    """USB disks that may be overwritten. The disk holding the running
    system is never included."""
    disks = []
    try:
        if IS_WINDOWS:
            rc, out, _ = ps(
                "Get-Disk | Where-Object { $_.BusType -eq 'USB' -and -not $_.IsSystem -and -not $_.IsBoot } | "
                "Select-Object Number,FriendlyName,Size | ConvertTo-Json -Compress",
                timeout=30,
            )
            for d in _json_list(out):
                disks.append(Disk(rf"\\.\PhysicalDrive{d['Number']}", int(d["Number"]), (d.get("FriendlyName") or "").strip(), int(d.get("Size") or 0)))
        elif sys.platform.startswith("linux"):
            out = subprocess.run(
                ["lsblk", "-J", "-b", "-o", "NAME,TRAN,MODEL,VENDOR,SIZE,TYPE,MOUNTPOINT"],
                capture_output=True, text=True, timeout=10,
            ).stdout
            for d in json.loads(out).get("blockdevices", []):
                if d.get("type") != "disk" or d.get("tran") != "usb":
                    continue
                mounts = [c.get("mountpoint") for c in [d] + (d.get("children") or [])]
                if any(m in ("/", "/boot", "/boot/efi", "/usr", "/home") for m in mounts):
                    continue
                name = " ".join(x.strip() for x in (d.get("vendor") or "", d.get("model") or "") if x and x.strip())
                disks.append(Disk(f"/dev/{d['name']}", -1, name, int(d.get("size") or 0)))
    except Exception as exc:
        log.warning("listing USB disks failed: %s", exc)
    return disks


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
    pat = re.compile(r"^Labtix_.+_labdoo-rtk-" + re.escape(version) + r"\.iso$", re.I)
    for a in release.get("assets") or []:
        if pat.match(a.get("name", "")):
            return a
    return None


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


def download(url, dest, size=None, sha256=None, progress=None, cancel=None):
    """Download url to dest (via dest.part). Skips the download if dest
    already exists with the right size/checksum. Returns dest."""
    if os.path.isfile(dest) and (size is None or os.path.getsize(dest) == size):
        if not sha256 or _sha256(dest, cancel=cancel) == sha256:
            log.info("using cached %s", dest)
            if progress:
                progress(1.0)
            return dest
    part = dest + ".part"
    h = hashlib.sha256()
    try:
        with urllib.request.urlopen(_request(url, "application/octet-stream"), timeout=60) as r, open(part, "wb") as f:
            total = size or int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                _check(cancel)
                buf = r.read(1024 * 1024)
                if not buf:
                    break
                f.write(buf)
                h.update(buf)
                done += len(buf)
                if progress and total:
                    progress(min(1.0, done / total))
    except Cancelled:
        _remove(part)
        raise
    except (urllib.error.URLError, OSError) as exc:
        _remove(part)
        raise FlashError(f"download failed: {exc}") from exc
    if size and os.path.getsize(part) != size:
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


def download_release_iso(progress=None, cancel=None, version=__version__):
    tag, asset = find_release_iso(version)
    dest = os.path.join(data_dir("images"), asset["name"])
    return download(asset["browser_download_url"], dest, asset.get("size"), _digest(asset), progress, cancel)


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
    else:
        unmount_all(disk)


def _finish(disk):
    if IS_WINDOWS:
        ps(f"Set-Disk -Number {disk.number} -IsOffline $false -ErrorAction SilentlyContinue")
        ps("Update-HostStorageCache -ErrorAction SilentlyContinue")
    else:
        subprocess.run(["sync"])
        for cmd in (["blockdev", "--rereadpt", disk.path], ["partprobe", disk.path]):
            try:
                if subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0:
                    break
            except (OSError, subprocess.TimeoutExpired):
                continue


def unmount_all(disk):
    try:
        mounts = open("/proc/mounts").read().splitlines()
    except OSError:
        return
    base = os.path.basename(disk.path)
    for line in mounts:
        src, mp = line.split()[:2]
        if src.startswith("/dev/") and os.path.basename(os.path.realpath(src)).startswith(base):
            mp = mp.replace("\\040", " ")
            subprocess.run(["umount", mp], capture_output=True)
            if mp in open("/proc/mounts").read():
                subprocess.run(["umount", "-l", mp], capture_output=True)


def _open_disk(disk, mode):
    try:
        return open(disk.path, mode, buffering=0)
    except PermissionError as exc:
        raise FlashError("no permission to write the stick: " + ("run as administrator" if IS_WINDOWS else "run as root")) from exc


def write_image(iso, disk, progress=None, cancel=None, verify=True, prepare=True):
    """Write the ISO to the whole disk, then read it back and compare.
    progress(phase, fraction) with phase "writing" or "verifying"."""
    size = os.path.getsize(iso)
    if disk.size and size > disk.size:
        raise FlashError(f"the stick is too small ({disk.size / 1e9:.1f} GB for a {size / 1e9:.1f} GB image)")
    if prepare:
        _prepare(disk)
    try:
        h = hashlib.sha256()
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
            with _open_disk(disk, "rb") as d:
                done = 0
                while done < size:
                    _check(cancel)
                    n = min(CHUNK, size - done)
                    v.update(d.read((n + SECTOR - 1) // SECTOR * SECTOR)[:n])
                    done += n
                    if progress:
                        progress("verifying", done / size)
            if v.digest() != h.digest():
                raise FlashError("verification failed: the stick does not contain what was written (faulty stick?)")
    finally:
        if prepare:
            _finish(disk)


# ------------------------------------------------------------------ Ventoy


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


def fetch_ventoy(progress=None, cancel=None, get_json=_get_json):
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
            with urllib.request.urlopen(_request(sums["browser_download_url"], "application/octet-stream"), timeout=30) as r:
                sha = parse_sha256_list(r.read().decode("utf-8", "replace")).get(asset["name"])
    archive = download(asset["browser_download_url"], os.path.join(base, asset["name"]), asset.get("size"), sha, progress, cancel)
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
                pct = int(open(os.path.join(tool_dir, "cli_percent.txt")).read().strip() or 0)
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
            ok = open(done_file).read().strip() == "0"
        except OSError:
            ok = False
        if not ok:
            log_txt = ""
            try:
                log_txt = open(os.path.join(tool_dir, "cli_log.txt"), errors="replace").read()[-600:]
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


def copy_file(src, dest_dir, progress=None, cancel=None):
    dest = os.path.join(dest_dir, os.path.basename(src))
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


def ventoy_flash(tool, iso, disk, progress=None, cancel=None, usb_check=True, keep_mounted=not IS_WINDOWS):
    """Install Ventoy, then copy the ISO onto it. Returns the path of the
    copied ISO. On Linux the partition stays mounted so the client config
    can be written into the ISO right after."""
    _check(cancel)
    install_ventoy(tool, disk, (lambda f: progress("installing Ventoy", f)) if progress else None, usb_check)
    root, cleanup = ventoy_mount(disk)
    try:
        free = shutil.disk_usage(root).free
        if free < os.path.getsize(iso):
            raise FlashError("not enough space on the Ventoy partition")
        dest = copy_file(iso, root, (lambda f: progress("copying ISO", f)) if progress else None, cancel)
    except BaseException:
        cleanup()
        raise
    if keep_mounted:
        subprocess.run(["sync"])
    else:
        cleanup()
    return dest
