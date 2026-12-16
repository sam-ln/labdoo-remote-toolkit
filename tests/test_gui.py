"""Smoke test of the server window, rendered offscreen."""

import copy
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from fakes import LaptopJobs, connect
from sample_report import SAMPLE

from labdoo_rtk.server import details, devicelist, gui, labdoodialogs, markers, pickers, usbdialog, widgets
from labdoo_rtk.server.db import Database


class FakeBackend(LaptopJobs):
    def __init__(self):
        self.progress = {"WIPING": 0.42}
        self.stages = {"WIPING": "shredding", "PF0ABCDE": "done"}
        self.start_job("WIPING", "wipe")
        self.sent = []

    def online(self):
        return {"WIPING", "PF0ABCDE"}

    def is_online(self, s):
        return s in self.online()

    def send_command(self, serial, action, command_id=None, **params):
        self.sent.append((serial, action, params))
        return command_id or "id"


class Cfg:
    token_generated = False
    port = 47810
    path = "x.ini"
    db_path = ""
    token = "t"


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def no_labdoo_network(monkeypatch):
    """GUI tests never reach labdoo.org (a window with Labdoo data on loads it at start)."""
    import urllib.error

    from labdoo_rtk.server import labdoo

    def offline(*a, **k):
        raise urllib.error.URLError("no network in tests")

    monkeypatch.setattr(labdoo.urllib.request, "urlopen", offline)


def test_main_window(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("PF0ABCDE", "h", "10.0.0.5")
    db.update_report("PF0ABCDE", copy.deepcopy(SAMPLE))
    db.set_stage("PF0ABCDE", "done", "")
    db.touch("WIPING")
    db.update_report("WIPING", copy.deepcopy(SAMPLE))
    db.set_stage("WIPING", "shredding", "nvme0n1 42%")
    backend = FakeBackend()
    w = gui.MainWindow(Cfg(), db, backend, gui.Bridge())
    connect(w)
    w.show()
    assert w.model.rowCount() == 2
    statuses = {r["serial"]: r for r in w.model.rows}
    assert statuses["WIPING"]["shredding"] and statuses["WIPING"]["progress"] == 0.42
    assert statuses["PF0ABCDE"]["status"] == "5/5 passed"

    for row in range(2):
        w.table.selectRow(row)
        app.processEvents()
        assert w.current is not None
        w.grab()
    w.show_detail("WIPING")
    assert w.detail.wipe_box.isVisible()
    w.show_detail("PF0ABCDE")
    assert not w.detail.wipe_box.isVisible()

    rows = w.detail.findChildren(details.ExpandableRow)
    cpu = next(r for r in rows if r.key == "info:Hardware:CPU")
    assert not cpu.box.isVisibleTo(cpu)
    cpu.toggle()
    assert cpu.box.isVisibleTo(cpu) and "info:Hardware:CPU" in w.detail.expanded
    # a rebuild keeps the row expanded
    w.detail.signature = None
    w.show_detail("PF0ABCDE")
    cpu = next(
        r for r in w.detail.findChildren(details.ExpandableRow) if r.key == "info:Hardware:CPU" and r.isVisibleTo(w)
    )
    assert cpu.box.isVisibleTo(cpu)
    assert any(r.key == "test:drives" for r in w.detail.findChildren(details.ExpandableRow))

    # "Stop wipe" replaces "Wipe drives…" while the selected laptop wipes
    def select(serial):
        for row in range(w.proxy.rowCount()):
            if w.model.serial_at(w.proxy.mapToSource(w.proxy.index(row, 0)).row()) == serial:
                w.table.selectRow(row)
        app.processEvents()

    select("WIPING")
    # Wipe stays: it adds a task that runs after the current wipe; the wipe
    # is no task of the list here, so there is nothing to pause
    assert w.btn_shred.isVisibleTo(w) and not w.btn_pause.isVisibleTo(w)
    select("PF0ABCDE")
    assert w.btn_shred.isVisibleTo(w) and not w.btn_cancel_task.isVisibleTo(w)

    # the Wiped column: spinner and percentage while wiping, no wipe in the status
    statuses = {r["serial"]: r for r in w.model.rows}
    assert statuses["WIPING"]["status"].startswith("Wiping - ") and "%" not in statuses["WIPING"]["status"]
    assert statuses["PF0ABCDE"]["wiped"] is None
    w._spin()
    w.grab()

    # several selected: the buttons act on all of them, without asking
    w.table.selectAll()
    app.processEvents()
    assert w.btn_reboot.text() == "Reboot (2)" and w.btn_delete.text() == "Delete record (2)"
    # a wiping laptop is in the selection: asked, "Reboot anyway"
    monkeypatch.setattr(w, "_confirm_power", lambda serials, action, label: serials)
    n = len(backend.sent)
    w.btn_reboot.click()
    assert sorted(x[0] for x in backend.sent[n:]) == ["PF0ABCDE", "WIPING"] and backend.sent[-1][1] == "reboot"

    # right click: copy, actions, remove
    w.table.selectRow(0)
    app.processEvents()
    shown = [x.text() for x in w.context_menu(w.selected_serials()).actions() if x.text()]
    assert shown[:2] == ["Copy all information", "Copy as JSON"] and shown[-1] == "Delete record" and "Reboot" in shown
    w.copy_info(["PF0ABCDE"])
    assert "PF0ABCDE" in gui.QGuiApplication.clipboard().text()
    w.copy_json(["PF0ABCDE", "WIPING"])
    assert set(json.loads(gui.QGuiApplication.clipboard().text())) == {"PF0ABCDE", "WIPING"}


def test_shred_dialog(app):
    # hard disks only: 3 random passes, no SSD option
    dlg = gui.ShredDialog(None, [("S", "Model", ["sda: 500 GB HDD"])])
    assert dlg.params() == {
        "passes": 3,
        "pattern": "random",
        "zero_pass": False,
        "secure_erase": False,
        "shutdown": False,
    }
    assert not dlg.secure.isVisibleTo(dlg)
    dlg.secure.setChecked(True)
    assert dlg.params()["secure_erase"] is False
    # with an SSD
    dlg = gui.ShredDialog(None, [("S", "Model", ["nvme0n1: 256 GB NVMe SSD"])], ssd=True)
    assert dlg.secure.isVisibleTo(dlg) and "may cause a restart" in dlg.secure.text()
    dlg.pattern.setCurrentIndex(1)
    dlg.zero_pass.setChecked(True)
    dlg.secure.setChecked(True)
    p = dlg.params()
    assert p["pattern"] == "zeros" and p["zero_pass"] is False and p["secure_erase"] is True


def test_usb_dialog(app, monkeypatch, tmp_path):
    from labdoo_rtk.server import flash, stick

    monkeypatch.setattr(flash, "usb_disks", lambda: [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000)])
    monkeypatch.setattr(stick, "discover", lambda extra=(): [stick.Target("raw-disk", "/dev/sdz", "Stick", current="")])
    monkeypatch.setattr(flash, "can_install_ventoy", lambda: True)  # the tests also run on macOS
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))

    class C(Cfg):
        path = str(tmp_path / "labdoo-server.ini")

    d = usbdialog.UsbDialog(None, C())
    d.refresh_all()
    assert d.disk_combo.count() == 1 and d.btn_flash.isEnabled() and d.btn_eject.isEnabled()
    # image and method are separate choices
    d.src_file.setChecked(True)
    d.m_ventoy.setChecked(True)
    assert d.src_file.isChecked() and d.m_ventoy.isChecked() and not d.m_direct.isChecked()
    d.m_direct.setChecked(True)
    assert d.src_file.isChecked() and not d.m_ventoy.isChecked()
    assert not d.disk_hint.isVisibleTo(d)

    # a stick with Ventoy selects Ventoy and says nothing is erased
    monkeypatch.setattr(flash, "usb_disks", lambda: [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000, True)])
    d.refresh_disks()
    assert d.m_ventoy.isChecked() and d.disk_hint.isVisibleTo(d) and "nothing is erased" in d.disk_hint.text()
    d.m_direct.setChecked(True)
    assert "erases it" in d.disk_hint.text()
    assert d.list.count() == 1 and d.btn_write.isEnabled()
    assert not d.adv.isVisibleTo(d)

    # without Ventoy (macOS) there is no method choice, even for a Ventoy stick
    monkeypatch.setattr(flash, "can_install_ventoy", lambda: False)
    d.refresh_disks()
    assert not d.method_box.isVisibleTo(d) and d.m_direct.isChecked() and "erases it" in d.disk_hint.text()
    monkeypatch.setattr(flash, "can_install_ventoy", lambda: True)
    d.refresh_disks()
    assert d.method_box.isVisibleTo(d)
    d.adv_toggle.setChecked(True)
    assert d.adv.isVisibleTo(d)

    # a job runs in its thread and reports back
    results = []
    d._run(lambda progress, cancel: (progress("writing", 0.5), 42)[1], lambda r, e: results.append((r, e)), "test")
    d.job.wait()
    app.processEvents()
    assert results == [(42, "")] and d.job is None


