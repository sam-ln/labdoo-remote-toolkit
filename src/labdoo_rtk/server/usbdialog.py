"""Prepare USB Boot Device dialog."""

import json
import os
import tempfile

from PySide6.QtCore import (
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QBrush,
    QGuiApplication,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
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
from ..common import fmt
from ..common.discovery import local_ipv4_addresses
from . import clientconfig, flash, stick
from . import config as server_config
from .i18n import _
from .widgets import GREY, Job


def load_usb_state(path):
    """Read and delete the settings the USB dialog saved before
    "Restart as administrator". Returns a dict or None."""
    try:
        with open(path, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        return None
    finally:
        try:
            os.remove(path)
        except OSError:
            pass
    return st if isinstance(st, dict) else None


class UsbDialog(QDialog):
    """Prepare a Labtix USB stick: 1. flash the image, 2. write the client
    configuration into it."""

    def __init__(self, parent, cfg, first_start=False, state=None):
        super().__init__(parent)
        self.cfg = cfg
        self.extra_isos = []
        self.targets = []
        self.disks = []
        self.job = None
        self.setWindowTitle(_("Prepare USB Boot Device"))
        self.resize(760, 720)
        defaults = server_config.load_client_defaults(cfg)
        lay = QVBoxLayout(self)
        if first_start:
            lay.addWidget(QLabel(_("New access token created. Prepare a stick so the laptops can connect.")))

        # ---- step 1
        s1 = QGroupBox(_("1. Flash image"))
        f1 = QFormLayout(s1)
        self.src_release = QRadioButton(_("Download from GitHub (Labtix ISO for server {v})", v=__version__))
        self.src_file = QRadioButton(_("ISO file:"))
        self.src_release.setChecked(True)
        self.iso_path = QLineEdit()
        self.iso_path.setPlaceholderText("Labtix_…_labdoo-rtk-….iso")
        browse = QPushButton(_("Browse…"))
        file_row = QHBoxLayout()
        file_row.addWidget(self.src_file)
        file_row.addWidget(self.iso_path, 1)
        file_row.addWidget(browse)
        src = QVBoxLayout()
        src.addWidget(self.src_release)
        src.addLayout(file_row)
        f1.addRow(_("Image:"), src)
        self.m_direct = QRadioButton(_("Write directly to the stick"))
        self.m_ventoy = QRadioButton(_("Ventoy (the stick can hold other ISOs too)"))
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
        self.method_sep = self._separator()
        f1.addRow(self.method_sep)
        f1.addRow(_("Method:"), self.method_box)
        f1.addRow(self._separator())
        disk_row = QHBoxLayout()
        self.disk_combo = QComboBox()
        self.btn_disks = QPushButton(_("Refresh"))
        self.btn_eject = QPushButton(_("Eject"))
        self.btn_eject.setToolTip(_("Safely remove the selected USB stick"))
        disk_row.addWidget(self.disk_combo, 1)
        disk_row.addWidget(self.btn_disks)
        disk_row.addWidget(self.btn_eject)
        f1.addRow(_("USB stick:"), disk_row)
        self.disk_hint = QLabel()
        self.disk_hint.setWordWrap(True)
        self.disk_hint.hide()
        f1.addRow("", self.disk_hint)
        self.btn_flash = QPushButton(_("Flash…"))
        f1.addRow("", self.btn_flash)
        lay.addWidget(s1)

        # ---- step 2
        s2 = QGroupBox(_("2. Configure client"))
        l2 = QVBoxLayout(s2)
        form = QFormLayout()
        self.ssid = QLineEdit(defaults.get("ssid", ""))
        self.ssid.setPlaceholderText(_("network name"))
        form.addRow(_("Wi-Fi name (SSID):"), self.ssid)
        pw_row = QHBoxLayout()
        self.psk = QLineEdit(defaults.get("psk", ""))
        self.psk.setEchoMode(QLineEdit.Password)
        self.psk.setPlaceholderText(_("leave empty for an open network"))
        show = QCheckBox(_("show"))
        show.toggled.connect(lambda on: self.psk.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        pw_row.addWidget(self.psk, 1)
        pw_row.addWidget(show)
        form.addRow(_("Wi-Fi password:"), pw_row)
        self.pin = QCheckBox(_("Only allow connections to this server (recommended in shared networks)"))
        self.pin.setToolTip(
            _(
                "The laptops check the server's certificate before they send anything. "
                "Off: they also connect to another server that answers on the network."
            )
        )
        self.pin.setChecked(defaults.get("pin", "yes") != "no")
        form.addRow("", self.pin)
        l2.addLayout(form)
        l2.addWidget(QLabel(_("Sticks found:")))
        self.list = QListWidget()
        self.list.setMinimumHeight(70)
        l2.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.btn_write = QPushButton(_("Write configuration"))
        self.btn_write.setDefault(True)
        self.btn_refresh = QPushButton(_("Refresh"))
        row.addWidget(self.btn_write)
        row.addWidget(self.btn_refresh)
        row.addStretch(1)
        l2.addLayout(row)

        self.adv_toggle = QToolButton()
        self.adv_toggle.setText(_("Advanced"))
        self.adv_toggle.setCheckable(True)
        self.adv_toggle.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.adv_toggle.setArrowType(Qt.RightArrow)
        self.adv_toggle.setAutoRaise(True)
        l2.addWidget(self.adv_toggle)
        self.adv = QWidget()
        fa = QFormLayout(self.adv)
        fa.setContentsMargins(16, 0, 0, 0)
        self.host = QComboBox()
        self.host.setEditable(True)
        hosts = local_ipv4_addresses() or ["192.168.1.10"]
        if defaults.get("host") and defaults["host"] not in hosts:
            hosts.insert(0, defaults["host"])
        self.host.addItems(hosts)
        if defaults.get("host"):
            self.host.setCurrentText(defaults["host"])
        self.host.setToolTip(_("Fallback address, used if the server is not found automatically"))
        fa.addRow(_("Server address:"), self.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(cfg.port)
        fa.addRow(_("Server port:"), self.port)
        self.stress = QSpinBox()
        self.stress.setRange(0, 3600)
        self.stress.setValue(int(defaults.get("stress_seconds", 60)))
        self.stress.setSuffix(" s")
        self.stress.setToolTip(_("0 disables the stress test"))
        fa.addRow(_("Stress test:"), self.stress)
        token = QLineEdit(cfg.token)
        token.setReadOnly(True)
        fa.addRow(_("Token:"), token)
        adv_btns = QHBoxLayout()
        self.btn_browse = QPushButton(_("Configure an ISO file…"))
        self.btn_save = QPushButton(_("Save as labdoo-client.ini…"))
        adv_btns.addWidget(self.btn_browse)
        adv_btns.addWidget(self.btn_save)
        adv_btns.addStretch(1)
        fa.addRow("", adv_btns)
        self.adv.setVisible(False)
        l2.addWidget(self.adv)
        lay.addWidget(s2, 1)

        # ---- progress / status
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
        self.btn_admin = QPushButton(_("Restart as administrator"))
        self.btn_admin.setVisible(False)
        bottom.addWidget(self.btn_admin)
        bottom.addStretch(1)
        self.btn_close = QPushButton(_("Close"))
        bottom.addWidget(self.btn_close)
        lay.addLayout(bottom)

        browse.clicked.connect(self.browse_flash_iso)
        self.iso_path.textEdited.connect(lambda _: self.src_file.setChecked(True))
        self.btn_disks.clicked.connect(self.refresh_disks)
        self.btn_eject.clicked.connect(self.eject)
        self.disk_combo.currentIndexChanged.connect(lambda _: self._disk_changed())
        self.method_group.buttonToggled.connect(lambda *_: self._update_disk_hint())
        self.btn_flash.clicked.connect(self.flash)
        self.btn_refresh.clicked.connect(self.refresh)
        self.btn_browse.clicked.connect(self.browse)
        self.btn_admin.clicked.connect(self.restart_admin)
        self.btn_write.clicked.connect(self.write_selected)
        self.btn_save.clicked.connect(self.save_file)
        self.btn_cancel.clicked.connect(self.cancel_job)
        self.btn_close.clicked.connect(self.accept)
        self.adv_toggle.toggled.connect(self._toggle_advanced)
        self.list.currentRowChanged.connect(lambda _: self._update_buttons())
        self._want = {}
        if state:
            self.set_state(state)
        QTimer.singleShot(0, self.refresh_all)

    # -- settings kept over "Restart as administrator"

    def state(self):
        d, t = self._disk(), self._selected()
        return {
            "source": "file" if self.src_file.isChecked() else "release",
            "iso": self.iso_path.text(),
            "method": "ventoy" if self.m_ventoy.isChecked() else "direct",
            "disk": d.path if d else None,
            "ssid": self.ssid.text(),
            "psk": self.psk.text(),
            "host": self.host.currentText(),
            "port": self.port.value(),
            "stress": self.stress.value(),
            "pin": self.pin.isChecked(),
            "advanced": self.adv_toggle.isChecked(),
            "extra_isos": list(self.extra_isos),
            "target": t.path if t else None,
        }

    def set_state(self, st):
        (self.src_file if st.get("source") == "file" else self.src_release).setChecked(True)
        self.iso_path.setText(st.get("iso") or "")
        for key, widget in (("ssid", self.ssid), ("psk", self.psk)):
            if isinstance(st.get(key), str):
                widget.setText(st[key])
        if st.get("host"):
            self.host.setCurrentText(str(st["host"]))
        for key, widget in (("port", self.port), ("stress", self.stress)):
            if isinstance(st.get(key), int):
                widget.setValue(st[key])
        if isinstance(st.get("pin"), bool):
            self.pin.setChecked(st["pin"])
        self.adv_toggle.setChecked(bool(st.get("advanced")))
        self.extra_isos = [p for p in st.get("extra_isos") or [] if isinstance(p, str) and os.path.exists(p)]
        # the disk list and the stick list are filled later
        self._want = {k: st.get(k) for k in ("disk", "method", "target")}

    # -- helpers

    @staticmethod
    def _separator():
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Sunken)
        line.setContentsMargins(0, 6, 0, 6)
        line.setMinimumHeight(14)
        return line

    def _disk(self):
        i = self.disk_combo.currentIndex()
        return self.disks[i] if 0 <= i < len(self.disks) else None

    @staticmethod
    def _method_shown():
        """Without Ventoy (macOS) there is no method choice: the image is
        always written directly."""
        return flash.can_install_ventoy()

    def _disk_changed(self):
        d = self._disk()
        shown = self._method_shown()
        if shown and d is not None and d.ventoy:
            self.m_ventoy.setChecked(True)
        if not shown:
            self.m_direct.setChecked(True)
        self.form1.setRowVisible(self.method_sep, shown)
        self.form1.setRowVisible(self.method_box, shown)
        self._update_disk_hint()
        self._update_buttons()

    def _update_disk_hint(self):
        d = self._disk()
        text, color = "", "#555"
        if d is not None and d.ventoy:
            if self.m_ventoy.isChecked():
                text = _("Ventoy found: the image is added next to the other ISOs, nothing is erased.")
            else:
                text = _("Ventoy found: writing directly erases it and all its ISOs.")
                color = "#c62828"
        self.disk_hint.setText(text)
        self.disk_hint.setStyleSheet(f"color: {color};")
        self.disk_hint.setVisible(bool(text))

    def _toggle_advanced(self, on):
        self.adv.setVisible(on)
        self.adv_toggle.setArrowType(Qt.DownArrow if on else Qt.RightArrow)

    def _message(self, text, error=False):
        self.status.setStyleSheet("color: #c62828;" if error else "color: #2e7d32;")
        self.status.setText(text)

    def _ini_text(self):
        ssid, psk = self.ssid.text(), self.psk.text()
        err = clientconfig.validate(ssid, psk)
        if err:
            self._message(err, error=True)
            return None
        server_config.save_client_defaults(
            self.cfg,
            {
                "ssid": ssid,
                "psk": psk,
                "host": self.host.currentText().strip(),
                "stress_seconds": self.stress.value(),
                "pin": "yes" if self.pin.isChecked() else "no",
            },
        )
        cert = getattr(self.cfg, "cert", None)
        return clientconfig.render(
            self.host.currentText().strip(),
            self.port.value(),
            self.cfg.token,
            ssid,
            psk,
            self.stress.value(),
            fingerprint=cert.fingerprint if cert is not None and self.pin.isChecked() else "",
        )

    def _update_buttons(self):
        busy = self.job is not None
        t = self._selected()
        self.btn_write.setEnabled(not busy and t is not None and t.usable)
        self.btn_flash.setEnabled(not busy and bool(self.disks))
        self.btn_eject.setEnabled(not busy and self._disk() is not None)
        for b in (self.btn_disks, self.btn_refresh, self.btn_browse, self.btn_save, self.btn_close):
            b.setEnabled(not busy)

    def _selected(self):
        row = self.list.currentRow()
        return self.targets[row] if 0 <= row < len(self.targets) else None

    def _set_busy(self, on):
        self.bar.setVisible(on)
        self.btn_cancel.setVisible(on)
        self._update_buttons()

    def _update_admin(self):
        needs = any(t.error and "administrator" in t.error for t in self.targets) or (
            stick.IS_WINDOWS and bool(self.disks)
        )
        self.btn_admin.setVisible(needs and stick.IS_WINDOWS and not stick.is_admin())

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore()
            return
        super().closeEvent(event)

    def reject(self):
        if self.job is None:
            super().reject()

    # -- step 1

    def refresh_all(self):
        self.refresh_disks()
        self.refresh()

    def refresh_disks(self):
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.disks = flash.usb_disks()
        finally:
            QGuiApplication.restoreOverrideCursor()
        self.disk_combo.clear()
        for d in self.disks:
            self.disk_combo.addItem(d.describe())
        if not self.disks:
            self.disk_combo.addItem(_("no USB stick found - plug one in and press Refresh"))
        want = self._want.pop("disk", None)
        for i, d in enumerate(self.disks):
            if d.path == want:
                self.disk_combo.setCurrentIndex(i)
        self._disk_changed()
        method = self._want.pop("method", None)
        if method and self._method_shown():
            (self.m_ventoy if method == "ventoy" else self.m_direct).setChecked(True)
        self._update_admin()
        self._update_buttons()

    def browse_flash_iso(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Labtix ISO", "", _("ISO image (*.iso)"))
        if path:
            self.iso_path.setText(path)
            self.src_file.setChecked(True)

    def flash(self):
        i = self.disk_combo.currentIndex()
        if not (0 <= i < len(self.disks)):
            return
        disk = self.disks[i]
        iso = None
        if self.src_file.isChecked():
            iso = self.iso_path.text().strip()
            if not os.path.isfile(iso):
                self._message(_("Select an ISO file first."), error=True)
                return
        ventoy = self.m_ventoy.isChecked()
        add_only = ventoy and disk.ventoy  # keep Ventoy and the ISOs on it
        if ventoy and not add_only and stick.IS_MAC:
            self._message(
                _(
                    "Ventoy cannot be installed on macOS. Write the image directly, or use a stick that has Ventoy already."
                ),
                error=True,
            )
            return
        # macOS asks for the password itself when the stick is opened
        if not stick.is_admin() and not stick.IS_MAC:
            self._message(
                _('Needs administrator rights. Use "Restart as administrator".')
                if stick.IS_WINDOWS
                else _("Needs root. Start the server with sudo."),
                error=True,
            )
            self.btn_admin.setVisible(stick.IS_WINDOWS)
            return
        if add_only:

            def done(found, error):
                if error:
                    self._message(_("Flashing failed: {error}", error=error), error=True)
                else:
                    ok, replace = self._ask_ventoy(disk, found or [])
                    if ok:
                        self._start_flash(disk, iso, ventoy, add_only, replace)

            self._run(
                lambda progress, cancel: flash.ventoy_labtix_isos(disk), done, _("Reading {disk}", disk=disk.describe())
            )
            return
        else:
            text = _("Erase this device?\n\n    {disk}\n\nAll data on it is lost.", disk=disk.describe())
            if disk.ventoy:
                text += _("\n\nThis includes Ventoy and its ISOs.")
            if disk.looks_like_hdd:
                text += _("\n\nLarger than 256 GB: is this really not an external hard disk?")
            box = QMessageBox(
                QMessageBox.Warning, _("Erase USB stick"), text, QMessageBox.Yes | QMessageBox.Cancel, self
            )
            box.button(QMessageBox.Yes).setText(_("Erase and flash"))
            box.setDefaultButton(QMessageBox.Cancel)
            if box.exec() != QMessageBox.Yes:
                return
        if ventoy and not add_only and not flash.ventoy_cached():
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

        def work(progress, cancel):
            path = iso
            if path is None:
                path = flash.download_release_iso(
                    lambda f: progress(_("downloading image"), f),
                    cancel,
                    on_bytes=fetching(progress, _("downloading image")),
                )
            if add_only:
                return flash.ventoy_flash(None, path, disk, progress, cancel, install=False, replace=replace)
            if ventoy:
                tool = flash.ventoy_cached() or flash.fetch_ventoy(
                    lambda f: progress(_("downloading Ventoy"), f),
                    cancel,
                    on_bytes=fetching(progress, _("downloading Ventoy")),
                )
                return flash.ventoy_flash(tool, path, disk, progress, cancel)
            flash.write_image(path, disk, progress, cancel)
            return None

        self._run(work, self._flash_done, _("Flashing {disk}", disk=disk.describe()))

    def eject(self):
        disk = self._disk()
        if disk is None:
            return

        def work(progress, cancel):
            progress(_("ejecting"), -1)
            flash.eject(disk)

        def done(result, error):
            if error:
                self._message(_("Eject failed: {error}", error=error), error=True)
                return
            # ISOs on the stick are gone with it
            self.extra_isos = [p for p in self.extra_isos if os.path.exists(p)]
            self.refresh_all()
            self._message(_("{disk} can be removed now.", disk=disk.describe()))

        self._run(work, done, _("Ejecting {disk}", disk=disk.describe()))

    def _flash_done(self, result, error):
        if error:
            self._message(_("Flashing failed: {error}", error=error), error=True)
            return
        # a replaced ISO is gone
        self.extra_isos = [p for p in self.extra_isos if os.path.exists(p)]
        if result and not stick.IS_WINDOWS:
            self.extra_isos.append(result)
        self.refresh_all()
        self._message(_("The stick is flashed. Now write the configuration (step 2)."))

    # -- jobs

    def _run(self, fn, done, title):
        self.job = Job(fn)
        self.job.progressed.connect(self._progress)
        self.job.finished_with.connect(lambda r, e: self._job_done(done, r, e))
        self.bar.setRange(0, 0)
        self.status.setStyleSheet("")
        self.status.setText(title + " …")
        self._title = title
        self._set_busy(True)
        self.job.start()

    def _progress(self, phase, f):
        if f < 0:
            self.bar.setRange(0, 0)
            self.bar.setFormat(phase)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(f * 1000))
            self.bar.setFormat(f"{phase} %p%")
        self.status.setStyleSheet("")
        self.status.setText(f"{self._title}: {phase}")

    def _job_done(self, done, result, error):
        self.job.wait()
        self.job = None
        self._set_busy(False)
        done(result, error)

    def cancel_job(self):
        if self.job is not None:
            self.job.cancelled = True
            self.status.setText(_("Cancelling …"))

    # -- step 2

    def refresh(self):
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.targets = stick.discover(self.extra_isos)
        finally:
            QGuiApplication.restoreOverrideCursor()
        self.list.clear()
        for t in self.targets:
            item = QListWidgetItem(t.describe())
            if not t.usable:
                item.setForeground(QBrush(GREY))
            self.list.addItem(item)
        usable = [i for i, t in enumerate(self.targets) if t.usable]
        want = self._want.pop("target", None)
        usable.sort(key=lambda i: self.targets[i].path != want)
        if usable:
            self.list.setCurrentRow(usable[0])
        self._update_admin()
        if not self.targets:
            self.list.addItem(_("No Labtix stick found. Flash one in step 1 or plug one in."))
            self.list.item(0).setForeground(QBrush(GREY))
            self.list.item(0).setFlags(Qt.NoItemFlags)
        self._update_buttons()

    def browse(self):
        path, _filter = QFileDialog.getOpenFileName(self, "Labtix ISO", "", _("ISO image (*.iso)"))
        if not path:
            return
        if stick.probe_iso(path) is None:
            self._message(_("This ISO has no configuration slot. Use the Labtix ISO from the release."), error=True)
            return
        self.extra_isos.append(path)
        self.refresh()

    def restart_admin(self):
        try:
            fd, path = tempfile.mkstemp(prefix="labdoo-usb-", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self.state(), f)
        except OSError:
            path = None
        if stick.relaunch_as_admin(["--usb-dialog", path] if path else []):
            QGuiApplication.instance().quit()
            return
        if path:
            os.remove(path)
        self._message(_("Could not restart as administrator."), error=True)

    def write_selected(self):
        t = self._selected()
        if t is None:
            return
        text = self._ini_text()
        if text is None:
            return
        try:
            stick.write(t, text)
        except Exception as exc:
            self._message(_("Writing failed: {error}", error=exc), error=True)
            return
        row = self.list.currentRow()
        self.list.item(row).setText(t.describe())
        self._message(_("Written to {target}. Eject the stick and boot the laptops from it.", target=t.label))

    def save_file(self):
        text = self._ini_text()
        if text is None:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, _("Save client config"), "labdoo-client.ini", "Config (*.ini)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError as exc:
            self._message(_("Could not write file: {error}", error=exc), error=True)
            return
        self._message(_("Saved {path}", path=path))
