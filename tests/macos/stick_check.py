"""macOS check of flashing a stick and writing the client config.

Run with sudo on a Mac (CI). Builds a small ISO with an empty config slot,
attaches a blank disk image as a stand-in for the stick, writes the ISO to
it like the server's "Flash" step, finds it through the volume macOS
mounts, writes the config, and ejects it.

    sudo python tests/macos/stick_check.py
"""

import os
import plistlib
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

from labdoo_rtk.common import configslot  # noqa: E402
from labdoo_rtk.server import clientconfig, flash, stick  # noqa: E402


def sh(*cmd):
    print("$", " ".join(cmd))
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def main():
    assert os.geteuid() == 0, "run with sudo"
    work = tempfile.mkdtemp()
    tree = os.path.join(work, "tree")
    os.makedirs(os.path.join(tree, *configslot.SLOT_PARTS[:-1]))
    with open(os.path.join(tree, *configslot.SLOT_PARTS), "wb") as f:
        f.write(configslot.make_slot())
    with open(os.path.join(tree, "README.txt"), "w") as f:
        f.write("test\n")
    iso = os.path.join(work, "test.iso")
    sh("hdiutil", "makehybrid", "-iso", "-joliet", "-default-volume-name", "LABTIXTEST", "-o", iso, tree)
    with open(iso, "rb") as f:
        assert configslot.find_slot(f) is not None, "test ISO has no slot"

    img = os.path.join(work, "stick.img")
    with open(img, "wb") as f:
        f.truncate(64 * 1024 * 1024)
    out = sh("hdiutil", "attach", "-imagekey", "diskimage-class=CRawDiskImage", "-nomount", "-plist", img)
    dev = [e["dev-entry"] for e in plistlib.loads(out.encode())["system-entities"]][0]
    raw = dev.replace("/dev/", "/dev/r")
    print("stand-in stick:", dev)
    disk = flash.Disk(raw, -1, "test stick", 64 * 1024 * 1024)

    flash.write_image(iso, disk, lambda p, f: None)
    print("written and verified")

    # the server finds a flashed stick through the ISO volume macOS mounts
    stick._usb_disks = lambda: [(raw, disk.describe())]
    t = None
    for _ in range(15):
        t = next((x for x in stick.discover() if x.path == raw), None)
        if t:
            break
        sh("diskutil", "mountDisk", dev)
        time.sleep(2)
    print(sh("diskutil", "list", dev))
    assert t is not None, "flashed stick not found"
    print("found:", t.describe())

    ini = clientconfig.render("192.168.1.10", 47810, "mac-token", "Labdoo WLAN", "p%ss#w0rd", 60)
    stick.write(t, ini)
    with open(raw, "rb", buffering=0) as f:
        off = configslot.find_slot(f)
        assert configslot.read_slot_at(f, off) == ini
    print("config written:", stick.discover()[0].describe() if stick.discover() else "(volume not mounted again)")

    # authopen passes a descriptor back (as root it does not ask)
    result = {}

    def try_authopen():
        try:
            fd = flash._authopen(raw, os.O_RDONLY)
            with os.fdopen(fd, "rb", buffering=0) as f:
                result["slot"] = configslot.find_slot(f)
        except Exception as exc:
            result["error"] = exc

    th = threading.Thread(target=try_authopen, daemon=True)
    th.start()
    th.join(60)
    print("authopen:", result or "no answer in 60 s")
    assert result.get("slot") == off, result

    flash.eject(disk)
    print("ejected")
    return 0


if __name__ == "__main__":
    sys.exit(main())
