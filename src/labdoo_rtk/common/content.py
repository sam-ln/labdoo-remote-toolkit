"""Labdoo install-disk layout, content lists and install plans.

The layout is the one of https://ftp.labdoo.org/download/install-disk/,
which Labdoo's install-disk-maker copies to a drive and the Labtix
installer reads:

    GENERIC_images/<image>/              Clonezilla image (clonezilla-img, parts, ...)
    wiki-archive/content_list/<name>.txt content lists ("language packages")
    wiki-archive/wikis/<LANG>/*.tar.gz   offline collections, unpacked to
                                         /home/labdoo/Public/wikis/<LANG>
    wiki-archive/kiwix/wikis/<LANG>/*.zim Kiwix files, copied to
                                         /home/labdoo/Public/kiwix/wikis

A content list has blocks that end at the first empty line:

    ####lang_1      EN
    ####wikis_1     en-afristory.tar.gz ... (one per line)
    ####kiwix_1     wikipedia_en_for_schools_*.zim ... (patterns)
    ####homepages_1 Firefox start pages, separated by |
    ####info        optional note
    (####lang_2 ... for the next language)

The suffix of the name (EN_DE_250) is the smallest disk in GB.
"""

import fnmatch
import hashlib
import os
import posixpath
import re
import struct

from . import clonezilla

IMAGES_DIR = "GENERIC_images"
LISTS_DIR = "wiki-archive/content_list"
WIKIS_DIR = "wiki-archive/wikis"
KIWIX_DIR = "wiki-archive/kiwix/wikis"

# small files of an image directory, fetched before the partition data
IMAGE_META = (
    "clonezilla-img",
    "disk",
    "parts",
    "MD5SUM",
    "efi-nvram.dat",
    "blkid.list",
    "dev-fs.list",
    "Info-img-id.txt",
)


def _block(lines, head):
    """Lines of the block that starts with head, up to the first empty line
    (like `sed -n "/head/,/^$/p"` in Labdoo's scripts), without comments."""
    out = []
    inside = False
    for line in lines:
        s = line.strip()
        if not inside:
            if s == head:
                inside = True
            continue
        if not s:
            break
        if not s.startswith("#"):
            out.append(s)
    return out


def parse_list(text):
    """{"langs": [{"lang", "wikis", "kiwix", "homepages"}], "info"}"""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    langs = []
    for n in sorted({int(m) for m in re.findall(r"^####lang_(\d+)\s*$", text or "", re.M)}):
        lang = (_block(lines, f"####lang_{n}") or [""])[0]
        if not lang:
            continue
        langs.append(
            {
                "lang": lang,
                # some lists write "/phet_uk_*.zim": the installer's shell joins it to the folder
                "wikis": [x.lstrip("/") for x in _block(lines, f"####wikis_{n}")],
                "kiwix": [x.lstrip("/") for x in _block(lines, f"####kiwix_{n}")],
                "homepages": " ".join(_block(lines, f"####homepages_{n}")),
            }
        )
    return {"langs": langs, "info": "\n".join(_block(lines, "####info"))}


def min_disk_gb(name):
    m = re.search(r"_(\d+)$", name or "")
    return int(m.group(1)) if m else None


def list_name(filename):
    return filename[:-4] if filename.endswith(".txt") else filename


def resolve_list(parsed, wiki_files, kiwix_files):
    """Files a content list needs, from what is there.
    wiki_files / kiwix_files: {LANG: {name: size}}.
    Returns (langs, missing): langs = [{"lang", "homepages", "items": [...]}],
    items = {"kind": "wiki"|"kiwix", "lang", "name", "path", "size"}."""
    langs = []
    missing = []
    for entry in parsed["langs"]:
        lang = entry["lang"]
        items = []
        have = wiki_files.get(lang) or {}
        for name in entry["wikis"]:
            if name in have:
                items.append(
                    {
                        "kind": "wiki",
                        "lang": lang,
                        "name": name,
                        "path": f"{WIKIS_DIR}/{lang}/{name}",
                        "size": have[name],
                    }
                )
            else:
                missing.append(f"{lang}/{name}")
        have = kiwix_files.get(lang) or {}
        for pattern in entry["kiwix"]:
            # Kiwix files carry their date in the name: only the newest of
            # several matches (the installer would copy all of them)
            found = [n for n in have if fnmatch.fnmatchcase(n, pattern)]
            if not found:
                missing.append(f"{lang}/{pattern}")
            for name in found and [newest(found)]:
                items.append(
                    {
                        "kind": "kiwix",
                        "lang": lang,
                        "name": name,
                        "path": f"{KIWIX_DIR}/{lang}/{name}",
                        "size": have[name],
                    }
                )
        langs.append({"lang": lang, "homepages": entry["homepages"], "items": items})
    return langs, missing


DATE_RE = re.compile(r"(?<!\d)(\d{4})-(\d\d)(?!\d)")


def version_stem(name):
    """ "wikipedia_en_all_mini_2026-06.zim" -> "wikipedia_en_all_mini_*.zim";
    the name itself when it has no date."""
    return DATE_RE.sub("*", name)


def newest(names):
    """The name with the latest date (YYYY-MM) in it."""
    return max(names, key=lambda n: ([m.group(0) for m in DATE_RE.finditer(n)], n))


