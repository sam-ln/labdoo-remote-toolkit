"""Export and import of laptops as JSON (File → Export… / Import…).

The file holds the stored fields of each laptop. When a field or the
report format changes, adapt FIELDS, export_devices() and import_devices()
here (and the CSV in present.csv_row), raise FORMAT_VERSION if old files
need different handling, and keep the test in tests/test_transfer.py
passing.
"""

import json
import re
import time

from .. import __version__

FORMAT = "labdoo-rtk-devices"
FORMAT_VERSION = 1

# stored per laptop; markers are written by name, the command log is left out
FIELDS = (
    "serial",
    "hostname",
    "ip",
    "first_seen",
    "last_seen",
    "report",
    "labdoo_id",
    "labdoo_status",
    "labdoo_model",
    "notes",
    "manual",
    "installed",
)

# what each field must be; anything else in a file is left empty
TYPES = {
    "serial": str,
    "hostname": str,
    "ip": str,
    "first_seen": (int, float),
    "last_seen": (int, float),
    "report": dict,
    "labdoo_id": str,
    "labdoo_status": str,
    "labdoo_model": str,
    "notes": str,
    "manual": dict,
    "installed": dict,
}


class ImportError_(ValueError):
    """The file is not an export of this tool."""


def export_devices(db, serials):
    """Dict for json.dump with the given laptops, in the given order."""
    markers = {m["id"]: m for m in db.markers()}
    used = set()
    devices = []
    for s in serials:
        d = db.get(s)
        if d is None:
            continue
        out = {k: d.get(k) for k in FIELDS if d.get(k) not in (None, "", {})}
        names = [markers[i]["name"] for i in d.get("markers") or [] if i in markers]
        if names:
            out["markers"] = names
            used.update(i for i in d["markers"] if i in markers)
        devices.append(out)
    return {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "app_version": __version__,
        "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "markers": [{"name": m["name"], "color": m["color"]} for i, m in markers.items() if i in used],
        "devices": devices,
    }


def read(path):
    """Load and check an export file. Returns the dict."""
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except ValueError as exc:
            raise ImportError_(f"not a JSON file: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("devices"), list):
        raise ImportError_("not an export of the Labdoo Remote Toolkit")
    return data


def existing(db, data):
    """Serials in the file that are already in the database."""
    serials = [d["serial"].strip() for d in data["devices"] if isinstance(d, dict) and isinstance(d.get("serial"), str)]
    return list(dict.fromkeys(s for s in serials if s and db.get(s)))


def import_devices(db, data, overwrite):
    """Add the laptops of an export. Existing ones are overwritten with the
    file's values when overwrite is True, else left as they are. Missing
    markers are created by name. Returns (added, updated, skipped)."""
    by_name = {m["name"].casefold(): m["id"] for m in db.markers()}
    listed = data.get("markers") if isinstance(data.get("markers"), list) else []
    colors = {
        m.get("name"): m.get("color")
        for m in listed
        if isinstance(m, dict) and isinstance(m.get("color"), str) and re.fullmatch(r"#[0-9a-fA-F]{6}", m["color"])
    }
    added = updated = skipped = 0
    for d in data["devices"]:
        if not isinstance(d, dict) or not isinstance(d.get("serial"), str) or not d["serial"].strip():
            skipped += 1
            continue
        serial = d["serial"].strip()
        known = db.get(serial) is not None
        if known and not overwrite:
            skipped += 1
            continue
        ids = []
        names = d.get("markers") if isinstance(d.get("markers"), list) else []
        for name in names:
            if not isinstance(name, str) or not name.strip():
                continue
            key = name.casefold()
            if key not in by_name:
                by_name[key] = db.add_marker(name, colors.get(name) or "#c9ced6")
            if by_name[key] not in ids:
                ids.append(by_name[key])
        fields = {k: d.get(k) if isinstance(d.get(k), TYPES[k]) else None for k in FIELDS if k != "serial"}
        db.put_device(serial, fields, ids)
        if known:
            updated += 1
        else:
            added += 1
    return added, updated, skipped
