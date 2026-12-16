"""Prepare USB Boot Device dialog: 1. flash the Labtix image onto a stick,
2. write the client configuration into it. One stick at the top serves
both steps. The dialog lives as long as the main window: closing it while
a job runs only hides it."""

import logging
import os

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..common import configslot, fmt
from ..common.discovery import local_ipv4_addresses
from . import clientconfig, flash, stick
from . import config as server_config
from .i18n import _
from .widgets import Job

log = logging.getLogger(__name__)
POLL_MS = 2500  # how often plugged-in sticks are looked for
NOTICE_STYLE = "QLabel { background: #fff3cd; color: #664d03; border: 1px solid #ffe69c; padding: 4px 6px; }"
OK_COLOR, ERROR_COLOR = "#2e7d32", "#c62828"


def needs_elevation():
    """Windows without administrator rights: the server restarts with them
    (UAC) before the dialog opens."""
    return stick.IS_WINDOWS and not stick.is_admin()


def elevation_icon():
    """The UAC shield for the buttons that open the dialog, while needed."""
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QStyle

    return QApplication.style().standardIcon(QStyle.SP_VistaShield) if needs_elevation() else QIcon()


def _yes(value, default):
    return default if value is None else value == "yes"


def _phase(text):
    """The flash steps name their phase in English."""
    return {
        "writing": _("writing"),
        "verifying": _("verifying"),
        "installing Ventoy": _("installing Ventoy"),
        "copying ISO": _("copying ISO"),
    }.get(text, text)


def _headline(text):
    label = QLabel(text)
    f = label.font()
    f.setBold(True)
    f.setPointSizeF(f.pointSizeF() * 1.3)
    label.setFont(f)
    label.setContentsMargins(0, 8, 0, 2)
    return label


def _panel():
    frame = QFrame()
    frame.setFrameShape(QFrame.StyledPanel)
    return frame


def _separator():
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setFrameShadow(QFrame.Sunken)
    return line


