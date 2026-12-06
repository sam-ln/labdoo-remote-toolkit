"""Actions on selected laptops: buttons, right-click menu, dialogs."""

import copy
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from labdoo_rtk.server import gui, i18n, present  # noqa: E402
from labdoo_rtk.server.db import Database  # noqa: E402

from sample_report import SAMPLE  # noqa: E402


class Backend:
    """IDLE and WIPING online (WIPING wipes), OFF offline."""

    def __init__(self):
        self.progress = {"WIPING": 0.5}
        self.stages = {"WIPING": "shredding", "IDLE": "done"}
        self.sent = []

    def online(self):
        return {"IDLE", "WIPING"}

    def is_online(self, s):
        return s in self.online()

    def send_command(self, serial, action, **params):
        self.sent.append((serial, action, params))
        return "id"


class Cfg:
    token_generated = False
    port = 47810
    path = "x.ini"
    db_path = ""
    token = "t"
    labdoo_online = False


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    db = Database(str(tmp_path / "d.sqlite3"))
    for s in ("IDLE", "WIPING", "OFF"):
        db.touch(s, "h", "10.0.0.5")
        db.update_report(s, copy.deepcopy(SAMPLE))
    db.set_stage("WIPING", "shredding", "sda 50%")
    w = gui.MainWindow(Cfg(), db, Backend(), gui.Bridge())
    w.show()
    yield w
    w.close()


def select(w, *serials):
    w.table.clearSelection()
    sm = w.table.selectionModel()
    for row in range(w.proxy.rowCount()):
        if w.model.serial_at(w.proxy.mapToSource(w.proxy.index(row, 0)).row()) in serials:
            F = gui.QItemSelectionModel.SelectionFlag
            sm.select(w.proxy.index(row, 0), F.Select | F.Rows)
    QtWidgets.QApplication.processEvents()
    assert sorted(w.selected_serials()) == sorted(serials)


def menu_texts(w):
    return [a.text() for a in w.context_menu(w.selected_serials()).actions() if a.text()]


def test_mixed_selection_offers_wipe_and_stop(win):
    w = win
    select(w, "IDLE", "WIPING", "OFF")
    # wipe only for the one not wiping yet, stop for the wiping one
    assert w.btn_shred.isVisibleTo(w) and w.btn_shred.text() == "Wipe drives…"
    assert w.btn_stop.isVisibleTo(w) and w.btn_stop.text() == "Stop wipe"
    assert w.btn_reboot.text() == "Reboot (2)" and w.btn_delete.text() == "Delete record (3)"
    texts = menu_texts(w)
    assert "Wipe drives…" in texts and "Stop wipe" in texts

    seen = {}

    class Dlg:
        def __init__(self, parent, targets, ssd=False):
            seen["targets"] = [t[0] for t in targets]

        def exec(self):
            return gui.QDialog.Accepted

        def params(self):
            return {"passes": 1}

    w_dialog = gui.ShredDialog
    gui.ShredDialog = Dlg
    try:
        w.do_shred()
    finally:
        gui.ShredDialog = w_dialog
    assert seen["targets"] == ["IDLE"]
    assert w.backend.sent == [("IDLE", "shred", {"passes": 1})]


def test_only_wiping_selected(win):
    w = win
    select(w, "WIPING")
    assert not w.btn_shred.isVisibleTo(w) and w.btn_stop.isVisibleTo(w)
    assert "Wipe drives…" not in menu_texts(w)


def test_offline_laptops_are_skipped(win, monkeypatch):
    w = win
    select(w, "OFF")
    for b in (w.btn_shred, w.btn_cmd, w.btn_recheck, w.btn_reboot, w.btn_shutdown):
        assert not b.isEnabled()
    assert w.btn_delete.isEnabled()
    menu = w.context_menu(["OFF"])
    assert not next(a for a in menu.actions() if a.text() == "Reboot").isEnabled()

    select(w, "IDLE", "OFF")
    w.btn_shutdown.click()
    assert w.backend.sent == [("IDLE", "shutdown", {})]
    assert "offline" in w.statusBar().currentMessage()


def test_command_dialog(win, monkeypatch):
    dlg = gui.CommandDialog(None, 2)
    ok = dlg.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
    assert not ok.isEnabled() and ok.text() == "Run"
    dlg.cmd.setText("   ")
    assert not ok.isEnabled()
    dlg.cmd.setText("uptime")
    assert ok.isEnabled()

    w = win
    select(w, "IDLE", "WIPING", "OFF")

    def run(self):
        self.cmd.setText("  lsusb ")
        self.timeout.setValue(30)
        return gui.QDialog.Accepted

    monkeypatch.setattr(gui.CommandDialog, "exec", run)
    w.do_command()
    assert sorted(w.backend.sent) == [
        ("IDLE", "exec", {"cmd": "lsusb", "timeout": 30}),
        ("WIPING", "exec", {"cmd": "lsusb", "timeout": 30}),
    ]