BIOS_BOOT = "21686148-6449-6E6F-744E-656564454649"
EFI_SYSTEM = "C12A7328-F81F-11D2-BA4B-00A0C93EC93B"
SKIP_DIRS = {"wiki-archive", "System Volume Information", "$RECYCLE.BIN", "lost+found"}


def image_boot(pt_sf):
    """How an image starts, from its <disk>-pt.sf (sfdisk -d):
    {"table": "gpt"|"dos", "bios": bool, "uefi": bool}, None without one.
    MBR: legacy BIOS (UEFI too with an EFI partition, type ef). GPT: UEFI
    with an EFI system partition, legacy BIOS with a BIOS boot partition."""
    text = pt_sf or ""
    if not re.search(r"^/dev/\S+\s*:", text, re.M):
        return None
    m = re.search(r"^label:\s*(\w+)", text, re.M)
    table = m.group(1).lower() if m else "dos"  # old sfdisk dumps have no label line
    types = [t.upper() for t in re.findall(r"(?:type|Id)=\s*([0-9A-Fa-f-]+)", text)]
    if table == "gpt":
        return {"table": "gpt", "bios": BIOS_BOOT in types, "uefi": EFI_SYSTEM in types}
    return {"table": "dos", "bios": True, "uefi": "EF" in types}


def read_boot(path):
    """image_boot of an image folder on this computer."""
    try:
        with open(os.path.join(path, "disk"), encoding="utf-8", errors="replace") as f:
            disk = (f.read().split() or ["sda"])[0]
    except OSError:
        disk = "sda"
    try:
        with open(os.path.join(path, f"{disk}-pt.sf"), encoding="utf-8", errors="replace") as f:
            return image_boot(f.read())
    except OSError:
        return None


def image_problem(files):
    """Why an image folder cannot be installed ("lvm", "compression",
    "old", "empty"), or None. files: names."""
    names = set(files)
    if "lvm_vg_dev.list" in names or any(n.startswith("lvm_") for n in names):
        return "lvm"
    if any(re.search(r"-ptcl-img\.(zst|bz2|xz|lz4|lzo|lzma|lzip)\.", n) for n in names):
        return "compression"
    if any(re.search(r"\.(ntfs|dd|\w+)-img\.(gz\.)?a[a-z]$", n) and "-ptcl-" not in n for n in names):
        return "old"
    if not clonezilla.image_parts(names):
        return "empty"
    return None


def is_image_dir(names):
    names = set(names)
    return "clonezilla-img" in names or ("parts" in names and "disk" in names)


def find_images(root, depth=4):
    """Image folders below root (relative, with /): GENERIC_images/<image>
    and folders anywhere else that hold a Clonezilla image (added by hand)."""
    out = []
    root = os.path.abspath(root)
    for dirpath, dirnames, filenames in os.walk(root):
        rel = os.path.relpath(dirpath, root)
        level = 0 if rel == "." else rel.count(os.sep) + 1
        if level and is_image_dir(filenames):
            out.append(rel.replace(os.sep, "/"))
            dirnames[:] = []
            continue
        if level >= depth:
            dirnames[:] = []
        dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in SKIP_DIRS)
    return out


def image_plan(path, files, boot=None):
    """Install plan of an image directory. files: {name: size}."""
    names = set(files)
    if "clonezilla-img" not in names and "parts" not in names:
        raise clonezilla.ImageError("not a Clonezilla image")
    parts = clonezilla.image_parts(names)
    if not parts:
        raise clonezilla.ImageError("no partclone image with gzip in this directory")
    return {
        "name": posixpath.basename(path.rstrip("/")),
        "path": path,
        "boot": boot,
        "meta": [
            n
            for n in sorted(names)
            if n not in {s for p in parts.values() for s in p["slices"]} and files[n] < 4 * 1024 * 1024
        ],
        "parts": [
            {"part": part, "fs": p["fs"], "slices": [{"name": s, "size": files[s]} for s in p["slices"]]}
            for part, p in sorted(parts.items())
        ],
    }


def plan_bytes(plan):
    """Bytes to transfer for a plan."""
    total = 0
    for p in (plan.get("image") or {}).get("parts", []):
        total += sum(s["size"] for s in p["slices"])
    for lang in (plan.get("content") or {}).get("langs", []):
        total += sum(i["size"] for i in lang["items"])
    return total


def fragments(size, fragment):
    return max(1, -(-int(size) // int(fragment))) if size else 0


def plan_fragments(plan, fragment):
    n = 0
    for p in (plan.get("image") or {}).get("parts", []):
        n += sum(fragments(s["size"], fragment) for s in p["slices"])
    for lang in (plan.get("content") or {}).get("langs", []):
        n += sum(fragments(i["size"], fragment) for i in lang["items"])
    return n


def zim_ok(path, check=None, progress=None):
    """True/False: a Kiwix file matches the MD5 it carries (the header field
    checksumPos points to the last 16 bytes). None: not a ZIM file.
    check(): called between reads (may raise to stop); progress(done, total)."""
    with open(path, "rb") as f:
        head = f.read(80)
        if len(head) < 80 or head[:4] != b"ZIM\x04":
            return None
        (pos,) = struct.unpack_from("<Q", head, 72)
        f.seek(pos)
        want = f.read(16)
        f.seek(0)
        h = hashlib.md5()
        left = pos
        while left:
            if check:
                check()
            if progress:
                progress(pos - left, pos)
            b = f.read(min(8 << 20, left))
            if not b:
                return False
            h.update(b)
            left -= len(b)
    return h.digest() == want
