"""Made-up laptops for the screenshots in docs/ (no real devices or people)."""

import copy
import os
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(REPO, "src"), os.path.join(REPO, "tests")]

from PySide6.QtWidgets import QApplication  # noqa: E402

from labdoo_rtk.common import jobs as J  # noqa: E402
from labdoo_rtk.server import gui, i18n  # noqa: E402
from labdoo_rtk.server import main as smain  # noqa: E402
from labdoo_rtk.server.db import Database  # noqa: E402
from labdoo_rtk.server.icon import app_icon  # noqa: E402
from sample_report import SAMPLE  # noqa: E402


def build():
    """(app, db, backend, cfg) with six laptops in different states."""
    app = QApplication([])
    smain.set_accent(app)
    app.setWindowIcon(app_icon())
    i18n.set_language("en")
    d = tempfile.mkdtemp()
    db = Database(os.path.join(d, "d.sqlite3"))

    def laptop(
        serial,
        vendor,
        product,
        version,
        model,
        cpu,
        ghz,
        cores,
        ram,
        disk,
        mah,
        design,
        health,
        ip,
        stage="done",
        **extra,
    ):
        r = copy.deepcopy(SAMPLE)
        r["serial"] = serial
        r["system"].update(vendor=vendor, product_name=product, product_version=version, model=model)
        r["cpu"].update(model=cpu, max_ghz=ghz, cores=cores, threads=cores * 2)
        r["memory"]["installed_mb"] = ram
        r["memory"]["modules"] = [{"size_mb": ram, "type": "DDR4", "speed": "2133 MT/s", "slot": "ChannelA-DIMM0"}]
        r["storage"]["disks"][0].update(
            size=f"{disk} GB", size_bytes=disk * 10**9, model="SSD", serial="S3" + serial[-8:]
        )
        r["storage"]["internal_total"] = f"{disk} GB"
        r["storage"]["internal_total_bytes"] = disk * 10**9
        b = r["battery"]["batteries"][0]
        b.update(
            full_mah=mah,
            design_mah=design,
            health_percent=health,
            full_wh=round(mah * 11.4 / 1000, 1),
            runtime_estimate_h=round(mah * 11.4 / 1000 / 10, 1),
        )
        r["client_version"] = "0.8.0"
        r.update(extra)
        db.touch(serial, "labtix", ip)
        db.update_report(serial, r, replace=True)
        db.set_stage(serial, stage, "")
        return r

    i5 = "Intel(R) Core(TM) i5-6300U CPU @ 2.40GHz"
    laptop(
        "PF0KX3LM",
        "LENOVO",
        "20HD0001GE",
        "ThinkPad T470",
        "ThinkPad T470 (20HD0001GE)",
        "Intel(R) Core(TM) i5-7300U CPU @ 2.60GHz",
        3.5,
        2,
        8192,
        256,
        3720,
        4080,
        91.2,
        "192.168.0.121",
        shred={
            "ok": True,
            "finished_at": "2026-12-02 10:41:55",
            "method": "3x random data",
            "disks": [{"disk": "nvme0n1", "ok": True, "method": "overwrite 3x random"}],
        },
    )
    laptop(
        "5CG7231ZQX",
        "HP",
        "HP EliteBook 840 G3",
        None,
        "HP EliteBook 840 G3",
        i5,
        3.0,
        2,
        8192,
        256,
        2950,
        3720,
        79.3,
        "192.168.0.122",
        stage="shredding",
    )
    laptop(
        "CN0X7K2D",
        "Dell Inc.",
        "Latitude E7470",
        None,
        "Dell Latitude E7470",
        i5,
        3.0,
        2,
        8192,
        128,
        410,
        3600,
        11.4,
        "192.168.0.123",
    )
    laptop(
        "NXMV9EV0075",
        "Acer",
        "Aspire E5-573G",
        "V1.25",
        "Acer Aspire E5-573G",
        "Intel(R) Core(TM) i5-5200U CPU @ 2.20GHz",
        2.7,
        2,
        8192,
        500,
        2100,
        2500,
        84.0,
        "192.168.0.124",
        stage="collecting",
    )
    laptop(
        "54321087C",
        "Sony Corporation",
        "SVF1521A1EW",
        "C60AWRS3",
        "Sony VAIO SVF1521A1EW",
        "Intel(R) Core(TM) i3-3227U CPU @ 1.90GHz",
        1.9,
        2,
        4096,
        500,
        2300,
        2500,
        92.0,
        "192.168.0.125",
        shred={
            "ok": True,
            "finished_at": "2026-12-02 11:40:12",
            "method": "3x random data",
            "disks": [{"disk": "sda", "ok": True, "method": "overwrite 3x random"}],
        },
    )
    laptop(
        "R9N0BX123456",
        "FUJITSU",
        "LIFEBOOK E746",
        None,
        "Fujitsu LIFEBOOK E746",
        "Intel(R) Core(TM) i5-6200U CPU @ 2.30GHz",
        2.8,
        2,
        8192,
        256,
        4100,
        4400,
        93.1,
        "192.168.0.126",
    )
    db.set_stage("NXMV9EV0075", "collecting", "drives and SMART")

    class B:
        progress = {"5CG7231ZQX": 0.37}
        eta = {"5CG7231ZQX": 3960}
        stages = {"5CG7231ZQX": "shredding", "NXMV9EV0075": "collecting"}

        def online(self):
            return {"PF0KX3LM", "5CG7231ZQX", "CN0X7K2D", "NXMV9EV0075", "R9N0BX123456"}

        def is_online(self, s):
            return s in self.online()

        # what runs on the laptops: a wipe and the tests
        jobs = {
            "5CG7231ZQX": [{"id": "1", "kind": J.WIPE, "state": J.RUNNING}],
            "NXMV9EV0075": [{"id": "auto:1", "kind": J.TESTS, "state": J.RUNNING}],
        }

        def running_jobs(self, s):
            return list(self.jobs.get(s, []))

        def doing(self, s, kind):
            return any(j["kind"] == kind for j in self.running_jobs(s))

    class C:
        token_generated = False
        port = 47810
        path = os.path.join(d, "x.ini")
        db_path = ""
        token = "kX3mQ9vR2tL8wZ5nH7pA4cY6"
        language = ""
        content_dir = os.path.join(d, "content")
        content_port = 47812
        fragment_mb = 1024

    gui.local_ipv4_addresses = lambda: ["192.168.0.35"]
    return app, db, B(), C()
