"""Screenshots for docs/MANUAL.md, with made-up laptops.

cd docs && QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 python manual_screenshots.py manual
"""

import os
import sys
import time

from mock_server import build, gui
from PySide6.QtCore import QCoreApplication, QEvent

from labdoo_rtk.server import details, markers, usbdialog

OUT = sys.argv[1] if len(sys.argv) > 1 else "manual"
os.makedirs(OUT, exist_ok=True)
app, db, backend, cfg = build()
gui.flash.usb_disks = lambda: [gui.flash.Disk(r"\\.\PhysicalDrive2", 2, "SanDisk Ultra USB 3.0", 32_000_000_000)]
CURRENT = "[server]\nhost = 192.168.0.35\nport = 47810\ntoken = x\n[wifi]\nssid = Labdoo-Hub\npsk = x\n"
usbdialog.stick.discover = lambda extra=(), disks=None: [
    usbdialog.stick.Target("raw-disk", r"\\.\PhysicalDrive2", "disk 2: SanDisk Ultra USB 3.0, 32.0 GB", current=CURRENT)
]
usbdialog.local_ipv4_addresses = lambda: ["192.168.0.35"]
gui.server_config.save_client_defaults = lambda c, v: None
gui.server_config.load_client_defaults = lambda c: {
    "ssid": "Labdoo-Hub",
    "psk": "a-wifi-password",
    "host": "192.168.0.35",
}


def save(widget, name):
    widget.show()
    app.processEvents()
    widget.grab().save(os.path.join(OUT, name))
    print("saved", name)


def settle():
    # remove the replaced detail rows, as the running app's event loop does
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def select(w, serial):
    for row in range(w.proxy.rowCount()):
        if w.model.serial_at(w.proxy.mapToSource(w.proxy.index(row, 0)).row()) == serial:
            w.table.selectRow(row)
    settle()


def expand(w, key):
    for er in w.detail.findChildren(details.ExpandableRow):
        if er.key == key and er.isVisibleTo(w):
            er.toggle()
    app.processEvents()


# a finished command with output on the ThinkPad
db.add_command("a1", "PF0KX3LM", "exec", {"cmd": "lsusb; uptime"})
db.append_output(
    "a1",
    "Bus 001 Device 003: ID 8087:0a2b Intel Corp. Bluetooth wireless interface\n"
    "Bus 001 Device 002: ID 5986:0706 Acer, Inc Integrated Camera\n"
    " 10:12:31 up 14 min,  1 user,  load average: 0.08, 0.31, 0.27\n",
)
db.finish_command("a1", 0, None)

# introduction
save(gui.IntroDialog(None, lambda: None, lambda: None), "intro.png")

# markers on two laptops
db.seed_markers(markers.example_markers())
pickup, adapter, battery = (m["id"] for m in db.markers())
db.set_device_markers("PF0KX3LM", [pickup, adapter])
db.set_device_markers("CN0X7K2D", [battery])

w = gui.MainWindow(cfg, db, backend, gui.Bridge())
w.resize(1440, 800)
w.show()

# markers: dots in the list, the field in the details
select(w, "PF0KX3LM")
save(w, "markers.png")

# tests of a laptop with a failed battery
select(w, "CN0X7K2D")
w.detail.tabs.setCurrentIndex(1)
expand(w, "test:battery")
w.detail.resize(720, 760)
save(w.detail, "tests.png")
w.detail.tabs.setCurrentIndex(0)

# a laptop being wiped: progress, time left, Stop wipe
select(w, "5CG7231ZQX")
save(w, "wiping.png")

# command log
select(w, "PF0KX3LM")
save(w.detail, "command-log.png")

# wipe dialog
dlg = gui.ShredDialog(
    w,
    [
        ("PF0KX3LM", "ThinkPad T470 (20HD0001GE)", ["nvme0n1: 256 GB NVMe SSD SAMSUNG MZVLW256HEHP"]),
        ("CN0X7K2D", "Dell Latitude E7470", ["sda: 128 GB SSD SanDisk X400"]),
    ],
    ssd=True,
)
save(dlg, "wipe-dialog.png")

# run command
cd = gui.CommandDialog(w, 2)
cd.cmd.setText("lsusb; uptime")
save(cd, "command.png")

# USB dialog for another server
ud = usbdialog.UsbDialog(w, cfg)
ud.manual_server.setChecked(True)
ud.refresh_all()
ud.resize(760, ud.sizeHint().height())
app.processEvents()
time.sleep(0.1)
save(ud, "usb-other-server.png")

# educational content: made-up downloads, no FTP server
from labdoo_rtk.server import contentgui  # noqa: E402

