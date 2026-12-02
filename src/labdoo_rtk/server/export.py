"""One JSON file per laptop in the app data folder, for other programs.

<app data>/LabdooRTK/devices/<serial>.json (Linux: ~/.config/labdoo-rtk/
devices/) is rewritten whenever the laptop reports something. It holds the
raw report as sent by the client plus the server's test results. Files are
replaced atomically, so a reader never sees a half written file. The SQLite
database next to it has the same data and the command history.
"""

import json
import logging
import os
import re
import time

log = logging.getLogger(__name__)

FORMAT = 1


def file_name(serial):
    return re.sub(r"[^A-Za-z0-9._-]", "_", serial) + ".json"


def device_json(dev):
    from . import present

    results = present.tests(dev, False)
    passed, counted, _, _ = present.test_counts(results)
    return {
        "format": FORMAT,
        "serial": dev["serial"],
        "date_added": _iso(dev.get("first_seen")),
        "last_seen": _iso(dev.get("last_seen")),
        "ip": dev.get("ip"),
        "hostname": dev.get("hostname"),
        "stage": dev.get("stage"),
        "stage_detail": dev.get("stage_detail"),
        "lost_during": dev.get("lost_during"),
        "tests_passed": passed,
        "tests_counted": counted,
        "tests": [{"name": t["name"], "result": t["state"], "summary": t["summary"]} for t in results],
        "report": dev.get("report") or {},
    }


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts)) if ts else None


def write(directory, dev):
    if not directory or not dev:
        return
    try:
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, file_name(dev["serial"]))
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(device_json(dev), f, indent=2, ensure_ascii=False, default=str)
        for _ in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                time.sleep(0.1)  # Windows: a reader has the file open
        log.warning("could not replace %s", path)
    except Exception as exc:
        log.warning("export of %s failed: %s", dev.get("serial"), exc)


def remove(directory, serial):
    if directory:
        try:
            os.remove(os.path.join(directory, file_name(serial)))
        except OSError:
            pass
