"""Clonezilla images: restore a partition from its partclone image, resumably.

Labdoo's images are Clonezilla image directories. Clonezilla saved each
partition with

    partclone.<fs> -c -s /dev/sdaN -o - | pigz -c --fast -b 1024 --rsyncable
        | split -b 4096MB - sdaN.<fs>-ptcl-img.gz.

so sdaN.<fs>-ptcl-img.gz.aa, .ab, ... are pieces of one gzip stream, and
that stream is one partclone image:

    header (110 bytes)  file system, block size, number of blocks, checksum mode
    bitmap              one bit per block of the partition: 1 = used
    data                the used blocks in order; after every
                        blocks_per_checksum blocks (and after the last one)
                        a CRC32 of these blocks

Restoring means writing each used block to its place on the partition, as
partclone.restore does. Part is what this module does, in Python, so the
installation can stop and go on later:

  - The writer only needs its position in the stream to know where the next
    byte goes (the bitmap says which block it is). Writing a part twice
    does no harm.
  - pigz ends each 1 MB of input with a sync marker (bytes 00 00 FF FF);
    the deflate data after it starts on a byte boundary. Decompression can
    start again there with the last 32 KB of output as dictionary.

A checkpoint is such a restart point: position in the compressed and in the
decompressed stream, the 32 KB, the running checksums. Candidates (any
00 00 FF FF can also appear by chance) are only used after a test
decompression from them gave the same bytes as the real one.
"""

import base64
import bisect
import re
import struct
import zlib

SYNC = b"\x00\x00\xff\xff"
WINDOW = 32768
M32 = 0xFFFFFFFF
HEADER_LEN = 110
MAGIC = b"partclone-image\x00"
CSM_CRC32 = 0x20
BM_BIT = 1
SLICE_RE = re.compile(r"^(?P<part>[A-Za-z0-9]+)\.(?P<fs>[A-Za-z0-9]+)-ptcl-img\.gz\.(?P<suffix>[a-z]+)$")
# kept while looking for a valid restart point
MAX_SINCE = 16 * 1024 * 1024


class ImageError(Exception):
    pass


def partclone_crc(seed, data):
    """partclone's CRC32: the zlib polynomial without the final inversion."""
    return ~zlib.crc32(data, ~seed & M32) & M32


# ---------------------------------------------------------------- image directory


def image_parts(files):
    """{part: {"fs", "slices": [names]}} from the file names of an image
    directory. Only partclone images compressed with gzip are supported."""
    parts = {}
    for name in sorted(files):
        m = SLICE_RE.match(name)
        if m:
            p = parts.setdefault(m["part"], {"fs": m["fs"], "slices": []})
            p["slices"].append(name)
    return parts


def part_number(part, disk):
    """ "sda2", "sda" -> "2"; "nvme0n1p2", "nvme0n1" -> "2"."""
    rest = part[len(disk) :] if part.startswith(disk) else re.sub(r"^.*?(\d+)$", r"\1", part)
    return rest.lstrip("p")


def partition_device(disk, number):
    """/dev/sda + 2 -> /dev/sda2; /dev/nvme0n1 + 2 -> /dev/nvme0n1p2."""
    return f"{disk}p{number}" if disk[-1:].isdigit() else f"{disk}{number}"


def parse_md5sum(text):
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^([0-9a-fA-F]{32})\s+\*?(.+)$", line.strip())
        if m:
            out[m.group(2).strip()] = m.group(1).lower()
    return out


def gzip_header_len(buf):
    """Length of the gzip header at the start of buf, None if buf is too short."""
    if len(buf) < 10:
        return None
    if buf[:3] != b"\x1f\x8b\x08":
        raise ImageError("not a gzip file")
    flags = buf[3]
    pos = 10
    if flags & 4:  # FEXTRA
        if len(buf) < pos + 2:
            return None
        pos += 2 + struct.unpack_from("<H", buf, pos)[0]
    for bit in (8, 16):  # FNAME, FCOMMENT: zero terminated
        if flags & bit:
            end = bytes(buf[pos:]).find(b"\x00")
            if end < 0:
                return None
            pos += end + 1
    if flags & 2:  # FHCRC
        pos += 2
    return pos if pos <= len(buf) else None