def test_usb_dialog_writes_the_fingerprint(app, monkeypatch, tmp_path):
    from labdoo_rtk.server import flash, stick

    monkeypatch.setattr(flash, "usb_disks", lambda: [])
    monkeypatch.setattr(stick, "discover", lambda extra=(): [])
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))

    class C(Cfg):
        path = str(tmp_path / "labdoo-server.ini")
        cert = type("Cert", (), {"fingerprint": "ef" * 32})()

    d = gui.UsbDialog(None, C())
    d.ssid.setText("Lab")
    assert d.pin.isChecked()  # on by default
    assert "fingerprint = " + "ef" * 32 in d._ini_text()
    d.pin.setChecked(False)
    assert "fingerprint = \n" in d._ini_text()
    # the choice is remembered for the next dialog
    assert not gui.UsbDialog(None, C()).pin.isChecked()
    assert d.state()["pin"] is False


def test_usb_dialog_state_after_restart(app, monkeypatch, tmp_path):
    import json

    from labdoo_rtk.server import flash, stick

    disks = [flash.Disk("/dev/sdy", -1, "A", 8_000_000_000), flash.Disk("/dev/sdz", -1, "B", 16_000_000_000, True)]
    monkeypatch.setattr(flash, "usb_disks", lambda: disks)
    monkeypatch.setattr(
        stick,
        "discover",
        lambda extra=(): [
            stick.Target("raw-disk", "/dev/sdy", "A", current=""),
            stick.Target("raw-disk", "/dev/sdz", "B", current=""),
        ],
    )
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))

    class C(Cfg):
        path = str(tmp_path / "labdoo-server.ini")

    d = usbdialog.UsbDialog(None, C())
    d.refresh_all()
    d.src_file.setChecked(True)
    d.iso_path.setText("C:/x.iso")
    d.disk_combo.setCurrentIndex(1)
    d.m_direct.setChecked(True)  # Ventoy stick, but written directly
    d.ssid.setText("Lab")
    d.psk.setText("secret123")
    d.stress.setValue(60)
    d.adv_toggle.setChecked(True)
    d.list.setCurrentRow(1)
    path = tmp_path / "state.json"
    path.write_text(json.dumps(d.state()))

    st = usbdialog.load_usb_state(str(path))
    assert not path.exists() and usbdialog.load_usb_state(str(path)) is None
    e = usbdialog.UsbDialog(None, C(), state=st)
    e.refresh_all()
    assert e.src_file.isChecked() and e.iso_path.text() == "C:/x.iso"
    assert e.disk_combo.currentIndex() == 1 and e.m_direct.isChecked()
    assert (e.ssid.text(), e.psk.text(), e.stress.value()) == ("Lab", "secret123", 60)
    assert e.adv_toggle.isChecked() and e.list.currentRow() == 1


