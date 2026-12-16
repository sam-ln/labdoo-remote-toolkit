"""Educational content: Labdoo's base images and language packages.

The server keeps a copy of parts of https://ftp.labdoo.org/download/install-disk/
in the same layout (common/content.py), so the folder can be copied to a
drive and used with the Labtix installer as it is. Files stay exactly as on
the FTP server; they are checked after downloading:

  image files       against the image's MD5SUM
  Kiwix files       against the MD5 at their end (ZIM format)
  .tar.gz           decompressed once (gzip CRC)

Downloads, deletions, moves and copies run one after the other in a
background thread (Jobs). The ContentServer gives the files to the
laptops while installing: HTTP, with ranges, only with the server token.
"""

import errno
import hashlib
import http.server
import json
import logging
import os
import re
import shutil
import socketserver
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

from .. import __version__
from ..common import clonezilla, fmt
from ..common import content as layout
from .i18n import _

log = logging.getLogger(__name__)

FTP_BASE = "https://ftp.labdoo.org/download/install-disk/"
META_DIR = ".labdoo-rtk"  # manifest and catalog inside the content folder
CHUNK = 1024 * 1024
TOKEN_HEADER = "X-Labdoo-Token"
FAT_TYPES = ("vfat", "fat", "fat12", "fat16", "fat32", "msdos")

LANG_NAMES = {
    "AR": "Arabic",
    "BS": "Bosnian",
    "CAT": "Catalan",
    "DE": "German",
    "EN": "English",
    "ES": "Spanish",
    "FA": "Persian",
    "FR": "French",
    "HI": "Hindi",
    "ID": "Indonesian",
    "IT": "Italian",
    "NE": "Nepali",
    "PT": "Portuguese",
    "RO": "Romanian",
    "RU": "Russian",
    "SQ": "Albanian",
    "SW": "Swahili",
    "TR": "Turkish",
    "UK": "Ukrainian",
    "ZH": "Chinese",
}
NICE = {
    "afristory": "African Storybook",
    "algebra2go": "Algebra2go",
    "binofino": "Bino and Fino",
    "bookdash": "Book Dash",
    "catdogbooks": "Cat and Dog Books",
    "ck12": "CK-12",
    "coreknowledge": "Core Knowledge",
    "gcf2015": "GCFLearnFree",
    "iicba": "IICBA",
    "openstax": "OpenStax",
    "rachel": "RACHEL",
    "rachelcourses": "RACHEL courses",
    "saylor": "Saylor Academy",
    "siyavula": "Siyavula",
    "wassce": "WASSCE",
    "wikipedia_for_schools": "Wikipedia for Schools",
    "askubuntu.com": "Ask Ubuntu",
    "ifixit": "iFixit",
    "phet": "PhET",
    "wikipedia for schools": "Wikipedia for Schools",
    "wiktionary simple": "Simple Wiktionary",
    "wikipedia simple": "Simple Wikipedia",
    "wikipedia top": "Wikipedia (top articles)",
    "gutenberg": "Project Gutenberg",
    "klexikon": "Klexikon",
    "ubuntuusers": "ubuntuusers",
    "oer4schools": "OER4Schools",
    "kaos": "KAOS",
    "refugeeguide": "Refugee Guide",
}


# ---------------------------------------------------------------- file checks


def zim_ok(path, stop=None):
    """True/False: the Kiwix file matches the MD5 it carries. None: no ZIM."""

    def check():
        if stop is not None and stop.is_set():
            raise Cancelled()

    return layout.zim_ok(path, check)


def gzip_ok(path, stop=None):
    d = zlib.decompressobj(31)
    with open(path, "rb") as f:
        while True:
            if stop is not None and stop.is_set():
                raise Cancelled()
            b = f.read(8 * CHUNK)
            if not b:
                break
            try:
                while b:
                    d.decompress(b, 64 * CHUNK)
                    b = d.unconsumed_tail
            except zlib.error:
                return False
            if d.eof:
                break
    return d.eof


def md5_file(path, stop=None):
    h = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            if stop is not None and stop.is_set():
                raise Cancelled()
            b = f.read(8 * CHUNK)
            if not b:
                return h.hexdigest()
            h.update(b)


def fs_type(path):
    """File system type of the drive a folder is on (lower case), or None."""
    import psutil

    path = os.path.abspath(path)
    best = None
    try:
        for p in psutil.disk_partitions(all=True):
            mp = os.path.abspath(p.mountpoint)
            if (path == mp or path.startswith(mp.rstrip(os.sep) + os.sep)) and (best is None or len(mp) > len(best[0])):
                best = (mp, p.fstype)
    except Exception:
        log.debug("file system of %s could not be read", path, exc_info=True)
        return None
    return (best[1] or "").lower() if best else None


def is_fat(path):
    return fs_type(path) in FAT_TYPES


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- FTP listing


ROW_RE = re.compile(
    r'<a href="(?P<href>[^"?][^"]*)">[^<]*</a>\s*</td>\s*<td[^>]*>\s*(?P<date>\d{4}-\d\d-\d\d \d\d:\d\d)\s*</td>\s*<td[^>]*>\s*(?P<size>[\d.]+[KMGT]?|-)\s*</td>'
)


def approx_size(text):
    m = re.match(r"([\d.]+)([KMGT]?)$", text or "")
    if not m:
        return 0
    return int(float(m.group(1)) * 1024 ** " KMGT".index(m.group(2) or " "))


