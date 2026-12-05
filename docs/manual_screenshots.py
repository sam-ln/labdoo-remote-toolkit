"""Screenshots for docs/MANUAL.md, with made-up laptops.

    cd docs && QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 python manual_screenshots.py manual
"""
import os
import sys
import time

from PySide6.QtCore import QCoreApplication, QEvent

from mock_server import build, gui

OUT = sys.argv[1] if len(sys.argv) > 1 else "manual"
os.makedirs(OUT, exist_ok=True)
app, db, backend, cfg = build()
gui.flash.usb_disks = lambda: [gui.flash.Disk(r"\\.\PhysicalDrive2", 2, "SanDisk Ultra USB 3.0", 32_000_000_000)]
CURRENT = "[server]\nhost = 192.168.0.35\nport = 47810\ntoken = x\n[wifi]\nssid = Labdoo-Hub\npsk = x\n"
gui.stick.discover = lambda extra=None: [
    gui.stick.Target("raw-disk", r"\\.\PhysicalDrive2", "disk 2: SanDisk Ultra USB 3.0, 32.0 GB", current=CURRENT)
]
gui.server_config.load_client_defaults = lambda c: {"ssid": "Labdoo-Hub", "psk": "a-wifi-password", "host": "192.168.0.35"}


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
    for er in w.detail.findChildren(gui.ExpandableRow):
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
db.seed_markers(gui.example_markers())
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

# USB dialog with Advanced open
ud = gui.UsbDialog(w, cfg)
ud.adv_toggle.setChecked(True)
ud.refresh_all()
ud.resize(760, 760)
app.processEvents()
time.sleep(0.1)
save(ud, "usb-advanced.png")
