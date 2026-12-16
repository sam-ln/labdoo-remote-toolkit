"""Actions on selected laptops: buttons, right-click menu, dialogs."""

import copy
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from fakes import LaptopJobs, connect
from sample_report import SAMPLE

from labdoo_rtk.common import version as versions
from labdoo_rtk.server import devicelist, gui, i18n, markers, pickers, present
from labdoo_rtk.server.db import Database


class Backend(LaptopJobs):
    """IDLE and WIPING online (WIPING wipes), OFF offline."""

    def __init__(self):
        self.progress = {"WIPING": 0.5}
        self.stages = {"WIPING": "shredding", "IDLE": "done"}
        self.start_job("WIPING", "wipe")
        self.sent = []

    def online(self):
        return {"IDLE", "WIPING"}

    def is_online(self, s):
        return s in self.online()

    def send_command(self, serial, action, command_id=None, **params):
        self.sent.append((serial, action, params))
        return command_id or f"id{len(self.sent)}"


class Cfg:
    token_generated = False
    port = 47810
    path = "x.ini"
    db_path = ""
    token = "t"
    labdoo_online = False
    content_port = 47812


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
    backend = Backend()
    backend.cfg = cfg = Cfg()  # the task list reads "Start tasks immediately" from it
    w = gui.MainWindow(cfg, db, backend, gui.Bridge())
    connect(w)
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


def test_mixed_selection_offers_wipe(win, monkeypatch):
    w = win
    select(w, "IDLE", "WIPING", "OFF")
    # wipe adds a task on both online laptops
    assert w.btn_shred.isVisibleTo(w) and w.btn_shred.text() == "Wipe drives… (2)"
    assert w.btn_reboot.text() == "Reboot (2)" and w.btn_delete.text() == "Delete record (3)"
    texts = menu_texts(w)
    assert "Wipe drives… (2)" in texts and "Pause" not in texts

    seen = {}

    class Dlg:
        def __init__(self, parent, targets, ssd=False, queued=False):
            seen["targets"] = [t[0] for t in targets]
            seen["queued"] = queued

        def exec(self):
            return gui.QDialog.Accepted

        def params(self):
            return {"passes": 1}

    w_dialog = gui.ShredDialog
    gui.ShredDialog = Dlg
    press(monkeypatch, "Only the others")  # WIPING wipes already: asked
    try:
        w.do_shred()
    finally:
        gui.ShredDialog = w_dialog
    assert seen["targets"] == ["IDLE"] and seen["queued"] is False
    assert w.backend.sent == [("IDLE", "shred", {"passes": 1, "shutdown": False})]
    assert [t["state"] for t in w.tasks.tasks("IDLE")] == ["running"]


def press(monkeypatch, label):
    """The next message boxes: click the button with this text (None: Cancel)."""
    seen = {}

    def fake_exec(box):
        names = {b.text(): b for b in box.buttons()}
        seen["buttons"] = sorted(names)
        seen["text"] = box.text()
        box._clicked = names.get(label)
        return gui.QMessageBox.Yes if label == "Yes" else 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda box: box._clicked)
    return seen


def test_only_wiping_selected(win):
    w = win
    select(w, "WIPING")
    # a second wipe can be planned after the running one (asked first)
    assert w.btn_shred.isVisibleTo(w)
    assert "Wipe drives…" in menu_texts(w)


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
    d = pickers.DevicePickDialog(None, w.db, "Export", "text", [("CSV", "csv"), ("JSON", "json")], ["OFF"])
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
    assert m.headerData(devicelist.WIPED_COL, gui.Qt.Horizontal) == "Wiped"
    assert m.data(m.index(rows["WIPING"], devicelist.WIPED_COL), UR) == 2
    assert m.data(m.index(rows["OFF"], devicelist.WIPED_COL), UR) == 0
    assert m.data(m.index(rows["OFF"], devicelist.WIPED_COL), gui.Qt.ToolTipRole) is None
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


def test_update_check_versions():
    assert versions.compare("v0.16.0", "0.16.0") == 0
    assert versions.compare("0.16", "0.16.0") == 0
    assert versions.compare("0.17.0-rc1", "0.16.9") == 1
    assert versions.compare("", "0.16.0") is None
    assert versions.compare("1.0", "0.99.0") == 1


def test_marker_chips_spacing_and_height(app):
    f = markers.MarkerField()
    defs = [{"id": i, "name": f"Marker number {i}", "color": markers.MARKER_COLORS[i]} for i in range(5)]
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
    w.db.seed_markers([("A very long marker name", markers.MARKER_COLORS[0])])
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
    w.backend.start_job("IDLE", "tests")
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
        # the tests are no task: they start at once, also next to the wipe
        assert w.backend.sent[-1] == ("WIPING", "recheck", {})
        assert w.tasks.planned("WIPING") == []
    finally:
        w.backend.stages["IDLE"] = "done"
        w.backend.end_job("IDLE", "tests")
    w._update_buttons()
    assert not w.btn_stop_tests.isVisible()


