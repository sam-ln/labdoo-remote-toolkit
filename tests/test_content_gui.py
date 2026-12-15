"""Educational Content Manager, Install dialog and the install actions in the main window."""

import copy
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from labdoo_rtk.server import content, contentgui, gui  # noqa: E402
from labdoo_rtk.server.db import Database  # noqa: E402

from content_fixture import IMAGE, FakeFtp, make_root  # noqa: E402
from fakes import LaptopJobs, connect  # noqa: E402
from sample_report import SAMPLE  # noqa: E402

PROBE = {
    "link": {"kind": "wifi", "band": "5"},
    "ram_free": 3 * 1024**3,
    "uefi": True,
    "disks": [
        {
            "name": "sda",
            "size_bytes": 500 * 10**9,
            "size": "500 GB",
            "type": "SSD",
            "model": "X",
            "is_boot_device": False,
        },
        {"name": "sdb", "size_bytes": 16 * 10**9, "size": "16 GB", "type": "USB", "is_boot_device": True},
    ],
}


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def process(timeout=0.3):
    t0 = time.time()
    while time.time() - t0 < timeout:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)


@pytest.fixture
def store(tmp_path):
    ftp = FakeFtp(make_root(str(tmp_path / "ftp"))["files"])
    s = content.Store(str(tmp_path / "content"), get=ftp.get, opener=ftp.opener)
    s.check_updates()
    s.download("image", IMAGE)
    s.download("list", "EN_1")
    t0 = time.time()
    while s.jobs.busy():
        assert time.time() - t0 < 20
        time.sleep(0.05)
    return s


class Cfg:
    token_generated = False
    port = 47810
    content_port = 47812
    fragment_mb = 1024
    path = "x.ini"
    db_path = ""
    token = "t"
    labdoo_online = False


def test_content_manager_lists_and_describes(app, store):
    dlg = contentgui.ContentManagerDialog(None, store, Cfg())
    names = {}
    for i in range(dlg.tree.topLevelItemCount()):
        row = dlg.tree.topLevelItem(i).data(0, gui.Qt.UserRole)
        if row:
            names[row["name"]] = dlg.tree.topLevelItem(i)
    assert set(names) == {IMAGE, "EN_1"}
    assert names[IMAGE].text(3) == "downloaded"
    names["EN_1"].setSelected(True)
    assert "English" in dlg.description.text() or "EN" in dlg.description.text()
    assert dlg.btn_delete.isEnabled() and dlg.btn_write.isEnabled() and not dlg.btn_download.isEnabled()
    dlg.close()


def make_dialog(store, probe_result=PROBE, installed=None):
    calls = []

    def probe(serial, media, cb, disk=None):
        calls.append((serial, media, disk))
        result = copy.deepcopy(probe_result)
        if media:
            result["media"] = media_result()
        cb(result, None)

    targets = [
        {
            "serial": "S1",
            "model": "T450",
            "labdoo_id": "000067212",
            "ip": "127.0.0.1",
            "report": copy.deepcopy(SAMPLE),
            "installed": installed,
        }
    ]
    dlg = contentgui.InstallDialog(None, store, Cfg(), targets, probe, lambda: None)
    process()
    return dlg, calls


def media_result():
    return [
        {
            "root": "/tmp/labdoo-rtk-media/sdc1/labdoo",
            "device": "/dev/sdc1",
            "label": "LABDOO",
            "fstype": "exfat",
            "usb_mbit": 480,
            "rotational": True,
            "images": [
                {
                    "name": IMAGE,
                    "path": f"GENERIC_images/{IMAGE}",
                    "meta": ["disk"],
                    "parts": [
                        {"part": "sda1", "fs": "vfat", "slices": [{"name": "sda1.vfat-ptcl-img.gz.aa", "size": 10**9}]}
                    ],
                }
            ],
            "lists": [
                {"list": "EN_1", "langs": [{"lang": "EN", "homepages": "", "items": []}], "missing": [], "info": ""}
            ],
        }
    ]


