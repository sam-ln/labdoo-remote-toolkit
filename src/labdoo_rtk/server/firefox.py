"""Firefox helper: hands the stored laptop data to the Labdoo extension.

The extension cannot read files, so Firefox starts this module as a
native messaging host. It reads the server database (read only) and
answers with the values for the Labdoo "Dootronic" form. The server
registers the host every time it starts.

Run as host:  python -m labdoo_rtk.server.firefox
"""

import base64
import json
import logging
import os
import shutil
import sqlite3
import struct
import sys
import threading
import time
from pathlib import Path

from .. import __version__
from ..common.model import compose_model
from . import config, i18n, labdoo, photo, present

log = logging.getLogger(__name__)

HOST_NAME = "labdoo_rtk"
EXTENSION_ID = "labdoo-remote-toolkit@sam-ln"
HOST_EXE = "labdoo-rtk-firefox-host" + (".exe" if sys.platform == "win32" else "")
SETTINGS_NAME = "native-host.json"
WIPED_NOTE = "Data has been securely wiped."

DESKTOP_CHASSIS = {3, 4, 5, 6, 7, 13, 15, 16, 24, 35, 36}


# ------------------------------------------------------------ form values


def _int(x):
    try:
        return int(str(x).strip())
    except (TypeError, ValueError):
        return None


def device_type(report):
    chassis = _int((report.get("system") or {}).get("chassis_type"))
    if chassis in DESKTOP_CHASSIS and not present.present_batteries(report):
        return "desktop"
    return "laptop"


def model_name(system):
    """Brand and model, as the Labdoo form asks for."""
    if system.get("vendor") and (system.get("product_name") or system.get("product_version")):
        name = compose_model(system.get("vendor"), system.get("product_name"), system.get("product_version"))
        if name:
            return name
    return system.get("model") or ""


def is_wiped(report):
    shred = report.get("shred") or {}
    return bool(shred.get("ok"))


def _num(x, digits=0):
    if x is None:
        return ""
    if digits == 0:
        return str(round(x))
    return f"{round(x, digits):g}"


def form_values(dev):
    """Values for the Labdoo form fields, as strings ("" = unknown)."""
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    mem = r.get("memory") or {}
    storage = r.get("storage") or {}
    bat = present.primary_battery(r) or {}
    wiped = is_wiped(r)

    disk_bytes = storage.get("internal_total_bytes")
    if disk_bytes is None and storage.get("disks") is not None:
        disk_bytes = sum(d.get("size_bytes") or 0 for d in present.internal_disks(r))
    runtime_h = bat.get("runtime_estimate_h")
    # a defect battery counts as none: Labdoo asks for 0 in that case
    bat_defect = bool(bat) and present.battery_verdict(bat)[0] == "defect"

    return {
        "model": model_name(system),
        "serial": dev["serial"],
        "device_type": device_type(r),
        "cpu_mhz": _num(cpu["max_ghz"] * 1000) if cpu.get("max_ghz") else "",
        "cores": _num(cpu.get("cores")),
        "ram_mb": _num(mem.get("installed_mb")),
        "hdd_gb": _num(disk_bytes / 1e9) if disk_bytes else "",
        "battery_minutes": "0" if bat_defect else _num(runtime_h * 60) if runtime_h else "",
        # the higher of the battery's design and highest measured voltage
        "volts": _num(present.labdoo_volts(r), 1),
        "amp_hours": "0" if bat_defect else _num(bat.get("full_mah")),
        # what the installer put on it, else "none" after a wipe
        "os": present.installed_text(dev) or ("none" if wiped else ""),
        "technical_note": WIPED_NOTE if wiped else "",
    }


def entry(dev):
    """One laptop in the extension's list."""
    r = dev.get("report") or {}
    shred = r.get("shred")
    results = present.tests(dev, False)
    passed, counted, _failed, _running = present.test_counts(results)
    return {
        "serial": dev["serial"],
        "model": present.model(dev),
        "labdoo_id": dev.get("labdoo_id") or "",
        "added": present.fmt_time(dev.get("first_seen")),
        "first_seen": dev.get("first_seen") or 0,
        "tests": f"{passed}/{counted}" if counted else "",
        "wiped": None if not shred else bool(shred.get("ok")),
        "wipe_stopped": bool(shred and shred.get("stopped")),
        "fields": form_values(dev),
    }


def safe_entry(dev):
    """entry(), or just the serial when the stored data has an unexpected shape."""
    try:
        return entry(dev)
    except Exception:
        log.warning("stored data of %s has an unexpected shape", dev.get("serial"), exc_info=True)
        return {
            "serial": dev["serial"],
            "model": "",
            "added": "",
            "first_seen": 0,
            "tests": "",
            "wiped": None,
            "fields": {"serial": dev["serial"]},
        }


# ------------------------------------------------------------ database


def store_labdoo_id(db_path, serial, labdoo_id, status=None):
    """Write the Labdoo ID of a laptop; returns the number of laptops changed."""
    if not os.path.isfile(db_path):
        raise FileNotFoundError(f"database not found: {db_path}")
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        cur = conn.execute(
            "UPDATE devices SET labdoo_id=?, labdoo_status=COALESCE(?, labdoo_status) WHERE serial=?",
            (labdoo_id, status, serial),
        )
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