def parse_index(html):
    """[(name, is_dir, approx size, date)] of an Apache directory listing."""
    out = []
    for m in ROW_RE.finditer(html or ""):
        href = urllib.parse.unquote(m["href"])
        if href.startswith(("/", "..")) or "://" in href:
            continue
        is_dir = href.endswith("/")
        out.append((href.rstrip("/"), is_dir, 0 if is_dir else approx_size(m["size"]), m["date"]))
    return out


def http_get(url, timeout=60, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": f"labdoo-rtk-server/{__version__}", **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


def read_url(url, timeout=60):
    with http_get(url, timeout) as r:
        return r.read()


# ---------------------------------------------------------------- texts


def nice_name(text):
    key = text.lower()
    if key in NICE:
        return NICE[key]
    return " ".join(w[:1].upper() + w[1:] for w in re.split(r"[_\-]+", text) if w)


def wiki_title(name, lang):
    base = re.sub(r"\.tar\.gz$", "", name)
    base = re.sub(rf"^{lang.lower()}-", "", base)
    return NICE.get(base.lower()) or nice_name(base)


def kiwix_title(pattern, lang):
    base = re.sub(r"\.zim$", "", pattern).replace("*", "")
    skip = (lang.lower(), "all", "maxi", "mini", "nopic")
    words = [w for w in base.split("_") if w and w.lower() not in skip and not re.match(r"^\d{4}-\d\d$", w)]
    key = " ".join(words).lower()
    return NICE.get(key) or nice_name(" ".join(words))


def lang_name(code):
    return _(LANG_NAMES[code]) if code in LANG_NAMES else code


def image_description(name):
    """From the image name and Labdoo's README."""
    m = re.search(r"(\d\d)_(\d\d)_LTS", name)
    desktop = next((d for d in ("MATE", "XFCE", "Cinnamon", "KDE", "LXQt") if d.upper() in name.upper()), None)
    parts = []
    if m:
        parts.append(_("Labdoo base system {version} LTS", version=f"{m.group(1)}.{m.group(2)}"))
    else:
        parts.append(_("Clonezilla image"))
    if desktop:
        parts.append(_("{desktop} desktop", desktop=desktop))
    text = ", ".join(parts)
    if "GENERIC_BASIC" in name.upper():
        text += ". " + _("Languages of the system: Catalan, German, English, Spanish, French, Ukrainian.")
    return text


PROBLEM_TEXT = {
    "lvm": "it uses LVM",
    "compression": "it is compressed with another method than gzip",
    "old": "it was saved by an old Clonezilla without partclone",
    "empty": "no partition image found",
}


def boot_text(boot):
    if boot.get("uefi") and boot.get("bios"):
        return _("Starts in UEFI and in legacy BIOS mode.")
    if boot.get("uefi"):
        return _("Starts in UEFI mode only.")
    if boot.get("bios"):
        return _("Starts in legacy BIOS mode only.")
    return _("Has no boot partition.")


def list_description(parsed):
    """Short text of what a language package holds."""
    lines = []
    for entry in parsed["langs"]:
        lang = entry["lang"]
        bits = []
        if entry["wikis"]:
            titles = [wiki_title(w, lang) for w in entry["wikis"]]
            bits.append(_("{n} learning collections ({names})", n=len(titles), names=", ".join(titles)))
        if entry["kiwix"]:
            titles = [kiwix_title(k, lang) for k in entry["kiwix"]]
            bits.append(_("{n} Kiwix libraries ({names})", n=len(titles), names=", ".join(titles)))
        lines.append(f"{lang_name(lang)}: " + ("; ".join(bits) if bits else _("start pages only")))
    if parsed.get("info"):
        lines.append(parsed["info"])
    return "\n".join(lines)


def list_languages(parsed):
    return ", ".join(lang_name(e["lang"]) for e in parsed["langs"])


# ---------------------------------------------------------------- the content folder


class Store:
    """The content folder: what is there, what the FTP server has, jobs."""

    def __init__(self, root, notify=None, get=read_url, opener=http_get):
        self.root = root
        self.notify = notify or (lambda kind, info: None)
        self.get = get
        self.opener = opener
        self.lock = threading.RLock()
        self.manifest = {"files": {}, "images": {}}
        self.catalog = None
        self._parts_cache = {}
        self.jobs = Jobs(self._job_event)
        # a folder the user chose: never created again when it is gone
        # (a drive that is not connected), else files land on another drive
        self.must_exist = False
        self.load()

    # -- persistence

    def meta_path(self, name):
        return os.path.join(self.root, META_DIR, name)

    def load(self):
        with self.lock:
            self.manifest = self._read_json("manifest.json") or {"files": {}, "images": {}}
            self.manifest.setdefault("files", {})
            self.manifest.setdefault("images", {})
            self.catalog = self._read_json("catalog.json")

    def _read_json(self, name):
        try:
            with open(self.meta_path(name), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def missing(self):
        """True when the chosen content folder is not there (drive not connected)."""
        return self.must_exist and not os.path.isdir(self.root)

    def _check_root(self):
        if self.missing():
            raise RuntimeError(
                _(
                    "The content folder {path} was not found. Connect its drive or choose another folder.",
                    path=self.root,
                )
            )

    def _write_json(self, name, data):
        self._check_root()
        path = self.meta_path(name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(path + ".tmp", path)

    def save(self):
        with self.lock:
            self._write_json("manifest.json", self.manifest)

    def path(self, rel):
        return os.path.join(self.root, *rel.split("/"))

    # -- what is here

    def local_files(self, rel_dir, verified=True, manual=False):
        """{name: size} of the finished (and checked) files in a folder.
        manual: also files the server did not download (put there by hand);
        files of an unfinished download are left out anyway."""
        d = self.path(rel_dir)
        out = {}
        try:
            names = os.listdir(d)
        except OSError:
            return out
        for name in names:
            if name.endswith(".part"):
                continue
            p = os.path.join(d, name)
            if not os.path.isfile(p):
                continue
            rel = f"{rel_dir}/{name}"
            rec = self.manifest["files"].get(rel)
            if verified and not (rec or {}).get("verified") and not (manual and rec is None):
                continue
            out[name] = os.path.getsize(p)
        return out

    def _subdirs(self, rel):
        try:
            return sorted(n for n in os.listdir(self.path(rel)) if os.path.isdir(os.path.join(self.path(rel), n)))
        except OSError:
            return []

    def image_dirs(self):
        """{name: rel} of the image folders here: the downloaded ones in
        GENERIC_images and Clonezilla images put anywhere in the folder by
        hand (GENERIC_images first when a name is twice)."""
        out = {}
        for rel in sorted(
            layout.find_images(self.root), key=lambda r: (not r.startswith(layout.IMAGES_DIR + "/"), r.count("/"), r)
        ):
            out.setdefault(rel.rsplit("/", 1)[-1], rel)
        return out

    def local_images(self, unusable=False):
        """Images that can be installed: [{"name", "path", "size", "plan",
        "parts", "manual", "problem"}]. A manual image is one that was not
        downloaded here; unusable=True also lists those that cannot be
        installed (with "problem")."""
        out = []
        for name, rel in self.image_dirs().items():
            info = self.manifest["images"].get(name) or {}
            downloaded = bool(info.get("complete")) and rel == f"{layout.IMAGES_DIR}/{name}"
            if not downloaded and any(r.startswith(rel + "/") for r in self.manifest["files"]):
                continue  # a download that is not finished
            files = self.local_files(rel, verified=downloaded)
            problem = layout.image_problem(files)
            try:
                plan = layout.image_plan(rel, files, layout.read_boot(self.path(rel)))
            except clonezilla.ImageError:
                plan = None
                problem = problem or "empty"
            if problem and not unusable:
                continue
            parts = (info.get("parts") or {}) if downloaded else ({} if problem else self._manual_parts(rel, files))
            out.append(
                {
                    "name": name,
                    "path": rel,
                    "size": sum(files.values()),
                    "plan": plan,
                    "parts": parts,
                    "manual": not downloaded,
                    "problem": problem,
                }
            )
        return out

    def _manual_parts(self, rel, files):
        """_image_parts of an image added by hand, read again only when its files change."""
        key = tuple(sorted(files.items()))
        hit = self._parts_cache.get(rel)
        if hit and hit[0] == key:
            return hit[1]
        parts = self._image_parts(rel, files)
        self._parts_cache[rel] = (key, parts)
        return parts

    def _wiki_kiwix(self):
        wikis = {
            lang: self.local_files(f"{layout.WIKIS_DIR}/{lang}", manual=True)
            for lang in self._subdirs(layout.WIKIS_DIR)
        }
        kiwix = {
            lang: self.local_files(f"{layout.KIWIX_DIR}/{lang}", manual=True)
            for lang in self._subdirs(layout.KIWIX_DIR)
        }
        return wikis, kiwix

    def local_lists(self):
        """Language packages here: [{"name", "parsed", "langs", "missing", "size",
        "complete", "manual"}]; manual: the list was put here by hand."""
        wikis, kiwix = self._wiki_kiwix()
        out = []
        for fname in sorted(self.local_files(layout.LISTS_DIR, manual=True)):
            if not fname.endswith(".txt"):
                continue
            try:
                with open(self.path(f"{layout.LISTS_DIR}/{fname}"), encoding="utf-8", errors="replace") as f:
                    parsed = layout.parse_list(f.read())
            except OSError:
                continue
            if not parsed["langs"]:
                continue  # none.txt: Labdoo's installer offers it as "no content"
            langs, missing = layout.resolve_list(parsed, wikis, kiwix)
            name = layout.list_name(fname)
            manual = f"{layout.LISTS_DIR}/{fname}" not in self.manifest["files"]
            out.append(
                {
                    "name": name,
                    "parsed": parsed,
                    "langs": langs,
                    "missing": missing,
                    "size": sum(i["size"] for lang in langs for i in lang["items"]),
                    "complete": not missing
                    and (manual or self.manifest.get("lists", {}).get(name, {}).get("complete", False)),
                    "manual": manual,
                }
            )
        return out

    def plan(self, image=None, lst=None):
        """Install plan for the laptop: image and/or language package from here."""
        plan = {"image": None, "content": None}
        active = self.jobs.activity()
        for kind, name in (("image", image), ("list", lst)):
            if name and (kind, name) in active:
                raise ValueError(_("{name} is still downloading", name=name))
        if image:
            img = next((i for i in self.local_images() if i["name"] == image), None)
            if img is None:
                raise ValueError(f"image {image} is not downloaded")
            plan["image"] = dict(img["plan"])
            plan["image"]["data_bytes"] = sum((p or {}).get("data_bytes", 0) for p in img["parts"].values()) or None
        if lst:
            entry = next((x for x in self.local_lists() if x["name"] == lst), None)
            if entry is None:
                raise ValueError(f"language package {lst} is not downloaded")
            plan["content"] = {"list": lst, "langs": entry["langs"], "missing": entry["missing"]}
        return plan

    # -- the FTP server

    def refresh_catalog(self, stop=None):
        """Read what the FTP server offers (about 100 small pages)."""
        from concurrent.futures import ThreadPoolExecutor

        def index(rel):
            if stop is not None and stop.is_set():
                raise Cancelled()
            return parse_index(
                self.get(FTP_BASE + urllib.parse.quote(rel.rstrip("/") + "/")).decode("utf-8", "replace")
            )

        cat = {"fetched": time.time(), "images": {}, "lists": {}, "wikis": {}, "kiwix": {}}
        for name, is_dir, _size, _date in index(layout.IMAGES_DIR):
            if is_dir:
                rows = index(f"{layout.IMAGES_DIR}/{name}")
                files = {n: {"size": s, "mtime": d} for n, isd, s, d in rows if not isd}
                if "clonezilla-img" in files and clonezilla.image_parts(files):
                    cat["images"][name] = {"path": f"{layout.IMAGES_DIR}/{name}", "files": files}
        lists = [(n, s, d) for n, isd, s, d in index(layout.LISTS_DIR) if not isd and n.endswith(".txt")]
        langs_w = [n for n, isd, _s, _d in index(layout.WIKIS_DIR) if isd]
        langs_k = [n for n, isd, _s, _d in index(layout.KIWIX_DIR) if isd]
        with ThreadPoolExecutor(8) as ex:
            texts = list(ex.map(lambda x: self.get(FTP_BASE + urllib.parse.quote(f"{layout.LISTS_DIR}/{x[0]}")), lists))
            w = list(ex.map(lambda lang: index(f"{layout.WIKIS_DIR}/{lang}"), langs_w))
            k = list(ex.map(lambda lang: index(f"{layout.KIWIX_DIR}/{lang}"), langs_k))
        for (n, s, d), text in zip(lists, texts):
            cat["lists"][layout.list_name(n)] = {
                "file": n,
                "size": s,
                "mtime": d,
                "text": text.decode("utf-8", "replace"),
            }
        for lang, rows in zip(langs_w, w):
            cat["wikis"][lang] = {n: {"size": s, "mtime": d} for n, isd, s, d in rows if not isd}
        for lang, rows in zip(langs_k, k):
            cat["kiwix"][lang] = {n: {"size": s, "mtime": d} for n, isd, s, d in rows if not isd}
        with self.lock:
            self.catalog = cat
            self._write_json("catalog.json", cat)
        return cat

    def remote_list_files(self, name):
        """[(rel, approx size, mtime)] of a language package on the FTP server, missing patterns."""
        cat = self.catalog or {}
        entry = cat.get("lists", {}).get(name)
        if not entry:
            return [], []
        parsed = layout.parse_list(entry["text"])
        sizes = lambda d: {lang: {n: v["size"] for n, v in files.items()} for lang, files in d.items()}  # noqa: E731
        langs, missing = layout.resolve_list(parsed, sizes(cat.get("wikis", {})), sizes(cat.get("kiwix", {})))
        files = [(f"{layout.LISTS_DIR}/{entry['file']}", entry["size"], entry["mtime"])]
        seen = set()
        for lang in langs:
            for i in lang["items"]:
                if i["path"] in seen:
                    continue
                seen.add(i["path"])
                group = "wikis" if i["kind"] == "wiki" else "kiwix"
                files.append((i["path"], i["size"], cat[group][i["lang"]][i["name"]]["mtime"]))
        return files, missing

    def remote_image_files(self, name):
        img = (self.catalog or {}).get("images", {}).get(name)
        if not img:
            return []
        return [(f"{img['path']}/{n}", v["size"], v["mtime"]) for n, v in sorted(img["files"].items())]

    def _state(self, files):
        """ "missing", "partial", "update" or "complete" for a set of remote files."""
        have = 0
        update = False
        for rel, _size, mtime in files:
            rec = self.manifest["files"].get(rel)
            if rec and rec.get("verified") and os.path.exists(self.path(rel)):
                have += 1
                if rec.get("mtime") and mtime and rec["mtime"] != mtime:
                    update = True
            elif self._older_versions(rel):
                # an older Kiwix file of the same kind is here
                have += 1
                update = True
        if not have:
            return "missing"
        if have < len(files):
            return "partial"
        return "update" if update else "complete"

    def _older_versions(self, rel):
        """Files here that are other dates of the Kiwix file rel."""
        folder, name = rel.rsplit("/", 1)
        stem = layout.version_stem(name)
        if stem == name:
            return []
        return [
            f"{folder}/{n}"
            for n in self.local_files(folder, verified=False)
            if n != name and layout.version_stem(n) == stem
        ]

    def overview(self):
        """Rows for the content manager: images and language packages, from
        the FTP catalog and what is here."""
        images = []
        lists = []
        cat = self.catalog or {"images": {}, "lists": {}}
        local_imgs = {i["name"]: i for i in self.local_images(unusable=True)}
        for name in sorted(set(cat.get("images", {})) | set(local_imgs)):
            files = self.remote_image_files(name)
            loc = local_imgs.get(name) or {}
            if loc.get("manual"):
                state = "manual"
                size = loc["size"]
            else:
                state = self._state(files) if files else ("complete" if loc else "missing")
                size = sum(s for _r, s, _m in files) or loc.get("size", 0)
            text = image_description(name)
            boot = (loc.get("plan") or {}).get("boot")
            if boot:
                text += "\n" + boot_text(boot)
            if loc.get("manual"):
                text += "\n" + _("Added by hand: {path}", path=loc["path"])
            if loc.get("problem"):
                text += "\n" + _("Cannot be installed: {reason}", reason=_(PROBLEM_TEXT[loc["problem"]]))
            images.append(
                {
                    "kind": "image",
                    "name": name,
                    "state": state,
                    "size": size,
                    "description": text,
                    "remote": bool(files),
                    "problem": loc.get("problem"),
                }
            )
        local_l = {x["name"]: x for x in self.local_lists()}
        remote_l = {n for n, e in cat.get("lists", {}).items() if layout.parse_list(e.get("text") or "")["langs"]}
        for name in sorted(remote_l | set(local_l)):
            files, missing = self.remote_list_files(name)
            loc = local_l.get(name) or {}
            description = None
            if loc.get("manual"):
                state = "manual"
                parsed = loc["parsed"]
                size = loc["size"]
                missing = loc["missing"]
                description = (
                    list_description(parsed) + "\n" + _("Added by hand: {path}", path=f"{layout.LISTS_DIR}/{name}.txt")
                )
            elif files:
                state = self._state(files)
                parsed = layout.parse_list(cat["lists"][name]["text"])
                size = sum(s for _r, s, _m in files)
            else:
                state = "complete" if local_l[name]["complete"] else "partial"
                parsed = local_l[name]["parsed"]
                size = local_l[name]["size"]
                missing = local_l[name]["missing"]
            lists.append(
                {
                    "kind": "list",
                    "name": name,
                    "state": state,
                    "size": size,
                    "languages": list_languages(parsed),
                    "description": description or list_description(parsed),
                    "missing": missing,
                    "min_gb": layout.min_disk_gb(name),
                    "remote": bool(files),
                }
            )
        # downloads that are running or waiting show as such
        active = self.jobs.activity()
        for r in images + lists:
            r["state"] = active.get((r["kind"], r["name"]), r["state"])
        return images, lists

    # -- jobs

    def _job_event(self, kind, info):
        self.notify(kind, info)

    def download(self, kind, name):
        title = _("Download {name}", name=name)
        self.jobs.add(title, lambda job: self._download(job, kind, name), download=True, key=(kind, name))

    def _download(self, job, kind, name):
        if self.catalog is None:
            job.step(_("Reading the list of the Labdoo FTP server"))
            self.refresh_catalog(job.stop)
        files = self.remote_image_files(name) if kind == "image" else self.remote_list_files(name)[0]
        if not files:
            raise RuntimeError(_("{name} is not on the Labdoo FTP server", name=name))
        need = [f for f in files if not self._have(f)]
        job.total = sum(s for _r, s, _m in need) or 1
        free = shutil.disk_usage(self._existing_parent(self.root)).free
        if job.total > free:
            raise RuntimeError(
                _(
                    "Not enough space in {path}: {need} needed, {free} free",
                    path=self.root,
                    need=fmt.fmt_bytes(job.total),
                    free=fmt.fmt_bytes(free),
                )
            )
        sums = {}
        if kind == "image":
            md5rel = next((r for r, _s, _m in files if r.endswith("/MD5SUM")), None)
            if md5rel:
                sums = clonezilla.parse_md5sum(
                    self.get(FTP_BASE + urllib.parse.quote(md5rel)).decode("utf-8", "replace")
                )
        for rel, size, mtime in need:
            self._fetch(job, rel, size)
            self._verify(job, rel, sums.get(rel.rsplit("/", 1)[1]))
            with self.lock:
                self.manifest["files"][rel] = {
                    "size": os.path.getsize(self.path(rel)),
                    "mtime": mtime,
                    "verified": True,
                }
                self.save()
        with self.lock:
            if kind == "image":
                job.step(_("Reading the image's partitions"))
                self.manifest["images"][name] = {
                    "complete": True,
                    "parts": self._image_parts(f"{layout.IMAGES_DIR}/{name}"),
                }
                # files of an older version that are no longer in the image
                keep = {r for r, _s, _m in files}
                for rel in [
                    r for r in self.manifest["files"] if r.startswith(f"{layout.IMAGES_DIR}/{name}/") and r not in keep
                ]:
                    self._remove_file(rel)
            else:
                self.manifest.setdefault("lists", {})[name] = {"complete": True}
                # a newer Kiwix file replaces the older ones (all lists use the newest)
                for rel, _s, _m in files:
                    if rel.startswith(layout.KIWIX_DIR + "/"):
                        for old in self._older_versions(rel):
                            if layout.newest([old.rsplit("/", 1)[1], rel.rsplit("/", 1)[1]]) != old.rsplit("/", 1)[1]:
                                self._remove_file(old)
            self.save()

    def _have(self, f):
        rel, _size, mtime = f
        rec = self.manifest["files"].get(rel)
        return bool(
            rec and rec.get("verified") and os.path.exists(self.path(rel)) and (not mtime or rec.get("mtime") == mtime)
        )

    @staticmethod
    def _existing_parent(path):
        while path and not os.path.exists(path):
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
        return path or "."

    def _fetch(self, job, rel, approx):
        """Download one file, going on from a .part file if there is one."""
        dest = self.path(rel)
        self._check_root()
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = dest + ".part"
        failures = 0
        base_done = job.done
        while True:
            have = os.path.getsize(part) if os.path.exists(part) else 0
            try:
                headers = {"Range": f"bytes={have}-"} if have else {}
                with self.opener(FTP_BASE + urllib.parse.quote(rel), 60, headers) as r:
                    if have and r.status != 206:
                        have = 0
                    with open(part, "ab" if have else "wb") as f:
                        job.step(rel.rsplit("/", 1)[1])
                        while True:
                            if job.stop.is_set():
                                raise Cancelled()
                            b = r.read(CHUNK)
                            if not b:
                                break
                            f.write(b)
                            have += len(b)
                            job.progress(base_done + have)
                break
            except urllib.error.HTTPError as exc:
                if exc.code == 416:  # already complete
                    break
                failures += 1
                if failures > 5 or exc.code == 404:
                    raise RuntimeError(f"{rel}: {exc}") from None
            except (OSError, ValueError) as exc:
                if isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EROFS, errno.EACCES):
                    # retrying does not help: the folder is full or not writable
                    raise RuntimeError(
                        _(
                            "{name}: cannot write to the content folder ({error})",
                            name=rel.rsplit("/", 1)[-1],
                            error=exc.strerror or exc,
                        )
                    ) from None
                failures += 1
                if failures > 5:
                    raise RuntimeError(f"{rel}: {exc}") from None
                log.warning("download of %s interrupted: %s", rel, exc)
            if job.stop.wait(min(60, 2**failures)):
                raise Cancelled()
        os.replace(part, dest)
        job.progress(base_done + os.path.getsize(dest))

    def _verify(self, job, rel, md5=None):
        path = self.path(rel)
        name = rel.rsplit("/", 1)[1]
        job.step(_("Checking {name}", name=name))
        if md5:
            ok = md5_file(path, job.stop) == md5
        elif name.endswith(".zim"):
            ok = zim_ok(path, job.stop) is not False
        elif name.endswith((".tar.gz", ".tgz")):
            ok = gzip_ok(path, job.stop)
        else:
            ok = True
        if not ok:
            os.remove(path)
            raise RuntimeError(_("{name} is damaged and was deleted; download it again", name=name))

    def _image_parts(self, rel, files=None):
        """Size of each partition's data (from the partclone headers; for a
        raw dd image the length in the gzip trailer)."""
        out = {}
        files = self.local_files(rel) if files is None else files
        for part, p in clonezilla.image_parts(files).items():
            try:
                paths = [self.path(f"{rel}/{s}") for s in p["slices"]]
                if p["fs"] == "dd":
                    with open(paths[-1], "rb") as f:
                        f.seek(-4, os.SEEK_END)
                        out[part] = {"fs": "dd", "data_bytes": struct.unpack("<I", f.read(4))[0]}
                    continue
                h = clonezilla.Header(read_head(paths))
                out[part] = {
                    "fs": p["fs"],
                    "data_bytes": h.data_bytes,
                    "block_size": h.block_size,
                    "device_size": h.device_size,
                }
            except (OSError, clonezilla.ImageError) as exc:
                log.warning("%s %s: %s", rel, part, exc)
        return out

    def delete(self, kind, name):
        self.jobs.add(_("Delete {name}", name=name), lambda job: self._delete(job, kind, name))

    def _delete(self, job, kind, name):
        with self.lock:
            if kind == "image":
                folder = self.image_dirs().get(name) or f"{layout.IMAGES_DIR}/{name}"
                shutil.rmtree(self.path(folder), ignore_errors=True)
                for rel in [r for r in self.manifest["files"] if r.startswith(f"{folder}/")]:
                    del self.manifest["files"][rel]
                self.manifest["images"].pop(name, None)
            else:
                lists = {x["name"]: x for x in self.local_lists()}
                entry = lists.get(name)
                if entry:
                    used = {
                        i["path"]
                        for other, x in lists.items()
                        if other != name
                        for lang in x["langs"]
                        for i in lang["items"]
                    }
                    for lang in entry["langs"]:
                        for i in lang["items"]:
                            if i["path"] not in used:
                                self._remove_file(i["path"])
                self._remove_file(f"{layout.LISTS_DIR}/{name}.txt")
                self.manifest.setdefault("lists", {}).pop(name, None)
            self.save()

    def _remove_file(self, rel):
        for p in (self.path(rel), self.path(rel) + ".part"):
            try:
                os.remove(p)
            except OSError:
                pass
        self.manifest["files"].pop(rel, None)

    def check_updates(self):
        self.jobs.add(
            _("Check for updates"),
            lambda job: (job.step(_("Reading the list of the Labdoo FTP server")), self.refresh_catalog(job.stop)),
        )

    def update_all(self):
        """Download the new versions of everything that has one."""
        images, lists = self.overview()
        for row in images + lists:
            if row["state"] == "update":
                self.download(row["kind"], row["name"])

    def relocate(self, new_root, mode, on_done=None):
        """Use another content folder; mode "move", "copy" or "none".
        on_done(new_root) runs once the folder is in use (not after an error)."""
        old = self.root

        def run(job):
            if mode in ("move", "copy") and os.path.isdir(old):
                files = []
                for dirpath, _dirs, names in os.walk(old):
                    for n in names:
                        files.append(os.path.relpath(os.path.join(dirpath, n), old))
                job.total = sum(os.path.getsize(os.path.join(old, f)) for f in files) or 1
                for f in files:
                    src = os.path.join(old, f)
                    dst = os.path.join(new_root, f)
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    job.step(os.path.basename(f))
                    size = os.path.getsize(src)
                    if mode == "move":
                        try:
                            os.replace(src, dst)  # same drive: quick
                            job.progress(job.done + size)
                            continue
                        except OSError:
                            pass
                    copy_file(src, dst, job)
                    if mode == "move":
                        os.remove(src)
                if mode == "move":
                    shutil.rmtree(old, ignore_errors=True)
            with self.lock:
                self.root = new_root
                self.load()
            if on_done:
                on_done(new_root)

        self.jobs.add(
            _("Move the content folder")
            if mode == "move"
            else _("Copy the content folder")
            if mode == "copy"
            else _("Change the content folder"),
            run,
        )

    def write_to_drive(self, target, images, lists):
        """Copy images and language packages to a folder on a drive, in the
        layout the Labtix installer reads."""
        if is_fat(target):
            raise ValueError(
                _(
                    "{path} is on a FAT drive, which cannot hold files over 4 GB. Use a drive with NTFS, exFAT or ext4.",
                    path=target,
                )
            )
        # (source, destination): images go to GENERIC_images, where the installers look
        pairs = {}
        local = {i["name"]: i for i in self.local_images()}
        for name in images:
            img = local.get(name)
            if img:
                for n in self.local_files(img["path"], verified=not img["manual"]):
                    pairs[f"{layout.IMAGES_DIR}/{name}/{n}"] = f"{img['path']}/{n}"
        by_name = {x["name"]: x for x in self.local_lists()}
        for name in lists:
            x = by_name.get(name)
            if not x:
                continue
            rels = [f"{layout.LISTS_DIR}/{name}.txt"] + [i["path"] for lang in x["langs"] for i in lang["items"]]
            pairs.update({r: r for r in rels})
        rels = sorted(pairs)

        def run(job):
            need = 0
            for rel in rels:
                dst = os.path.join(target, *rel.split("/"))
                size = os.path.getsize(self.path(pairs[rel]))
                if not (os.path.exists(dst) and os.path.getsize(dst) == size):
                    need += size
            free = shutil.disk_usage(target).free
            if need > free:
                raise RuntimeError(
                    _(
                        "Not enough space in {path}: {need} needed, {free} free",
                        path=target,
                        need=fmt.fmt_bytes(need),
                        free=fmt.fmt_bytes(free),
                    )
                )
            job.total = need or 1
            for rel in rels:
                dst = os.path.join(target, *rel.split("/"))
                src = self.path(pairs[rel])
                if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src):
                    continue
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                job.step(rel.rsplit("/", 1)[1])
                copy_file(src, dst, job)

        self.jobs.add(_("Write to {path}", path=target), run)


def read_head(slice_paths):
    """Partclone header and bitmap from the start of a partition image."""
    head = clonezilla.read_head(_file_chunks(slice_paths))
    if head is None:
        raise clonezilla.ImageError("no partclone header")
    return head


def _file_chunks(paths):
    for p in paths:
        with open(p, "rb") as f:
            while True:
                b = f.read(CHUNK)
                if not b:
                    break
                yield b


def copy_file(src, dst, job):
    tmp = dst + ".part"
    with open(src, "rb") as fi, open(tmp, "wb") as fo:
        while True:
            if job.stop.is_set():
                raise Cancelled()
            b = fi.read(8 * CHUNK)
            if not b:
                break
            fo.write(b)
            job.progress(job.done + len(b))
    os.replace(tmp, dst)


# ---------------------------------------------------------------- jobs


class Job:
    def __init__(self, title, fn, download=False, key=None):
        self.title = title
        self.fn = fn
        self.download = download
        self.key = key  # (kind, name) of the image or language package
        self.stop = threading.Event()
        self.done = 0
        self.total = 0
        self.item = ""
        self.started = None
        self.error = None
        self._points = []

    def step(self, item):
        self.item = item

    def progress(self, done):
        self.done = done
        now = time.monotonic()
        self._points.append((now, done))
        while len(self._points) > 2 and now - self._points[0][0] > 30:
            self._points.pop(0)

    def rate(self):
        if len(self._points) < 2:
            return None
        (t0, d0), (t1, d1) = self._points[0], self._points[-1]
        return (d1 - d0) / (t1 - t0) if t1 - t0 >= 2 and d1 > d0 else None

    def eta(self):
        r = self.rate()
        return (self.total - self.done) / r if r and self.total > self.done else None


class Jobs:
    """Runs jobs one after the other in a background thread."""

    def __init__(self, notify):
        self.notify = notify
        self.queue = []
        self.current = None
        self.lock = threading.Lock()
        self.thread = None
        self.downloads = []  # finished downloads since the jobs were last idle

    def add(self, title, fn, download=False, key=None):
        job = Job(title, fn, download, key)
        with self.lock:
            self.queue.append(job)
            if self.thread is None or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._run, name="content-jobs", daemon=True)
                self.thread.start()
        self.notify("queued", {"title": title})
        return job

    def busy(self):
        with self.lock:
            return self.current is not None or bool(self.queue)

    def activity(self):
        """{(kind, name): "downloading" or "queued"} of the download jobs."""
        with self.lock:
            out = {j.key: "queued" for j in self.queue if j.download and j.key}
            if self.current is not None and self.current.download and self.current.key:
                out[self.current.key] = "downloading"
        return out

    def pending(self):
        with self.lock:
            return [j.title for j in self.queue]

    def cancel(self):
        with self.lock:
            self.queue.clear()
            if self.current:
                self.current.stop.set()

    def _run(self):
        while True:
            with self.lock:
                if not self.queue:
                    self.current = None
                    return
                job = self.current = self.queue.pop(0)
            job.started = time.time()
            try:
                job.fn(job)
            except Cancelled:
                job.error = _("Stopped")
            except Exception as exc:  # shown to the user
                log.exception("%s failed", job.title)
                job.error = str(exc)
            with self.lock:
                self.current = None
                last = not self.queue
                if job.download:
                    self.downloads.append({"title": job.title, "error": job.error})
                downloads = self.downloads if last else []
                if last:
                    self.downloads = []
            # downloads: all downloads started since the last idle time, on the last job only
            self.notify("finished", {"title": job.title, "error": job.error, "last": last, "downloads": downloads})


