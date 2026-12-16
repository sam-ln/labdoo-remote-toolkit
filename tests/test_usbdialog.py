"""The USB boot media dialog: what it flashes, writes and ejects, driven
through its buttons with the disk and stick functions replaced."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from labdoo_rtk.server import flash, stick, usbdialog  # noqa: E402

QMessageBox = QtWidgets.QMessageBox


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Calls(list):
    def __call__(self, name):
        return [c for c in self if c[0] == name]


@pytest.fixture
def env(app, monkeypatch, tmp_path):
    """A Linux server running as root with one plain 16 GB stick that holds
    a Labtix image; every disk operation is recorded instead of done."""
    calls = Calls()
    state = {
        "disks": [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000)],
        "targets": [stick.Target("raw-disk", "/dev/sdz", "Stick", current="")],
        "labtix_on_ventoy": [],
    }
    monkeypatch.setattr(flash, "usb_disks", lambda: list(state["disks"]))
    monkeypatch.setattr(stick, "discover", lambda extra=(), disks=None: list(state["targets"]))
    monkeypatch.setattr(flash, "can_install_ventoy", lambda: True)
    monkeypatch.setattr(stick, "IS_WINDOWS", False)
    monkeypatch.setattr(stick, "IS_MAC", False)
    monkeypatch.setattr(stick, "is_admin", lambda: True)
    monkeypatch.setattr(flash, "ventoy_cached", lambda: None)
    monkeypatch.setattr(flash, "cached_iso", lambda *a, **k: None)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))

    def download_release_iso(progress=None, cancel=None, on_bytes=None, **k):
        calls.append(("download_release_iso",))
        return "/cache/labtix.iso"

    def fetch_ventoy(progress=None, cancel=None, on_bytes=None, **k):
        calls.append(("fetch_ventoy",))
        return "/cache/Ventoy2Disk.sh"

    def write_image(path, disk, progress=None, cancel=None, **k):
        calls.append(("write_image", path, disk.path, cancel() if cancel else None))

    def ventoy_flash(tool, path, disk, progress=None, cancel=None, install=True, replace=None, **k):
        calls.append(("ventoy_flash", tool, path, disk.path, install, replace))
        return None

    monkeypatch.setattr(flash, "download_release_iso", download_release_iso)
    monkeypatch.setattr(flash, "fetch_ventoy", fetch_ventoy)
    monkeypatch.setattr(flash, "write_image", write_image)
    monkeypatch.setattr(flash, "ventoy_flash", ventoy_flash)
    monkeypatch.setattr(flash, "ventoy_labtix_isos", lambda disk: list(state["labtix_on_ventoy"]))
    monkeypatch.setattr(flash, "eject", lambda disk: calls.append(("eject", disk.path)))
    monkeypatch.setattr(stick, "write", lambda t, text: calls.append(("write", t.path, text)))
    monkeypatch.setattr(usbdialog, "local_ipv4_addresses", lambda: ["192.168.0.35", "10.0.0.7"])

    class C:
        port = 47810
        token = "tok123"
        path = str(tmp_path / "labdoo-server.ini")
        cert = type("Cert", (), {"fingerprint": "ab" * 32})()

    state["cfg"] = C
    state["tmp"] = tmp_path
    return calls, state


def answer(monkeypatch, accept=True, pick=0):
    """Answer every message box: accept with the pick-th accepting button,
    or reject. Records the boxes' texts."""
    asked = []
    accepting = (QMessageBox.AcceptRole, QMessageBox.YesRole)

    def exec_(box):
        asked.append(box.text())
        if accept:
            buttons = [b for b in box.buttons() if box.buttonRole(b) in accepting]
        else:
            buttons = [b for b in box.buttons() if box.buttonRole(b) not in accepting]
        buttons[pick if accept else 0].click()
        return box.standardButton(box.clickedButton())

    def question(parent, title, text, buttons=QMessageBox.Ok, default=None):
        asked.append(text)
        if not accept:
            return QMessageBox.Cancel
        return QMessageBox.Yes if buttons & QMessageBox.Yes else QMessageBox.Ok

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return asked


def opened(app, state):
    d = usbdialog.UsbDialog(None, state["cfg"]())
    d.refresh_all()
    app.processEvents()
    return d