# "Tag on labdoo.org" in the server leaves the serial here; the extension
# fills the form with it when the Create Dootronic page opens (also after
# logging in first).
FILL_REQUEST_NAME = "labdoo-fill-request.json"
FILL_REQUEST_MAX_AGE = 3600


def fill_request_path(db_path):
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), FILL_REQUEST_NAME)


def request_fill(db_path, serial, now=None):
    path = fill_request_path(db_path)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"serial": serial, "time": time.time() if now is None else now}, f)
    os.replace(path + ".tmp", path)


def take_fill_request(db_path, now=None, max_age=FILL_REQUEST_MAX_AGE):
    """Serial of a pending fill request (removed when read), or None."""
    path = fill_request_path(db_path)
    try:
        with open(path, encoding="utf-8") as f:
            req = json.load(f)
        os.remove(path)
    except (OSError, ValueError):
        return None
    now = time.time() if now is None else now
    if not isinstance(req, dict) or not req.get("serial") or not 0 <= now - float(req.get("time") or 0) <= max_age:
        return None
    return str(req["serial"])


def read_devices(db_path):
    if not os.path.isfile(db_path):
        raise FileNotFoundError(f"database not found: {db_path}")
    uri = Path(db_path).resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM devices ORDER BY first_seen DESC").fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        d = dict(row)
        try:
            d["report"] = json.loads(d.get("report") or "{}")
        except ValueError:
            d["report"] = {}
        out.append(d)
    return out


def handle(msg, db_path):
    cmd = (msg or {}).get("cmd")
    if cmd == "ping":
        return {"ok": True, "version": __version__}
    if cmd == "list":
        try:
            devices = [safe_entry(d) for d in read_devices(db_path)]
        except (OSError, sqlite3.Error) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "version": __version__, "database": db_path, "devices": devices}
    if cmd == "take_fill":
        serial = take_fill_request(db_path)
        if not serial:
            return {"ok": True, "device": None}
        try:
            dev = next((d for d in read_devices(db_path) if d["serial"] == serial), None)
        except (OSError, sqlite3.Error) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "device": safe_entry(dev) if dev else None}
    if cmd == "set_labdoo_id":
        # the extension saw the page of a dootronic it filled the form for
        try:
            lid = labdoo.normalize_id(msg.get("id"))
            status = str(msg.get("status") or "").upper() or None
            n = store_labdoo_id(db_path, str(msg.get("serial") or ""), lid, status)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        except (OSError, sqlite3.Error) as exc:
            return {"ok": False, "error": str(exc)}
        return {"ok": True, "updated": n}
    return {"ok": False, "error": f"unknown command: {cmd!r}"}


# ------------------------------------------------------------ host


def read_message(stream):
    head = stream.read(4)
    if len(head) < 4:
        return None
    (n,) = struct.unpack("=I", head)
    return json.loads(stream.read(n).decode("utf-8"))


def write_message(stream, obj):
    data = json.dumps(obj).encode("utf-8")
    stream.write(struct.pack("=I", len(data)))
    stream.write(data)
    stream.flush()


def settings_path():
    env = os.environ.get("LABDOO_RTK_HOST_SETTINGS")
    if env:
        return env
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), SETTINGS_NAME)
    return os.path.join(config.config_dir(), "firefox", SETTINGS_NAME)


def database_path():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            db = json.load(f).get("database")
        if db:
            return db
    except (OSError, ValueError):
        pass
    return os.path.join(config.config_dir(), "devices.sqlite3")


PHOTO_PART_CHARS = 600_000  # Firefox takes at most 1 MB per message from the helper


