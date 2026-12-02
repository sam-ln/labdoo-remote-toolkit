"""Windows check of flashing a stick and writing the client config.

Run as administrator with the number of a scratch disk (e.g. an attached
VHD) and a Labtix ISO. THE DISK IS OVERWRITTEN. Covers the server's
"Flash image" step (direct write and Ventoy, which is downloaded) and the
"Configure client" step on both.

    python tests/windows/raw_stick_check.py DISK_NUMBER path\\to\\labtix.iso
"""

import hashlib
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from labdoo_rtk.common import configslot  # noqa: E402
from labdoo_rtk.server import clientconfig, flash, stick  # noqa: E402

CHUNK = 4 * 1024 * 1024


def ps(cmd):
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout


def main():
    disk_no, iso = int(sys.argv[1]), sys.argv[2]
    dev = rf"\\.\PhysicalDrive{disk_no}"
    size = os.path.getsize(iso)
    assert stick.is_admin(), "must run as administrator"

    disk = flash.Disk(dev, disk_no, "scratch disk", int(ps(f"(Get-Disk -Number {disk_no}).Size").strip()))
    print(f"flashing {iso} ({size} bytes) to {disk.describe()}")
    last = {}

    def progress(phase, f):
        if f is not None and f - last.get(phase, -1) >= 0.25:
            last[phase] = f
            print(f"  {phase} {f * 100:.0f}%")

    flash.write_image(iso, disk, progress)
    ps("Update-HostStorageCache")
    time.sleep(5)
    print("partitions/volumes Windows sees now:")
    print(ps(f"Get-Partition -DiskNumber {disk_no} | Format-Table -AutoSize | Out-String -Width 200"))
    print(ps("Get-Volume | Format-Table -AutoSize | Out-String -Width 200"))

    t = stick.probe_iso(dev, kind="raw-disk", label=f"disk {disk_no}", raw=True)
    assert t is not None, "slot not found on raw disk"
    assert t.usable, t.error
    print("found:", t.describe(), "offset", t.offset)

    ini = clientconfig.render("192.168.1.10", 47810, "win-token-789", "Labdoo WLAN", "p%ss#w0rd", 60)
    stick.write(t, ini)
    t2 = stick.probe_iso(dev, kind="raw-disk", label=f"disk {disk_no}", raw=True)
    print("after write:", t2.describe())
    assert t2.current == ini

    # Everything except the slot must still match the ISO
    expected = hashlib.sha256()
    actual = hashlib.sha256()
    slot = configslot.make_slot(ini)
    with open(iso, "rb") as src, open(dev, "rb", buffering=0) as d:
        pos = 0
        while pos < size:
            n = min(CHUNK, size - pos)
            a = src.read(n)
            b = d.read((n + 511) // 512 * 512)[:n]
            lo, hi = max(t.offset, pos), min(t.offset + len(slot), pos + n)
            if lo < hi:
                a = a[: lo - pos] + slot[lo - t.offset : hi - t.offset] + a[hi - pos :]
            expected.update(a)
            actual.update(b)
            pos += n
    assert expected.digest() == actual.digest(), "disk content differs outside the slot"
    print("disk matches ISO except the config slot")

    # The ISO file itself (Ventoy case)
    copy = os.path.join(os.environ.get("RUNNER_TEMP", "."), "copy.iso")
    with open(iso, "rb") as s, open(copy, "wb") as d:
        while True:
            buf = s.read(CHUNK)
            if not buf:
                break
            d.write(buf)
    f = stick.probe_iso(copy)
    stick.write(f, ini)
    assert stick.probe_iso(copy).current == ini
    print("ISO file:", stick.probe_iso(copy).describe())

    print("USB disk listing runs:", stick._usb_disks(), flash.usb_disks())

    # Ventoy on the same disk
    tool = flash.ventoy_cached() or flash.fetch_ventoy()
    print("Ventoy tool:", tool)
    on_stick = flash.ventoy_flash(tool, iso, disk, progress, usb_check=False)
    print("ISO copied to", on_stick)
    v = stick.probe_iso(on_stick)
    assert v is not None and v.usable, "ISO on the Ventoy partition not usable"
    stick.write(v, ini)
    assert stick.probe_iso(on_stick).current == ini
    found = [t.path for t in stick.discover()]
    print("discover():", found)
    assert any(os.path.normcase(p) == os.path.normcase(on_stick) for p in found), "Ventoy ISO not discovered"

    # Ventoy is recognised; adding the image again keeps the other files
    assert flash.has_ventoy(disk), "Ventoy not detected"
    disk.ventoy = True
    root, cleanup = flash.ventoy_mount(disk)
    with open(os.path.join(root, "other.iso"), "wb") as f:
        f.write(b"keep me")
    cleanup()
    flash.ventoy_flash(None, iso, disk, progress, install=False)
    root, cleanup = flash.ventoy_mount(disk)
    assert open(os.path.join(root, "other.iso"), "rb").read() == b"keep me", "other ISO lost"
    cleanup()
    print("Ventoy add-only OK")
    try:
        flash.eject(disk)
        print("eject: ok")
    except flash.FlashError as exc:  # a virtual disk may refuse; real sticks are tested by hand
        print("eject:", exc)
    print("OK")


if __name__ == "__main__":
    main()