def test_relaunch_args():
    from labdoo_rtk.server import stick

    assert stick.relaunch_args(["-c", "x.ini", "--usb-dialog", "old.json"], ["--usb-dialog", "new.json"]) == [
        "-c",
        "x.ini",
        "--usb-dialog",
        "new.json",
    ]
    assert stick.relaunch_args(["--usb-dialog=a", "-v"]) == ["-v"]


def test_extension_link():
    assert gui.extension_url("0.8.0") == (
        "https://github.com/sam-ln/labdoo-remote-toolkit/releases/download/v0.8.0/labdoo-rtk-firefox-0.8.0.xpi"
    )


def test_intro_dont_show_again(app, tmp_path, monkeypatch):
    from labdoo_rtk.server import config

    path = tmp_path / "labdoo-server.ini"
    cfg = config.load(str(path))
    assert cfg.show_intro
    opened = []
    dlg = gui.IntroDialog(None, lambda: opened.append("usb"), lambda: opened.append("ext"))
    assert "three steps" in dlg.findChildren(QtWidgets.QLabel)[0].text()

    w = QtWidgets.QWidget()
    w.cfg = cfg
    w.generate_client_config = lambda first_start=False: opened.append("usb")
    w.get_extension = lambda: opened.append("ext")

    def fake_exec(self):
        self.dont_show.setChecked(True)
        return 1

    monkeypatch.setattr(gui.IntroDialog, "exec", fake_exec)
    gui.MainWindow.show_intro(w)
    assert config.load(str(path)).show_intro is False


def test_labdoo_column_and_details(app, tmp_path, monkeypatch):
    from labdoo_rtk.server import labdoo

    monkeypatch.setattr(labdoo.config, "config_dir", lambda: str(tmp_path))
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("PF0ABCDE", "h", "10.0.0.5")
    db.update_report("PF0ABCDE", copy.deepcopy(SAMPLE))
    db.import_device("C02NK77BG086", "MacBookAir6,2", "000067212", "S1")
    cfg = Cfg()
    cfg.path = str(tmp_path / "s.ini")
    (tmp_path / "s.ini").write_text("[server]\n")
    cfg.labdoo_online = False
    w = gui.MainWindow(cfg, db, FakeBackend(), gui.Bridge())
    connect(w)
    m = w.model
    col = {k: i for i, (k, _l) in enumerate(devicelist.COLUMNS)}
    rows = {m.rows[r]["serial"]: r for r in range(m.rowCount())}
    imported = m.index(rows["C02NK77BG086"], col["labdoo_id"])
    assert m.data(imported) == "67212"
    assert m.data(imported, gui.Qt.ForegroundRole).color() == widgets.GREY
    assert m.data(m.index(rows["C02NK77BG086"], col["labdoo_status"])) == "S1"
    assert m.data(m.index(rows["PF0ABCDE"], col["labdoo_id"])) == "untagged"
    # untagged sorts after the highest ID
    w.table.sortByColumn(col["labdoo_id"], gui.Qt.AscendingOrder)
    order = [w.proxy.index(r, col["labdoo_id"]).data() for r in range(w.proxy.rowCount())]
    assert order == ["67212", "untagged"]

    # off: columns, buttons and the Labdoo section are hidden
    assert w.table.isColumnHidden(col["labdoo_id"]) and w.table.isColumnHidden(col["labdoo_status"])
    assert not w.btn_labdoo_update.isVisibleTo(w)
    w.select_serial("C02NK77BG086")
    titles = [b.title() for b in w.detail.findChildren(QtWidgets.QGroupBox)]
    assert "Labdoo" not in titles
    # tagged: no "View on Labdoo website" while off, and no "Tag" either
    assert not w.detail.labdoo_view.isVisibleTo(w.detail) and not w.detail.labdoo_tag.isVisibleTo(w.detail)
    opened = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    w._open_on_labdoo(w.table.currentIndex())
    assert opened == []

    # untagged: "Tag on labdoo.org"
    w.select_serial("PF0ABCDE")
    assert w.detail.labdoo_tag.isVisibleTo(w.detail) and not w.detail.labdoo_view.isVisibleTo(w.detail)
    requests = []
    monkeypatch.setattr(gui.firefox, "request_fill", lambda db_path, serial: requests.append(serial))
    monkeypatch.setattr(gui, "find_firefox", lambda: None)
    w.detail.labdoo_tag.click()
    assert requests == ["PF0ABCDE"] and opened == [gui.DOOTRONIC_URL]
    opened.clear()
    w.select_serial("C02NK77BG086")

    # turning it on shows them and loads the list
    loads = []
    monkeypatch.setattr(w, "update_labdoo", lambda: loads.append(1))
    w.act_labdoo_online.setChecked(True)
    assert cfg.labdoo_online and loads == [1]
    assert not w.table.isColumnHidden(col["labdoo_id"]) and w.btn_labdoo_update.isVisibleTo(w)
    titles = [b.title() for b in w.detail.findChildren(QtWidgets.QGroupBox) if not b.isHidden()]
    assert "Labdoo" in titles and w.detail.labdoo_view.isVisibleTo(w.detail)
    sections = gui.present.info_sections(db.get("C02NK77BG086"), False, labdoo_on=True)
    assert sections[0][0] == "Labdoo"
    # the online dot sits in the status column, not at the serial
    r = rows["PF0ABCDE"]
    assert m.data(m.index(r, col["serial"]), gui.Qt.DecorationRole) is None
    assert m.data(m.index(r, col["status"]), gui.Qt.DecorationRole) is not None
    assert "online" not in m.data(m.index(r, col["status"])) and "offline" not in m.data(m.index(r, col["status"]))
    assert not w.detail.labdoo_tag.isVisibleTo(w.detail)  # it has an ID
    text = gui.present.as_text(db.get("C02NK77BG086"), False, True)
    assert "Labdoo ID: 000067212" in text and "[S1]" in text
    w._open_on_labdoo(w.table.currentIndex())
    assert opened == ["https://platform.labdoo.org/content/000067212"]


