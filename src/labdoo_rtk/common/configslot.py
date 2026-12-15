"""Client configuration stored inside the Labtix ISO.

The ISO contains a fixed-size file /boot/labdoo-rtk/client.ini (the "slot").
Because an ISO 9660 file is one contiguous run of sectors, the server can
overwrite its contents in place without rebuilding the image:

  * in an .iso file, e.g. on a Ventoy stick
  * on a USB stick the ISO was written to directly (raw device)
  * on a stick prepared in "ISO mode" (files copied to FAT), as plain file

antiX copies /antiX/linuxfs and the whole /boot directory to RAM when booting
with toram, so the slot is available at /live/to-ram/boot/labdoo-rtk/client.ini
after the stick is pulled.

Slot layout (SLOT_SIZE bytes, UTF-8, padded with newlines, no NUL bytes):

    #LABDOO-RTK-CONFIG-SLOT v1
    <ini text, may be empty>
    #LABDOO-RTK-CONFIG-END
    \\n\\n\\n...
"""

import os
import struct
import sys

SLOT_SIZE = 16384
HEADER = b"#LABDOO-RTK-CONFIG-SLOT v1\n"
END = b"#LABDOO-RTK-CONFIG-END\n"
SLOT_PARTS = ("boot", "labdoo-rtk", "client.ini")
SECTOR = 2048


class SlotError(Exception):
    pass


def make_slot(ini_text=""):
    body = ini_text.encode("utf-8") if ini_text else b""
    if body and not body.endswith(b"\n"):
        body += b"\n"
    data = HEADER + body + END
    if len(data) > SLOT_SIZE:
        raise SlotError(f"config too large ({len(data)} > {SLOT_SIZE} bytes)")
    return data + b"\n" * (SLOT_SIZE - len(data))


def parse_slot(data):
    """Return the ini text of a slot, "" for an empty slot, None if data is
    not a slot."""
    if not data.startswith(HEADER):
        return None
    rest = data[len(HEADER) :]
    end = rest.find(END)
    if end < 0:
        return None
    return rest[:end].decode("utf-8", "replace")


def is_filled(text):
    return bool(text) and "[server]" in text


# ------------------------------------------------------------------ ISO 9660


def _norm(name):
    """Normalise an ISO 9660 directory record name for comparison."""
    n = name.decode("ascii", "replace").upper()
    if ";" in n:
        n = n.split(";", 1)[0]
    return n.rstrip(".").replace("-", "_")


def _read(f, offset, size):
    f.seek(offset)
    data = f.read(size)
    if len(data) < size:
        raise SlotError("short read")
    return data


def _dir_entries(f, lba, size):
    data = _read(f, lba * SECTOR, _round_up(size))
    pos = 0
    while pos < size:
        length = data[pos]
        if length == 0:
            # records do not cross sector boundaries
            pos = (pos // SECTOR + 1) * SECTOR
            continue
        rec = data[pos : pos + length]
        extent = struct.unpack_from("<I", rec, 2)[0]
        dsize = struct.unpack_from("<I", rec, 10)[0]
        flags = rec[25]
        nlen = rec[32]
        name = rec[33 : 33 + nlen]
        if name not in (b"\x00", b"\x01"):
            yield _norm(name), extent, dsize, bool(flags & 2)
        pos += length


def _round_up(n):
    return (n + SECTOR - 1) // SECTOR * SECTOR


def find_slot(f):
    """Byte offset of the slot in an ISO 9660 image (file or raw disk), or
    None. The image must start at offset 0 (true for .iso files and for
    sticks the ISO was written to directly)."""
    try:
        pvd = _read(f, 16 * SECTOR, SECTOR)
    except (OSError, SlotError):
        return None
    if pvd[0] != 1 or pvd[1:6] != b"CD001":
        return None
    root = pvd[156:190]
    root_lba = struct.unpack_from("<I", root, 2)[0]
    root_size = struct.unpack_from("<I", root, 10)[0]
    # Names in the primary volume descriptor depend on the tool and its
    # options (LABDOO_R vs LABDOO_RTK), so identify the slot by size and
    # header, searching two directory levels, expected names first.
    want = [_norm(p.encode()) for p in SLOT_PARTS[:-1]]

    def files_in(lba, size, depth, level=0):
        entries = list(_dir_entries(f, lba, size))
        for name, flba, fsize, is_dir in entries:
            if not is_dir and fsize == SLOT_SIZE:
                yield flba
        if depth:
            dirs = [e for e in entries if e[3]]
            exp = want[level] if level < len(want) else ""
            dirs.sort(key=lambda d: not exp.startswith(d[0]))
            for _, dlba, dsize, _ in dirs:
                yield from files_in(dlba, dsize, depth - 1, level + 1)

    try:
        for flba in files_in(root_lba, root_size, 2):
            off = flba * SECTOR
            # whole sectors only: raw Windows devices refuse unaligned reads
            if _read(f, off, SECTOR).startswith(HEADER):
                return off
    except (OSError, SlotError, struct.error, IndexError):
        return None
    return None


def read_slot_at(f, offset):
    return parse_slot(_read(f, offset, SLOT_SIZE))


def write_slot_at(f, offset, ini_text):
    data = make_slot(ini_text)
    f.seek(offset)
    f.write(data)
    f.flush()
    try:
        os.fsync(f.fileno())
    except OSError:
        pass
    f.seek(offset)
    if f.read(SLOT_SIZE) != data:
        raise SlotError("verification after write failed")


def main(argv=None):
    """Helper for the ISO build: write an empty or filled slot file.

    python -m labdoo_rtk.common.configslot OUTPUT [INI]
    """
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        print(main.__doc__)
        return 2
    text = ""
    if len(argv) > 1:
        with open(argv[1], encoding="utf-8") as f:
            text = f.read()
    with open(argv[0], "wb") as f:
        f.write(make_slot(text))
    return 0


if __name__ == "__main__":
    sys.exit(main())