def test_install_dialog_plan_estimate_and_confirm(app, store):
    dlg, calls = make_dialog(store)
    assert calls == [("S1", False, None)]
    assert dlg.host_edits["S1"].text() == "labdoo-000067212"
    # the image is preselected on a laptop without an installation
    assert dlg.image.currentText() == IMAGE
    dlg.lst.setCurrentIndex(1)
    assert "Time needed" in dlg.estimate.text() and "Wi-Fi 5 GHz" in dlg.estimate.text()
    # the boot stick is not offered
    combo = dlg.disk_combos["S1"]
    assert [combo.itemData(i)["name"] for i in range(combo.count())] == ["sda"]
    ok = dlg.buttons.button(QtWidgets.QDialogButtonBox.Ok)
    assert not ok.isEnabled()  # erasing not confirmed
    dlg.erase.setChecked(True)
    assert ok.isEnabled()
    p = dlg.params("S1")
    assert p["disk"] == "sda" and p["source"] == "server" and p["port"] == 47812
    assert p["plan"]["image"]["name"] == IMAGE and p["plan"]["content"]["list"] == "EN_1"
    assert p["fragment"] == 1024 * 1024 * 1024 and p["hostname"] == "labdoo-000067212"
    # content only: nothing to confirm
    dlg.image.setCurrentIndex(0)
    assert not dlg.erase.isVisible() and ok.isEnabled()
    assert dlg.params("S1")["plan"]["image"] is None


def test_install_dialog_warnings(app, store):
    bad = dict(PROBE, uefi=False, ram_free=600 * 1024**2)
    dlg, _calls = make_dialog(store, bad)
    text = dlg.warnings.text()
    assert "UEFI" in text and "RAM" in text and "at most 320 MB" in text
    dlg.fragment.setValue(256)
    assert "RAM" not in dlg.warnings.text()


def test_install_dialog_from_a_drive(app, store):
    dlg, calls = make_dialog(store)
    dlg.src_drive.setChecked(True)
    process()
    assert calls[-1] == ("S1", True, "sda")  # the target disk is not searched
    assert "LABDOO" in dlg.drive_combo.currentText()
    assert dlg.image.currentText() == IMAGE
    dlg.lst.setCurrentIndex(1)
    dlg.erase.setChecked(True)
    p = dlg.params("S1")
    assert p["source"] == "drive" and p["media"] == "/tmp/labdoo-rtk-media/sdc1/labdoo"
    assert p["plan"]["image"]["parts"][0]["part"] == "sda1"
    assert "USB 2" in dlg.estimate.text()


# ---------------------------------------------------------------- main window


class Backend(LaptopJobs):
    def __init__(self):
        self.start_job("BUSY", "install")
        self.progress = {"BUSY": 0.4}
        self.eta = {"BUSY": 300}
        self.install = {
            "BUSY": {
                "step": "writing sda2",
                "item": "sda2.ext4-ptcl-img.gz.ab",
                "fragment": 3,
                "fragments": 9,
                "fragments_left": 7,
                "bytes_done": 3 * 10**9,
                "bytes_total": 9 * 10**9,
                "rate": 11.5e6,
            }
        }
        self.stages = {"BUSY": "installing", "IDLE": "done"}
        self.sent = []

    def online(self):
        return {"IDLE", "BUSY"}

    def is_online(self, s):
        return s in self.online()

    def send_command(self, serial, action, command_id=None, **params):
        self.sent.append((serial, action, params))
        return command_id or f"id{len(self.sent)}"


@pytest.fixture
def win(app, tmp_path, monkeypatch, store):
    monkeypatch.setattr(gui.MainWindow, "_startup_labdoo", lambda self: None)
    db = Database(str(tmp_path / "d.sqlite3"))
    for s in ("IDLE", "BUSY"):
        db.touch(s, "h", "127.0.0.1")
        db.update_report(s, copy.deepcopy(SAMPLE))
    db.set_stage("BUSY", "installing", "writing sda2")
    w = gui.MainWindow(Cfg(), db, Backend(), gui.Bridge(), store=store)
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


def test_install_buttons_and_progress(win):
    w = win
    select(w, "BUSY")
    assert not w.btn_install.isVisible()  # installs (no task of the list here: nothing to pause)
    assert w.detail.install_box.isVisible()
    text = w.detail.install_label.text()
    assert "Writing partition sda2" in text and "Fragment 3 of 9 - 7 to go" in text and "11.5 MB/s" in text
    select(w, "IDLE")
    assert w.btn_install.isVisible() and w.btn_install.isEnabled() and not w.btn_pause.isVisible()
    assert not w.detail.install_box.isVisible()


def test_install_sends_the_plan(win, monkeypatch):
    w = win
    select(w, "IDLE")

    def fake_exec(dlg):
        w.on_event("command_done", "IDLE", {"id": f"id{len(w.backend.sent)}", "result": PROBE})
        process(0.1)
        dlg.lst.setCurrentIndex(1)
        dlg.erase.setChecked(True)
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(contentgui.InstallDialog, "exec", fake_exec)
    w.do_install()
    probe, sent = w.backend.sent[0], w.backend.sent[-1]
    assert probe[1] == "install_probe"
    assert sent[1] == "install" and sent[2]["disk"] == "sda" and sent[2]["plan"]["content"]["list"] == "EN_1"