def test_labdoo_import_dialog(app, tmp_path, monkeypatch):
    from labdoo_rtk.server import labdoo

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("PF0ABCDE", "h", "10.0.0.5")
    db.update_report("PF0ABCDE", copy.deepcopy(SAMPLE))
    cfg = Cfg()
    cfg.path = str(tmp_path / "s.ini")
    (tmp_path / "s.ini").write_text("[server]\n")
    cfg.labdoo_online = True
    cfg.labdoo_user = ""
    entries = [
        {"id": f"0000672{n:02d}", "status": "S1", "serial": f"SER{n}", "model": f"Model {n}", "created": "2026-12-01"}
        for n in (10, 11, 12, 13)
    ] + [{"id": "000012345", "status": "S2", "serial": "PF0ABCDE", "model": "ThinkPad", "created": "2020-01-01"}]
    monkeypatch.setattr(labdoo, "fetch_user", lambda uid: sorted(entries, key=lambda e: e["id"], reverse=True))

    def run(dlg):
        while dlg.job is not None:
            dlg.job.wait(50)
            app.processEvents()

    d = labdoodialogs.LabdooImportDialog(None, cfg, db)
    d.tabs.setCurrentIndex(1)
    d.user.setText("999999")
    d.load_user()
    run(d)
    assert cfg.labdoo_user == "999999" and "labdoo_user = 999999" in (tmp_path / "s.ini").read_text()
    assert d.table.rowCount() == 5 and d.table.item(0, 0).text() == "67213"
    # already in the list: grey
    assert d.table.item(4, 3).foreground().color() == widgets.GREY
    # "all older than this" from 67211
    d.table.setCurrentCell(2, 0)
    d.select_from(newer=False)
    assert [d._entry_at(r)["id"] for r in d._selected_rows()] == ["000067211", "000067210", "000012345"]
    assert d.btn_import.text() == "Import 3"
    d.select_from(newer=True)
    assert len(d._selected_rows()) == 3 and d._entry_at(d._selected_rows()[0])["id"] == "000067213"
    d.table.selectAll()
    assert d.btn_import.text() == "Import 5"
    d.do_import()
    assert d.result() == gui.QDialog.Accepted and len(d.entries) == 5

    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    w = gui.MainWindow(cfg, db, FakeBackend(), gui.Bridge())
    connect(w)
    shown = []
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a: shown.append(a[2]))
    w.import_entries(d.entries, ["000099999"])
    assert db.get("SER12")["labdoo_id"] == "000067212" and db.get("PF0ABCDE")["labdoo_id"] == "000012345"
    assert "4 laptop(s) imported" in shown[0] and "1 already in the list" in shown[0] and "99999" in shown[0]

    # by IDs: pages are read one by one
    monkeypatch.setattr(
        labdoo,
        "fetch_entry",
        lambda lid: {"id": lid, "serial": "NEW1", "model": "X", "status": "S0"} if lid == "000000777" else None,
    )
    d = labdoodialogs.LabdooImportDialog(None, cfg, db)
    assert d.tabs.currentIndex() == 1  # the last user is remembered
    d.tabs.setCurrentIndex(0)
    d.ids.setPlainText("abc")
    d.do_import()
    assert "Not a Labdoo ID: abc" in d.status.text()
    d.ids.setPlainText("777, 778")
    d.do_import()
    run(d)
    assert [e["serial"] for e in d.entries] == ["NEW1"] and d.missing == ["000000778"]


def test_labdoo_error_text():
    from labdoo_rtk.server import labdoo

    t = labdoodialogs.labdoo_error_text(
        labdoo.LabdooError("cannot reach labdoo.org: x", "offline"), "cannot reach labdoo.org: x"
    )
    assert t.startswith("Could not load the data from labdoo.org.") and "internet connection" in t
    assert "error 503" in labdoodialogs.labdoo_error_text(labdoo.LabdooError("x", "http", 503))
    assert "broke off" in labdoodialogs.labdoo_error_text(labdoo.LabdooError("x", "broken"))
    assert labdoodialogs.labdoo_error_text(ValueError("odd"), "odd").endswith("\nodd")


def test_ask_labdoo_online_once(app, tmp_path, monkeypatch):
    from labdoo_rtk.server import config

    path = tmp_path / "labdoo-server.ini"
    cfg = config.load(str(path))
    assert cfg.labdoo_asked is False and cfg.labdoo_online is False
    w = QtWidgets.QWidget()
    w.cfg = cfg
    turned = []
    w.set_labdoo_online = lambda on: turned.append(on)
    asked = []
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a: asked.append(a[1]) or gui.QMessageBox.Yes)
    gui.MainWindow.ask_labdoo_online(w)
    assert asked and turned == [True]
    assert config.load(str(path)).labdoo_asked is True
    gui.MainWindow.ask_labdoo_online(w)
    assert len(asked) == 1