def finish(app, d):
    """Let the running job and the ones it starts end."""
    for _ in range(5):
        if d.job is None:
            break
        d.job.wait()
        app.processEvents()
    assert d.job is None


def test_direct_flash_downloads_and_writes_after_asking(app, env, monkeypatch):
    calls, state = env
    asked = answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.btn_flash.click()
    finish(app, d)
    assert len(asked) == 1 and "/dev/sdz" in asked[0]
    assert calls("download_release_iso") and calls("write_image") == [
        ("write_image", "/cache/labtix.iso", "/dev/sdz", False)
    ]


def test_declined_erase_writes_nothing(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=False)
    d = opened(app, state)
    d.btn_flash.click()
    finish(app, d)
    assert not calls("write_image") and not calls("download_release_iso")


def test_flash_from_iso_file(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    iso = state["tmp"] / "own.iso"
    d = opened(app, state)
    d.src_file.setChecked(True)
    d.iso_path.setText(str(iso))
    d.btn_flash.click()  # the file does not exist
    finish(app, d)
    assert not calls("write_image")
    iso.write_bytes(b"x")
    d.btn_flash.click()
    finish(app, d)
    assert calls("write_image") == [("write_image", str(iso), "/dev/sdz", False)] and not calls("download_release_iso")


def test_install_ventoy_downloads_it_after_asking(app, env, monkeypatch):
    calls, state = env
    asked = answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.m_ventoy.setChecked(True)
    d.btn_flash.click()
    finish(app, d)
    assert len(asked) == 2  # erase, download Ventoy
    assert calls("fetch_ventoy") and calls("ventoy_flash") == [
        ("ventoy_flash", "/cache/Ventoy2Disk.sh", "/cache/labtix.iso", "/dev/sdz", True, None)
    ]


def test_add_to_ventoy_replaces_or_keeps(app, env, monkeypatch):
    calls, state = env
    state["disks"] = [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000, True)]
    state["labtix_on_ventoy"] = ["/mnt/v/Labtix_old.iso"]
    for pick, replace in ((0, True), (1, False)):
        calls.clear()
        asked = answer(monkeypatch, accept=True, pick=pick)
        d = opened(app, state)
        assert d.m_ventoy.isChecked()  # a Ventoy stick preselects Ventoy
        d.btn_flash.click()
        finish(app, d)
        assert len(asked) == 1 and "Labtix_old.iso" in asked[0]
        assert not calls("fetch_ventoy")
        assert calls("ventoy_flash") == [("ventoy_flash", None, "/cache/labtix.iso", "/dev/sdz", False, replace)]


