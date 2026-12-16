"""Labdoo IDs and statuses from platform.labdoo.org.

The public Dootronics dashboard lists every dootronic with its Labdoo ID,
status, serial number and model. It is downloaded on request (about 6 MB)
and kept in the data folder, so laptops that connect later get their ID
from the cached list. A single dootronic is read from its own page.
"""

import gzip
import html
import http.client
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request

from .. import __version__
from . import config

log = logging.getLogger(__name__)

BASE = "https://platform.labdoo.org"
DASHBOARD = BASE + "/content/dootronics-dashboard"
CACHE_NAME = "labdoo-dootronics.json"
ID_DIGITS = 9

# The site's own names (Create Dootronic form); German in i18n_de
STATUSES = {
    "S0": "Tagged with a Labdoo ID",
    "S1": "Donated, waiting to pass quality assurance",
    "S2": "Passed quality assurance",
    "S3": "Assigned to an edoovillage, waiting to be shipped",
    "S4": "Deployed and being used",
    "S5": "Waiting to be repaired or recycled",
    "S6": "Recycled",
    "S7": "(Library) Checked out",
    "S8": "(Library) Available",
    "S9": "Deployed but not working",
    "T1": "In transit going to an edoovillage",
    "T2": "In transit going to a recycling factory",
    "L1": "Dootronic was lost",
}

# Entered instead of a serial number on the site
PLACEHOLDERS = re.compile(
    r"(UNKNOWN|UNBEKANNT\w*|NOTAPPLICABLE|NOTAVAILABLE|DESCONOCIDO|DESCONEGUT|NOSABEMOS|NONE|NA|TBD\w*|X+|0+|1+|-*)"
)


class LabdooError(Exception):
    """Loading from labdoo.org failed. kind: "offline" (no connection),
    "timeout", "broken" (connection broke off), "http" (error status, in
    code) or "page" (a page this version cannot read)."""

    def __init__(self, message, kind="page", code=None):
        super().__init__(message)
        self.kind = kind
        self.code = code


# ---------------------------------------------------------------- IDs


def normalize_id(text):
    """'67212', '000067212' or ' 67 212 ' -> '000067212'. Raises ValueError."""
    digits = re.sub(r"[\s.]", "", str(text or ""))
    if not digits.isdigit() or len(digits) > ID_DIGITS or int(digits) == 0:
        raise ValueError(f"not a Labdoo ID: {text!r}")
    return digits.zfill(ID_DIGITS)


def short_id(labdoo_id):
    """'000067212' -> '67212' (as shown in the list)."""
    return str(int(labdoo_id)) if labdoo_id else ""


def url(labdoo_id):
    return f"{BASE}/content/{normalize_id(labdoo_id)}"


LABELS_PER_PAGE = 100  # keeps the link under ~2000 characters (Windows)


def labels_urls(labdoo_ids, per_page=LABELS_PER_PAGE):
    """Links to Labdoo's label page with the three labels of each ID. The
    page takes the id parameter repeatedly, keeps the order and skips
    unknown IDs; more than per_page IDs are split over several pages."""
    ids = []
    for lid in labdoo_ids:
        lid = normalize_id(lid)
        if lid not in ids:
            ids.append(lid)
    return [
        f"{BASE}/content/tag-one-dooject?" + "&".join(f"id={i}" for i in ids[n : n + per_page])
        for n in range(0, len(ids), per_page)
    ]


LOGO_URL = BASE + "/profiles/labdoo/files/pictures/labdoo-site-logo.png"


def _text(fragment):
    t = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.IGNORECASE)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return "\n".join(line.strip() for line in t.splitlines() if line.strip())


def parse_labels(page):
    """The label tables of the tag-one-dooject page, without the site
    around them: [{"id", "tags": [caption, ...], "battery": [lines],
    "note", "html": the table as on the page}] in page order."""
    out = []
    for table in re.findall(r"<table\b.*?</table>", page or "", flags=re.DOTALL | re.IGNORECASE):
        ids = re.findall(r"ID:\s*(\d{%d})" % ID_DIGITS, table)
        if not ids:
            continue
        tags = []
        for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", table, flags=re.DOTALL | re.IGNORECASE):
            text = _text(cell)
            m = re.match(r"(.+?)\s*\nID:\s*\d+", text, flags=re.DOTALL)
            if m:
                tags.append(" ".join(m.group(1).split()))
        battery = []
        m = re.search(r"Battery<br>\s*watt-hours:(.*?)</strong>", table, flags=re.DOTALL | re.IGNORECASE)
        if m:
            battery = _text(m.group(1)).splitlines()
        note = ""
        m = re.search(r"color:\s*red[^>]*>(.*?)</strong>", table, flags=re.DOTALL | re.IGNORECASE)
        if m:
            note = " ".join(_text(m.group(1)).split())
        out.append({"id": ids[0], "tags": tags, "battery": battery, "note": note, "html": table})
    return out