class UsbDialog(QDialog):
    # a job ended while the dialog was hidden: (text, failed)
    background_done = Signal(str, bool)

    def __init__(self, parent, cfg):
        super().__init__(parent)
        self.cfg = cfg
        self.disks = []
        self.targets = []
        self.extra_isos = []  # ISOs flashed onto a Ventoy stick that is mounted where discover() does not look
        self.job = None
        self._scan = None
        self._scan_key = None
        self._title = ""
        self.setWindowTitle(_("Prepare USB Boot Device"))
        st = server_config.load_client_defaults(cfg)
        self._want_disk = st.get("disk")
        self._build(st)
        self._connect()
        self._poll_timer = QTimer(self)
        self._poll_timer.timeout.connect(self._poll)
        self._poll_timer.start(POLL_MS)
        self.resize(760, self.sizeHint().height())
        QTimer.singleShot(0, self.refresh_all)

    # -- layout

    def _build(self, st):
        lay = QVBoxLayout(self)
        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.body)

        top = QHBoxLayout()
        top.addWidget(QLabel(_("USB stick:")))
        self.disk_combo = QComboBox()
        top.addWidget(self.disk_combo, 1)
        self.btn_disks = QPushButton(_("Refresh"))
        self.btn_eject = QPushButton(_("Eject"))
        self.btn_eject.setToolTip(_("Safely remove the selected USB stick"))
        top.addWidget(self.btn_disks)
        top.addWidget(self.btn_eject)
        body.addLayout(top)
        self.big_notice = QLabel(_("Larger than 128 GB: this may be a hard disk or SSD rather than a USB stick."))
        self.big_notice.setStyleSheet(NOTICE_STYLE)
        self.big_notice.setWordWrap(True)
        self.big_notice.hide()
        body.addWidget(self.big_notice)

        # step 1
        body.addWidget(_headline(_("1. Flash image")))
        p1 = _panel()
        l1 = QVBoxLayout(p1)
        f1 = QFormLayout()
        self.src_release = QRadioButton()
        self.src_file = QRadioButton(_("ISO file:"))
        (self.src_file if st.get("source") == "file" else self.src_release).setChecked(True)
        self.iso_path = QLineEdit(st.get("iso", "") if os.path.isfile(st.get("iso", "")) else "")
        self.iso_path.setPlaceholderText("Labtix_…_labdoo-rtk-….iso")
        self.btn_browse_iso = QPushButton(_("Browse…"))
        file_row = QHBoxLayout()
        file_row.addWidget(self.src_file)
        file_row.addWidget(self.iso_path, 1)
        file_row.addWidget(self.btn_browse_iso)
        src = QVBoxLayout()
        src.addWidget(self.src_release)
        src.addLayout(file_row)
        f1.addRow(_("Image:"), src)
        self.m_direct = QRadioButton(_("Write directly to the stick"))
        self.m_ventoy = QRadioButton()
        self.m_direct.setChecked(True)
        # all radio buttons share one parent, so they need explicit groups
        self.src_group = QButtonGroup(self)
        self.src_group.addButton(self.src_release)
        self.src_group.addButton(self.src_file)
        self.method_group = QButtonGroup(self)
        self.method_group.addButton(self.m_direct)
        self.method_group.addButton(self.m_ventoy)
        self.method_box = QWidget()
        m = QVBoxLayout(self.method_box)
        m.setContentsMargins(0, 0, 0, 0)
        m.addWidget(self.m_direct)
        m.addWidget(self.m_ventoy)
        self.form1 = f1
        self.method_sep = _separator()
        f1.addRow(self.method_sep)
        f1.addRow(_("Method:"), self.method_box)
        l1.addLayout(f1)
        l1.addSpacing(8)
        self.btn_flash = QPushButton(_("Flash…"))
        l1.addWidget(self.btn_flash)
        body.addWidget(p1)

        # step 2
        body.addWidget(_headline(_("2. Configure client")))
        p2 = _panel()
        l2 = QVBoxLayout(p2)
        self.lan_only = QCheckBox(_("Use LAN only"))
        self.lan_only.setChecked(_yes(st.get("lan_only"), False))
        l2.addWidget(self.lan_only)
        form = QFormLayout()
        self.ssid = QLineEdit(st.get("ssid", ""))
        self.ssid.setPlaceholderText(_("network name"))
        form.addRow(_("Wi-Fi name (SSID):"), self.ssid)
        pw_row = QHBoxLayout()
        self.psk = QLineEdit(st.get("psk", ""))
        self.psk.setEchoMode(QLineEdit.Password)
        self.psk.setPlaceholderText(_("leave empty for an open network"))
        self.show_psk = QCheckBox(_("show"))
        pw_row.addWidget(self.psk, 1)
        pw_row.addWidget(self.show_psk)
        form.addRow(_("Wi-Fi password:"), pw_row)
        l2.addLayout(form)
        self.pin = QCheckBox(_("Only allow connections to this server (recommended in shared networks)"))
        self.pin.setToolTip(
            _(
                "The laptops check the server's certificate before they send anything. "
                "Off: they also connect to another server that answers on the network."
            )
        )
        self._pin_choice = _yes(st.get("pin"), True)
        self.pin.setChecked(self._pin_choice)
        l2.addWidget(self.pin)

        l2.addSpacing(8)
        self.this_server = QCheckBox(_("Configure to use with this server"))
        self.this_server.setChecked(_yes(st.get("this_server"), True))
        l2.addWidget(self.this_server)
        self.server_box = QWidget()
        fs = QFormLayout(self.server_box)
        fs.setContentsMargins(16, 0, 0, 0)
        self.host = QComboBox()
        self.host.setEditable(True)
        self.host.addItems(local_ipv4_addresses())
        if st.get("host"):
            self.host.setCurrentText(st["host"])
        self.host.setToolTip(_("Used if the server is not found automatically"))
        fs.addRow(_("Server address:"), self.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(int(st["port"]) if str(st.get("port", "")).isdigit() else self.cfg.port)
        fs.addRow(_("Server port:"), self.port)
        self.token = QLineEdit(st.get("token") or self.cfg.token)
        fs.addRow(_("Token:"), self.token)
        l2.addWidget(self.server_box)

        l2.addSpacing(8)
        self.eject_after = QCheckBox(_("Eject USB device after configuring"))
        self.eject_after.setChecked(_yes(st.get("eject"), True))
        l2.addWidget(self.eject_after)
        self.write_notice = QLabel()
        self.write_notice.setWordWrap(True)
        self.write_notice.hide()
        l2.addWidget(self.write_notice)
        wr = QHBoxLayout()
        self.btn_write = QPushButton()
        wr.addWidget(self.btn_write, 1)
        self.btn_more = QToolButton()
        self.btn_more.setText("☰")
        self.btn_more.setPopupMode(QToolButton.InstantPopup)
        self.btn_more.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        more = QMenu(self.btn_more)
        self.act_save = more.addAction(_("Save configuration to file…"))
        self.act_iso = more.addAction(_("Configure existing ISO file…"))
        self.btn_more.setMenu(more)
        self.btn_more.setFixedHeight(self.btn_write.sizeHint().height())
        wr.addWidget(self.btn_more)
        l2.addLayout(wr)
        body.addWidget(p2)
        lay.addStretch(1)

        prow = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        self.btn_cancel = QPushButton(_("Cancel"))
        self.btn_cancel.hide()
        prow.addWidget(self.bar, 1)
        prow.addWidget(self.btn_cancel)
        lay.addLayout(prow)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_close = QPushButton(_("Close"))
        self.btn_close.setDefault(True)
        bottom.addWidget(self.btn_close)
        lay.addLayout(bottom)
        self._lan_changed(self.lan_only.isChecked())
        self._this_server_changed(self.this_server.isChecked())
        self._update_labels()

    def _connect(self):
        self.btn_browse_iso.clicked.connect(self.browse_flash_iso)
        self.iso_path.textEdited.connect(lambda _text: self.src_file.setChecked(True))
        self.btn_disks.clicked.connect(self.refresh_all)
        self.btn_eject.clicked.connect(self.eject)
        self.disk_combo.currentIndexChanged.connect(lambda _i: self._disk_changed())
        self.btn_flash.clicked.connect(self.flash)
        self.btn_write.clicked.connect(self.write_configuration)
        self.act_save.triggered.connect(self.save_file)
        self.act_iso.triggered.connect(self.configure_iso)
        self.btn_cancel.clicked.connect(self.cancel_job)
        self.btn_close.clicked.connect(self.close)
        self.lan_only.toggled.connect(self._lan_changed)
        self.this_server.toggled.connect(self._this_server_changed)
        self.pin.toggled.connect(self._pin_toggled)
        self.show_psk.toggled.connect(lambda on: self.psk.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))

    # -- settings, remembered between openings

    def settings(self):
        d = self._disk()
        yes = lambda on: "yes" if on else "no"  # noqa: E731
        return {
            "source": "file" if self.src_file.isChecked() else "release",
            "iso": self.iso_path.text().strip(),
            "lan_only": yes(self.lan_only.isChecked()),
            "ssid": self.ssid.text(),
            "psk": self.psk.text(),
            "pin": yes(self._pin_choice),
            "this_server": yes(self.this_server.isChecked()),
            "host": self.host.currentText().strip(),
            "port": self.port.value(),
            "token": self.token.text().strip(),
            "eject": yes(self.eject_after.isChecked()),
            "disk": d.path if d else (self._want_disk or ""),
        }

    def save_settings(self):
        try:
            server_config.save_client_defaults(self.cfg, self.settings())
        except OSError:
            log.exception("saving the USB dialog settings failed")

    # -- small parts

    def _disk(self):
        i = self.disk_combo.currentIndex()
        return self.disks[i] if 0 <= i < len(self.disks) else None

    def _disk_targets(self):
        d = self._disk()
        return stick.on_disk(self.targets, d) if d else []

    @staticmethod
    def _method_shown():
        """Without Ventoy (macOS) there is no method choice: the image is
        always written directly."""
        return flash.can_install_ventoy()

    def _lan_changed(self, on):
        for w in (self.ssid, self.psk, self.show_psk):
            w.setEnabled(not on)

    def _this_server_changed(self, on):
        self.server_box.setVisible(not on)
        # another server's certificate is not known here
        self.pin.setEnabled(on)
        self.pin.blockSignals(True)
        self.pin.setChecked(on and self._pin_choice)
        self.pin.blockSignals(False)

    def _pin_toggled(self, on):
        if self.pin.isEnabled():
            self._pin_choice = on

    def _message(self, text, error=False):
        self.status.setStyleSheet(f"color: {ERROR_COLOR if error else OK_COLOR};")
        self.status.setText(text)

    def _update_labels(self):
        cached = flash.cached_iso() is not None
        self.src_release.setText(
            _("Use the downloaded Labtix ISO for server {v}", v=__version__)
            if cached
            else _("Download from GitHub (Labtix ISO for server {v})", v=__version__)
        )
        d = self._disk()
        if d is not None and d.ventoy:
            self.m_ventoy.setText(_("Add to Ventoy (allows multiple images)"))
        elif flash.ventoy_cached():
            self.m_ventoy.setText(_("Install Ventoy (allows multiple images)"))
        else:
            self.m_ventoy.setText(_("Download and install Ventoy (allows multiple images)"))

    def _disk_changed(self):
        d = self._disk()
        shown = self._method_shown()
        # a Ventoy stick gets the image next to its other ISOs unless said otherwise
        (self.m_ventoy if shown and d is not None and d.ventoy else self.m_direct).setChecked(True)
        self.form1.setRowVisible(self.method_sep, shown)
        self.form1.setRowVisible(self.method_box, shown)
        self.big_notice.setVisible(d is not None and d.looks_like_hdd)
        self._update_labels()
        self._update_buttons()

    def _update_buttons(self):
        d = self._disk()
        targets = self._disk_targets()
        usable = [t for t in targets if t.usable]
        notice = ""
        if d is not None and not targets:
            notice = _("This drive contains no valid Labtix installation yet. Begin with Step 1.")
        elif targets and not usable:
            notice = _(targets[0].error)
        self.write_notice.setText(notice)
        self.write_notice.setVisible(bool(notice))
        self.btn_write.setText(_("Select target…") if len(usable) > 1 else _("Write configuration"))
        self.btn_write.setEnabled(bool(usable))
        self.btn_flash.setEnabled(d is not None)
        self.btn_eject.setEnabled(d is not None)

    # -- the stick list

    def refresh_all(self):
        """Look for sticks now (the Refresh button; after every job)."""
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            disks = flash.usb_disks()
            targets = stick.discover(self._extra_isos(), disks)
        finally:
            QGuiApplication.restoreOverrideCursor()
        self._apply(disks, targets)

    def _extra_isos(self):
        self.extra_isos = [p for p in self.extra_isos if os.path.exists(p)]
        return list(self.extra_isos)

    @staticmethod
    def _key(disks):
        return [(d.path, d.size, d.ventoy, tuple(d.mounts)) for d in disks]

    def _poll(self):
        """Sticks plugged in or pulled out show up by themselves."""
        if self.job is not None or self._scan is not None or not self.isVisible():
            return
        extra = self._extra_isos()

        def scan(progress, cancel):
            disks = flash.usb_disks()
            if self._key(disks) == self._scan_key:
                return None
            return disks, stick.discover(extra, disks)

        def done(result, error):
            self._scan = None
            if result and self.job is None:
                self._apply(*result)

        self._scan = Job(scan)
        self._scan.finished_with.connect(done)
        self._scan.start()

    def _apply(self, disks, targets):
        before = self._disk()
        want = before.path if before is not None else self._want_disk
        self._want_disk = None
        self.disks, self.targets = disks, targets
        self._scan_key = self._key(disks)
        self.disk_combo.blockSignals(True)
        self.disk_combo.clear()
        for d in disks:
            self.disk_combo.addItem(d.describe())
        if not disks:
            self.disk_combo.addItem(_("no USB stick found - plug one in"))
        index = next((i for i, d in enumerate(disks) if d.path == want), 0)
        self.disk_combo.setCurrentIndex(index)
        self.disk_combo.blockSignals(False)
        after = self._disk()
        # another stick, or Ventoy put on it or taken off: its defaults again
        if before is None or after is None or (after.path, after.ventoy) != (before.path, before.ventoy):
            self._disk_changed()
        else:
            self.big_notice.setVisible(after.looks_like_hdd)
            self._update_labels()
            self._update_buttons()

    # -- jobs: one at a time

    def running(self):
        return self.job is not None

    def _run(self, fn, done, title):
        self.job = Job(fn)
        self.job.progressed.connect(self._progress)
        self.job.finished_with.connect(lambda r, e: self._job_done(done, r, e))
        self._title = title
        self.bar.setRange(0, 0)
        self.bar.setFormat(title)
        self.status.clear()
        self._set_busy(True)
        self.job.start()

    def _set_busy(self, on):
        self.body.setEnabled(not on)
        self.bar.setVisible(on)
        self.btn_cancel.setVisible(on)
        self.btn_cancel.setEnabled(on)

    def _progress(self, phase, f):
        if f < 0:
            self.bar.setRange(0, 0)
            self.bar.setFormat(phase)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(f * 1000))
            self.bar.setFormat(f"{phase} - %p%")

    def _job_done(self, done, result, error):
        job, self.job = self.job, None
        job.wait()
        self._set_busy(False)
        done(result, error)
        cancelled = job.cancelled or error == _("Cancelled.")
        if not self.isVisible() and not cancelled and self.status.text():
            self.background_done.emit(self.status.text(), bool(error))

    def cancel_job(self):
        if self.job is not None:
            self.job.cancelled = True
            self.btn_cancel.setEnabled(False)
            self.bar.setFormat(_("Cancelling …"))

    def closeEvent(self, event):
        # a running job goes on; the dialog only hides (QDialog's own
        # closeEvent would reject, which closes again)
        self.save_settings()
        event.accept()

    def reject(self):
        self.close()

    # -- step 1

    def browse_flash_iso(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Labtix ISO", "", _("ISO image (*.iso)"))
        if path:
            self.iso_path.setText(path)
            self.src_file.setChecked(True)

    def flash(self):
        disk = self._disk()
        if disk is None:
            return
        iso = None
        if self.src_file.isChecked():
            iso = self.iso_path.text().strip()
            if not os.path.isfile(iso):
                self._message(_("Select an ISO file first."), error=True)
                return
            if not self._accept_iso(iso):
                return
        ventoy = self.m_ventoy.isChecked()
        add_only = ventoy and disk.ventoy  # keep Ventoy and the ISOs on it
        # macOS asks for the password itself when the stick is opened
        if not stick.is_admin() and not stick.IS_MAC:
            self._message(
                _("Needs administrator rights.") if stick.IS_WINDOWS else _("Needs root. Start the server with sudo."),
                error=True,
            )
            return
        if add_only:

            def done(found, error):
                if error:
                    self._message(_("Flashing failed: {error}", error=error), error=True)
                    return
                ok, replace = self._ask_ventoy(disk, found or [])
                if ok:
                    self._start_flash(disk, iso, ventoy, add_only, replace)

            self._run(
                lambda progress, cancel: flash.ventoy_labtix_isos(disk), done, _("Reading {disk}", disk=disk.describe())
            )
            return
        text = _("Erase this device?\n\n    {disk}\n\nAll data on it is lost.", disk=disk.describe())
        if disk.ventoy:
            text += _("\n\nThis includes Ventoy and its ISOs.")
        if disk.looks_like_hdd:
            text += _("\n\nLarger than 128 GB: is this really not an external hard disk?")
        box = QMessageBox(QMessageBox.Warning, _("Erase USB stick"), text, QMessageBox.Yes | QMessageBox.Cancel, self)
        box.button(QMessageBox.Yes).setText(_("Erase and flash"))
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() != QMessageBox.Yes:
            return
        if ventoy and not flash.ventoy_cached():
            if (
                QMessageBox.question(
                    self,
                    _("Download Ventoy"),
                    _(
                        "Download Ventoy from github.com/ventoy/Ventoy (about 20 MB)?\nIt is kept in {path}",
                        path=os.path.join(server_config.config_dir(), "ventoy"),
                    ),
                    QMessageBox.Ok | QMessageBox.Cancel,
                )
                != QMessageBox.Ok
            ):
                return
        self._start_flash(disk, iso, ventoy, add_only)

    def _accept_iso(self, iso):
        """An ISO without the Remote Toolkit can be flashed, after a warning."""
        kind = stick.iso_kind(iso)
        if kind == "rtk":
            return True
        if kind == "antix":
            text = _(
                "This Labtix ISO does not contain the Remote Toolkit: the laptops will not connect to this server. "
                "Flash it anyway?"
            )
        else:
            text = _("This is not a Labtix ISO. Flash it anyway?")
        answer = QMessageBox.question(self, _("Flash image"), text, QMessageBox.Yes | QMessageBox.Cancel)
        return answer == QMessageBox.Yes

    def _still_there(self, disk):
        """The stick may have been swapped since the list was read: another
        one can get the same device name."""
        now = next((d for d in flash.usb_disks() if d.path == disk.path), None)
        if now is not None and (now.name, now.size) == (disk.name, disk.size):
            return True
        self.refresh_all()
        self._message(_("The USB stick has changed. Check the selection and try again."), error=True)
        return False

    def _ask_ventoy(self, disk, found):
        """Ask before adding to a Ventoy stick. Returns (ok, replace):
        replace is None when there is no Labtix RTK ISO on it yet."""
        if not found:
            ok = QMessageBox.question(
                self,
                _("Add to Ventoy stick"),
                _("Add the Labtix image to this Ventoy stick?\n\n    {disk}\n\nOther ISOs stay.", disk=disk.describe()),
                QMessageBox.Ok | QMessageBox.Cancel,
            )
            return ok == QMessageBox.Ok, None
        box = QMessageBox(
            QMessageBox.Question,
            _("Add to Ventoy stick"),
            _(
                "This Ventoy stick has a Labtix RTK image already:\n\n{files}\n\n"
                "Replace it, or keep it and add the new one next to it?",
                files="\n".join("    " + f for f in found),
            ),
            QMessageBox.Cancel,
            self,
        )
        b_replace = box.addButton(_("Replace"), QMessageBox.AcceptRole)
        b_keep = box.addButton(_("Keep both"), QMessageBox.AcceptRole)
        box.setDefaultButton(b_replace)
        box.exec()
        clicked = box.clickedButton()
        return clicked in (b_replace, b_keep), clicked is b_replace

    def _start_flash(self, disk, iso, ventoy, add_only, replace=None):
        if not self._still_there(disk):
            return

        def fetching(progress, label):
            meter = flash.RateMeter()

            def on_bytes(done, total):
                rate, left = meter.update(done, total)
                text = label
                if rate:
                    text += f" - {rate / 1e6:.1f} MB/s"
                    if left is not None:
                        text += " - " + _("{t} left", t=fmt.fmt_duration(left))
                progress(text, done / total if total else -1)

            return on_bytes

        def phase(progress):
            return lambda name, f: progress(_phase(name), f)

        def work(progress, cancel):
            path = iso
            if path is None:
                path = flash.download_release_iso(
                    lambda f: progress(_("downloading image"), f),
                    cancel,
                    on_bytes=fetching(progress, _("downloading image")),
                )
            if add_only:
                return flash.ventoy_flash(None, path, disk, phase(progress), cancel, install=False, replace=replace)
            if ventoy:
                tool = flash.ventoy_cached() or flash.fetch_ventoy(
                    lambda f: progress(_("downloading Ventoy"), f),
                    cancel,
                    on_bytes=fetching(progress, _("downloading Ventoy")),
                )
                return flash.ventoy_flash(tool, path, disk, phase(progress), cancel)
            flash.write_image(path, disk, phase(progress), cancel)
            return None

        self._run(work, self._flash_done, _("Flashing {disk}", disk=disk.describe()))

    def _flash_done(self, result, error):
        if result and not stick.IS_WINDOWS:
            self.extra_isos.append(result)
        self.refresh_all()
        if error:
            self._message(_("Flashing failed: {error}", error=error), error=True)
        else:
            self._message(_("The stick is flashed. Now write the configuration (step 2)."))

    def eject(self):
        disk = self._disk()
        if disk is None or not self._still_there(disk):
            return

        def work(progress, cancel):
            progress(_("ejecting"), -1)
            flash.eject(disk)

        def done(result, error):
            self.refresh_all()
            if error:
                self._warn_eject(error)
            else:
                self._message(_("{disk} can be removed now.", disk=disk.describe()))

        self._run(work, done, _("Ejecting {disk}", disk=disk.describe()))

    def _warn_eject(self, error):
        QMessageBox.warning(self, _("Eject"), _("The USB stick could not be ejected: {error}", error=error))

    # -- step 2

    def _ini_text(self):
        """The configuration from the fields, or None (the reason is shown)."""
        lan = self.lan_only.isChecked()
        ssid, psk = ("", "") if lan else (self.ssid.text(), self.psk.text())
        err = clientconfig.validate(ssid, psk, lan)
        if err:
            self._message(_(err), error=True)
            return None
        self.save_settings()
        if self.this_server.isChecked():
            cert = getattr(self.cfg, "cert", None)
            pin = cert is not None and self.pin.isChecked()
            return clientconfig.render(
                local_ipv4_addresses(),
                self.cfg.port,
                self.cfg.token,
                ssid,
                psk,
                fingerprint=cert.fingerprint if pin else "",
            )
        return clientconfig.render(
            self.host.currentText().strip(), self.port.value(), self.token.text().strip(), ssid, psk
        )

    def _confirm_overwrite(self, target):
        if not configslot.is_filled(target.current or ""):
            return True
        answer = QMessageBox.question(
            self,
            _("Write configuration"),
            _("{target} is configured already. Replace its configuration?", target=target.label),
            QMessageBox.Yes | QMessageBox.Cancel,
        )
        return answer == QMessageBox.Yes

    def write_configuration(self):
        usable = [t for t in self._disk_targets() if t.usable]
        if len(usable) == 1:
            self._write_to(usable[0])
        elif usable:
            menu = QMenu(self)
            disk = self._disk()
            for t in usable:
                where = _("image written directly") if t.kind == "raw-disk" else t.path
                menu.addAction(f"{disk.describe()}: {where}").triggered.connect(
                    lambda _checked=False, t=t: self._write_to(t)
                )
            menu.aboutToHide.connect(menu.deleteLater)
            menu.popup(self.btn_write.mapToGlobal(self.btn_write.rect().bottomLeft()))

    def _write_to(self, target):
        """Write the configuration into target on the selected stick, then
        eject the stick if wanted."""
        text = self._ini_text()
        if text is None or not self._confirm_overwrite(target):
            return
        disk = self._disk() if self.eject_after.isChecked() else None
        if self._disk() is None or not self._still_there(self._disk()):
            return

        def work(progress, cancel):
            stick.write(target, text)
            if disk is None:
                return None
            progress(_("ejecting"), -1)
            try:
                flash.eject(disk)
            except Exception as exc:  # the configuration is written; only the eject failed
                return str(exc) or type(exc).__name__
            return None

        def done(eject_error, error):
            self.refresh_all()
            if error:
                self._message(_("Writing failed: {error}", error=error), error=True)
                return
            if disk is None or eject_error:
                self._message(
                    _("USB device has been configured successfully.")
                    + " "
                    + _("Safely eject it before using it to boot a laptop.")
                )
            else:
                self._message(_("USB device has been configured successfully."))
            if eject_error:
                self._warn_eject(eject_error)

        self._run(work, done, _("Writing to {target}", target=target.label))

    def save_file(self):
        text = self._ini_text()
        if text is None:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, _("Save configuration to file"), "labdoo-client.ini", "Config (*.ini)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError as exc:
            self._message(_("Could not write file: {error}", error=exc), error=True)
            return
        self._message(_("Configuration saved to {path}", path=path))

    def configure_iso(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Labtix ISO", "", _("ISO image (*.iso)"))
        if not path:
            return
        target = stick.probe_iso(path)
        if target is None:
            self._message(_("This ISO has no configuration slot. Use the Labtix ISO from the release."), error=True)
            return
        text = self._ini_text()
        if text is None or not self._confirm_overwrite(target):
            return

        def done(result, error):
            if error:
                self._message(_("Writing failed: {error}", error=error), error=True)
            else:
                self._message(_("{path} has been configured successfully.", path=path))

        self._run(lambda progress, cancel: stick.write(target, text), done, _("Writing to {target}", target=path))
