"""Find Labtix sticks / ISO files and write the client config into them.

Three kinds of targets:

  iso-file   an .iso on a mounted drive, e.g. the Ventoy partition, or any
             .iso the user picks
  raw-disk   a USB stick the ISO was written to directly (dd, Etcher, Rufus
             in DD mode); written through the raw device, needs admin/root
             (macOS asks for the password when writing)
  slot-file  /boot/labdoo-rtk/client.ini on a mounted FAT stick (Rufus "ISO mode")
"""

import json
import logging
import os
import subprocess
import sys
from dataclasses import dataclass, field

from ..common import configslot

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
SKIP_DIRS = {"windows", "program files", "program files (x86)", "$recycle.bin", "system volume information", "ventoy"}


@dataclass
class Target:
    kind: str  # iso-file | raw-disk | slot-file
    path: str
    label: str
    offset: int = 0
    current: str = None  # ini text currently in the slot, "" if empty
    error: str = None  # set if the target cannot be used (e.g. needs admin)
    extra: dict = field(default_factory=dict)

    @property
    def usable(self):
        return self.error is None

    def describe(self):
        from .i18n import _

        kind = {
            "iso-file": _("ISO file"),
            "raw-disk": _("USB stick (ISO written directly)"),
            "slot-file": _("USB stick (files copied)"),
        }[self.kind]
        state = ""
        if self.extra.get("ask") and self.current is None:
            state = " - " + _("asks for your password")
        elif self.error:
            state = f" - {_(self.error)}"
        elif configslot.is_filled(self.current or ""):
            ssid = _ini_value(self.current, "wifi", "ssid")
            state = " - " + _("configured (Wi-Fi: {ssid})", ssid=ssid or _("none"))
        else:
            state = " - " + _("not configured")
        return f"{kind}: {self.label}{state}"


def _ini_value(text, section, key):
    import configparser

    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read_string(text or "")
        return cp.get(section, key, fallback=None)
    except configparser.Error:
        return None


def _open(path, mode, raw=False, ask=False):
    # Raw devices need unbuffered, sector aligned I/O
    if raw:
        from .flash import open_device

        return open_device(path, mode, ask)
    return open(path, mode)


def probe_iso(path, kind="iso-file", label=None, raw=False):
    """Return a Target if path is an ISO image with a config slot."""
    try:
        with _open(path, "rb", raw) as f:
            off = configslot.find_slot(f)
            if off is None:
                return None
            current = configslot.read_slot_at(f, off)
    except PermissionError:
        if IS_MAC and raw:
            # read and written with the password when writing
            return Target(kind, path, label or path, extra={"ask": True})
        return Target(kind, path, label or path, error="needs administrator rights" if IS_WINDOWS else "needs root")
    except OSError as exc:
        log.debug("cannot read %s: %s", path, exc)
        return None
    return Target(kind, path, label or path, offset=off, current=current)


def probe_slot_file(path, label=None):
    try:
        with open(path, "rb") as f:
            text = configslot.parse_slot(f.read(configslot.SLOT_SIZE + 1))
    except OSError:
        return None
    if text is None:
        return None
    t = Target("slot-file", path, label or path, current=text)
    if not os.access(path, os.W_OK):
        t.error = "read-only"
    return t


# ------------------------------------------------------------------ discovery


def _mount_points():
    """(mountpoint, fstype) of drives worth scanning."""
    out = []
    try:
        import psutil

        parts = psutil.disk_partitions(all=False)
    except Exception:
        log.debug("drive list could not be read", exc_info=True)
        parts = []
    sysdrive = (os.environ.get("SystemDrive", "C:") + "\\").upper()
    for p in parts:
        mp = p.mountpoint
        if IS_WINDOWS:
            if mp.upper() == sysdrive or "cdrom" in p.opts:
                continue
        else:
            if not mp.startswith(("/media/", "/run/media/", "/mnt/", "/Volumes/")):
                continue
        out.append((mp, (p.fstype or "").lower(), p.device))
    return out


def _iso_files(root, depth=2):
    found = []
    try:
        entries = list(os.scandir(root))
    except OSError:
        return found
    for e in entries:
        try:
            if e.is_file() and e.name.lower().endswith(".iso"):
                found.append(e.path)
            elif depth > 1 and e.is_dir() and e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                found += _iso_files(e.path, depth - 1)
        except OSError:
            continue
    return found