# ---------------------------------------------------------------- partclone


class Header:
    """The partclone image header (image format version 2)."""

    def __init__(self, raw):
        raw = bytes(raw[:HEADER_LEN])
        if len(raw) < HEADER_LEN or raw[:16] != MAGIC:
            raise ImageError("not a partclone image")
        version = raw[30:34]
        if version != b"0002":
            raise ImageError(f"partclone image version {version.decode('ascii', 'replace')} is not supported")
        if struct.unpack_from("<H", raw, 34)[0] != 0xC0DE:
            raise ImageError("partclone image from a big-endian machine")
        (crc,) = struct.unpack_from("<I", raw, 106)
        if partclone_crc(M32, raw[:106]) != crc:
            raise ImageError("partclone header damaged (checksum)")
        self.ptc_version = raw[16:30].split(b"\x00")[0].decode("ascii", "replace")
        self.fs = raw[36:52].split(b"\x00")[0].decode("ascii", "replace")
        self.device_size, self.total_blocks, self.used_blocks, _used_bitmap, self.block_size = struct.unpack_from(
            "<QQQQI", raw, 52
        )
        (
            _feature_size,
            _img_version,
            _cpu_bits,
            self.checksum_mode,
            self.checksum_size,
            self.blocks_per_checksum,
            self.reseed,
            self.bitmap_mode,
        ) = struct.unpack_from("<IHHHHIBB", raw, 88)
        if self.bitmap_mode != BM_BIT:
            raise ImageError(f"partclone bitmap mode {self.bitmap_mode} is not supported")
        if self.checksum_size and self.checksum_mode != CSM_CRC32:
            raise ImageError(f"partclone checksum mode {self.checksum_mode} is not supported")
        if not self.checksum_size or not self.blocks_per_checksum:
            self.checksum_size = 0
            self.blocks_per_checksum = 1 << 62
        if not self.block_size:
            raise ImageError("partclone block size 0")
        self.bitmap_len = (self.total_blocks + 7) // 8
        # header, bitmap, CRC32 of the bitmap
        self.data_start = HEADER_LEN + self.bitmap_len + 4

    @property
    def data_bytes(self):
        """Bytes written to the partition."""
        return self.used_blocks * self.block_size

    @property
    def stream_len(self):
        groups = -(-self.used_blocks // self.blocks_per_checksum) if self.checksum_size else 0
        return self.data_start + self.used_blocks * self.block_size + groups * self.checksum_size


def bitmap_runs(bitmap, total):
    """[(first block, count)] of used blocks, in order."""
    runs = []
    start = None
    for m in re.finditer(rb"\xff+|\x00+|[^\x00\xff]", bitmap):
        b0 = m.start() * 8
        ch = m.group()[0]
        if ch == 0xFF:
            if start is None:
                start = b0
        elif ch == 0:
            if start is not None:
                runs.append((start, b0 - start))
                start = None
        else:
            for bit in range(8):
                blk = b0 + bit
                if ch >> bit & 1:
                    if start is None:
                        start = blk
                elif start is not None:
                    runs.append((start, blk - start))
                    start = None
    if start is not None:
        runs.append((start, len(bitmap) * 8 - start))
    # bits past the last block are not blocks
    out = []
    for s, n in runs:
        n = min(n, total - s)
        if n > 0:
            out.append((s, n))
    return out


class Partclone:
    """Writes a partclone image stream to a partition.

    feed() takes the decompressed stream piece by piece and calls
    write(offset, data) for the block data, at the place it belongs on the
    partition. Block group checksums are checked as they come. state()
    and the head (header and bitmap) are all it takes to go on later.
    """

    def __init__(self, write, size=None, head=None, state=None):
        self.write = write
        self.size = size  # of the target partition, checked before writing
        self.head = bytearray()
        self.header = None
        self.runs = None
        self.u = 0  # position in the stream
        self.crc = M32  # partclone checksum of the current block group
        self.data_crc = 0  # zlib CRC32 of all block data so far, for the check after writing
        self.ck = b""  # checksum bytes of the current group read so far
        self.written = 0
        if head is not None:
            self.u = 0
            self.feed(head)
            if self.header is None or self.u < self.header.data_start:
                raise ImageError("incomplete partclone header")
        if state:
            self.u = int(state["u"])
            self.crc = int(state["crc"])
            self.data_crc = int(state["data_crc"])
            self.ck = bytes.fromhex(state.get("ck") or "")

    def state(self):
        return {"u": self.u, "crc": self.crc, "data_crc": self.data_crc, "ck": self.ck.hex()}

    @property
    def done(self):
        return self.header is not None and self.u >= self.header.stream_len

    def _ready(self):
        h = self.header
        bitmap = bytes(self.head[HEADER_LEN : HEADER_LEN + h.bitmap_len])
        (crc,) = struct.unpack_from("<I", self.head, HEADER_LEN + h.bitmap_len)
        if partclone_crc(M32, bitmap) != crc:
            raise ImageError("partclone bitmap damaged (checksum)")
        self.runs = bitmap_runs(bitmap, h.total_blocks)
        used = sum(n for _s, n in self.runs)
        if used != h.used_blocks:
            raise ImageError(f"bitmap has {used} used blocks, header says {h.used_blocks}")
        self.run_used = []  # used-block index at the start of each run
        k = 0
        for _s, n in self.runs:
            self.run_used.append(k)
            k += n
        if self.runs and self.size is not None:
            last = self.runs[-1][0] + self.runs[-1][1]
            if last * h.block_size > self.size:
                raise ImageError(
                    f"partition too small: the image needs {last * h.block_size} bytes, the partition has {self.size}"
                )

    def head_bytes(self):
        return bytes(self.head[: self.header.data_start]) if self.header else b""

    def feed(self, data):
        mv = memoryview(data)
        pos = 0
        n = len(mv)
        while pos < n:
            if self.header is None or self.u < self.header.data_start:
                need = (HEADER_LEN if self.header is None else self.header.data_start) - self.u
                take = min(need, n - pos)
                self.head += mv[pos : pos + take]
                self.u += take
                pos += take
                if self.header is None and self.u >= HEADER_LEN:
                    self.header = Header(self.head)
                elif self.header is not None and self.u >= self.header.data_start:
                    self._ready()
                continue
            pos += self._data(mv[pos:])

    def _data(self, mv):
        """Consume block data or checksum bytes; returns bytes used."""
        h = self.header
        bs, bpc, cs = h.block_size, h.blocks_per_checksum, h.checksum_size
        rel = self.u - h.data_start
        group_len = bpc * bs + cs
        g, in_group = divmod(rel, group_len)
        blocks = min(bpc, h.used_blocks - g * bpc)
        if blocks <= 0:
            raise ImageError("more data than the partclone image holds")
        if in_group < blocks * bs:
            k, off = divmod(in_group, bs)
            k += g * bpc
            r = bisect.bisect_right(self.run_used, k) - 1
            first, count = self.runs[r]
            disk_block = first + (k - self.run_used[r])
            left_in_run = (self.run_used[r] + count - k) * bs - off
            left_in_group = blocks * bs - in_group
            take = min(len(mv), left_in_run, left_in_group)
            chunk = mv[:take]
            self.write(disk_block * bs + off, chunk)
            if cs:
                self.crc = partclone_crc(self.crc, chunk)
            self.data_crc = zlib.crc32(chunk, self.data_crc)
            self.written += take
            self.u += take
            return take
        # checksum after the group
        take = min(len(mv), cs - len(self.ck))
        self.ck += bytes(mv[:take])
        self.u += take
        if len(self.ck) == cs:
            (want,) = struct.unpack("<I", self.ck[:4])
            if want != self.crc:
                raise ImageError(f"checksum error in block group {g} of the image")
            self.ck = b""
            if h.reseed:
                self.crc = M32
        return take


class _RawHeader:
    """What the installer reads from a partclone header, for a raw image."""

    fs = "dd"
    data_start = 0

    def __init__(self, sink):
        self.sink = sink

    @property
    def data_bytes(self):
        return self.sink.u


class Raw:
    """Writes a raw partition image (partclone.dd, saved by Clonezilla as
    sdaN.dd-ptcl-img.gz.*: the bytes of the partition, without header,
    e.g. the BIOS boot partition of an image for UEFI and legacy BIOS).
    Same interface as Partclone."""

    def __init__(self, write, size=None, state=None):
        self.write = write
        self.size = size
        self.u = 0
        self.data_crc = 0
        self.written = 0
        self.header = _RawHeader(self)
        if state:
            self.u = int(state["u"])
            self.data_crc = int(state["data_crc"])

    def state(self):
        return {"u": self.u, "data_crc": self.data_crc}

    @property
    def done(self):
        return True  # the gzip stream says when it ends

    def head_bytes(self):
        return b""

    def feed(self, data):
        if not data:
            return
        if self.size is not None and self.u + len(data) > self.size:
            raise ImageError(f"partition too small: the image needs more than {self.size} bytes")
        self.write(self.u, data)
        self.data_crc = zlib.crc32(data, self.data_crc)
        self.u += len(data)
        self.written += len(data)


# ---------------------------------------------------------------- gzip stream


class Stream:
    """Decompresses one partition's gzip stream (all its slices in a row)
    and hands the data to sink (a Partclone). Keeps restart points.

    feed(chunk) takes the compressed data in order; self.c is the offset of
    the next byte expected. checkpoint() returns the newest verified
    restart point at or before self.c."""

    def __init__(self, sink, resume=None):
        self.sink = sink
        self.c = 0  # offset in the compressed stream
        self.u = 0  # offset in the decompressed stream
        self.crc = 0  # gzip CRC32 of the decompressed data
        self.tail = bytearray()  # last 32 KB of output
        self.need_header = True
        self.header_buf = bytearray()
        self.trailer = bytearray()
        self.eof = False
        self.prev = b""  # last 3 bytes of the previous chunk (marker across chunks)
        self.since_comp = bytearray()  # compressed data since the oldest candidate
        self.since_out = bytearray()  # output since the oldest candidate
        self.cands = []  # [(comp_off, out_off, point)]
        if resume:
            self.c = int(resume["c"])
            self.u = int(resume["u"])
            self.crc = int(resume["crc"])
            self.tail = bytearray(base64.b64decode(resume["window"]))
            self.need_header = False
            self.d = zlib.decompressobj(-15, zdict=bytes(self.tail)) if self.tail else zlib.decompressobj(-15)
        else:
            self.d = zlib.decompressobj(-15)

    # -- feeding

    def feed(self, chunk):
        chunk = bytes(chunk)
        if self.eof:
            self._trailer(chunk)
            self.c += len(chunk)
            return
        if self.need_header:
            self.header_buf += chunk
            n = gzip_header_len(self.header_buf)
            if n is None:
                self.c += len(chunk)
                return
            rest = bytes(self.header_buf[n:])
            self.c += len(chunk) - len(rest)
            self.need_header = False
            self.header_buf = bytearray()
            chunk = rest
            self.prev = b""
        # split after each sync marker
        look = self.prev + chunk
        cuts = [m.end() - len(self.prev) for m in re.finditer(re.escape(SYNC), look) if m.end() > len(self.prev)]
        self.prev = look[-3:]
        start = 0
        for cut in cuts + [len(chunk)]:
            if self.eof:
                # after the end of the deflate data: the gzip trailer
                self._trailer(chunk[start:])
                self.c += len(chunk) - start
                break
            if cut > start:
                self._inflate(chunk[start:cut])
                start = cut
            if cut in cuts and not self.eof:
                self._candidate()

    def _inflate(self, piece):
        if self.eof:
            self._trailer(piece)
            self.c += len(piece)
            return
        out = self.d.decompress(piece)
        used = len(piece)
        if self.d.eof:
            rest = self.d.unused_data
            used -= len(rest)
            self.eof = True
            self._output(out)
            self.c += used
            self._trailer(rest)
            self.c += len(rest)
            return
        self._output(out)
        if self.cands:
            self.since_comp += piece
        self.c += used

    def _output(self, out):
        if not out:
            return
        self.crc = zlib.crc32(out, self.crc)
        self.u += len(out)
        self.tail += out
        if len(self.tail) > WINDOW:
            del self.tail[: len(self.tail) - WINDOW]
        if self.cands:
            self.since_out += out
            if len(self.since_out) > MAX_SINCE:
                self._drop_oldest()
        self.sink.feed(out)

    def _trailer(self, data):
        self.trailer += data
        if len(self.trailer) >= 8:
            crc, isize = struct.unpack("<II", bytes(self.trailer[:8]))
            if crc != self.crc or isize != self.u & M32:
                raise ImageError("gzip checksum error: the image data is damaged")

    @property
    def finished(self):
        return self.eof and len(self.trailer) >= 8

    # -- restart points

    def _candidate(self):
        if len(self.cands) >= 3:
            self._drop_oldest()
        point = {
            "c": self.c,
            "u": self.u,
            "crc": self.crc,
            "window": base64.b64encode(bytes(self.tail)).decode("ascii"),
            "sink": self.sink.state(),
        }
        self.cands.append((len(self.since_comp), len(self.since_out), point))

    def _drop_oldest(self):
        if not self.cands:
            self.since_comp = bytearray()
            self.since_out = bytearray()
            return
        self.cands.pop(0)
        if self.cands:
            c0, o0, _p = self.cands[0]
            del self.since_comp[:c0]
            del self.since_out[:o0]
            self.cands = [(c - c0, o - o0, p) for c, o, p in self.cands]
        else:
            self.since_comp = bytearray()
            self.since_out = bytearray()

    def checkpoint(self):
        """Newest restart point that decompresses the same as the real
        stream, or None."""
        for c_off, o_off, point in reversed(self.cands):
            comp = bytes(self.since_comp[c_off:])
            want = bytes(self.since_out[o_off:])
            if len(want) < 64:
                continue  # too little after it to check
            try:
                d = zlib.decompressobj(-15, zdict=base64.b64decode(point["window"]))
                got = d.decompress(comp, len(want))
            except zlib.error:
                continue
            if len(got) >= min(len(want), 64) and want.startswith(got):
                return point
        return None


class _HeadRead(Exception):
    pass


class _HeadCollector:
    """Stream output target that keeps the decompressed bytes up to the data start."""

    def __init__(self):
        self.buf = bytearray()
        self.need = None

    def feed(self, data):
        self.buf += data
        if self.need is None and len(self.buf) >= HEADER_LEN:
            self.need = Header(self.buf).data_start
        if self.need is not None and len(self.buf) >= self.need:
            raise _HeadRead()

    def state(self):
        return {}


def read_head(chunks):
    """Partclone header and bitmap from the compressed start of a partition
    image, given as an iterable of gzip chunks; None if the data ends first."""
    col = _HeadCollector()
    st = Stream(col)
    try:
        for b in chunks:
            st.feed(b)
    except _HeadRead:
        return bytes(col.buf[: col.need])
    finally:
        close = getattr(chunks, "close", None)
        if close:
            close()
    return None
