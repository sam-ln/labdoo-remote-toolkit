"""Screenshot of the server window with made-up laptops for the README.

    QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1.5 python docs/server_screenshot.py docs/server.png
"""
import copy, os, sys, tempfile
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, "src"), os.path.join(REPO, "tests")]
from PySide6.QtWidgets import QApplication
from labdoo_rtk.server import gui, main as smain, i18n
from labdoo_rtk.server.db import Database
from labdoo_rtk.server.icon import app_icon
from sample_report import SAMPLE

app = QApplication([]); smain.set_accent(app); app.setWindowIcon(app_icon()); i18n.set_language("en")
d = tempfile.mkdtemp(); db = Database(os.path.join(d, "d.sqlite3"))

def laptop(serial, vendor, product, version, model, cpu, ghz, cores, ram, disk, mah, design, health, ip, stage="done", **extra):
    r = copy.deepcopy(SAMPLE)
    r["serial"] = serial
    r["system"].update(vendor=vendor, product_name=product, product_version=version, model=model)
    r["cpu"].update(model=cpu, max_ghz=ghz, cores=cores, threads=cores * 2)
    r["memory"]["installed_mb"] = ram
    r["memory"]["modules"] = [{"size_mb": ram, "type": "DDR4", "speed": "2133 MT/s", "slot": "ChannelA-DIMM0"}]
    r["storage"]["disks"][0].update(size=f"{disk} GB", size_bytes=disk * 10**9, model="SSD", serial="S3" + serial[-8:])
    r["storage"]["internal_total"] = f"{disk} GB"; r["storage"]["internal_total_bytes"] = disk * 10**9
    b = r["battery"]["batteries"][0]
    b.update(full_mah=mah, design_mah=design, health_percent=health, full_wh=round(mah * 11.4 / 1000, 1), runtime_estimate_h=round(mah * 11.4 / 1000 / 10, 1))
    r["client_version"] = "0.8.0"
    r.update(extra)
    db.touch(serial, "labtix", ip)
    db.update_report(serial, r, replace=True)
    db.set_stage(serial, stage, "")
    return r

i5 = "Intel(R) Core(TM) i5-6300U CPU @ 2.40GHz"
laptop("PF0KX3LM", "LENOVO", "20HD0001GE", "ThinkPad T470", "ThinkPad T470 (20HD0001GE)", "Intel(R) Core(TM) i5-7300U CPU @ 2.60GHz", 3.5, 2, 8192, 256, 3720, 4080, 91.2, "192.168.0.121",
       shred={"ok": True, "finished_at": "2026-12-02 10:41:55", "method": "2x random data", "disks": [{"disk": "nvme0n1", "ok": True, "method": "overwrite 2x random"}]})
laptop("5CG7231ZQX", "HP", "HP EliteBook 840 G3", None, "HP EliteBook 840 G3", i5, 3.0, 2, 8192, 256, 2950, 3720, 79.3, "192.168.0.122", stage="shredding")
r = laptop("CN0X7K2D", "Dell Inc.", "Latitude E7470", None, "Dell Latitude E7470", i5, 3.0, 2, 8192, 128, 410, 3600, 11.4, "192.168.0.123")
laptop("NXMV9EV0075", "Acer", "Aspire E5-573G", "V1.25", "Acer Aspire E5-573G", "Intel(R) Core(TM) i5-5200U CPU @ 2.20GHz", 2.7, 2, 8192, 500, 2100, 2500, 84.0, "192.168.0.124",
       stage="collecting")
laptop("54321087C", "Sony Corporation", "SVF1521A1EW", "C60AWRS3", "Sony VAIO SVF1521A1EW", "Intel(R) Core(TM) i3-3227U CPU @ 1.90GHz", 1.9, 2, 4096, 500, 2300, 2500, 92.0, "192.168.0.125",
       shred={"ok": True, "finished_at": "2026-12-02 11:40:12", "method": "2x random data", "disks": [{"disk": "sda", "ok": True, "method": "overwrite 2x random"}]})
laptop("R9N0BX123456", "FUJITSU", "LIFEBOOK E746", None, "Fujitsu LIFEBOOK E746", "Intel(R) Core(TM) i5-6200U CPU @ 2.30GHz", 2.8, 2, 8192, 256, 4100, 4400, 93.1, "192.168.0.126")
db.set_stage("NXMV9EV0075", "collecting", "drives and SMART")

class B:
    progress = {"5CG7231ZQX": 0.37}; eta = {"5CG7231ZQX": 3960}
    stages = {"5CG7231ZQX": "shredding", "NXMV9EV0075": "collecting"}
    def online(self): return {"PF0KX3LM", "5CG7231ZQX", "CN0X7K2D", "NXMV9EV0075", "R9N0BX123456"}
    def is_online(self, s): return s in self.online()

class C:
    token_generated = False; port = 47810; path = os.path.join(d, "x.ini"); db_path = ""; token = "t"; language = ""

gui.local_ipv4_addresses = lambda: ["192.168.0.35"]
w = gui.MainWindow(C(), db, B(), gui.Bridge()); w.resize(1440, 800); w.show()
for row in range(w.proxy.rowCount()):
    if w.model.serial_at(w.proxy.mapToSource(w.proxy.index(row, 0)).row()) == "PF0KX3LM":
        w.table.selectRow(row)
app.processEvents()
for er in w.detail.findChildren(gui.ExpandableRow):
    if er.key == "info:Hardware:Battery":
        er.toggle()
app.processEvents()
w.grab().save(sys.argv[1])