def test_labdoo_update_at_start(app, monkeypatch):
    w = QtWidgets.QWidget()
    w.cfg = Cfg()
    calls = []
    w.update_labdoo = lambda quiet=False: calls.append(quiet)
    w.cfg.labdoo_online, w.cfg.labdoo_asked = False, True
    gui.MainWindow._startup_labdoo(w)
    w.cfg.labdoo_online, w.cfg.labdoo_asked = True, False  # the first-start question loads it
    gui.MainWindow._startup_labdoo(w)
    assert calls == []
    w.cfg.labdoo_asked = True
    gui.MainWindow._startup_labdoo(w)
    assert calls == [True]


def test_print_labels(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    for n, serial in enumerate(("A1", "B2", "C3", "D4")):
        db.touch(serial, "h", "10.0.0.5")
        if serial != "D4":
            db.set_labdoo(serial, f"0000672{10 + n}", "S1")
    cfg = Cfg()
    cfg.labdoo_online = True
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    w = gui.MainWindow(cfg, db, FakeBackend(), gui.Bridge())
    connect(w)
    opened = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    assert not w.btn_labels.isHidden()

    page = open(os.path.join(os.path.dirname(__file__), "data", "labels_tables.html"), encoding="utf-8").read()
    asked = []

    def fetch(ids):
        asked.append(list(ids))
        return [dict(e, id=i) for e, i in zip(gui.labdoo.parse_labels(page) * 3, ids)], None

    monkeypatch.setattr(gui.labelsheet, "fetch", fetch)
    seen = {}

    def fake_exec(dlg):
        seen["rows"] = dlg.pick.table.rowCount()
        seen["pre"] = [e["serial"] for e in dlg.pick.selected_entries()]
        assert "1 laptop(s) without Labdoo ID" in dlg.findChildren(QtWidgets.QLabel)[0].text()
        dlg.btn_pdf.click()
        return dlg.result()

    monkeypatch.setattr(labdoodialogs.PrintLabelsDialog, "exec", fake_exec)
    pdf = tmp_path / "labels"
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(pdf), ""))

    def run():
        w.print_labels()
        if w.labdoo_job:
            w.labdoo_job.wait()
        for _i in range(20):
            app.processEvents()

    # the selected laptops preselected, always in the dialog; saved as PDF
    for serial in ("A1", "B2"):
        for row in range(w.proxy.rowCount()):
            if w.model.serial_at(w.proxy.mapToSource(w.proxy.index(row, 0)).row()) == serial:
                w.table.selectionModel().select(
                    w.proxy.index(row, 0), gui.QItemSelectionModel.Select | gui.QItemSelectionModel.Rows
                )
    run()
    assert seen["rows"] == 3 and sorted(seen["pre"]) == ["A1", "B2"]
    assert sorted(asked[-1]) == ["000067210", "000067211"]
    out = tmp_path / "labels.pdf"
    assert out.read_bytes().startswith(b"%PDF") and "labels of 2 laptop(s)" in w.statusBar().currentMessage()
    assert not opened  # no browser

    # nothing selected: nothing preselected, buttons off until chosen
    w.table.clearSelection()
    dlg = labdoodialogs.PrintLabelsDialog(w, db, [])
    assert not dlg.btn_print.isEnabled() and not dlg.btn_pdf.isEnabled()
    dlg.pick.table.setCurrentCell(1, 0)
    dlg.pick.select_from(newer=False)
    assert dlg.btn_print.isEnabled()

    # the sheet: the page's own tables (the note wraps in its two cells as
    # there), no website around them, local pictures
    labels = gui.labdoo.parse_labels(page)
    html = gui.labelsheet.sheet_html(labels)
    assert html.count("<table") == 2 and 'colspan="2"' in html and "Not available" in html and "<header" not in html
    assert "api.qrserver.com" not in html and "/profiles/" not in html and 'width="780"' in html
    link = "qr:http://platform.labdoo.org/laptop/000067220"
    assert set(labdoodialogs.label_resources(labels, b"x")) == {link.replace("220", "212"), link, "logo.png"}
    assert labdoodialogs.label_document(labels, None).pageCount() >= 1
    # without the page's HTML: drawn like it
    drawn = gui.labelsheet.sheet_html([dict(e, html=None) for e in labels])
    assert "colspan='2'" in drawn and "qr-000067212.png" in drawn