def test_paused_installation_resumes_from_its_checkpoint(win):
    """Resuming is done through the paused task, not from the context menu."""
    w = win
    tid = w.tasks.add("IDLE", "install", {"plan": {"image": {"name": IMAGE}}, "port": 47812})
    job = w.db.task(tid)["job"]
    state = {"id": "x", "finished": False, "plan": {"image": {"name": IMAGE}}, "done": ["partition"]}
    w.tasks.event("checkpoint", "IDLE", {"id": job, "state": state})
    w.tasks.event("job", "IDLE", {"job": {"id": job, "kind": "install", "state": "paused", "origin": "server"}})
    select(w, "IDLE")
    assert "Resume installation" not in [a.text() for a in w.context_menu(["IDLE"]).actions()]
    w._update_buttons()
    assert w.btn_resume.isVisible()
    w.btn_resume.click()
    serial, action_name, params = w.backend.sent[-1]
    assert (serial, action_name) == ("IDLE", "install")
    assert params["resume"]["id"] == "x" and params["resume_of"] == job and params["port"] == 47812


def test_content_events_show_progress_and_notify(win, monkeypatch):
    w = win
    notes = []
    monkeypatch.setattr(w, "_notify", lambda title, text: notes.append(text))
    w.on_event("content_queued", "", {"title": "Download EN_1"})
    w.on_event(
        "content_finished",
        "",
        {
            "title": "Download EN_1",
            "error": None,
            "last": True,
            "downloads": [{"title": "Download EN_1", "error": None}],
        },
    )
    assert "Finished: Download EN_1" in w.statusBar().currentMessage()
    assert not w.content_label.isVisible()
    assert notes == ["All downloads are finished."]
    # a list update alone: no notification
    w.on_event("content_finished", "", {"title": "Check for updates", "error": None, "last": True, "downloads": []})
    # stopped: none either
    w.on_event(
        "content_finished",
        "",
        {
            "title": "Download X",
            "error": "Stopped",
            "last": True,
            "downloads": [{"title": "Download X", "error": "Stopped"}],
        },
    )
    assert len(notes) == 1
    w.on_event(
        "content_finished",
        "",
        {
            "title": "Download X",
            "error": "404",
            "last": True,
            "downloads": [{"title": "Download EN_1", "error": None}, {"title": "Download X", "error": "404"}],
        },
    )
    assert notes[-1].startswith("1 of 2 downloads failed")


def test_jobs_report_downloads_on_the_last_job():
    events = []
    jobs = content.Jobs(lambda kind, info: events.append((kind, info)))
    gate = __import__("threading").Event()
    jobs.add("Check for updates", lambda job: gate.wait(5))
    jobs.add("Download A", lambda job: None, download=True)
    jobs.add("Download B", lambda job: (_ for _ in ()).throw(RuntimeError("bad")), download=True)
    gate.set()
    t0 = time.time()
    while jobs.busy() or len([e for e in events if e[0] == "finished"]) < 3:
        assert time.time() - t0 < 5
        time.sleep(0.01)
    done = [info for kind, info in events if kind == "finished"]
    assert [d["downloads"] for d in done[:2]] == [[], []]
    assert done[2]["last"] and done[2]["downloads"] == [
        {"title": "Download A", "error": None},
        {"title": "Download B", "error": "bad"},
    ]


def test_manual_images_in_manager_and_install_dialog(app, store):
    from content_fixture import MBR_IMAGE, make_manual

    make_manual(store.root)
    dlg = contentgui.ContentManagerDialog(None, store, Cfg())
    rows = {}
    for i in range(dlg.tree.topLevelItemCount()):
        row = dlg.tree.topLevelItem(i).data(0, gui.Qt.UserRole)
        if row:
            rows[row["name"]] = dlg.tree.topLevelItem(i)
    assert rows[MBR_IMAGE].text(3) == "added manually" and rows[IMAGE].text(3) == "downloaded"
    rows[MBR_IMAGE].setSelected(True)
    assert dlg.btn_write.isEnabled() and dlg.btn_delete.isEnabled() and not dlg.btn_download.isEnabled()
    assert "Added by hand" in dlg.description.text()
    dlg.close()

    ilg, _calls = make_dialog(store)
    labels = [ilg.image.itemText(i) for i in range(ilg.image.count())]
    assert f"{MBR_IMAGE} (added manually)" in labels
    assert ilg.image.currentText() == IMAGE  # the downloaded image is preselected
    ilg.image.setCurrentIndex(labels.index(f"{MBR_IMAGE} (added manually)"))
    assert "legacy BIOS mode only" in ilg.description.text()
    assert "switch the BIOS to legacy mode" in ilg.warnings.text()  # the laptop started in UEFI mode
    assert ilg.params("S1")["plan"]["image"]["boot"]["table"] == "dos"
    # a laptop in legacy BIOS mode: fine for this image
    ilg2, _c = make_dialog(store, dict(PROBE, uefi=False))
    ilg2.image.setCurrentIndex(labels.index(f"{MBR_IMAGE} (added manually)"))
    assert "UEFI" not in ilg2.warnings.text() and "legacy" not in ilg2.warnings.text()