# ---------------------------------------------------------------- web server for the laptops


class ContentServer:
    """Gives the content files to the laptops: HTTPS with the server's
    certificate, GET with Range, with the server token in the
    X-Labdoo-Token header unless authenticate() is off."""

    def __init__(self, root_getter, token, bind, port, ssl_context, authenticate=lambda: True):
        self.root_getter = root_getter
        self.token = token
        self.bind = bind
        self.port = port
        self.ssl_context = ssl_context
        self.authenticate = authenticate
        self.httpd = None
        self.error = None

    def start(self):
        server = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 120  # a stalled laptop (or TLS handshake) frees its thread

            def log_message(self, fmt, *args):
                log.debug("content %s - %s", self.address_string(), fmt % args)

            def do_HEAD(self):
                self._serve(head=True)

            def do_GET(self):
                self._serve(head=False)

            def _fail(self, code):
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _serve(self, head):
                import hmac

                if server.authenticate() and not hmac.compare_digest(
                    self.headers.get(TOKEN_HEADER, ""), str(server.token)
                ):
                    return self._fail(403)
                path = server.resolve(urllib.parse.unquote(urllib.parse.urlsplit(self.path).path))
                if path is None:
                    return self._fail(404)
                try:
                    f = open(path, "rb")  # noqa: SIM115 - closed below
                    size = os.fstat(f.fileno()).st_size
                except OSError:  # deleted, moved or the drive is gone
                    return self._fail(404)
                with f:
                    self._send(f, size, head)

            def _send(self, f, size, head):
                start, end = 0, size
                rng = self.headers.get("Range")
                if rng:
                    m = re.match(r"bytes=(\d+)-(\d*)$", rng.strip())
                    if not m:
                        return self._fail(416)
                    start = int(m.group(1))
                    end = min(size, int(m.group(2)) + 1) if m.group(2) else size
                    if start >= size or start >= end:
                        return self._fail(416)
                self.send_response(206 if rng else 200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(end - start))
                self.send_header("Accept-Ranges", "bytes")
                if rng:
                    self.send_header("Content-Range", f"bytes {start}-{end - 1}/{size}")
                self.end_headers()
                if head:
                    return
                try:
                    self.connection.sendfile(f, start, end - start)
                except (ConnectionError, OSError) as exc:
                    log.debug("content transfer ended: %s", exc)

        class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
            daemon_threads = True
            allow_reuse_address = True

            def get_request(self):
                # the TLS handshake runs in the request's thread, not here
                sock, addr = super().get_request()
                return server.ssl_context.wrap_socket(sock, server_side=True, do_handshake_on_connect=False), addr

            def handle_error(self, request, client_address):
                log.debug("content request from %s failed", client_address[0], exc_info=True)

        try:
            self.httpd = Server((self.bind, self.port), Handler)
        except OSError as exc:
            self.error = f"cannot listen on {self.bind}:{self.port}: {exc}"
            log.warning(self.error)
            return False
        threading.Thread(target=self.httpd.serve_forever, name="content-server", daemon=True).start()
        log.info("content web server on %s:%d (HTTPS)", self.bind, self.port)
        return True

    def resolve(self, urlpath):
        """Full path of a requested file inside the content folder, or None."""
        root = os.path.realpath(self.root_getter())
        rel = urlpath.lstrip("/")
        parts = rel.split("/")
        if not rel or any(p in ("", ".", "..") or p.startswith(".") for p in parts) or rel.endswith(".part"):
            return None
        full = os.path.realpath(os.path.join(root, *parts))
        if not full.startswith(root + os.sep) or not os.path.isfile(full):
            return None
        return full

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