def test_delete_key_and_dont_ask(app, tmp_path, monkeypatch):
    from PySide6.QtTest import QTest

    db = Database(str(tmp_path / "d.sqlite3"))
    for s in ("A1", "B2", "C3"):
        db.touch(s, "h", "10.0.0.5")
    cfg = Cfg()
    cfg.path = str(tmp_path / "s.ini")
    (tmp_path / "s.ini").write_text("[server]\n")
    cfg.confirm_delete = True
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    for old in app.topLevelWidgets():  # other tests' windows must not hold the focus
        old.close()
    w = gui.MainWindow(cfg, db, FakeBackend(), gui.Bridge())
    connect(w)
    w.show()
    w.activateWindow()
    QtWidgets.QApplication.processEvents()
    asked = []

    def answer(reply, tick):
        def fake_exec(box):
            asked.append(box.text())
            box.checkBox().setChecked(tick)
            return reply

        monkeypatch.setattr(gui.QMessageBox, "exec", fake_exec)

    # No: nothing deleted
    answer(gui.QMessageBox.No, True)
    w.select_serial("A1")
    w.table.setFocus()
    QTest.keyClick(w.table, gui.Qt.Key_Delete)
    assert asked and "A1" in asked[0] and db.get("A1") and cfg.confirm_delete

    # Yes with "Don't ask again": deleted, setting stored and shown in the menu
    answer(gui.QMessageBox.Yes, True)
    w.select_serial("A1")
    QTest.keyClick(w.table, gui.Qt.Key_Delete)
    assert db.get("A1") is None and cfg.confirm_delete is False
    assert "confirm_delete = no" in (tmp_path / "s.ini").read_text() and not w.act_confirm_delete.isChecked()

    # no more question
    asked.clear()
    w.select_serial("B2")
    QTest.keyClick(w.table, gui.Qt.Key_Delete)
    assert asked == [] and db.get("B2") is None

    # Del in the filter field edits the text, it does not delete
    w.select_serial("C3")
    w.filter.setText("x")
    w.filter.setFocus()
    w.filter.setCursorPosition(0)
    QTest.keyClick(w.filter, gui.Qt.Key_Delete)
    assert db.get("C3") and w.filter.text() == ""

    w.act_confirm_delete.setChecked(True)
    assert cfg.confirm_delete is True
    w.close()


def test_personal_notes(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    for s in ("A1", "B2"):
        db.touch(s, "h", "10.0.0.5")
    cfg = Cfg()
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    w = gui.MainWindow(cfg, db, FakeBackend(), gui.Bridge())
    connect(w)
    notes = w.detail.notes
    assert w.detail.notes_box.isHidden()
    w.select_serial("A1")
    assert not w.detail.notes_box.isHidden() and notes.toPlainText() == ""
    notes.setPlainText("Akku tauschen")
    # a reload while typing keeps the text
    w.reload()
    w.show_detail("A1")
    assert notes.toPlainText() == "Akku tauschen" and db.get("A1")["notes"] is None
    # switching to another laptop saves right away
    w.select_serial("B2")
    assert db.get("A1")["notes"] == "Akku tauschen" and notes.toPlainText() == ""
    notes.setPlainText("Lüfter laut")
    w.detail.notes_timer.timeout.emit()  # the short pause after typing
    assert db.get("B2")["notes"] == "Lüfter laut"
    w.select_serial("A1")
    assert notes.toPlainText() == "Akku tauschen"
    # not in "Copy all", but in the CSV
    assert "Akku" not in gui.present.as_text(db.get("A1"), False)
    assert gui.present.csv_row(db.get("A1"))["notes"] == "Akku tauschen"
    notes.setPlainText("")
    w.close()  # saves pending notes
    assert db.get("A1")["notes"] is None


def test_help_links(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    w = gui.MainWindow(Cfg(), db, FakeBackend(), gui.Bridge())
    connect(w)
    opened = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()))
    help_menu = [m for m in w.menuBar().actions() if m.text() == "&Help"][0].menu()
    acts = {a.text(): a for a in help_menu.actions()}
    acts["Quick start"].trigger()
    acts["User manual"].trigger()
    assert opened == [gui.QUICK_START_URL, gui.MANUAL_URL]