def test_needs_new_client():
    from labdoo_rtk.server.contentgui import needs_new_client

    gpt = {"boot": {"table": "gpt"}, "parts": [{"fs": "ext4"}], "meta": ["sda-pt.sf"]}
    assert not needs_new_client(gpt) and not needs_new_client(None)
    assert needs_new_client({**gpt, "parts": [{"fs": "dd"}, {"fs": "ext4"}]})
    assert needs_new_client({**gpt, "boot": {"table": "dos"}})
    assert needs_new_client({**gpt, "meta": ["swappt-sda5.info"]})


def test_estimate_unknown_link_speed():
    from labdoo_rtk.server import estimate

    rate, text = estimate.link_rate({"kind": "ethernet", "speed_mbit": -1})
    assert rate > 0 and "Mbit" not in text
    rate, _text = estimate.link_rate({"kind": "wifi", "band": "5", "bitrate_mbit": 0})
    assert rate > 0


def test_content_manager_shows_downloads(app, store):
    import threading

    dlg = contentgui.ContentManagerDialog(None, store, Cfg())

    def row(name):
        for i in range(dlg.tree.topLevelItemCount()):
            it = dlg.tree.topLevelItem(i)
            if (it.data(0, gui.Qt.UserRole) or {}).get("name") == name:
                return it

    gate = threading.Event()
    store.jobs.add("blocker", lambda job: gate.wait(10))
    store.download("list", "EN_1")
    dlg._poll()
    assert row("EN_1").text(3) == "waiting to download"
    gate.set()
    while store.jobs.busy():
        process()
    # a running download shows its share in its row
    job = content.Job("Download EN_1", None, download=True, key=("list", "EN_1"))
    job.total, job.done = 200, 90
    store.jobs.current = job
    dlg.refresh()
    dlg._poll()
    assert row("EN_1").text(3) == "downloading 45 %"
    assert not dlg.btn_download.isEnabled()
    store.jobs.current = None
    dlg.close()


def test_install_dialog_greys_out_downloads(app, store):
    import threading

    gate = threading.Event()
    store.jobs.add("blocker", lambda job: gate.wait(10))
    store.download("list", "EN_1")
    store.download("image", IMAGE)
    try:
        dlg, _calls = make_dialog(store)
        for combo, name in ((dlg.image, IMAGE), (dlg.lst, "EN_1")):
            texts = [combo.itemText(i) for i in range(combo.count())]
            assert f"{name} - still downloading" in texts and name not in texts
            i = texts.index(f"{name} - still downloading")
            assert not combo.model().item(i).isEnabled()
        assert dlg.image.currentIndex() == 0 and dlg.lst.currentIndex() == 0
        with pytest.raises(ValueError, match="still downloading"):
            store.plan(None, "EN_1")
    finally:
        gate.set()
    while store.jobs.busy():
        process()
    dlg._downloads_changed()
    assert dlg.lst.findText("EN_1") > 0 and dlg.image.findText(IMAGE) > 0
    dlg.close()


def test_wifi_detected_by_adapter_type(monkeypatch):
    from labdoo_rtk.server import estimate

    text = (
        "Hardware Port: Ethernet\nDevice: en0\nEthernet Address: aa\n\n"
        "Hardware Port: Wi-Fi\nDevice: en1\nEthernet Address: bb\n"
    )
    assert estimate.mac_hardware_ports(text) == {"en0": "other", "en1": "wifi"}
    import psutil
    from types import SimpleNamespace

    monkeypatch.setattr(psutil, "net_if_addrs", lambda: {"wlan0": [SimpleNamespace(address="127.0.0.1")]})
    monkeypatch.setattr(psutil, "net_if_stats", lambda: {"wlan0": SimpleNamespace(speed=300)})
    monkeypatch.setattr(estimate, "is_wifi", lambda iface: True)
    monkeypatch.setattr(estimate, "wifi_details", lambda iface: {})  # e.g. netsh without location permission
    link = estimate.server_link("127.0.0.1")
    assert link["kind"] == "wifi" and link["bitrate_mbit"] == 300.0
    assert estimate.link_rate(link)[1] == "Wi-Fi (300 Mbit/s)"
    monkeypatch.setattr(estimate, "is_wifi", lambda iface: None)  # unknown: not called a cable
    assert estimate.server_link("127.0.0.1")["kind"] is None