def test_auto_test_menu(win, monkeypatch):
    w = win
    saved = []
    monkeypatch.setattr(gui.server_config, "set_value", lambda path, k, v: saved.append((k, v)))
    w.cfg.auto_test = True
    w.set_auto_test(False)
    assert saved == [("auto_test", "no")] and w.cfg.auto_test is False
    w.set_start_tasks(False)
    assert saved[-1] == ("start_tasks", "no") and w.cfg.start_tasks is False and not w.tasks.autostart()
    w.set_start_tasks(True)
    assert w.act_start_tasks.text() == "Start tasks immediately"
    assert w.act_authenticate.isChecked()  # on by default
    w.act_authenticate.setChecked(False)
    assert saved[-1] == ("authenticate", "no") and w.cfg.authenticate is False
    w.act_advertise.setChecked(True)
    w.act_advertise.setChecked(False)
    assert saved[-1] == ("advertise", "no") and w.cfg.advertise is False


def test_wipe_during_installation_asks(win, monkeypatch):
    w = win
    w.backend.stages["IDLE"] = "installing"
    w.backend.start_job("IDLE", "install")
    try:
        select(w, "IDLE", "WIPING")  # one installs, one wipes
        w._update_buttons()
        # a wipe can be planned on both; a second installation only where none runs
        assert w.btn_shred.text() == "Wipe drives… (2)" and w.btn_install.text() == "Install content…"
        seen = press(monkeypatch, None)  # Cancel
        n = len(w.backend.sent)
        w.do_shred()
        assert len(w.backend.sent) == n and w.tasks.tasks("IDLE") == []
        assert "IDLE: an installation is planned or running" in seen["text"]
        assert "WIPING: a wipe is already planned or running" in seen["text"]
    finally:
        w.backend.stages["IDLE"] = "done"
        w.backend.end_job("IDLE", "install")


def test_tests_seen_next_to_a_wipe(tmp_path):
    from labdoo_rtk.server.backend import Backend

    db = Database(str(tmp_path / "d.sqlite3"))
    db.touch("S")
    be = Backend(type("C", (), {"advertise": False})(), db, lambda *a: None)

    def job(jid, kind, state="running"):
        be._dispatch("S", {"type": "job", "job": {"id": jid, "kind": kind, "state": state, "origin": "laptop"}})

    job("local:1", "wipe")
    be._dispatch("S", {"type": "stage", "stage": "shredding", "detail": "sda 1%", "progress": 0.01})
    job("local:2", "tests")
    be._dispatch("S", {"type": "stage", "stage": "stress_test", "detail": "0/60s"})
    # the wipe stays the stage shown; both jobs are known
    assert be.stages["S"] == "shredding" and be.doing("S", "tests") and be.doing("S", "wipe")
    job("local:2", "tests", "stopped")
    be._dispatch("S", {"type": "stage", "stage": "done", "detail": "tests stopped"})
    assert not be.doing("S", "tests") and be.stages["S"] == "shredding"
    # the laptop's own jobs are in its task list
    # the laptop's wipe is in its task list, the tests are no task
    assert [(t["kind"], t["state"], t["origin"]) for t in db.tasks("S")] == [("wipe", "running", "laptop")]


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


def tab_rows(table):
    return [(table.item(r, 0).text(), table.item(r, 1).text()) for r in range(table.rowCount())]