def test_speaker_buttons_and_requirement_warning(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("PF0ABCDE", "h", "10.0.0.5")
    r = copy.deepcopy(SAMPLE)
    r["memory"]["installed_mb"] = 2048
    db.update_report("PF0ABCDE", r)
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    backend = FakeBackend()
    w = gui.MainWindow(Cfg(), db, backend, gui.Bridge())
    connect(w)
    w.select_serial("PF0ABCDE")
    # yellow warning under RAM
    warns = [x for x in w.detail.findChildren(QtWidgets.QWidget, "requirement_warning")]
    assert len(warns) == 1 and "3 GB" in warns[0].findChildren(QtWidgets.QLabel)[1].text()
    # speakers: play, then audible
    assert w.detail.btn_play_sound.isEnabled()
    w.detail.btn_play_sound.click()
    assert backend.sent[-1][:2] == ("PF0ABCDE", "play_sound")
    w.detail.btn_audible.click()
    assert db.get("PF0ABCDE")["manual"]["speakers"]["result"] == "ok"
    assert w.detail.btn_audible.isChecked() and not w.detail.btn_not_audible.isChecked()
    w.detail.btn_not_audible.click()
    assert db.get("PF0ABCDE")["manual"]["speakers"]["result"] == "fail"


def test_markers(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    for s in ("A1", "B2", "C3"):
        db.touch(s, "h", "10.0.0.5")
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    w = gui.MainWindow(Cfg(), db, FakeBackend(), gui.Bridge())
    connect(w)
    w.show()
    # the examples, once per database, in the language of that start
    names = [m["name"] for m in db.markers()]
    assert names == ["Waiting for pickup", "Needs power adapter", "Needs replacement battery"]
    assert all(m["color"] in markers.MARKER_COLORS for m in db.markers())
    pickup, adapter, battery = (m["id"] for m in db.markers())
    db.delete_marker(battery)
    assert db.seed_markers(markers.example_markers()) is False  # not again
    w.reload()
    assert [w.marker_filter.itemText(i) for i in range(w.marker_filter.count())] == [
        "All markers",
        "Waiting for pickup",
        "Needs power adapter",
        "Without marker",
    ]

    # no laptop has a marker: no column, no filter box
    assert w.table.isColumnHidden(devicelist.MARKERS_COL) and w.marker_filter.isHidden()
    assert w.model.headerData(devicelist.MARKERS_COL, gui.Qt.Horizontal) == ""

    # set in the details: only the set markers show, added by name
    w.select_serial("A1")
    field = w.detail.marker_field
    assert field.chips == [] and not field.isHidden()
    assert field.names.stringList() == ["Waiting for pickup", "Needs power adapter"]
    field.edit.setText("needs power ADAPTER")
    field.edit.returnPressed.emit()
    assert db.get("A1")["markers"] == [adapter]
    assert [c.property("marker_name") for c in w.detail.marker_field.chips] == ["Needs power adapter"]
    assert w.detail.marker_field.names.stringList() == ["Waiting for pickup"]
    assert not w.table.isColumnHidden(devicelist.MARKERS_COL) and not w.marker_filter.isHidden()
    one = w.table.columnWidth(devicelist.MARKERS_COL)
    w.select_serial("B2")
    w.detail.marker_field.completer.activated.emit("Waiting for pickup")
    w.detail.marker_field._picked("Needs power adapter")
    assert db.get("B2")["markers"] == sorted([pickup, adapter])
    assert w.table.columnWidth(devicelist.MARKERS_COL) == markers.MarkerDelegate.width_for(2) > one
    # remove with the chip's x, and add again
    chip = next(c for c in w.detail.marker_field.chips if c.property("marker_name") == "Waiting for pickup")
    chip.remove_button.click()
    assert db.get("B2")["markers"] == [adapter]
    w.detail.marker_field._picked("Waiting for pickup")
    assert db.get("B2")["markers"] == sorted([adapter, pickup])
    rows = {r["serial"]: r for r in w.model.rows}
    assert sorted(rows["B2"]["markers"]) == sorted([pickup, adapter]) and rows["C3"]["markers"] == []
    w.grab()  # dots drawn

    def shown():
        return sorted(
            w.model.serial_at(w.proxy.mapToSource(w.proxy.index(r, 0)).row()) for r in range(w.proxy.rowCount())
        )

    # filter by marker, without marker, and by name in the text filter
    w.marker_filter.setCurrentIndex(w.marker_filter.findData(adapter))
    assert shown() == ["A1", "B2"]
    w.marker_filter.setCurrentIndex(w.marker_filter.findData(pickup))
    assert shown() == ["B2"]
    w.marker_filter.setCurrentIndex(w.marker_filter.findData(devicelist.DeviceProxy.NONE))
    assert shown() == ["C3"]
    w.marker_filter.setCurrentIndex(0)
    w.filter.setText("power adapt")
    assert shown() == ["A1", "B2"]
    w.filter.setText("")

    # sorting by the column: laptops without markers last
    w.table.sortByColumn(devicelist.MARKERS_COL, gui.Qt.AscendingOrder)
    order = [w.model.serial_at(w.proxy.mapToSource(w.proxy.index(r, 0)).row()) for r in range(3)]
    assert order[-1] == "C3"

    # CSV
    names = {m["id"]: m["name"] for m in db.markers()}
    assert gui.present.csv_row(db.get("B2"), names)["markers"] == "Waiting for pickup; Needs power adapter"

    # a new name in the details: created with the first unused colour and set
    w.select_serial("C3")
    w.detail.marker_field._picked("Needs keyboard")
    kb = next(m for m in db.markers() if m["name"] == "Needs keyboard")
    assert db.get("C3")["markers"] == [kb["id"]] and kb["color"] == markers.MARKER_COLORS[0]
    assert w.marker_filter.findText("Needs keyboard") > 0
    assert [c.property("marker_name") for c in w.detail.marker_field.chips] == ["Needs keyboard"]

    # edit and delete: the laptops follow
    db.update_marker(adapter, "Netzteil fehlt", "#123456")
    w.reload()
    assert w.model.marker_names(next(i for i, r in enumerate(w.model.rows) if r["serial"] == "A1")) == [
        "Netzteil fehlt"
    ]
    db.delete_marker(adapter)
    assert db.get("A1")["markers"] == [] and db.get("B2")["markers"] == [pickup]
    w.reload()
    assert w.marker_filter.findText("Netzteil fehlt") < 0
    w.close()


def test_marker_dialogs(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("A1")
    a = db.add_marker("Waiting for pickup", markers.MARKER_COLORS[0])
    db.set_device_markers("A1", [a])
    dlg = markers.MarkerEditDialog(None, ["Waiting for pickup"])
    ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
    assert not ok.isEnabled()
    dlg.name.setText(" waiting FOR pickup ")
    assert not ok.isEnabled() and dlg.error.text()
    dlg.name.setText("Needs battery")
    assert ok.isEnabled()
    dlg.group.buttons()[6].click()
    assert dlg.value() == ("Needs battery", markers.MARKER_COLORS[6])
    monkeypatch.setattr(markers.QColorDialog, "getColor", staticmethod(lambda *a, **k: markers.QColor("#336699")))
    dlg.custom.click()
    assert dlg.value()[1] == "#336699" and dlg.custom.isChecked()

    changed = []
    m = markers.MarkersDialog(None, db, lambda: changed.append(1))
    assert m.list.count() == 1 and not m.btn_delete.isEnabled()
    m.list.setCurrentRow(0)
    monkeypatch.setattr(gui.QMessageBox, "question", staticmethod(lambda *a, **k: gui.QMessageBox.Yes))
    m.delete()
    assert m.list.count() == 0 and db.markers() == [] and db.get("A1")["markers"] == [] and changed


def test_example_markers_in_german_stay_german(tmp_path):
    from labdoo_rtk.server import i18n

    db = Database(str(tmp_path / "d.sqlite3"))
    old = i18n.language()
    try:
        i18n.set_language("de")
        db.seed_markers(markers.example_markers())
        i18n.set_language("en")
        db.seed_markers(markers.example_markers())  # a later start in English: nothing changes
    finally:
        i18n.set_language(old)
    assert [m["name"] for m in db.markers()] == ["Wartet auf Abholung", "Benötigt Netzteil", "Benötigt Ersatzakku"]


def test_export_import_and_help(app, tmp_path, monkeypatch):
    db = Database(str(tmp_path / "d.sqlite3"))
    for s in ("A1", "B2"):
        db.touch(s, "h", "10.0.0.5")
        db.update_report(s, copy.deepcopy(SAMPLE))
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    w = gui.MainWindow(Cfg(), db, FakeBackend(), gui.Bridge())
    connect(w)
    menus = {a.text(): [x.text() for x in a.menu().actions()] for a in w.menuBar().actions()}
    assert "&Markers" not in menus and "Manage markers…" in menus["&File"]
    assert {"Export…", "Import…"} <= set(menus["&File"])
    assert {"Check for updates", "Source code on GitHub"} <= set(menus["&Help"])
    assert "sam-ln" in gui.about_text(Cfg()) and "MIT" in gui.about_text(Cfg()) and "segno" in gui.about_text(Cfg())

    # the selection dialog: preselected from the list, CSV or JSON
    dlg = pickers.DevicePickDialog(w, db, "Export", "", [("Export as CSV", "csv"), ("Export as JSON", "json")], ["B2"])
    assert dlg.selected() == ["B2"] and dlg.choice_buttons[0].isEnabled()
    dlg.table.clearSelection()
    assert not dlg.choice_buttons[1].isEnabled()
    dlg.table.selectAll()
    dlg.choice_buttons[1].click()
    assert dlg.choice == "json" and sorted(dlg.serials) == ["A1", "B2"]

    out = tmp_path / "x.json"
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    w.export_json(["A1"])
    assert [d["serial"] for d in json.loads(out.read_text())["devices"]] == ["A1"]
    csv_out = tmp_path / "x.csv"
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(csv_out), ""))
    w.export_csv(["A1", "B2"])
    assert csv_out.read_text(encoding="utf-8-sig").count("\n") == 3

    # import: an existing laptop asks whether to overwrite
    db.set_notes("A1", "local")
    data = json.loads(out.read_text())
    data["devices"][0]["notes"] = "imported"
    data["devices"].append({"serial": "NEW1", "report": {"system": {"model": "X"}}})
    out.write_text(json.dumps(data))
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a, **k: (str(out), ""))
    asked = []
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda self: asked.append(self.text()) or gui.QMessageBox.No)
    w.import_json()
    assert "overwrite" in asked[-1] and db.get("A1")["notes"] == "local" and db.get("NEW1")
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda self: gui.QMessageBox.Yes)
    w.import_json()
    assert db.get("A1")["notes"] == "imported"
    # cancel changes nothing, another file is refused with a plain message
    db.set_notes("A1", "again local")
    monkeypatch.setattr(gui.QMessageBox, "exec", lambda self: gui.QMessageBox.Cancel)
    w.import_json()
    assert db.get("A1")["notes"] == "again local"
    other = tmp_path / "other.json"
    other.write_text('{"devices": []}')
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a, **k: (str(other), ""))
    warned = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    w.import_json()
    assert warned and "is not an export" in warned[-1]

    # update check
    seen = []
    monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda u: seen.append(u.toString()))
    monkeypatch.setattr(gui.QMessageBox, "information", lambda *a, **k: seen.append("latest"))
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *a, **k: gui.QMessageBox.Yes)
    monkeypatch.setattr(gui.flash, "latest_release", lambda: (f"v{gui.__version__}", "u"))
    w.check_updates()
    assert seen[-1] == "latest"
    monkeypatch.setattr(gui.flash, "latest_release", lambda: ("v99.0.0", "https://example.org/r"))
    w.check_updates()
    assert seen[-1] == "https://example.org/r"
    monkeypatch.setattr(gui.flash, "latest_release", lambda: ("v" + gui.__version__.rsplit(".", 1)[0], "u"))
    w.check_updates()
    assert seen[-1] == "latest"
    w.close()


