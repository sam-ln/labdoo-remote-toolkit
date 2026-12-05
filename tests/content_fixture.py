"""Test data for the installer: partclone images made in Python, a content
folder in the layout of Labdoo's install disk, and a fake FTP server."""

import gzip
import hashlib
import io
import os
import random
import struct
import zlib

from labdoo_rtk.common import clonezilla

IMAGE = "24_04_LTS_GENERIC_BASIC_MATE"
DATE = "2026-01-10 12:00"


def partclone_image(blocks, used, block_size=4096, bpc=4, fs="EXTFS"):
    """A partclone v2 image. blocks: bytes of the whole partition;
    used: set of used block numbers."""
    total = len(blocks) // block_size
    head = bytearray(clonezilla.MAGIC)
    head += b"0.3.27".ljust(14, b"\x00")
    head += b"0002"
    head += struct.pack("<H", 0xC0DE)
    head += fs.encode().ljust(16, b"\x00")
    head += struct.pack("<QQQQI", len(blocks), total, len(used), len(used), block_size)
    head += struct.pack("<IHHHHIBB", 0, 2, 64, clonezilla.CSM_CRC32, 4, bpc, 1, clonezilla.BM_BIT)
    head += struct.pack("<I", clonezilla.partclone_crc(clonezilla.M32, bytes(head)))
    assert len(head) == clonezilla.HEADER_LEN
    bitmap = bytearray((total + 7) // 8)
    for b in used:
        bitmap[b // 8] |= 1 << (b % 8)
    out = bytearray(head) + bitmap + struct.pack("<I", clonezilla.partclone_crc(clonezilla.M32, bytes(bitmap)))
    crc = clonezilla.M32
    n = 0
    for b in sorted(used):
        data = blocks[b * block_size:(b + 1) * block_size]
        out += data
        crc = clonezilla.partclone_crc(crc, data)
        n += 1
        if n % bpc == 0 or n == len(used):
            out += struct.pack("<I", crc)
            crc = clonezilla.M32
    return bytes(out)


def pigz_like(data, every=16384):
    """gzip with a sync marker every `every` input bytes, as pigz writes."""
    out = bytearray(b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03")
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    for i in range(0, len(data), every):
        out += c.compress(data[i:i + every])
        out += c.flush(zlib.Z_SYNC_FLUSH)
    out += c.flush(zlib.Z_FINISH)
    out += struct.pack("<II", zlib.crc32(data), len(data) & 0xFFFFFFFF)
    return bytes(out)


def partition(total=96, block_size=4096, seed=1):
    """(partition bytes, used blocks): random data, a third of it unused."""
    rnd = random.Random(seed)
    used = {b for b in range(total) if rnd.random() < 0.66}
    blocks = bytearray(total * block_size)
    for b in used:
        # compressible but not trivial
        word = rnd.randbytes(64) if hasattr(rnd, "randbytes") else bytes(rnd.getrandbits(8) for _ in range(64))
        blocks[b * block_size:(b + 1) * block_size] = word * (block_size // 64)
    return bytes(blocks), used


def make_root(root, slice_size=20000):
    """A content folder like ftp.labdoo.org/download/install-disk/: one
    image (two partitions), a language package with a collection and a
    Kiwix file. Returns {"files": {rel: bytes}, "parts": {part: (blocks, used)}}."""
    files = {}
    parts = {}
    img = f"GENERIC_images/{IMAGE}"
    files[f"{img}/clonezilla-img"] = b"This image was saved by Clonezilla\n"
    files[f"{img}/disk"] = b"sda\n"
    files[f"{img}/parts"] = b"sda1 sda2\n"
    for n, fs, total, seed in ((1, "vfat", 32, 2), (2, "ext4", 96, 3)):
        blocks, used = partition(total, seed=seed)
        parts[f"sda{n}"] = (blocks, used)
        gz = pigz_like(partclone_image(blocks, used, fs=fs.upper()))
        for i in range(0, len(gz), slice_size):
            files[f"{img}/sda{n}.{fs}-ptcl-img.gz.a{chr(ord('a') + i // slice_size)}"] = gz[i:i + slice_size]
    md5 = "".join(f"{hashlib.md5(v).hexdigest()}  {k.rsplit('/', 1)[1]}\n" for k, v in sorted(files.items()))
    files[f"{img}/MD5SUM"] = md5.encode()

    tar = io.BytesIO()
    import tarfile

    with tarfile.open(fileobj=tar, mode="w") as t:
        data = b"<html>test</html>"
        info = tarfile.TarInfo("en-test/index.html")
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    files["wiki-archive/wikis/EN/en-test.tar.gz"] = gzip.compress(tar.getvalue())
    files["wiki-archive/kiwix/wikis/EN/wikipedia_en_test_2026-01.zim"] = zim(b"x" * 5000)
    files["wiki-archive/content_list/EN_1.txt"] = (
        "####lang_1\nEN\n\n####wikis_1\nen-test.tar.gz\n\n####kiwix_1\nwikipedia_en_test_*.zim\n\n"
        "####homepages_1\nfile:///home/labdoo/Public/wikis/EN/en-test/index.html\n\n"
    ).encode()
    for rel, data in files.items():
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    return {"files": files, "parts": parts}


def zim(body):
    """A file with the ZIM header fields the check reads and a correct MD5."""
    head = bytearray(80)
    head[:4] = b"ZIM\x04"
    data_len = 80 + len(body)
    struct.pack_into("<Q", head, 72, data_len)
    data = bytes(head) + body
    return data + hashlib.md5(data).digest()


class FakeFtp:
    """Serves files like the Apache listing of ftp.labdoo.org."""

    def __init__(self, files):
        self.files = dict(files)
        self.requests = []

    def _dirs(self, prefix):
        names = {}
        for rel, data in self.files.items():
            if not rel.startswith(prefix):
                continue
            rest = rel[len(prefix):]
            if "/" in rest:
                names[rest.split("/", 1)[0] + "/"] = "-"
            else:
                names[rest] = str(len(data))
        return names

    def get(self, url):
        from labdoo_rtk.server.content import FTP_BASE
        import urllib.parse

        rel = urllib.parse.unquote(url[len(FTP_BASE):])
        self.requests.append(rel)
        if rel.endswith("/") or rel == "":
            rows = "".join(
                f'<tr><td><a href="{urllib.parse.quote(n)}">{n}</a></td><td align="right">{DATE}  </td>'
                f'<td align="right">{s} </td></tr>\n'
                for n, s in sorted(self._dirs(rel).items())
            )
            return f'<table><tr><td><a href="/download/">Parent Directory</a></td><td>&nbsp;</td><td align="right">  - </td></tr>\n{rows}</table>'.encode()
        if rel not in self.files:
            import urllib.error

            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return self.files[rel]

    def opener(self, url, timeout=60, headers=None):
        data = self.get(url)
        start = 0
        rng = (headers or {}).get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
        return _Resp(data[start:], 206 if rng else 200)


class _Resp(io.BytesIO):
    def __init__(self, data, status):
        super().__init__(data)
        self.status = status