def test_tasks_tab(win, monkeypatch):
    w = win
    select(w, "IDLE")
    w.current = "IDLE"
    tab = w.detail.tasks_tab
    tabs = w.detail.tabs
    w.show_detail("IDLE")
    assert not tabs.isTabVisible(tabs.indexOf(tab))  # no tasks yet
    assert not tab.shutdown.isEnabled()
    w._add_tasks(["IDLE"], "wipe", {"passes": 1, "shutdown": True})
    tid = w.tasks.tasks("IDLE")[0]["id"]
    assert tabs.isTabVisible(tabs.indexOf(tab)) and tabs.currentWidget() is tab  # shown when a task is added
    w.tasks.add("IDLE", "wipe", {"passes": 2})  # a second wipe is fine
    w.tasks.add("IDLE", "install", {"plan": {}})
    w.show_detail("IDLE")
    assert tab_rows(tab.active) == [("Wipe drives - 1x random data", "Running 0 %")] or tab_rows(tab.active)[0][
        1
    ].startswith("Running")
    assert [r[1] for r in tab_rows(tab.scheduled)] == ["Planned", "Planned"]
    assert tab.previous.isHidden() and tab.shutdown.isChecked() and tab.shutdown.isEnabled()
    assert tabs.tabText(tabs.indexOf(tab)) == "Tasks (3)"
    assert tab.selected_id == tid and tab.btn_pause.isVisibleTo(tab) and tab.btn_cancel.isVisibleTo(tab)

    # reorder the scheduled ones
    second, install = [t["id"] for t in w.tasks.queued("IDLE")]
    tab.selected_id = install
    tab._selected()
    assert tab.btn_up.isEnabled() and not tab.btn_down.isEnabled()
    tab.btn_up.click()
    assert [t["kind"] for t in w.tasks.queued("IDLE")] == ["install", "wipe"]

    # pause: sent to the laptop, "Pausing…" until the laptop reports it
    tab.selected_id = tid
    tab._selected()
    tab.btn_pause.click()
    job = w.db.task(tid)["job"]
    assert w.backend.sent[-1][:2] == ("IDLE", "pause") and w.backend.sent[-1][2]["job"] == job
    w.show_detail("IDLE")
    assert tab_rows(tab.active)[0][1] == "Pausing…" and not tab.btn_pause.isEnabled()
    w.tasks.event(
        "job",
        "IDLE",
        {"job": {"id": job, "kind": "wipe", "state": "paused", "origin": "server", "checkpoint": {"disks": {}}}},
    )
    w.show_detail("IDLE")
    assert tab_rows(tab.active)[0][1] == "Paused" and tab.btn_resume.isVisibleTo(tab)
    assert "is paused" in tab.notice.text()
    w.tasks.event("job", "IDLE", {"job": {"id": job, "kind": "wipe", "state": "paused", "origin": "server"}})
    tab.btn_resume.click()
    assert w.backend.sent[-1][1] == "shred" and "resume" in w.backend.sent[-1][2]

    # it fails: the list waits, the tab says so
    job = w.db.task(tid)["job"]
    w.tasks.event("output", "IDLE", {"id": job, "text": "sda: write error\n"})
    w.tasks.event(
        "job",
        "IDLE",
        {
            "job": {
                "id": job,
                "kind": "wipe",
                "state": "failed",
                "origin": "server",
                "error": "one or more drives failed",
            }
        },
    )
    w.show_detail("IDLE")
    assert "failed" in tab.notice.text() and "sda: write error" in tab.log.toPlainText()
    assert tabs.tabText(tabs.indexOf(tab)).endswith("!")
    assert tab.btn_proceed.isVisibleTo(tab) and tab.btn_retry_active.isVisibleTo(tab)
    w.model.reload()
    statuses = {r["serial"]: r for r in w.model.rows}
    assert "task failed, check it" in statuses["IDLE"]["status"] and "2 task(s) planned" in statuses["IDLE"]["status"]
    tab.btn_proceed.click()
    assert w.backend.sent[-1][:2] == ("IDLE", "install")
    w.show_detail("IDLE")
    assert [r[1] for r in tab_rows(tab.previous)] == ["Failed"]

    # previous: Retry for the failed one, remove it
    tab.selected_id = tid
    tab._selected()
    assert tab.btn_retry.text() == "Retry" and tab.btn_retry.isEnabled()
    tab.btn_remove.click()
    assert w.db.task(tid) is None
    # clear scheduled
    assert w.db.get("IDLE")["tasks_shutdown"]
    press(monkeypatch, "Yes")
    tab.list_action.emit("clear_scheduled", "IDLE")
    assert w.tasks.queued("IDLE") == []

    # the last task cancelled: no switch-off, the box is cleared
    cur = w.tasks.current("IDLE")
    tab.selected_id = cur["id"]
    tab.btn_cancel.click()  # an installation: no question
    w.tasks.event(
        "job", "IDLE", {"job": {"id": cur["job"], "kind": "install", "state": "cancelled", "origin": "server"}}
    )
    assert not w.db.get("IDLE")["tasks_shutdown"]
    w.show_detail("IDLE")
    assert not tab.shutdown.isEnabled() and not tab.shutdown.isChecked()
    assert [r[1] for r in tab_rows(tab.previous)] == ["Cancelled"]
    tab.selected_id = cur["id"]
    tab._selected()
    assert tab.btn_retry.text() == "Retry"


def test_pause_and_cancel_buttons(win, monkeypatch):
    w = win
    w.tasks.add("IDLE", "wipe", {"passes": 1})
    select(w, "IDLE", "WIPING")
    w._update_buttons()
    assert w.btn_pause.isVisibleTo(w) and w.btn_pause.text() == "Pause" and not w.btn_resume.isVisibleTo(w)
    assert "Pause" in menu_texts(w) and "Cancel task" in menu_texts(w)
    w.btn_pause.click()
    assert w.backend.sent[-1][:2] == ("IDLE", "pause")
    w._update_buttons()
    assert not w.btn_pause.isVisibleTo(w)  # pausing
    # a running wipe: cancel asks first
    seen = press(monkeypatch, None)
    w.btn_cancel_task.click()
    assert "Cancel the wipe on 1 laptop(s)?" in seen["text"] and w.backend.sent[-1][1] == "pause"
    press(monkeypatch, "Yes")
    w.btn_cancel_task.click()
    assert w.backend.sent[-1][:2] == ("IDLE", "cancel")