def _usb_disks():
    """(device path, description) of USB disks."""
    disks = []
    if IS_WINDOWS:
        cmd = [
            "powershell",
            "-NoProfile",
            "-Command",
            "Get-Disk | Where-Object BusType -eq 'USB' | "
            "Select-Object Number,FriendlyName,Size | ConvertTo-Json -Compress",
        ]
        try:
            out = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=20,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            ).stdout
            data = json.loads(out) if out.strip() else []
            if isinstance(data, dict):
                data = [data]
            for d in data:
                size = (d.get("Size") or 0) / 1e9
                disks.append(
                    (
                        rf"\\.\PhysicalDrive{d['Number']}",
                        f"disk {d['Number']} {d.get('FriendlyName') or ''} {size:.0f} GB",
                    )
                )
        except Exception as exc:
            log.debug("Get-Disk failed: %s", exc)
    elif IS_MAC:
        from . import flash

        disks = [(d.path, d.describe()) for d in flash.usb_disks()]
    elif sys.platform.startswith("linux"):
        try:
            out = subprocess.run(
                ["lsblk", "-J", "-b", "-d", "-o", "NAME,TRAN,MODEL,SIZE,TYPE"],
                capture_output=True,
                text=True,
                timeout=10,
            ).stdout
            for d in json.loads(out).get("blockdevices", []):
                if d.get("type") == "disk" and d.get("tran") == "usb":
                    size = int(d.get("size") or 0) / 1e9
                    disks.append(
                        (f"/dev/{d['name']}", f"/dev/{d['name']} {(d.get('model') or '').strip()} {size:.0f} GB")
                    )
        except Exception as exc:
            log.debug("lsblk failed: %s", exc)
    return disks


def _mac_raw_target(dev, mp, usb):
    """macOS mounts the ISO 9660 volume of a stick the image was written to.
    Its slot file shows the current config; writing goes to the raw disk."""
    from .flash import mac_whole_disk

    whole = mac_whole_disk(dev or "")
    path = f"/dev/r{whole}" if whole else None
    if path not in usb:
        return None
    t = probe_slot_file(os.path.join(mp, *configslot.SLOT_PARTS))
    if t is None:
        return None
    return Target("raw-disk", path, usb[path], current=t.current, extra={"ask": True})


def discover(extra_isos=()):
    targets = []
    seen = set()
    usb = dict(_usb_disks())
    raw_seen = set()
    for mp, fstype, dev in _mount_points():
        if fstype == "cd9660":  # macOS
            t = _mac_raw_target(dev, mp, usb)
            if t and t.path not in raw_seen:
                raw_seen.add(t.path)
                targets.append(t)
        elif fstype != "iso9660":
            t = probe_slot_file(os.path.join(mp, *configslot.SLOT_PARTS))
            if t:
                targets.append(t)
        for iso in _iso_files(mp):
            t = probe_iso(iso)
            if t and os.path.normcase(iso) not in seen:
                seen.add(os.path.normcase(iso))
                targets.append(t)
    for dev, desc in usb.items():
        if dev in raw_seen:
            continue
        t = probe_iso(dev, kind="raw-disk", label=desc, raw=True)
        # macOS without root: only sticks with a Labtix volume (above) are known
        if t and not (t.extra.get("ask") and t.current is None):
            targets.append(t)
    for iso in extra_isos:
        if os.path.normcase(iso) not in seen:
            t = probe_iso(iso)
            if t:
                targets.append(t)
    return targets


# ------------------------------------------------------------------ write


def write(target, ini_text):
    if not target.usable:
        raise configslot.SlotError(target.error)
    raw = target.kind == "raw-disk"
    if raw and IS_MAC:
        return _write_mac_raw(target, ini_text)
    with _open(target.path, "r+b", raw) as f:
        if target.kind == "slot-file":
            configslot.write_slot_at(f, 0, ini_text)
        else:
            # re-check: the stick may have been swapped since the scan
            off = configslot.find_slot(f)
            if off is None:
                raise configslot.SlotError("config slot not found any more")
            configslot.write_slot_at(f, off, ini_text)
    target.current = ini_text


def _write_mac_raw(target, ini_text):
    from . import flash

    disk = "/dev/" + flash.mac_whole_disk(target.path)
    # macOS refuses raw writes while a volume of the disk is mounted
    flash._diskutil("unmountDisk", disk, check=True)
    try:
        with _open(target.path, "r+b", raw=True, ask=True) as f:
            off = configslot.find_slot(f)
            if off is None:
                raise configslot.SlotError("no Labtix image on this stick")
            configslot.write_slot_at(f, off, ini_text)
    finally:
        flash._diskutil("mountDisk", disk)
    target.current = ini_text


def is_admin():
    if IS_WINDOWS:
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except (AttributeError, OSError):
            return False
    return os.geteuid() == 0


def relaunch_args(argv, extra=()):
    """Arguments for the restarted process: the old ones without a previous
    --usb-dialog, plus extra."""
    args, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif a == "--usb-dialog":
            skip = True
        elif not a.startswith("--usb-dialog="):
            args.append(a)
    return args + list(extra)


def relaunch_as_admin(extra=()):
    """Windows: start this program again with a UAC prompt. Returns True if
    the new process was started."""
    if not IS_WINDOWS:
        return False
    import ctypes

    args = " ".join(f'"{a}"' for a in relaunch_args(sys.argv[1:], extra))
    if getattr(sys, "frozen", False):
        exe, params = sys.executable, args
    else:
        exe, params = sys.executable, "-m labdoo_rtk.server " + args
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, None, 1)
    return rc > 32