def fetch_labels(labdoo_ids, get=None):
    """Label data of the IDs from labdoo.org (unknown IDs are skipped)."""
    out = []
    for u in labels_urls(labdoo_ids):
        out += parse_labels((get or _get)(u) or "")
    return out


def fetch_logo():
    """The Labdoo logo as PNG bytes, or None."""
    req = urllib.request.Request(LOGO_URL, headers={"User-Agent": f"labdoo-rtk-server/{__version__}"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException):
        return None


def status_name(code):
    """English name of a status code ('S1' -> 'Donated, ...'); translate with _()."""
    return STATUSES.get((code or "").upper())


# ---------------------------------------------------------------- serials


def norm_serial(serial):
    return re.sub(r"[^0-9A-Z]", "", str(serial or "").upper())


def serial_keys(serial):
    """Keys a serial is found under: the whole serial and, for entries like
    'HF7QDC2 - ACE17193', its first part. Placeholders and very short values
    give none."""
    keys = []
    full = norm_serial(serial)
    first = norm_serial(re.split(r"\s+-\s+|[\s/|,;]+", str(serial or "").strip(), maxsplit=1)[0])
    for k in (full, first):
        if len(k) >= 5 and not PLACEHOLDERS.fullmatch(k) and k not in keys:
            keys.append(k)
    return keys


def same_serial(a, b):
    """True if two spellings are the same serial ('HF7QDC2 - ACE17193', 'hf7qdc2')."""
    return bool(set(serial_keys(a)) & set(serial_keys(b)))


class Index:
    """Dootronics by serial and by ID."""

    def __init__(self, entries):
        self.entries = entries
        self.by_id = {e["id"]: e for e in entries}
        self.by_serial = {}
        for e in entries:
            for k in serial_keys(e.get("serial")):
                self.by_serial.setdefault(k, []).append(e)

    def find(self, serial):
        """Dootronics with this serial number (several if it was entered twice)."""
        out = []
        for k in serial_keys(serial):
            for e in self.by_serial.get(k, []):
                if e not in out:
                    out.append(e)
        return out

    def get(self, labdoo_id):
        return self.by_id.get(labdoo_id)


# ---------------------------------------------------------------- download


def _get(url_, timeout=120):
    req = urllib.request.Request(
        url_, headers={"User-Agent": f"labdoo-rtk-server/{__version__}", "Accept-Encoding": "gzip"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise LabdooError(f"labdoo.org answered {exc.code}", "http", exc.code) from exc
    except urllib.error.URLError as exc:
        kind = "timeout" if isinstance(exc.reason, TimeoutError) else "offline"
        raise LabdooError(f"cannot reach labdoo.org: {exc.reason}", kind) from exc
    except TimeoutError as exc:
        raise LabdooError("labdoo.org did not answer in time", "timeout") from exc
    except (http.client.HTTPException, OSError) as exc:
        raise LabdooError(f"connection to labdoo.org broke off: {exc}", "broken") from exc
    return data.decode("utf-8", "replace")


def parse_dashboard(text, allow_empty=False):
    """Entries of the dashboard page: the table data is a JavaScript array
    whose rows end with a free-text column 'id:... status:... serialnumber:...
    pickmeup:... model:... createddate:...'."""
    head = text.find("['Labdoo ID'")
    if head < 0:
        raise LabdooError("unexpected page from labdoo.org (no dootronics table)")
    entries = []
    for row in text[head:].split('["<!--')[1:]:
        m = re.search(r" id:(\d{9}) ", row)
        if not m:
            continue
        e = {"id": m.group(1)}
        for key, pat in (
            ("status", r" status:(\S*)"),
            ("serial", r"serialnumber:(.*?) pickmeup:"),
            ("model", r" model:(.*?) createddate:"),
            ("created", r"createddate:(\S*)"),
        ):
            f = re.search(pat, row, re.DOTALL)
            e[key] = html.unescape(f.group(1).strip()) if f else ""
        entries.append(e)
    if not entries and not allow_empty:
        raise LabdooError("unexpected page from labdoo.org (no dootronics found)")
    return entries


def cache_path():
    return os.path.join(config.config_dir(), CACHE_NAME)


def download_list(get=_get):
    """Download all dootronics, keep them in the cache and return an Index."""
    text = get(DASHBOARD, timeout=300)
    if text is None:
        raise LabdooError("the dootronics list was not found on labdoo.org")
    entries = parse_dashboard(text)
    path = cache_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"time": time.time(), "entries": entries}, f)
    os.replace(path + ".tmp", path)
    log.info("Labdoo list: %d dootronics", len(entries))
    return Index(entries)


def cached_list():
    """Index of the cached list, or None."""
    try:
        with open(cache_path(), encoding="utf-8") as f:
            return Index(json.load(f).get("entries") or [])
    except (OSError, ValueError):
        return None


_cached = {"mtime": None, "index": None}


def cached_index():
    """cached_list(), read again only when the file changed."""
    try:
        mtime = os.path.getmtime(cache_path())
    except OSError:
        return None
    if _cached["mtime"] != mtime:
        _cached["index"], _cached["mtime"] = cached_list(), mtime
    return _cached["index"]


def _field(page, name):
    m = re.search(rf'field-name-field-{name}\b.*?<div class="field-item[^"]*">(.*?)</div>', page, re.DOTALL)
    return html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip() if m else ""


def parse_page(page, labdoo_id):
    status = re.match(r"\[([A-Z]\d)\]", _field(page, "status"))
    return {
        "id": labdoo_id,
        "serial": _field(page, "serial-number"),
        "model": _field(page, "model"),
        "status": status.group(1) if status else "",
    }


def parse_ids(text):
    """Labdoo IDs from text (separated by spaces, commas, semicolons or
    lines), normalized and without repeats. Raises ValueError naming the
    first entry that is no ID."""
    out = []
    for word in re.split(r"[\s,;]+", text or ""):
        if not word:
            continue
        # a pasted link to a dootronic's page
        m = re.search(r"/content/(\d{1,9})\b", word)
        if m:
            word = m.group(1)
        try:
            lid = normalize_id(word)
        except ValueError:
            raise ValueError(word) from None
        if lid not in out:
            out.append(lid)
    return out


def user_url(user_id):
    return f"{DASHBOARD}?u={user_id}"


def fetch_user(user_id, get=_get):
    """The dootronics of one labdoo.org user (the dashboard filtered by
    owner), newest first. An unknown user gives an empty list."""
    user_id = str(user_id).strip()
    if not user_id.isdigit():
        raise ValueError(user_id)
    text = get(user_url(user_id), timeout=120)
    if text is None:
        raise LabdooError("the dootronics list was not found on labdoo.org")
    return sorted(parse_dashboard(text, allow_empty=True), key=lambda e: e["id"], reverse=True)


def fetch_entry(labdoo_id, get=_get):
    """One dootronic from its page, or None if there is no such ID."""
    labdoo_id = normalize_id(labdoo_id)
    page = get(url(labdoo_id), timeout=60)
    if page is None:
        return None
    return parse_page(page, labdoo_id)


# ---------------------------------------------------------------- apply


def apply(db, index):
    """Fill in Labdoo IDs and statuses from the list. A laptop with an ID
    gets that dootronic's status; one without gets the ID only when exactly
    one dootronic has its serial. Returns what was done."""
    done = {"ids": [], "statuses": 0, "several": [], "untagged": 0}
    for d in db.all():
        serial = d["serial"]
        if d.get("labdoo_id"):
            e = index.get(d["labdoo_id"])
            if e and e.get("status") and e["status"] != d.get("labdoo_status"):
                db.set_labdoo(serial, status=e["status"])
                done["statuses"] += 1
            continue
        found = index.find(serial)
        if len(found) == 1:
            db.set_labdoo(serial, found[0]["id"], found[0].get("status") or None)
            done["ids"].append((serial, found[0]["id"]))
        else:
            done["untagged"] += 1
            if found:
                done["several"].append((serial, [e["id"] for e in found]))
    return done