def test_bring_to_front(app):
    from PySide6.QtWidgets import QWidget

    w = QWidget()
    w.show()
    w.showMinimized()
    widgets.bring_to_front(w)  # no error off Windows; restores a minimized window
    assert not w.isMinimized()
    w.close()


def test_bring_to_front_windows_calls(app, monkeypatch):
    import ctypes
    from types import SimpleNamespace

    from PySide6.QtWidgets import QWidget

    calls = []
    user32 = SimpleNamespace(
        GetForegroundWindow=lambda: 111,
        GetWindowThreadProcessId=lambda hwnd, pid: 7,
        AttachThreadInput=lambda a, b, on: calls.append(("attach", a, b, on)) or 1,
        BringWindowToTop=lambda hwnd: calls.append(("top", hwnd)),
        SetForegroundWindow=lambda hwnd: calls.append(("front", hwnd)),
    )
    kernel32 = SimpleNamespace(GetCurrentThreadId=lambda: 9)
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(user32=user32, kernel32=kernel32), raising=False)
    monkeypatch.setattr(gui.sys, "platform", "win32")
    w = QWidget()
    w.show()
    widgets.bring_to_front(w)
    hwnd = int(w.winId())
    assert calls == [("attach", 7, 9, True), ("top", hwnd), ("front", hwnd), ("attach", 7, 9, False)]
    w.close()