def test_flash_needs_root_on_linux(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    monkeypatch.setattr(stick, "is_admin", lambda: False)
    d = opened(app, state)
    d.btn_flash.click()
    finish(app, d)
    assert not calls("write_image") and "sudo" in d.status.text()


def test_cancel_reaches_the_running_flash(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    import threading

    release = threading.Event()

    def slow_write(path, disk, progress=None, cancel=None, **k):
        release.wait(5)
        calls.append(("write_image", path, disk.path, cancel()))

    monkeypatch.setattr(flash, "write_image", slow_write)
    d = opened(app, state)
    d.btn_flash.click()
    for _ in range(50):  # the download step ends at once
        app.processEvents()
        if calls("download_release_iso"):
            break
    d.btn_cancel.click()
    release.set()
    finish(app, d)
    assert calls("write_image")[0][3] is True


def test_write_configuration(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("Labdoo Net")
    d.psk.setText("secret123")
    d.btn_write.click()
    finish(app, d)
    ((_, path, text),) = calls("write")
    assert path == "/dev/sdz"
    for line in (
        "token = tok123",
        "port = 47810",
        "ssid = Labdoo Net",
        "psk = secret123",
        "fingerprint = " + "ab" * 32,
    ):
        assert line in text
    # the Wi-Fi values are offered again next time
    e = opened(app, state)
    assert (e.ssid.text(), e.psk.text()) == ("Labdoo Net", "secret123")


def test_write_needs_a_wifi_name(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("")
    d.btn_write.click()
    finish(app, d)
    assert not calls("write")


def test_save_configuration_to_file(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    out = state["tmp"] / "labdoo-client.ini"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(out), "")))
    d = opened(app, state)
    d.ssid.setText("Labdoo Net")
    d.act_save.trigger()
    text = out.read_text()
    assert "token = tok123" in text and "ssid = Labdoo Net" in text
    assert str(out) in d.status.text()


def test_eject(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.btn_eject.click()
    finish(app, d)
    assert calls("eject") == [("eject", "/dev/sdz")]


# ---------------------------------------------------------------- the agreed behaviour


def configured(path="/dev/sdz"):
    return stick.Target("raw-disk", path, "Stick", current="[server]\nhost = 1.2.3.4\n")


def test_method_follows_the_stick(app, env, monkeypatch):
    calls, state = env
    d = opened(app, state)
    assert d.m_direct.isChecked() and d.m_ventoy.text().startswith("Download and install Ventoy")
    state["disks"] = [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000, True)]
    d.refresh_all()
    assert d.m_ventoy.isChecked() and d.m_ventoy.text().startswith("Add to Ventoy")
    # without Ventoy (macOS) there is no method choice, even for a Ventoy stick
    monkeypatch.setattr(flash, "can_install_ventoy", lambda: False)
    state["disks"] = [flash.Disk("/dev/sdy", -1, "Other", 16_000_000_000, True)]
    d.refresh_all()
    assert not d.method_box.isVisibleTo(d) and d.m_direct.isChecked()


def test_labels_say_what_is_downloaded(app, env, monkeypatch):
    calls, state = env
    d = opened(app, state)
    assert d.src_release.text().startswith("Download from GitHub")
    monkeypatch.setattr(flash, "cached_iso", lambda *a, **k: "/cache/labtix.iso")
    monkeypatch.setattr(flash, "ventoy_cached", lambda: "/cache/Ventoy2Disk.sh")
    d.refresh_all()
    assert d.src_release.text().startswith("Use the downloaded") and d.m_ventoy.text().startswith("Install Ventoy")


def test_big_disk_notice(app, env):
    calls, state = env
    d = opened(app, state)
    assert not d.big_notice.isVisibleTo(d)
    state["disks"] = [flash.Disk("/dev/sdz", -1, "Disk", 500_000_000_000)]
    d.refresh_all()
    assert d.big_notice.isVisibleTo(d)


def test_this_server_writes_all_addresses_and_the_pin(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("Lab")
    assert d.this_server.isChecked() and not d.server_box.isVisibleTo(d)
    d.btn_write.click()
    finish(app, d)
    text = calls("write")[-1][2]
    assert "hosts = 192.168.0.35, 10.0.0.7" in text and "fingerprint = " + "ab" * 32 in text
    assert "token = tok123" in text and "port = 47810" in text and "stress_seconds" not in text


def test_other_server(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("Lab")
    d.this_server.setChecked(False)
    # prefilled with this server's values; no pin for another server
    assert d.server_box.isVisibleTo(d) and d.token.text() == "tok123" and d.port.value() == 47810
    assert d.host.currentText() == "192.168.0.35"
    assert not d.pin.isEnabled() and not d.pin.isChecked()
    d.host.setCurrentText("10.9.8.7")
    d.port.setValue(5000)
    d.token.setText("other")
    d.btn_write.click()
    finish(app, d)
    text = calls("write")[-1][2]
    assert "hosts = 10.9.8.7" in text and "port = 5000" in text and "token = other" in text
    assert "fingerprint = \n" in text
    # back to this server: the pin choice comes back
    d.this_server.setChecked(True)
    assert d.pin.isEnabled() and d.pin.isChecked()


def test_lan_only(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("Lab")
    d.psk.setText("secret")
    d.lan_only.setChecked(True)
    assert not d.ssid.isEnabled() and not d.psk.isEnabled() and d.ssid.text() == "Lab"
    d.btn_write.click()
    finish(app, d)
    assert "\n[wifi]\n" not in calls("write")[-1][2]
    d.lan_only.setChecked(False)
    assert d.ssid.isEnabled() and d.psk.text() == "secret"


def test_settings_are_remembered(app, env, monkeypatch):
    calls, state = env
    iso = state["tmp"] / "own.iso"
    iso.write_bytes(b"x")
    state["disks"] = [flash.Disk("/dev/sdy", -1, "A", 8_000_000_000), flash.Disk("/dev/sdz", -1, "B", 16_000_000_000)]
    d = opened(app, state)
    d.src_file.setChecked(True)
    d.iso_path.setText(str(iso))
    d.disk_combo.setCurrentIndex(1)
    d.lan_only.setChecked(True)
    d.ssid.setText("Lab")
    d.psk.setText("secret123")
    d.pin.setChecked(False)
    d.this_server.setChecked(False)
    d.host.setCurrentText("10.9.8.7")
    d.port.setValue(5000)
    d.token.setText("other")
    d.eject_after.setChecked(False)
    d.close()
    e = opened(app, state)
    assert e.src_file.isChecked() and e.iso_path.text() == str(iso) and e.disk_combo.currentIndex() == 1
    assert e.lan_only.isChecked() and (e.ssid.text(), e.psk.text()) == ("Lab", "secret123")
    assert not e.this_server.isChecked() and (e.host.currentText(), e.port.value(), e.token.text()) == (
        "10.9.8.7",
        5000,
        "other",
    )
    assert not e.eject_after.isChecked()
    e.this_server.setChecked(True)
    assert not e.pin.isChecked()
    # a file that is gone is not offered again
    e.close()
    iso.unlink()
    assert opened(app, state).iso_path.text() == ""


def test_selection_kept_when_sticks_change(app, env):
    calls, state = env
    a, b = flash.Disk("/dev/sdy", -1, "A", 8_000_000_000), flash.Disk("/dev/sdz", -1, "B", 16_000_000_000)
    state["disks"] = [a, b]
    d = opened(app, state)
    d.disk_combo.setCurrentIndex(1)
    state["disks"] = [flash.Disk("/dev/sdx", -1, "C", 8_000_000_000), a, b]
    d.refresh_all()
    assert d._disk().path == "/dev/sdz"
    state["disks"] = [a]
    d.refresh_all()
    assert d._disk().path == "/dev/sdy"


def test_sticks_are_found_by_themselves(app, env):
    calls, state = env
    state["disks"] = []
    d = opened(app, state)
    d.show()
    assert d._disk() is None
    state["disks"] = [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000)]
    d._poll()
    d._scan.wait()
    app.processEvents()
    assert d._disk().path == "/dev/sdz" and d.btn_write.isEnabled()
    d.close()


def test_stick_without_labtix(app, env):
    calls, state = env
    state["targets"] = []
    d = opened(app, state)
    assert not d.btn_write.isEnabled() and d.write_notice.isVisibleTo(d) and "Step 1" in d.write_notice.text()


def test_several_targets_ask_which_one(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    state["disks"] = [flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000, True, ("/media/x/Ventoy",))]
    state["targets"] = [
        stick.Target("iso-file", "/media/x/Ventoy/Labtix_a.iso", "a", current=""),
        stick.Target("iso-file", "/media/x/Ventoy/Labtix_b.iso", "b", current=""),
        stick.Target("iso-file", "/media/other/Labtix_c.iso", "c", current=""),  # another drive
    ]
    d = opened(app, state)
    d.ssid.setText("Lab")
    assert d.btn_write.text() == "Select target…"
    d.btn_write.click()
    menu = [m for m in d.findChildren(QtWidgets.QMenu) if m.isVisible()][-1]
    shown = [x.text() for x in menu.actions()]
    menu.actions()[1].trigger()
    finish(app, d)
    assert len(shown) == 2 and "Labtix_b.iso" in shown[1]
    assert [c[1] for c in calls("write")] == ["/media/x/Ventoy/Labtix_b.iso"]


def test_overwrite_asks_first(app, env, monkeypatch):
    calls, state = env
    state["targets"] = [configured()]
    asked = answer(monkeypatch, accept=False)
    d = opened(app, state)
    d.ssid.setText("Lab")
    d.btn_write.click()
    finish(app, d)
    assert len(asked) == 1 and not calls("write")
    answer(monkeypatch, accept=True)
    d.btn_write.click()
    finish(app, d)
    assert calls("write")


def test_eject_after_configuring(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("Lab")
    assert d.eject_after.isChecked()
    d.btn_write.click()
    finish(app, d)
    assert [c[0] for c in calls if c[0] in ("write", "eject")] == ["write", "eject"]
    assert d.status.text() == "USB device has been configured successfully."
    calls.clear()
    d.eject_after.setChecked(False)
    d.btn_write.click()
    finish(app, d)
    assert not calls("eject") and "Safely eject" in d.status.text()


def test_failed_eject_warns(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda parent, title, text, *a: warned.append(text)))

    def refuse(disk):
        raise flash.FlashError("busy")

    monkeypatch.setattr(flash, "eject", refuse)
    d = opened(app, state)
    d.ssid.setText("Lab")
    d.btn_write.click()
    finish(app, d)
    assert calls("write") and len(warned) == 1 and "busy" in warned[0]
    d.btn_eject.click()
    finish(app, d)
    assert len(warned) == 2


def test_configure_existing_iso(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    iso = str(state["tmp"] / "Labtix.iso")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (iso, "")))
    monkeypatch.setattr(stick, "probe_iso", lambda p: stick.Target("iso-file", p, p, current=""))
    d = opened(app, state)
    d.ssid.setText("Lab")
    d.act_iso.trigger()
    finish(app, d)
    assert [c[1] for c in calls("write")] == [iso] and iso in d.status.text() and not calls("eject")


def test_inputs_locked_while_a_job_runs(app, env, monkeypatch):
    calls, state = env
    import threading

    go = threading.Event()
    d = opened(app, state)
    d._run(lambda progress, cancel: go.wait(5), lambda r, e: None, "test")
    assert not d.body.isEnabled() and d.btn_cancel.isVisibleTo(d) and d.btn_close.isEnabled()
    go.set()
    finish(app, d)
    assert d.body.isEnabled() and not d.btn_cancel.isVisibleTo(d)


def test_failed_flash_refreshes(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)

    def broken(path, disk, progress=None, cancel=None, **k):
        state["targets"] = []
        raise flash.FlashError("I/O error")

    monkeypatch.setattr(flash, "write_image", broken)
    d = opened(app, state)
    d.btn_flash.click()
    finish(app, d)
    assert "I/O error" in d.status.text() and not d.btn_write.isEnabled()


def test_closed_dialog_reports_when_done(app, env, monkeypatch):
    calls, state = env
    import threading

    d = opened(app, state)
    d.show()
    ended = []
    d.background_done.connect(lambda text, failed: ended.append((text, failed)))
    for cancel in (False, True):
        go = threading.Event()
        d.show()
        d._run(lambda progress, c: go.wait(5) and None, lambda r, e: d._message("done"), "test")
        d.close()  # hides; the job goes on
        assert d.running() and not d.isVisible()
        if cancel:
            d.cancel_job()
        go.set()
        finish(app, d)
    assert ended == [("done", False)]


def main_window(app, state):
    from labdoo_rtk.server import gui
    from labdoo_rtk.server.db import Database

    class Backend:
        def online(self):
            return set()

        def is_online(self, s):
            return False

    cfg = state["cfg"]()
    cfg.db_path = ""
    cfg.token_generated = False
    w = gui.MainWindow(cfg, Database(str(state["tmp"] / "d.sqlite3")), Backend(), gui.Bridge())
    return gui, w


def test_windows_asks_for_admin_rights_before_opening(app, env, monkeypatch):
    calls, state = env
    monkeypatch.setattr(stick, "IS_WINDOWS", True)
    monkeypatch.setattr(stick, "is_admin", lambda: False)
    restarts = []
    monkeypatch.setattr(stick, "relaunch_as_admin", lambda extra=(): restarts.append(list(extra)) or False)
    gui, w = main_window(app, state)
    assert usbdialog.needs_elevation()  # the buttons carry the UAC shield (drawn on Windows only)
    w.generate_client_config()  # UAC declined
    assert restarts == [["--usb-dialog"]] and w.usb_dialog is None and w.statusBar().currentMessage()
    quit_calls = []
    monkeypatch.setattr(stick, "relaunch_as_admin", lambda extra=(): True)
    monkeypatch.setattr(
        gui.QApplication, "instance", staticmethod(lambda: type("A", (), {"quit": lambda: quit_calls.append(1)}))
    )
    w.generate_client_config()
    assert quit_calls and w.usb_dialog is None
    # with the rights there is nothing to ask and no shield
    monkeypatch.setattr(stick, "is_admin", lambda: True)
    assert usbdialog.elevation_icon().isNull()
    w.generate_client_config()
    assert w.usb_dialog is not None and w.usb_dialog.isVisible()
    w.usb_dialog.close()
    w.close()


def test_quitting_while_a_stick_is_written(app, env, monkeypatch):
    import threading

    calls, state = env
    gui, w = main_window(app, state)
    w.show()
    w.generate_client_config()
    d = w.usb_dialog
    go = threading.Event()
    cancelled = []

    def work(progress, cancel):
        while not go.is_set() and not cancel():
            go.wait(0.05)
        cancelled.append(cancel())

    d._run(work, lambda r, e: None, "test")
    d.close()
    picks = iter(["Continue job", "Show job", "Cancel job"])

    def exec_(box):
        name = next(picks)
        [b for b in box.buttons() if b.text() == name][0].click()
        return 0

    monkeypatch.setattr(QMessageBox, "exec", exec_)
    w.close()  # continue: the server keeps running
    assert w.isVisible() and d.running() and not d.isVisible()
    w.close()  # show the job
    assert w.isVisible() and d.isVisible()
    w.close()  # cancel the job, then quit
    finish(app, d)
    assert not w.isVisible() and cancelled == [True]


def test_swapped_stick_is_not_written(app, env, monkeypatch):
    calls, state = env
    answer(monkeypatch, accept=True)
    d = opened(app, state)
    d.ssid.setText("Lab")
    # another stick under the same device name since the last look
    state["disks"] = [flash.Disk("/dev/sdz", -1, "Other", 64_000_000_000)]
    for button in (d.btn_flash, d.btn_write):
        d.disk_combo.setCurrentIndex(0)
        d.disks[0] = flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000)
        button.click()
        finish(app, d)
        assert "changed" in d.status.text() and d._disk().name == "Other"
    assert not calls("write_image") and not calls("write") and not calls("download_release_iso")


def iso_image(path, volume_id):
    data = bytearray(17 * 2048)
    pvd = 16 * 2048
    data[pvd] = 1
    data[pvd + 1 : pvd + 6] = b"CD001"
    data[pvd + 40 : pvd + 72] = volume_id.ljust(32).encode()
    path.write_bytes(bytes(data))
    return str(path)


def test_iso_kind(tmp_path):
    assert stick.iso_kind(iso_image(tmp_path / "labtix.iso", "antiXLIVE")) == "antix"
    assert stick.iso_kind(iso_image(tmp_path / "ubuntu.iso", "Ubuntu 24.04 LTS amd64")) == "other"
    (tmp_path / "junk.iso").write_bytes(b"x")
    assert stick.iso_kind(str(tmp_path / "junk.iso")) == "other"
    assert stick.iso_kind(str(tmp_path / "missing.iso")) == "other"


def test_other_isos_need_a_yes(app, env, monkeypatch):
    calls, state = env
    for volume, words in (("antiXLIVE", "does not contain the Remote Toolkit"), ("Ubuntu", "not a Labtix ISO")):
        iso = iso_image(state["tmp"] / f"{volume}.iso", volume)
        for accept in (False, True):
            calls.clear()
            asked = answer(monkeypatch, accept=accept)
            d = opened(app, state)
            d.src_file.setChecked(True)
            d.iso_path.setText(iso)
            d.btn_flash.click()
            finish(app, d)
            assert words in asked[0]
            assert bool(calls("write_image")) is accept


def test_restart_waits_for_the_old_server(monkeypatch):
    import socket
    import threading

    from labdoo_rtk.server import main as smain

    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen()
    port = held.getsockname()[1]
    assert not smain.wait_for_ports("127.0.0.1", [port], 0.3)
    threading.Timer(0.5, held.close).start()
    assert smain.wait_for_ports("127.0.0.1", [port], 10)