class Host:
    """Answers the extension's messages. With runtime.connectNative the
    helper keeps running while the extension holds the connection: then it
    can also run the photo web server (photo.py) and send the pictures
    from the phone as events."""

    def __init__(self, stdout, db_path, photo_server=None):
        self.stdout = stdout
        self.db_path = db_path
        self.lock = threading.Lock()
        self.photos = None
        self.photo_server = photo_server  # for tests: a factory like photo.PhotoServer
        self.photo_count = 0

    def send(self, obj):
        with self.lock:
            write_message(self.stdout, obj)

    def handle(self, msg):
        cmd = (msg or {}).get("cmd") or ""
        if cmd.startswith("photo_"):
            answer = self.handle_photo(cmd, msg)
        else:
            answer = handle(msg, self.db_path)
        if isinstance(msg, dict) and "re" in msg:
            answer["re"] = msg["re"]
        return answer

    def handle_photo(self, cmd, msg):
        if cmd == "photo_start":
            if msg.get("lang") in i18n.LANGUAGES:
                i18n.set_language(msg["lang"])
            target = msg.get("target") or {}
            if self.photos is None or not self.photos.running():
                factory = self.photo_server or photo.PhotoServer
                self.photos = factory(self._photo_received, self._photo_idle)
                try:
                    urls = self.photos.start(target)
                except OSError as exc:
                    self.photos = None
                    return {"ok": False, "error": str(exc)}
            else:
                self.photos.set_target(target)
                urls = self.photos.urls()
            return {"ok": True, "urls": urls, "qr": [photo.qr_data_uri(u) for u in urls]}
        if self.photos is None:
            return {"ok": False, "error": "the photo web server is not running"}
        if cmd == "photo_target":
            self.photos.set_target(msg.get("target") or {})
            return {"ok": True}
        if cmd == "photo_result":
            self.photos.set_result(msg.get("ok"), msg.get("error"))
            return {"ok": True}
        if cmd == "photo_stop":
            self.photos.stop()
            self.photos = None
            return {"ok": True}
        return {"ok": False, "error": f"unknown command: {cmd!r}"}

    def _photo_received(self, data, mime, target):
        self.photo_count += 1
        text = base64.b64encode(data).decode("ascii")
        parts = [text[i : i + PHOTO_PART_CHARS] for i in range(0, len(text), PHOTO_PART_CHARS)]
        for i, part in enumerate(parts):
            self.send(
                {
                    "event": "photo",
                    "id": self.photo_count,
                    "part": i,
                    "parts": len(parts),
                    "data": part,
                    "mime": mime,
                    "target": target,
                }
            )

    def _photo_idle(self):
        self.photos = None
        self.send({"event": "photo_stopped", "reason": "idle"})

    def close(self):
        if self.photos is not None:
            self.photos.stop()


def serve(stdin, stdout, db_path):
    host = Host(stdout, db_path)
    try:
        while True:
            msg = read_message(stdin)
            if msg is None:
                return
            host.send(host.handle(msg))
    finally:
        host.close()


def host_main():
    serve(sys.stdin.buffer, sys.stdout.buffer, database_path())
    return 0


# ------------------------------------------------------------ registration


def host_manifest(host_path):
    return {
        "name": HOST_NAME,
        "description": "Labdoo Remote Toolkit laptop data",
        "path": host_path,
        "type": "stdio",
        "allowed_extensions": [EXTENSION_ID],
    }


def _bundled_host():
    base = getattr(sys, "_MEIPASS", None)
    if base:
        p = os.path.join(base, HOST_EXE)
        if os.path.isfile(p):
            return p
    return None


def _install_host(folder):
    """Put the host program into folder and return its path."""
    bundled = _bundled_host()
    if bundled:
        name, ext = os.path.splitext(HOST_EXE)
        # versioned name: Firefox may still run an older copy
        dest = os.path.join(folder, f"{name}-{__version__}{ext}")
        if not os.path.isfile(dest) or os.path.getsize(dest) != os.path.getsize(bundled):
            shutil.copyfile(bundled, dest + ".tmp")
            os.replace(dest + ".tmp", dest)
        os.chmod(dest, 0o755)
        return dest

    if getattr(sys, "frozen", False):
        return None
    # running from source: a launcher that calls this module
    src = str(Path(__file__).resolve().parents[2])
    settings = os.path.join(folder, SETTINGS_NAME)
    if sys.platform == "win32":
        dest = os.path.join(folder, "labdoo-rtk-firefox-host.bat")
        text = (
            "@echo off\r\n"
            f'set "PYTHONPATH={src}"\r\n'
            f'set "LABDOO_RTK_HOST_SETTINGS={settings}"\r\n'
            f'"{sys.executable}" -m labdoo_rtk.server.firefox %*\r\n'
        )
    else:
        dest = os.path.join(folder, "labdoo-rtk-firefox-host.sh")
        text = (
            "#!/bin/sh\n"
            f"PYTHONPATH='{src}' LABDOO_RTK_HOST_SETTINGS='{settings}' "
            f"exec '{sys.executable}' -m labdoo_rtk.server.firefox \"$@\"\n"
        )
    with open(dest, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.chmod(dest, 0o755)
    return dest


def _register_windows(manifest_path):
    import winreg

    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Mozilla\NativeMessagingHosts\{HOST_NAME}")
    with key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, manifest_path)


def manifest_dir():
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/Mozilla/NativeMessagingHosts")
    return os.path.expanduser("~/.mozilla/native-messaging-hosts")


def register(db_path, folder=None):
    """Install the host and tell Firefox where it is. Returns the manifest path."""
    folder = folder or os.path.join(config.config_dir(), "firefox")
    os.makedirs(folder, exist_ok=True)
    host = _install_host(folder)
    if not host:
        return None
    with open(os.path.join(folder, SETTINGS_NAME), "w", encoding="utf-8") as f:
        json.dump({"database": os.path.abspath(db_path), "written": time.time()}, f, indent=1)

    manifest = host_manifest(host)
    if sys.platform == "win32":
        path = os.path.join(folder, HOST_NAME + ".json")
        _write_json(path, manifest)
        _register_windows(path)
    else:
        path = os.path.join(manifest_dir(), HOST_NAME + ".json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write_json(path, manifest)
    return path


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1)


if __name__ == "__main__":
    sys.exit(host_main())