def test_tasks_wait_for_run_when_the_setting_is_off(win, monkeypatch):
    w = win
    monkeypatch.setattr(gui.server_config, "set_value", lambda path, k, v: None)
    w.set_start_tasks(False)
    try:
        select(w, "IDLE")
        w.current = "IDLE"
        assert w._would_wait(["IDLE"])
        w.tasks.add("IDLE", "wipe", {"passes": 1})
        assert w.backend.sent == []  # waits
        w.show_detail("IDLE")
        tab = w.detail.tasks_tab
        assert tab.btn_run.isVisibleTo(tab) and "Run tasks" in tab.notice.text()
        tab.btn_run.click()
        assert w.backend.sent[-1][:2] == ("IDLE", "shred")
    finally:
        w.set_start_tasks(True)


def test_tasks_monitor(win, monkeypatch):
    w = win
    w.tasks.add("IDLE", "wipe", {"passes": 1})
    w.tasks.add("IDLE", "install", {"plan": {}})
    w.open_tasks_monitor()
    mon = w.monitor
    assert mon.isVisible() and not mon.isModal()
    assert mon.table.rowCount() == 1
    assert mon.table.item(0, 1).text().startswith("Wipe drives - 1x random data: Running")
    assert mon.table.item(0, 2).text() == "+1 more tasks scheduled"
    assert "(IDLE)" in mon.table.item(0, 0).text()
    # click opens the laptop's Tasks tab
    select(w, "OFF")
    mon.table.itemClicked.emit(mon.table.item(0, 1))
    assert w.current == "IDLE" and w.detail.tabs.currentWidget() is w.detail.tasks_tab
    mon.table.selectRow(0)
    assert mon.btn_pause.isEnabled() and mon.btn_clear.isEnabled() and not mon.btn_resume.isEnabled()
    mon.btn_pause.click()
    assert w.backend.sent[-1][:2] == ("IDLE", "pause")
    assert mon.table.item(0, 1).text().endswith("Pausing…")
    # cancel all: the scheduled one is removed, the running one cancelled on the laptop
    press(monkeypatch, "Yes")
    mon.cancel_all()
    assert w.backend.sent[-1][:2] == ("IDLE", "cancel") and w.tasks.queued("IDLE") == []
    job = w.tasks.current("IDLE")["job"]
    w.tasks.event("job", "IDLE", {"job": {"id": job, "kind": "wipe", "state": "cancelled", "origin": "server"}})
    mon.refresh()
    assert mon.table.rowCount() == 1 and mon.table.item(0, 1).text().startswith("All tasks ended")
    assert not mon.btn_cancel_all.isEnabled()
    mon.close()


def test_run_or_add_task_in_the_dialogs(win):
    dlg = gui.ShredDialog(None, [("IDLE", "m", ["sda"])], queued=False)
    ok = dlg.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
    assert ok.text() == "Run" and dlg.shutdown.text() == "Shut down when all tasks are done"
    assert not dlg.shutdown.isChecked()  # off unless asked for
    dlg = gui.ShredDialog(None, [("IDLE", "m", ["sda"])], queued=True)
    ok = dlg.findChild(QtWidgets.QDialogButtonBox).button(QtWidgets.QDialogButtonBox.Ok)
    assert ok.text() == "Add task"


def test_only_one_installation_per_laptop(win, monkeypatch):
    w = win
    w.tasks.add("IDLE", "install", {"plan": {}})
    select(w, "IDLE")
    w._update_buttons()
    assert not w.btn_install.isEnabled()
    warned = []
    monkeypatch.setattr(gui.QMessageBox, "warning", lambda parent, title, text: warned.append(text))
    w._add_tasks(["IDLE", "OFF"], "install", {"plan": {}})
    assert "IDLE: an installation is already planned or running" in warned[0] and "OFF: offline" in warned[0]
    assert len(w.tasks.planned("IDLE", "install")) == 1 and w.tasks.tasks("OFF") == []


def test_serial_column_hidden_with_labdoo_data(win):
    w = win
    col = [k for k, _l in devicelist.COLUMNS].index("serial")
    w._show_labdoo(True)
    assert w.table.isColumnHidden(col)
    w._show_labdoo(False)
    assert not w.table.isColumnHidden(col)