def test_labdoo_entries_in_the_menu(win, monkeypatch):
    w = win
    select(w, "IDLE")
    assert "Tag on labdoo.org" not in menu_texts(w)  # labdoo.org switched off
    w.cfg.labdoo_online = True
    try:
        assert "Tag on labdoo.org" in menu_texts(w)
        w.db.set_labdoo("IDLE", "000067212", "S2")
        assert "View on Labdoo website" in menu_texts(w)
        opened = []
        monkeypatch.setattr(gui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
        next(a for a in w.context_menu(["IDLE"]).actions() if a.text() == "View on Labdoo website").trigger()
        assert opened == ["https://platform.labdoo.org/content/000067212"]
        # not for several laptops
        select(w, "IDLE", "OFF")
        texts = menu_texts(w)
        assert "View on Labdoo website" not in texts and "Tag on labdoo.org" not in texts
    finally:
        w.cfg.labdoo_online = False


def test_menu_delete_and_recheck(win, monkeypatch):
    w = win
    select(w, "IDLE")
    texts = menu_texts(w)
    assert texts[:2] == ["Copy all information", "Copy as JSON"] and texts[-1] == "Delete record"
    next(a for a in w.context_menu(["IDLE"]).actions() if a.text() == "Re-run checks").trigger()
    assert w.backend.sent[-1] == ("IDLE", "recheck", {})
    monkeypatch.setattr(w, "_confirm_delete", lambda serials: True)
    next(a for a in w.context_menu(["IDLE"]).actions() if a.text() == "Delete record").trigger()
    assert w.db.get("IDLE") is None
    assert w.context_menu([]) is None


def test_device_pick_dialog(win):
    w = win
    d = gui.DevicePickDialog(None, w.db, "Export", "text", [("CSV", "csv"), ("JSON", "json")], ["OFF"])
    assert d.selected() == ["OFF"] and d.count.text() == "1 of 3 selected"
    csv, json_ = d.choice_buttons
    d.table.clearSelection()
    assert not csv.isEnabled() and not json_.isEnabled() and d.count.text() == "0 of 3 selected"
    d.table.selectAll()
    assert csv.isEnabled() and len(d.selected()) == 3
    json_.click()
    assert d.choice == "json" and sorted(d.serials) == ["IDLE", "OFF", "WIPING"]
    assert d.result() == gui.QDialog.Accepted


def test_wiped_column(win):
    w = win
    w.db.set_stage("IDLE", "shred_done", "all drives wiped")
    w.reload()
    m = w.model
    rows = {m.serial_at(r): r for r in range(m.rowCount())}
    UR = gui.Qt.UserRole
    assert m.headerData(gui.WIPED_COL, gui.Qt.Horizontal) == "Wiped"
    assert m.data(m.index(rows["WIPING"], gui.WIPED_COL), UR) == 2
    assert m.data(m.index(rows["OFF"], gui.WIPED_COL), UR) == 0
    assert m.data(m.index(rows["OFF"], gui.WIPED_COL), gui.Qt.ToolTipRole) is None
    w.grab()  # tick, spinner and empty cell drawn


def test_stage_details_translated():
    dev = {"serial": "X", "report": {}, "stage": "collecting", "stage_detail": "drive self-test 40 %"}
    assert "drive self-test 40 %" in present.status(dev, True)["text"]
    try:
        i18n.set_language("de")
        assert present.stage_detail("drives and SMART") == "Laufwerke und SMART"
        assert present.stage_detail("drive self-test 40 %") != "drive self-test 40 %"
        assert "40 %" in present.stage_detail("drive self-test 40 %")
        assert present.stage_detail("something new") == "something new"
        assert present.stage_detail(None) == ""
    finally:
        i18n.set_language("en")


def test_version_tuple():
    assert gui.version_tuple("v0.16.0") == (0, 16, 0)
    assert gui.version_tuple("0.17.0-rc1") > gui.version_tuple("0.16.9")
    assert gui.version_tuple("") == (0,)
    assert gui.version_tuple("1.0") > gui.version_tuple("0.99.0")


def test_marker_chips_spacing_and_height(app):
    f = gui.MarkerField()
    defs = [{"id": i, "name": f"Marker number {i}", "color": gui.MARKER_COLORS[i]} for i in range(5)]
    f.set_markers(defs, [0])
    f.resize(500, f.flow.heightForWidth(500))
    f.show()
    QtWidgets.QApplication.processEvents()
    one_row = f.flow.heightForWidth(500)
    m = f.flow.contentsMargins()
    chip = f.chips[0].geometry()
    assert m.left() > 0 and chip.x() >= m.left() and chip.y() >= m.top()
    f.set_markers(defs, [0, 1, 2, 3, 4])
    QtWidgets.QApplication.processEvents()
    assert f.flow.heightForWidth(500) > one_row  # wraps into more rows
    f.resize(500, f.flow.heightForWidth(500))
    QtWidgets.QApplication.processEvents()
    a, b = f.chips[0].geometry(), f.chips[1].geometry()
    assert b.x() - a.right() > f.flow.spacing() - 1  # gap between chips
    assert f.sizePolicy().hasHeightForWidth()  # never squeezed below its rows
    f.close()


def test_marker_filter_and_about_not_squeezed(win):
    w = win
    w.db.seed_markers([("A very long marker name", gui.MARKER_COLORS[0])])
    w.db.set_device_markers("IDLE", [w.db.markers()[0]["id"]])
    w.reload()
    QtWidgets.QApplication.processEvents()
    f = w.marker_filter
    assert f.isVisibleTo(w) and f.width() >= f.sizeHint().width()
    box = gui.about_box(w)
    label = box.findChild(QtWidgets.QLabel, "qt_msgbox_informativelabel")
    assert "MIT" in label.text() and label.minimumWidth() > 400


def test_stop_tests(win):
    w = win
    w.backend.stages["IDLE"] = "stress_test"
    try:
        select(w, "IDLE")
        w._update_buttons()
        assert w.btn_stop_tests.isVisible() and not w.btn_recheck.isVisible()
        assert "Stop tests" in menu_texts(w) and "Re-run checks" not in menu_texts(w)
        w.btn_stop_tests.click()
        assert w.backend.sent[-1] == ("IDLE", "stop_tests", {})
        select(w, "IDLE", "WIPING")  # one testing, one not: both buttons, each for one laptop
        w._update_buttons()
        assert w.btn_stop_tests.isVisible() and w.btn_recheck.isVisible()
        w.btn_recheck.click()
        assert w.backend.sent[-1] == ("WIPING", "recheck", {})
    finally:
        w.backend.stages["IDLE"] = "done"
    w._update_buttons()
    assert not w.btn_stop_tests.isVisible()


def test_auto_test_menu(win, monkeypatch):
    w = win
    saved = []
    monkeypatch.setattr(gui.server_config, "set_value", lambda path, k, v: saved.append((k, v)))
    w.cfg.auto_test = True
    w.set_auto_test(False)
    assert saved == [("auto_test", "no")] and w.cfg.auto_test is False


def test_no_wipe_during_installation(win):
    w = win
    w.backend.stages["IDLE"] = "installing"
    try:
        select(w, "IDLE", "WIPING")  # one installs, one wipes
        w._update_buttons()
        assert not w.btn_shred.isEnabled() and not w.btn_install.isEnabled()
        texts = menu_texts(w)
        assert "Wipe drives…" not in texts and "Install content…" not in texts
        assert "Stop wipe" in texts and "Stop installation" in texts
        n = len(w.backend.sent)
        w.do_shred()
        assert len(w.backend.sent) == n
    finally:
        w.backend.stages["IDLE"] = "done"


def test_tests_seen_next_to_a_wipe(tmp_path):
    from labdoo_rtk.server.backend import Backend

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("S")
    be = Backend(type("C", (), {"advertise": False})(), db, lambda *a: None)
    be._dispatch("S", {"type": "stage", "stage": "shredding", "detail": "sda 1%", "progress": 0.01})
    be._dispatch("S", {"type": "stage", "stage": "stress_test", "detail": "0/60s"})
    assert be.stages["S"] == "shredding" and "S" in be.testing
    be._dispatch("S", {"type": "stage", "stage": "done", "detail": "tests stopped"})
    assert "S" not in be.testing and be.stages["S"] == "shredding"


def test_power_asks_during_a_wipe(win, monkeypatch):
    w = win
    choice = {}

    def fake_exec(box):
        names = {b.text(): b for b in box.buttons()}
        choice["buttons"] = sorted(names)
        box._clicked = names.get(choice.get("press"))
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda box: box._clicked)

    select(w, "WIPING", "IDLE")
    choice["press"] = "Only the others"
    w.btn_shutdown.click()
    assert "Shut down anyway" in choice["buttons"]
    assert w.backend.sent == [("IDLE", "shutdown", {})]

    w.backend.sent.clear()
    choice["press"] = "Reboot anyway"
    w.btn_reboot.click()
    assert sorted(s for s, _a, _p in w.backend.sent) == ["IDLE", "WIPING"]

    w.backend.sent.clear()
    select(w, "WIPING")
    choice["press"] = None  # Cancel
    w.btn_shutdown.click()
    assert w.backend.sent == [] and "Only the others" not in choice["buttons"]