GB = 10**9
IMG = "24_04_LTS_GENERIC_BASIC_MATE"
images = [
    {
        "kind": "image",
        "name": IMG,
        "state": "complete",
        "size": int(9.8 * GB),
        "remote": True,
        "description": gui.content_store.image_description(IMG),
    }
]
lists = [
    {
        "kind": "list",
        "name": n,
        "state": st,
        "size": int(sz * GB),
        "remote": True,
        "languages": langs,
        "min_gb": gb,
        "missing": [],
        "description": desc,
    }
    for n, st, sz, langs, gb, desc in (
        (
            "EN_250",
            "complete",
            41.2,
            "English",
            250,
            "English: 9 learning collections (African Storybook, CK-12, OpenStax, ...); "
            "3 Kiwix libraries (Wikipedia for Schools, Simple Wiktionary, PhET)",
        ),
        (
            "EN_DE_250",
            "update",
            63.5,
            "English, German",
            250,
            "English: 9 learning collections; 3 Kiwix libraries\n"
            "German: 4 learning collections (Klexikon, ...); 2 Kiwix libraries",
        ),
        ("ES_500", "missing", 112.0, "Spanish", 500, "Spanish: 7 learning collections; 4 Kiwix libraries"),
        ("FR_250", "missing", 38.7, "French", 250, "French: 6 learning collections; 2 Kiwix libraries"),
    )
]
store = w.store
store.overview = lambda: (images, lists)
store.catalog = {}
cm = contentgui.ContentManagerDialog(w, store, cfg)
cm.tree.topLevelItem(4).setSelected(True)
cm.location.setText("/home/volunteer/Labdoo content  (412.3 GB free)")
cm.resize(900, 560)
save(cm, "content-manager.png")

plan_image = {
    "name": IMG,
    "path": f"GENERIC_images/{IMG}",
    "meta": [],
    "data_bytes": 22 * GB,
    "parts": [
        {"part": "sda1", "fs": "vfat", "slices": [{"name": "sda1.vfat-ptcl-img.gz.aa", "size": 6_000_000}]},
        {
            "part": "sda2",
            "fs": "ext4",
            "slices": [
                {"name": "sda2.ext4-ptcl-img.gz.aa", "size": 4096 * 10**6},
                {"name": "sda2.ext4-ptcl-img.gz.ab", "size": 5_700_000_000},
            ],
        },
    ],
}
plan_list = {
    "list": "EN_250",
    "missing": [],
    "langs": [
        {
            "lang": "EN",
            "homepages": "",
            "items": [
                {"kind": "wiki", "lang": "EN", "name": "en-books.tar.gz", "path": "x", "size": int(30 * GB)},
                {"kind": "kiwix", "lang": "EN", "name": "wikipedia.zim", "path": "y", "size": int(11.2 * GB)},
            ],
        }
    ],
}
store.local_images = lambda: [
    {
        "name": IMG,
        "path": plan_image["path"],
        "size": int(9.8 * GB),
        "plan": {"boot": {"uefi": True, "bios": False, "table": "gpt"}},
        "parts": {},
        "manual": False,
        "problem": None,
    }
]
store.local_lists = lambda: [
    {
        "name": "EN_250",
        "parsed": {"langs": [], "info": ""},
        "langs": plan_list["langs"],
        "missing": [],
        "size": int(41.2 * GB),
        "complete": True,
        "manual": False,
    }
]
store.plan = lambda image=None, lst=None: {
    "image": plan_image if image else None,
    "content": plan_list if lst else None,
}
probe = {
    "link": {"kind": "wifi", "band": "5", "bitrate_mbit": 300},
    "ram_free": 3 * 1024**3,
    "uefi": True,
    "disks": [
        {
            "name": "nvme0n1",
            "size": "256 GB",
            "size_bytes": 256 * GB,
            "type": "NVMe SSD",
            "model": "SAMSUNG MZVLW256HEHP",
        }
    ],
}
contentgui.estimate.server_link = lambda ip: {"kind": "ethernet", "speed_mbit": 1000}
dev = db.get("PF0KX3LM")
idlg = contentgui.InstallDialog(
    w,
    store,
    cfg,
    [
        {
            "serial": "PF0KX3LM",
            "model": "ThinkPad T470 (20HD0001GE)",
            "labdoo_id": "000067212",
            "ip": "192.168.0.121",
            "report": dev["report"],
            "installed": None,
        }
    ],
    lambda s, media, cb, disk=None: cb(probe, None),
    lambda: None,
)
for _ in range(20):
    app.processEvents()
    time.sleep(0.02)
idlg.lst.setCurrentIndex(1)
idlg.erase.setChecked(True)
save(idlg, "install-dialog.png")

# a laptop being installed: step, fragments, rate, time left
db.set_stage("R9N0BX123456", "installing", "writing sda2")
backend.stages["R9N0BX123456"] = "installing"
backend.progress["R9N0BX123456"] = 0.42
backend.eta["R9N0BX123456"] = 1500
backend.install = {
    "R9N0BX123456": {
        "step": "writing sda2",
        "item": "sda2.ext4-ptcl-img.gz.ab",
        "fragment": 9,
        "fragments": 52,
        "fragments_left": 44,
        "bytes_done": int(21.7 * GB),
        "bytes_total": int(51.6 * GB),
        "rate": 11.6e6,
    }
}
w.reload()
select(w, "R9N0BX123456")
save(w, "installing.png")
