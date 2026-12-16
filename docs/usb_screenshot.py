"""Screenshot of the Prepare USB Boot Device dialog with a made-up stick for the README.

QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 python docs/usb_screenshot.py docs/usb.png
"""

import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
from PySide6.QtWidgets import QApplication

from labdoo_rtk.server import config as server_config
from labdoo_rtk.server import flash, gui, i18n, stick, usbdialog
from labdoo_rtk.server import main as smain

app = QApplication([])
smain.set_accent(app)
i18n.set_language("en")
d = tempfile.mkdtemp()
flash.usb_disks = lambda: [flash.Disk(r"\\.\PhysicalDrive2", 2, "SanDisk Ultra USB 3.0", 32_000_000_000)]
current = "[server]\nhost = 192.168.0.35\nport = 47810\ntoken = x\n[wifi]\nssid = Labdoo-Hub\npsk = secret\n"
stick.discover = lambda extra=None: [
    stick.Target("raw-disk", r"\\.\PhysicalDrive2", "disk 2: SanDisk Ultra USB 3.0, 32.0 GB", current=current)
]
stick.is_admin = lambda: True
gui.local_ipv4_addresses = lambda: ["192.168.0.35"]
server_config.load_client_defaults = lambda cfg: {
    "ssid": "Labdoo-Hub",
    "psk": "a-wifi-password",
    "host": "192.168.0.35",
}
server_config.save_client_defaults = lambda cfg, v: None


class C:
    port = 47810
    token = "x"
    path = os.path.join(d, "x.ini")


dlg = usbdialog.UsbDialog(None, C())
dlg.show()
app.processEvents()
dlg.refresh_all()
app.processEvents()
dlg._message("Written to disk 2: SanDisk Ultra USB 3.0, 32.0 GB. Eject the stick and boot the laptops from it.")
dlg.resize(760, 600)
app.processEvents()
dlg.grab().save(sys.argv[1])
