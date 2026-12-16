"""Qt main window: device list on the left, details on the right, and its smaller dialogs."""

import csv
import json
import logging
import os
import sqlite3
import subprocess
import sys
import time

from PySide6.QtCore import (
    QItemSelectionModel,
    QObject,
    QRect,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QDesktopServices,
    QGuiApplication,
    QKeySequence,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..common import jobs as J
from ..common import version as versions
from ..common.discovery import local_ipv4_addresses
from . import config as server_config
from . import content as content_store
from . import contentgui, firefox, flash, i18n, labdoo, present, stick, transfer
from . import labels as labelsheet
from . import tasks as _tasks
from .details import DetailPanel
from .devicelist import (
    COLUMN_WIDTHS,
    COLUMNS,
    MARKERS_COL,
    STATUS_COL,
    WIPED_COL,
    DeviceModel,
    DeviceProxy,
    WipeDelegate,
)
from .i18n import _
from .labdoodialogs import (
    LabdooImportDialog,
    PrintLabelsDialog,
    labdoo_error_text,
    label_document,
    print_label_document,
)
from .markers import MarkerDelegate, MarkersDialog, example_markers, marker_icon, next_marker_color
from .pickers import DevicePickDialog
from .taskview import TasksMonitor
from .usbdialog import UsbDialog, elevation_icon, needs_elevation
from .widgets import Job, bring_to_front

log = logging.getLogger(__name__)


class Bridge(QObject):
    """Carries backend events (from its thread) into the GUI thread."""

    event = Signal(str, str, object)

    def notify(self, kind, serial, payload):
        self.event.emit(kind, serial, payload)


DOOTRONIC_URL = "https://platform.labdoo.org/de/node/add/laptop"
REPO_URL = "https://github.com/sam-ln/labdoo-remote-toolkit"
QUICK_START_URL = "https://github.com/sam-ln/labdoo-remote-toolkit#quick-start"
MANUAL_URL = "https://github.com/sam-ln/labdoo-remote-toolkit/blob/main/docs/MANUAL.md"


# libraries and assets in the programs, with their licences (README "Credits" too)
CREDITS = (
    ("Qt for Python (PySide6)", "The Qt Company", "LGPL-3.0"),
    ("websockets", "Aymeric Augustin and contributors", "BSD-3-Clause"),
    ("python-zeroconf", "Paul Scott-Murphy, William McVey and contributors", "LGPL-2.1"),
    ("ifaddr", "Stefan C. Mueller", "MIT"),
    ("psutil", "Giampaolo Rodola", "BSD-3-Clause"),
    ("segno (QR codes)", "Lars Heuer", "BSD-3-Clause"),
    ("Python", "Python Software Foundation", "PSF-2.0"),
    ("PyInstaller (bootloader)", "PyInstaller Development Team", "GPL-2.0 with bootloader exception"),
    ("Ventoy (downloaded when chosen)", "longpanda", "GPL-3.0"),
)


def about_text(cfg):
    lines = [
        f"Labdoo Remote Toolkit Server {__version__}",
        _("Independent tool for Labdoo volunteers, not an official Labdoo product."),
        _("By sam-ln. Published under the MIT license."),
        REPO_URL,
        "",
        _("Config: {path}", path=cfg.path),
        _("Database: {path}", path=cfg.db_path),
        "",
        _(
            "Labtix by Labdoo volunteers (installers by thomsen, sanitize scripts by Javier Prieto Sabugo), based on antiX Linux by anticapitalista and the antiX team."
        ),
        _("Icon based on the Labdoo logo, © Labdoo.org, CC BY-SA 3.0 (globe removed, redrawn)."),
        "",
        _("Uses:"),
    ]
    lines += [f"  {name} - {who} - {lic}" for name, who, lic in CREDITS]
    return "\n".join(lines)


def about_box(parent):
    """About dialog: wide enough that the credit lines don't wrap."""
    box = QMessageBox(QMessageBox.Information, _("About"), "", parent=parent)
    if parent is not None and not parent.windowIcon().isNull():
        box.setIconPixmap(parent.windowIcon().pixmap(64, 64))
    title, rest = about_text(parent.cfg).split("\n", 1)
    box.setText(f"<b>{title}</b>")
    box.setInformativeText(rest)
    label = box.findChild(QLabel, "qt_msgbox_informativelabel")
    if label is not None:
        label.setMinimumWidth(label.fontMetrics().horizontalAdvance("x" * 90))
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return box


def extension_url(version=__version__):
    from .flash import REPO

    return f"https://github.com/{REPO}/releases/download/v{version}/labdoo-rtk-firefox-{version}.xpi"


def find_firefox():
    """Path of Firefox, or None."""
    import shutil

    for name in ("firefox", "firefox-esr"):
        p = shutil.which(name)
        if p:
            return p
    for p in ("/Applications/Firefox.app", os.path.expanduser("~/Applications/Firefox.app")):
        if os.path.isdir(p):
            return p
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = os.path.join(base, "Mozilla Firefox", "firefox.exe")
            if os.path.isfile(p):
                return p
    return None


# ---------------------------------------------------------------- dialogs


class ShredDialog(QDialog):
    """ssd: a laptop to wipe has an SSD (NVMe, SATA SSD or eMMC); only
    then the built-in erase is offered."""

    def __init__(self, parent, targets, ssd=False, queued=False):
        super().__init__(parent)
        self.setWindowTitle(_("Wipe drives"))
        lay = QVBoxLayout(self)
        txt = [_("All drives except the boot USB drive will be wiped on:")]
        for serial, model, disks in targets:
            txt.append(f"\n• {serial}  {model or ''}")
            for d in disks:
                txt.append(f"     {d}")
        info = QLabel("\n".join(txt))
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(info)

        box = QGroupBox(_("Method"))
        form = QFormLayout(box)
        self.passes = QSpinBox()
        self.passes.setRange(1, 35)
        self.passes.setValue(3)  # as Labdoo's Labtix
        form.addRow(_("Passes:"), self.passes)
        self.pattern = QComboBox()
        self.pattern.addItem(_("Random data"), "random")
        self.pattern.addItem(_("Zeros"), "zeros")
        form.addRow(_("Write:"), self.pattern)
        self.zero_pass = QCheckBox(_("Finish with a pass of zeros"))
        form.addRow("", self.zero_pass)
        self.pattern.currentIndexChanged.connect(
            lambda _: self.zero_pass.setEnabled(self.pattern.currentData() == "random")
        )
        self.secure = QCheckBox(_("Use the drive's built-in erase on SSDs (may cause a restart)"))
        self.secure.setToolTip(
            _("SATA SSDs: the laptop may suspend for a few seconds to unlock the drive. Some laptops restart instead.")
        )
        form.addRow(_("SSDs:"), self.secure)
        hint = QLabel(
            _(
                "NVMe format, ATA Secure Erase or eMMC secure discard; also clears spare areas.\n"
                "Falls back to overwriting. Hard disks are always overwritten."
            )
        )
        hint.setStyleSheet("color: palette(dark);")
        form.addRow("", hint)
        self.ssd = bool(ssd)
        for w in (self.secure, hint):
            form.setRowVisible(w, self.ssd)
        lay.addWidget(box)

        warn = QLabel(_("This cannot be undone."))
        warn.setStyleSheet("color: #c62828; font-weight: bold;")
        lay.addWidget(warn)
        self.shutdown = QCheckBox(_("Shut down when all tasks are done"))
        lay.addWidget(self.shutdown)
        form = QFormLayout()
        self.confirm = QLineEdit()
        self.confirm.setPlaceholderText("SHRED")
        form.addRow(_("Type SHRED to confirm:"), self.confirm)
        lay.addLayout(form)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        # Run: starts at once; Add task: waits for what runs or is planned
        self.buttons.button(QDialogButtonBox.Ok).setText(_("Add task") if queued else _("Run"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(_("Cancel"))
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.confirm.textChanged.connect(
            lambda t: self.buttons.button(QDialogButtonBox.Ok).setEnabled(t.strip() == "SHRED")
        )

    def params(self):
        pattern = self.pattern.currentData()
        return {
            "passes": self.passes.value(),
            "pattern": pattern,
            "zero_pass": self.zero_pass.isChecked() and pattern == "random",
            "secure_erase": self.ssd and self.secure.isChecked(),
            "shutdown": self.shutdown.isChecked(),
        }


class IntroDialog(QDialog):
    """The three steps of the work, shown at start until switched off."""

    def __init__(self, parent, open_usb, get_extension):
        super().__init__(parent)
        self.setWindowTitle(_("Welcome to the Labdoo Remote Toolkit"))
        self.setFixedWidth(660)
        lay = QVBoxLayout(self)
        lay.setSpacing(16)
        lay.setContentsMargins(20, 18, 20, 16)
        head = QLabel(_("Check, wipe and register donated laptops in three steps."))
        f = head.font()
        f.setPointSize(f.pointSize() + 3)
        f.setBold(True)
        head.setFont(f)
        lay.addWidget(head)

        def step(number, title, text, action=None):
            box = QHBoxLayout()
            badge = QLabel(str(number))
            badge.setFixedSize(34, 34)
            badge.setAlignment(Qt.AlignCenter)
            badge.setStyleSheet(
                "QLabel { background: #f14e00; color: white; border-radius: 17px; font-weight: bold; font-size: 15px; }"
            )
            box.addWidget(badge, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(4)
            col.setContentsMargins(0, 0, 0, 0)
            t = QLabel(title)
            tf = t.font()
            tf.setBold(True)
            tf.setPointSize(tf.pointSize() + 1)
            t.setFont(tf)
            col.addWidget(t)
            body = QLabel(text)
            body.setWordWrap(True)
            body.setFixedWidth(560)  # fixed width: correct height for the wrapped text
            body.setTextFormat(Qt.RichText)
            body.linkActivated.connect(self._link)
            col.addWidget(body)
            if action:
                row = QHBoxLayout()
                row.addWidget(action)
                row.addStretch(1)
                col.addLayout(row)
            box.addLayout(col)
            box.addStretch(1)
            box.setSpacing(12)
            lay.addLayout(box)

        self._open_usb = open_usb
        usb = QPushButton(elevation_icon(), _("Prepare USB Boot Device…"))
        usb.clicked.connect(self._usb)
        step(
            1,
            _("Copy Labtix to a USB drive and configure it"),
            _(
                "Plug a USB drive into this computer and click the button. Labtix (the system the laptops start from) "
                "and your Wi-Fi name and password are written to it. Everything on the drive is erased. "
                "One drive is enough for any number of laptops."
            ),
            usb,
        )
        step(
            2,
            _("Collect laptop information and shred the data"),
            _(
                "Start a laptop from the USB drive: switch it on and press the boot menu key (often F12, F9 or Esc). "
                "The laptop connects to this computer by itself and shows up in the list with its test results. "
                "This computer and the laptops must be in the same Wi-Fi. "
                "When the tests are done, select the laptop and click <b>Wipe drives…</b> to erase its disks."
            ),
        )
        ext = QPushButton(_("Get browser extension…"))
        ext.clicked.connect(get_extension)
        step(
            3,
            _("Import laptop information to Labdoo.org"),
            _(
                'Install the Firefox extension. Then open <a href="{url}">Create Dootronic</a> on platform.labdoo.org, '
                "click the orange laptop symbol in the Firefox toolbar and pick the laptop. The form is filled in; "
                "add a photo, check the values and save.",
                url=DOOTRONIC_URL,
            ),
            ext,
        )

        bottom = QHBoxLayout()
        self.dont_show = QCheckBox(_("Don't show this again"))
        bottom.addWidget(self.dont_show)
        bottom.addStretch(1)
        start = QPushButton(_("Get started"))
        start.setDefault(True)
        start.clicked.connect(self.accept)
        bottom.addWidget(start)
        lay.addSpacing(6)
        lay.addLayout(bottom)

    def _link(self, url):
        QDesktopServices.openUrl(QUrl(url))

    def _usb(self):
        self.accept()
        QTimer.singleShot(0, self._open_usb)


class CommandDialog(QDialog):
    def __init__(self, parent, count):
        super().__init__(parent)
        self.setWindowTitle(_("Run command"))
        lay = QFormLayout(self)
        lay.addRow(QLabel(_("Runs as root via /bin/sh on {n} device(s).", n=count)))
        self.cmd = QLineEdit()
        self.cmd.setMinimumWidth(420)
        self.cmd.setPlaceholderText(_("e.g. lsusb; uptime"))
        lay.addRow(_("Command:"), self.cmd)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 86400)
        self.timeout.setValue(600)
        self.timeout.setSuffix(" s")
        lay.addRow(_("Timeout:"), self.timeout)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.button(QDialogButtonBox.Cancel).setText(_("Cancel"))
        ok = b.button(QDialogButtonBox.Ok)
        ok.setText(_("Run"))
        ok.setEnabled(False)
        self.cmd.textChanged.connect(lambda t: ok.setEnabled(bool(t.strip())))
        b.accepted.connect(self.accept)
        b.rejected.connect(self.reject)
        lay.addRow(b)


class MainWindow(QMainWindow):
    def __init__(self, cfg, db, backend, bridge, open_usb=False, store=None):
        super().__init__()
        self.cfg = cfg
        self.db = db
        self.backend = backend
        # the laptops' task lists (the backend's; one of its own without a running backend)
        self.tasks = getattr(backend, "tasks", None) or _tasks.TaskQueue(db, backend, bridge.notify)
        # educational content (images, language packages) and its jobs
        self.store = store or content_store.Store(
            getattr(cfg, "content_dir", "") or server_config.default_content_dir(cfg.path),
            notify=lambda kind, info: bridge.notify("content_" + kind, "", info),
        )
        self.waiters = {}  # command id -> callback(result, error) for install_probe
        self.content_dialog = None
        self.tray = None
        self.usb_dialog = None
        self.setWindowTitle(f"Labdoo Remote Toolkit Server {__version__}")
        self.resize(1400, 820)

        self.model = DeviceModel(db, backend)
        try:
            db.seed_markers(example_markers())
        except Exception as exc:  # the list works without them
            log.warning("could not create the example markers: %s", exc)
        self.proxy = DeviceProxy()
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.UserRole)

        self.table = QTableView()
        self.table.setModel(self.proxy)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # newest first (database order) until a header is clicked
        self.table.horizontalHeader().setSortIndicator(-1, Qt.AscendingOrder)
        self.table.setSortingEnabled(True)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setItemDelegateForColumn(WIPED_COL, WipeDelegate(self.table, self.proxy, self.model))
        self.table.setItemDelegateForColumn(MARKERS_COL, MarkerDelegate(self.table, self.proxy, self.model))
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(False)
        h.setSectionResizeMode(STATUS_COL, QHeaderView.Stretch)
        h.setSectionResizeMode(MARKERS_COL, QHeaderView.Fixed)
        h.setMinimumSectionSize(MarkerDelegate.width_for(1))
        for col, (key, _l) in enumerate(COLUMNS):
            if key in COLUMN_WIDTHS:
                # at least as wide as the (translated) header
                h.resizeSection(col, max(COLUMN_WIDTHS[key], h.sectionSizeFromContents(col).width() + 8))
        self.table.setColumnHidden(MARKERS_COL, True)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        # spins the wipe indicator while a laptop is wiping
        self.spin_timer = QTimer(self)
        self.spin_timer.setInterval(50)
        self.spin_timer.timeout.connect(self._spin)
        self.spin_timer.start()

        self.filter = QLineEdit()
        self.filter.setPlaceholderText(_("Filter (serial, model, status ...)"))
        self.filter.setMinimumWidth(180)
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self.proxy.set_text)
        self.marker_filter = QComboBox()
        self.marker_filter.setToolTip(_("Show only laptops with this marker"))
        self.marker_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        # as wide as its longest entry, never cut off by the buttons next to it
        self.marker_filter.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.marker_filter.currentIndexChanged.connect(
            lambda _i: self.proxy.set_marker(self.marker_filter.currentData())
        )

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self.filter, 1)
        top.addWidget(self.marker_filter)
        self.btn_labdoo_update = QPushButton(_("Update Labdoo data"))
        self.btn_labdoo_update.setToolTip(
            _("Load the list of dootronics from labdoo.org and fill in the IDs by serial number")
        )
        self.btn_labdoo_update.clicked.connect(self.update_labdoo)
        self.btn_labdoo_import = QPushButton(_("Import from Labdoo…"))
        self.btn_labdoo_import.setToolTip(_("Add a laptop from labdoo.org by its Labdoo ID"))
        self.btn_labdoo_import.clicked.connect(self.import_labdoo)
        self.btn_labels = QPushButton(_("Print labels…"))
        self.btn_labels.setToolTip(_("Print the Labdoo labels or save them as PDF"))
        self.btn_labels.clicked.connect(self.print_labels)
        top.addWidget(self.btn_labdoo_update)
        top.addWidget(self.btn_labdoo_import)
        top.addWidget(self.btn_labels)
        self.btn_clientcfg = QPushButton(_("Prepare USB Boot Device…"))
        self.btn_clientcfg.setIcon(elevation_icon())
        self.btn_clientcfg.clicked.connect(lambda: self.generate_client_config())
        top.addWidget(self.btn_clientcfg)
        ll.addLayout(top)
        ll.addWidget(self.table)

        actions = QHBoxLayout()
        self.btn_shred = QPushButton(_("Wipe drives…"))
        self.btn_shred.setStyleSheet(
            "QPushButton { color: #c62828; font-weight: bold; } QPushButton:disabled { color: palette(mid); }"
        )
        self.btn_install = QPushButton(_("Install content…"))
        self.btn_install.setToolTip(_("Install Educational Content: the Labdoo system and a language package"))
        # the selected laptops' current task (wipe or installation)
        self.btn_pause = QPushButton(_("Pause"))
        self.btn_pause.setToolTip(_("Pauses the running task; Resume goes on from where it stopped"))
        self.btn_resume = QPushButton(_("Resume"))
        self.btn_cancel_task = QPushButton(_("Cancel task"))
        self.btn_cancel_task.setToolTip(_("Ends the current task; the next scheduled one starts"))
        self.btn_cancel_task.setStyleSheet(
            "QPushButton { color: #c62828; } QPushButton:disabled { color: palette(mid); }"
        )
        for b in (self.btn_pause, self.btn_resume, self.btn_cancel_task):
            b.setVisible(False)
        self.btn_cmd = QPushButton(_("Run command…"))
        self.btn_recheck = QPushButton(_("Re-run checks"))
        self.btn_stop_tests = QPushButton(_("Stop tests"))
        self.btn_stop_tests.setToolTip(_("Ends the running tests; the laptop stays untested"))
        self.btn_stop_tests.setVisible(False)
        self.btn_reboot = QPushButton(_("Reboot"))
        self.btn_shutdown = QPushButton(_("Shut down"))
        self.btn_delete = QPushButton(_("Delete record"))
        self.btn_delete.setToolTip(_("Removes the selected laptops from the list (Del key)"))
        for b in (
            self.btn_shred,
            self.btn_install,
            self.btn_pause,
            self.btn_resume,
            self.btn_cancel_task,
            self.btn_cmd,
            self.btn_recheck,
            self.btn_stop_tests,
            self.btn_reboot,
            self.btn_shutdown,
        ):
            actions.addWidget(b)
        actions.addStretch(1)
        actions.addWidget(self.btn_delete)
        ll.addLayout(actions)

        self.detail = DetailPanel()
        self.detail.copied.connect(lambda t: self.statusBar().showMessage(_("Copied: {text}", text=t[:80]), 2500))
        self.detail.tag_requested.connect(self.tag_on_labdoo)
        self.detail.notes_changed.connect(self.save_notes)
        self.detail.play_sound.connect(self.play_sound)
        self.detail.speaker_result.connect(self.set_speaker_result)
        self.detail.markers_set.connect(self.set_device_markers)
        self.detail.new_marker.connect(self.new_marker_for)
        tt = self.detail.tasks_tab
        tt.action.connect(self.task_action)
        tt.list_action.connect(self.task_list_action)
        tt.shutdown_set.connect(self.set_tasks_shutdown)
        self.monitor = None  # File → Tasks Monitor

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([800, 600])
        self.setCentralWidget(split)

        self._menu()
        self.server_label = QLabel()
        self.version_label = QLabel()
        self.version_label.setStyleSheet("color: #b9770e")
        self.version_label.hide()
        self.statusBar().addPermanentWidget(self.version_label)
        self.content_label = QLabel()
        self.content_label.setStyleSheet("color: palette(dark);")
        self.content_label.hide()
        self.statusBar().addPermanentWidget(self.content_label)
        self.statusBar().addPermanentWidget(self.server_label)
        self._content_timer = QTimer(self)
        self._content_timer.timeout.connect(self._show_content_job)

        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(self._open_on_labdoo)
        self.btn_shred.clicked.connect(self.do_shred)
        self.btn_install.clicked.connect(self.do_install)
        self.btn_pause.clicked.connect(lambda: self.halt_selected("pause"))
        self.btn_resume.clicked.connect(lambda: self.halt_selected("resume"))
        self.btn_cancel_task.clicked.connect(lambda: self.halt_selected("cancel"))
        self.btn_cmd.clicked.connect(self.do_command)
        self.btn_recheck.clicked.connect(self.do_recheck)
        self.btn_stop_tests.clicked.connect(self.do_stop_tests)
        self.btn_reboot.clicked.connect(lambda: self._simple("reboot", _("Reboot")))
        self.btn_shutdown.clicked.connect(lambda: self._simple("shutdown", _("Shut down")))
        self.btn_delete.clicked.connect(self.do_delete)
        # Del (and the Mac's backspace-like delete key) in the list
        for key in [QKeySequence.Delete] + ([QKeySequence(Qt.Key_Backspace)] if sys.platform == "darwin" else []):
            QShortcut(key, self.table, self.do_delete, context=Qt.WidgetShortcut)

        bridge.event.connect(self.on_event)
        self.labdoo_job = None
        # the Firefox helper stores Labdoo IDs in the database
        self._db_version = db.data_version()
        self._db_timer = QTimer(self)
        self._db_timer.timeout.connect(self._check_db)
        self._db_timer.start(3000)
        self._pending_reload = False
        self.current = None
        self._show_labdoo(bool(getattr(cfg, "labdoo_online", False)))
        self.reload()
        self._update_buttons()
        if open_usb:
            QTimer.singleShot(300, self.generate_client_config)
        else:
            QTimer.singleShot(300, self._first_dialogs)
        QTimer.singleShot(500, self._startup_labdoo)

    def _first_dialogs(self):
        """At start: ask once about labdoo.org, then the intro or, on the
        very first start, the USB dialog."""
        self.ask_labdoo_online()
        if getattr(self.cfg, "show_intro", False):
            self.show_intro()
        elif self.cfg.token_generated:
            self.generate_client_config()

    def ask_labdoo_online(self):
        """Ask once (first start, or the first start of a version with this
        setting) whether to load information from labdoo.org."""
        if getattr(self.cfg, "labdoo_asked", True):
            return
        if not getattr(self.cfg, "labdoo_online", False):
            answer = QMessageBox.question(
                self,
                _("Load information from labdoo.org"),
                _(
                    "Load the Labdoo ID and status of your laptops from labdoo.org?\n\n"
                    "The server then downloads the public list of dootronics from platform.labdoo.org "
                    "(about 6 MB) and can import dootronics. You can change this in the settings."
                ),
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.Yes,
            )
            self.set_labdoo_online(answer == QMessageBox.Yes)
        try:
            server_config.set_value(self.cfg.path, "labdoo_asked", "yes")
        except OSError:
            pass
        self.cfg.labdoo_asked = True

    def _menu(self):
        m = self.menuBar().addMenu(_("&File"))
        a = QAction(elevation_icon(), _("Prepare USB Boot Device…"), self)
        a.setShortcut(QKeySequence("Ctrl+G"))
        a.triggered.connect(lambda: self.generate_client_config())
        m.addAction(a)
        a = QAction(_("Educational Content Manager…"), self)
        a.triggered.connect(self.open_content_manager)
        m.addAction(a)
        a = QAction(_("Manage markers…"), self)
        a.triggered.connect(self.manage_markers)
        m.addAction(a)
        a = QAction(_("Tasks Monitor…"), self)
        a.setShortcut(QKeySequence("Ctrl+T"))
        a.triggered.connect(self.open_tasks_monitor)
        m.addAction(a)
        m.addSeparator()
        a = QAction(_("Export…"), self)
        a.setShortcut(QKeySequence("Ctrl+E"))
        a.triggered.connect(self.export)
        m.addAction(a)
        a = QAction(_("Import…"), self)
        a.setShortcut(QKeySequence("Ctrl+I"))
        a.triggered.connect(self.import_json)
        m.addAction(a)
        m.addSeparator()
        a = QAction(_("Open data folder"), self)
        a.triggered.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.cfg.path))))
        m.addAction(a)
        m.addSeparator()
        a = QAction(_("Quit"), self)
        a.setShortcut(QKeySequence.Quit)
        a.triggered.connect(self.close)
        m.addAction(a)
        st = self.menuBar().addMenu(_("&Settings"))
        lang_menu = st.addMenu(_("Language"))
        group = QActionGroup(self)
        current = getattr(self.cfg, "language", "") or ""
        for code, name in [("", _("System language"))] + list(i18n.LANGUAGES.items()):
            a = QAction(name, self, checkable=True)
            a.setChecked(code == current)
            a.triggered.connect(lambda _checked=False, c=code: self.set_language(c))
            group.addAction(a)
            lang_menu.addAction(a)
        self.act_labdoo_online = QAction(_("Load information from labdoo.org"), self, checkable=True)
        self.act_labdoo_online.setChecked(bool(getattr(self.cfg, "labdoo_online", False)))
        self.act_labdoo_online.toggled.connect(self.set_labdoo_online)
        st.addAction(self.act_labdoo_online)
        self.act_auto_test = QAction(_("Automatically test untested laptops"), self, checkable=True)
        self.act_auto_test.setToolTip(_('Off: laptops only send their information; "Re-run checks" tests them.'))
        self.act_auto_test.setChecked(bool(getattr(self.cfg, "auto_test", True)))
        self.act_auto_test.toggled.connect(self.set_auto_test)
        st.addAction(self.act_auto_test)
        self.act_start_tasks = QAction(_("Start tasks immediately"), self, checkable=True)
        self.act_start_tasks.setToolTip(_('Off: added tasks wait until you click "Run tasks".'))
        self.act_start_tasks.setChecked(bool(getattr(self.cfg, "start_tasks", True)))
        self.act_start_tasks.toggled.connect(self.set_start_tasks)
        st.addAction(self.act_start_tasks)
        self.act_authenticate = QAction(
            _("Authenticate connecting devices (recommended in shared networks)"), self, checkable=True
        )
        self.act_authenticate.setToolTip(
            _(
                "Laptops need the token from the USB drive's configuration. Off: any device on the network can connect as a laptop."
            )
        )
        self.act_authenticate.setChecked(bool(getattr(self.cfg, "authenticate", True)))
        self.act_authenticate.toggled.connect(self.set_authenticate)
        st.addAction(self.act_authenticate)
        self.act_advertise = QAction(_("Devices can find this server automatically (mDNS)"), self, checkable=True)
        self.act_advertise.setToolTip(
            _(
                "Announces the server on the network (mDNS and broadcast). Off: laptops use the server address on the USB drive."
            )
        )
        self.act_advertise.setChecked(bool(getattr(self.cfg, "advertise", True)))
        self.act_advertise.toggled.connect(self.set_advertise)
        st.addAction(self.act_advertise)
        self.act_confirm_delete = QAction(_("Ask before deleting records"), self, checkable=True)
        self.act_confirm_delete.setChecked(bool(getattr(self.cfg, "confirm_delete", True)))
        self.act_confirm_delete.toggled.connect(self.set_confirm_delete)
        st.addAction(self.act_confirm_delete)
        h = self.menuBar().addMenu(_("&Help"))
        a = QAction(_("Introduction"), self)
        a.triggered.connect(self.show_intro)
        h.addAction(a)
        for text, url in ((_("Quick start"), QUICK_START_URL), (_("User manual"), MANUAL_URL)):
            a = QAction(text, self)
            a.triggered.connect(lambda _checked=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            h.addAction(a)
        a = QAction(_("Get browser extension…"), self)
        a.triggered.connect(self.get_extension)
        h.addAction(a)
        h.addSeparator()
        a = QAction(_("Check for updates"), self)
        a.triggered.connect(self.check_updates)
        h.addAction(a)
        a = QAction(_("Source code on GitHub"), self)
        a.triggered.connect(lambda: QDesktopServices.openUrl(QUrl(REPO_URL)))
        h.addAction(a)
        h.addSeparator()
        a = QAction(_("About"), self)
        a.triggered.connect(self.about)
        h.addAction(a)

    def about(self):
        about_box(self).exec()

    def check_updates(self):
        """Ask GitHub for the latest release and offer to open it."""
        QGuiApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            latest = flash.latest_release()
        except Exception as exc:
            latest, error = None, str(exc)
        finally:
            QGuiApplication.restoreOverrideCursor()
        if latest is None:
            QMessageBox.warning(self, _("Check for updates"), _("Could not reach GitHub: {error}", error=error))
            return
        tag, url = latest
        if (versions.compare(tag, __version__) or 0) <= 0:
            QMessageBox.information(
                self, _("Check for updates"), _("You have the latest version ({version}).", version=__version__)
            )
            return
        answer = QMessageBox.question(
            self,
            _("Check for updates"),
            _(
                "Version {new} is available (you have {old}). Open the download page on GitHub?",
                new=tag.lstrip("v"),
                old=__version__,
            ),
        )
        if answer == QMessageBox.Yes:
            QDesktopServices.openUrl(QUrl(url))

    def show_intro(self):
        dlg = IntroDialog(self, self.generate_client_config, self.get_extension)
        dlg.dont_show.setChecked(not getattr(self.cfg, "show_intro", True))
        dlg.exec()
        show = not dlg.dont_show.isChecked()
        if show != getattr(self.cfg, "show_intro", True):
            server_config.set_value(self.cfg.path, "show_intro", "yes" if show else "no")
            self.cfg.show_intro = show

    def set_language(self, code):
        """Store the language; it applies at the next start."""
        if code == (getattr(self.cfg, "language", "") or ""):
            return
        server_config.set_value(self.cfg.path, "language", code)
        self.cfg.language = code
        QMessageBox.information(self, _("Language"), _("The language changes after a restart of the server."))

    @staticmethod
    def _open_in_firefox(url):
        """Open url in Firefox (the extension lives there), else in the
        default browser. Returns True if Firefox was used."""
        ff = find_firefox()
        if ff:
            try:
                # a second Firefox process on macOS only says "already running"
                subprocess.Popen(["open", "-a", ff, url] if ff.endswith(".app") else [ff, url])
                return True
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl(url))
        return False

    def get_extension(self):
        """Open the Firefox extension of this server's release in Firefox,
        which then offers to install it."""
        if self._open_in_firefox(extension_url()):
            self.statusBar().showMessage(
                _("Opened the extension download in Firefox. Open the file there to install it."), 10000
            )
        else:
            self.statusBar().showMessage(_("Download the extension and open it in Firefox to install it."), 10000)

    def tag_on_labdoo(self, serial):
        """Open Create Dootronic; the extension fills the form with this
        laptop when the page opens (after logging in, if needed)."""
        try:
            firefox.request_fill(self.cfg.db_path, serial)
        except OSError as exc:
            log.warning("could not store the fill request: %s", exc)
        self._open_in_firefox(DOOTRONIC_URL)
        self.statusBar().showMessage(
            _(
                "Opened Create Dootronic. With the Firefox extension the form is filled in with {serial}, also after logging in.",
                serial=serial,
            ),
            15000,
        )

    # ---------------------------------------------------------- Labdoo

    def set_start_tasks(self, on):
        on = bool(on)
        try:
            server_config.set_value(self.cfg.path, "start_tasks", "yes" if on else "no")
        except OSError as exc:
            log.warning("could not store start_tasks: %s", exc)
        self.cfg.start_tasks = on
        if on:
            for s in list(self.tasks.seen):
                self.tasks.pump(s)
        if self.current:
            self.show_tasks(self.current)

    def set_authenticate(self, on):
        try:
            server_config.set_value(self.cfg.path, "authenticate", "yes" if on else "no")
        except OSError as exc:
            log.warning("could not store authenticate: %s", exc)
        self.cfg.authenticate = on

    def set_advertise(self, on):
        on = bool(on)
        try:
            server_config.set_value(self.cfg.path, "advertise", "yes" if on else "no")
        except OSError as exc:
            log.warning("could not store advertise: %s", exc)
        if hasattr(self.backend, "set_advertise"):
            self.backend.set_advertise(on)
        self.cfg.advertise = on

    def set_auto_test(self, on):
        try:
            server_config.set_value(self.cfg.path, "auto_test", "yes" if on else "no")
        except OSError as exc:
            log.warning("could not store auto_test: %s", exc)
        self.cfg.auto_test = on

    def set_labdoo_online(self, on):
        on = bool(on)
        changed = on != bool(getattr(self.cfg, "labdoo_online", False))
        if changed:
            server_config.set_value(self.cfg.path, "labdoo_online", "yes" if on else "no")
            self.cfg.labdoo_online = on
        if self.act_labdoo_online.isChecked() != on:
            self.act_labdoo_online.setChecked(on)
        self._show_labdoo(on)
        if changed and on:
            self.update_labdoo()

    def _show_labdoo(self, on):
        """Labdoo columns, buttons and details only when loading from
        labdoo.org is on."""
        for key in ("labdoo_id", "labdoo_status"):
            self.table.setColumnHidden([k for k, _l in COLUMNS].index(key), not on)
        # with Labdoo ID and status the serial number is not needed in the list
        self.table.setColumnHidden([k for k, _l in COLUMNS].index("serial"), on)
        self.btn_labdoo_update.setVisible(on)
        self.btn_labdoo_import.setVisible(on)
        self.btn_labels.setVisible(on)
        self.detail.set_labdoo_on(on)

    def print_labels(self):
        """Choose laptops (the selected ones preselected), load their labels
        from labdoo.org and print them or save them as PDF."""
        dlg = PrintLabelsDialog(self, self.db, self.selected_serials())
        if not dlg.exec():
            return
        choice, ids = dlg.choice, dlg.ids
        self._labdoo_run(
            lambda progress, cancel: labelsheet.fetch(ids),
            lambda result, error: self._labels_loaded(result, error, choice, len(ids)),
            _("Loading the labels from labdoo.org …"),
        )

    def _labels_loaded(self, result, error, choice, wanted):
        if error:
            QMessageBox.warning(self, _("Print labels"), error)
            return
        labels, logo = result
        if not labels:
            QMessageBox.warning(self, _("Print labels"), _("labdoo.org returned no labels for these IDs."))
            return
        from PySide6.QtCore import QMarginsF
        from PySide6.QtGui import QPageLayout, QPageSize
        from PySide6.QtPrintSupport import QPrintDialog, QPrinter

        printer = QPrinter(QPrinter.HighResolution)
        printer.setPageLayout(
            QPageLayout(
                QPageSize(QPageSize.A4), QPageLayout.Portrait, QMarginsF(10, 10, 10, 10), QPageLayout.Millimeter
            )
        )
        if choice == "pdf":
            name = "labdoo-labels.pdf" if len(labels) > 1 else f"labdoo-labels-{labels[0]['id']}.pdf"
            path, _filter = QFileDialog.getSaveFileName(self, _("Save as PDF…"), name, "PDF (*.pdf)")
            if not path:
                return
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            printer.setOutputFormat(QPrinter.PdfFormat)
            printer.setOutputFileName(path)
        elif QPrintDialog(printer, self).exec() != QDialog.Accepted:
            return
        if not print_label_document(label_document(labels, logo), printer):
            QMessageBox.warning(
                self,
                _("Print labels"),
                _("Could not write {path}", path=path) if choice == "pdf" else _("Could not start printing."),
            )
            return
        msg = (
            _("Saved the labels of {n} laptop(s) to {path}", n=len(labels), path=path)
            if choice == "pdf"
            else _("Sent the labels of {n} laptop(s) to the printer", n=len(labels))
        )
        if len(labels) < wanted:
            msg += " " + _("{n} not found on labdoo.org.", n=wanted - len(labels))
        self.statusBar().showMessage(msg, 15000)

    def _open_on_labdoo(self, index):
        if not getattr(self.cfg, "labdoo_online", False):
            return
        dev = self.db.get(self.model.serial_at(self.proxy.mapToSource(index).row()))
        if dev and dev.get("labdoo_id"):
            QDesktopServices.openUrl(QUrl(labdoo.url(dev["labdoo_id"])))

    def _labdoo_run(self, fn, done, text, quiet=False):
        """quiet: no busy cursor (a background update at start)."""
        if self.labdoo_job is not None:
            return
        self.labdoo_job = Job(fn)
        self.labdoo_job.finished_with.connect(lambda r, e: self._labdoo_finished(done, r, e, quiet))
        for b in (self.btn_labdoo_update, self.btn_labdoo_import):
            b.setEnabled(False)
        self.statusBar().showMessage(text)
        if not quiet:
            QGuiApplication.setOverrideCursor(Qt.BusyCursor)
        self.labdoo_job.start()

    def _labdoo_finished(self, done, result, error, quiet=False):
        self.labdoo_job.wait()
        exc, self.labdoo_job = self.labdoo_job.exc, None
        if error:
            error = labdoo_error_text(exc, error)
        if not quiet:
            QGuiApplication.restoreOverrideCursor()
        for b in (self.btn_labdoo_update, self.btn_labdoo_import):
            b.setEnabled(True)
        self.statusBar().clearMessage()
        done(result, error)

    def update_labdoo(self, quiet=False):
        """Load the dootronics list and fill in IDs and statuses. quiet (at
        start): the result and errors go to the status bar, no dialogs."""
        self._labdoo_run(
            lambda progress, cancel: labdoo.download_list(),
            lambda index, error: self._labdoo_updated(index, error, quiet),
            _("Loading the list of dootronics from labdoo.org …"),
            quiet,
        )

    def _startup_labdoo(self):
        """Update the Labdoo data at start when loading from labdoo.org is on
        (on the very first start, answering the question does it)."""
        if getattr(self.cfg, "labdoo_online", False) and getattr(self.cfg, "labdoo_asked", True):
            self.update_labdoo(quiet=True)

    def _labdoo_updated(self, index, error, quiet=False):
        if error:
            if quiet:
                self.statusBar().showMessage(error.replace("\n", " "), 30000)
            else:
                QMessageBox.warning(self, _("Update Labdoo data"), error)
            return
        done = labdoo.apply(self.db, index)
        self.reload()
        if quiet:
            self.statusBar().showMessage(
                _(
                    "Labdoo data updated: {n} Labdoo ID(s) found, {m} status(es) updated.",
                    n=len(done["ids"]),
                    m=done["statuses"],
                ),
                15000,
            )
            return
        lines = [
            _("{n} Labdoo ID(s) found, {m} status(es) updated.", n=len(done["ids"]), m=done["statuses"]),
            _("{n} laptop(s) not found on labdoo.org (untagged).", n=done["untagged"]),
        ]
        if done["several"]:
            lines.append("")
            lines.append(
                _('Several dootronics have the same serial number. Use "Import from Labdoo…" with the right ID:')
            )
            for serial, ids in done["several"]:
                lines.append(f"{serial}: " + ", ".join(labdoo.short_id(i) for i in ids))
        QMessageBox.information(self, _("Update Labdoo data"), "\n".join(lines))

    def import_labdoo(self):
        dlg = LabdooImportDialog(self, self.cfg, self.db)
        if dlg.exec() != QDialog.Accepted:
            return
        self.import_entries(dlg.entries, dlg.missing)

    def import_entries(self, entries, missing=()):
        """Add dootronics from labdoo.org to the list. A laptop that is in
        the list already gets the Labdoo ID and status."""
        imported, updated, no_serial = [], [], []
        devs = self.db.all()
        for e in entries:
            lid = e["id"]
            serial = (e.get("serial") or "").strip()
            if not labdoo.serial_keys(serial):
                no_serial.append(labdoo.short_id(lid))
                continue
            known = next((d for d in devs if labdoo.same_serial(d["serial"], serial)), None)
            if known:
                self.db.set_labdoo(known["serial"], lid, e.get("status") or None)
                updated.append(known["serial"])
            else:
                self.db.import_device(serial, e.get("model") or "", lid, e.get("status") or None)
                devs.append({"serial": serial})
                imported.append(serial)
        self.reload()
        last = (imported or updated or [None])[-1]
        if last:
            self.select_serial(last)
        lines = []
        if imported:
            lines.append(_("{n} laptop(s) imported. They appear in grey until they connect.", n=len(imported)))
        if updated:
            lines.append(_("{n} already in the list; Labdoo ID and status updated.", n=len(updated)))
        if no_serial:
            lines.append(_("No serial number on labdoo.org: {ids}", ids=", ".join(no_serial)))
        if missing:
            lines.append(_("Not found: {ids}", ids=", ".join(labdoo.short_id(i) for i in missing)))
        if no_serial or missing or len(entries) > 1:
            QMessageBox.information(self, _("Import from Labdoo"), "\n".join(lines) or _("Nothing imported."))
        elif lines:
            self.statusBar().showMessage(lines[0], 10000)

    def select_serial(self, serial):
        for row in range(self.proxy.rowCount()):
            src = self.proxy.mapToSource(self.proxy.index(row, 0))
            if self.model.serial_at(src.row()) == serial:
                self.table.selectRow(row)
                self.table.scrollTo(self.proxy.index(row, 0))
                return

    def _check_db(self):
        try:
            v = self.db.data_version()
        except sqlite3.Error:
            return
        if v != self._db_version:
            self._db_version = v
            self.schedule_reload()

    # ---------------------------------------------------------- data

    def reload(self):
        selected = set(self.selected_serials())
        current = self.current
        self.model.reload()
        self._markers_loaded()
        sel = self.table.selectionModel()
        sel.blockSignals(True)
        self.table.clearSelection()
        for row in range(self.proxy.rowCount()):
            src = self.proxy.mapToSource(self.proxy.index(row, 0))
            serial = self.model.serial_at(src.row())
            if serial in selected:
                sel.select(
                    self.proxy.index(row, 0),
                    QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows,
                )
        sel.blockSignals(False)
        if current:
            self.show_detail(current, keep_log=True)
        online = len(self.backend.online())
        ips = ", ".join(local_ipv4_addresses()) or "?"
        self.server_label.setText(
            _(
                "Listening on {ips} port {port} - {online} online / {total} devices",
                ips=ips,
                port=self.cfg.port,
                online=online,
                total=len(self.model.rows),
            )
        )
        self._update_buttons()

    def schedule_reload(self):
        # Collapse bursts of events into one reload
        if not self._pending_reload:
            self._pending_reload = True
            QTimer.singleShot(300, self._do_reload)

    def _check_client_version(self, serial, client_version):
        """Subtle hint when a client is newer than this server."""
        if versions.compare(client_version, __version__) == 1:
            self.version_label.setText(
                _(
                    "⚠ {serial} runs client {client}, server {server} is outdated",
                    serial=serial,
                    client=client_version,
                    server=__version__,
                )
            )
            self.version_label.setToolTip(_("Download the matching server from the releases page."))
            self.version_label.show()

    def _do_reload(self):
        self._pending_reload = False
        self.reload()

    def on_event(self, kind, serial, payload):
        if kind == "online":
            self._check_client_version(serial, (payload or {}).get("version"))
        if kind == "command_output":
            if serial == self.current:
                cur = self.detail.log.textCursor()
                cur.movePosition(cur.MoveOperation.End)
                cur.insertText(payload.get("text", ""))
                self.detail.log.ensureCursorVisible()
            return
        if kind.startswith("content_"):
            self._content_event(kind[len("content_") :], payload or {})
            return
        if kind == "command_done" and (payload or {}).get("id") in self.waiters:
            self.waiters.pop(payload["id"])(payload.get("result"), payload.get("error"))
        if kind in ("command_sent", "command_done") and serial == self.current:
            self.detail.show_log(self.db.commands(serial))
        if kind == "command_done" and payload.get("error") and not payload.get("busy"):
            self.statusBar().showMessage(f"{serial}: {payload['error']}", 8000)
        if kind in ("tasks", "jobs", "stage", "online", "offline"):
            if serial == self.current:
                self.show_tasks(serial)
            if self.monitor is not None:
                self.monitor.schedule_refresh()
        if kind in ("tasks", "jobs"):
            self._update_buttons()
        if kind == "install_state" and (payload or {}).get("finished"):
            self.statusBar().showMessage(_("{serial}: installation finished", serial=serial), 10000)
        if kind in ("stage", "online", "offline", "install_state"):
            self._update_buttons()  # Pause/Cancel while a task runs
        self.schedule_reload()

    def selected_serials(self):
        rows = {i.row() for i in self.table.selectionModel().selectedRows()}
        out = []
        for r in sorted(rows):
            src = self.proxy.mapToSource(self.proxy.index(r, 0))
            s = self.model.serial_at(src.row())
            if s:
                out.append(s)
        return out

    def _selection_changed(self, *_):
        serials = self.selected_serials()
        idx = self.table.currentIndex()
        cur = None
        if idx.isValid():
            cur = self.model.serial_at(self.proxy.mapToSource(idx).row())
        if cur not in serials:
            cur = serials[0] if serials else None
        self.current = cur
        self.show_detail(cur)
        self._update_buttons()

    def show_tasks(self, serial):
        """The Tasks tab of the laptop in the details."""
        dev = self.db.get(serial) if serial else None
        tasks = self.tasks.tasks(serial) if dev else []
        self.detail.tasks_tab.show_tasks(
            serial if dev else None,
            tasks,
            bool((dev or {}).get("tasks_shutdown")),
            bool(dev) and self.backend.is_online(serial),
            progress=self.backend.progress.get(serial) if dev else None,
            waiting=bool(dev) and self.tasks.waiting_for_run(serial),
        )
        open_ = sum(1 for t in tasks if t["state"] in _tasks.OPEN)
        review = any(t["state"] == "failed" and not t.get("reviewed") for t in tasks)
        tabs = self.detail.tabs
        idx = tabs.indexOf(self.detail.tasks_tab)
        tabs.setTabText(idx, _("Tasks") + (f" ({open_})" if open_ else "") + (" !" if review else ""))
        # only for laptops with tasks
        if not tasks and tabs.currentIndex() == idx:
            tabs.setCurrentIndex(0)
        tabs.setTabVisible(idx, bool(tasks))

    def open_tasks(self, serial):
        """Select the laptop and show its Tasks tab."""
        for r in range(self.proxy.rowCount()):
            src = self.proxy.mapToSource(self.proxy.index(r, 0))
            if self.model.serial_at(src.row()) == serial:
                self.table.selectRow(r)
                self.table.setCurrentIndex(self.proxy.index(r, 0))
                self.table.scrollTo(self.proxy.index(r, 0))
                break
        if self.current != serial:
            self.current = serial
            self.show_detail(serial)
        self.show_tasks(serial)
        if self.detail.tabs.isTabVisible(self.detail.tabs.indexOf(self.detail.tasks_tab)):
            self.detail.tabs.setCurrentWidget(self.detail.tasks_tab)

    def show_detail(self, serial, keep_log=False):
        if serial is None:
            self.detail.show_device(None, False)
            self.detail.log.clear()
            self.show_tasks(None)
            return
        dev = self.db.get(serial)
        if dev is None:
            self.current = None
            self.detail.show_device(None, False)
            self.show_tasks(None)
            return
        self.show_tasks(serial)
        self.detail.show_device(
            dev,
            self.backend.is_online(serial),
            self.backend.progress.get(serial),
            getattr(self.backend, "eta", {}).get(serial),
            install=getattr(self.backend, "install", {}).get(serial),
        )
        if not keep_log:
            self.detail.show_log(self.db.commands(serial))

    def _update_buttons(self):
        serials = self.selected_serials()
        n_online = sum(1 for s in serials if self.backend.is_online(s))
        testing = self._testing(serials)
        can_install = self._can_add(serials, J.INSTALL)
        can_test = [s for s in serials if self.backend.is_online(s) and s not in testing]
        pausable, resumable, cancellable = self._halt_targets(serials)
        # with several laptops selected the buttons act on all online ones
        for b, label, n in (
            (self.btn_shred, "Wipe drives…", n_online),
            (self.btn_install, "Install content…", len(can_install)),
            (self.btn_pause, "Pause", len(pausable)),
            (self.btn_resume, "Resume", len(resumable)),
            (self.btn_cancel_task, "Cancel task", len(cancellable)),
            (self.btn_cmd, "Run command…", n_online),
            (self.btn_recheck, "Re-run checks", len(can_test)),
            (self.btn_stop_tests, "Stop tests", len(testing)),
            (self.btn_reboot, "Reboot", n_online),
            (self.btn_shutdown, "Shut down", n_online),
            (self.btn_delete, "Delete record", len(serials)),
        ):
            text = _(label)
            b.setText(f"{text} ({n})" if n > 1 else text)
            b.setEnabled(n > 0)
        self.btn_pause.setVisible(bool(pausable))
        self.btn_resume.setVisible(bool(resumable))
        self.btn_cancel_task.setVisible(bool(cancellable))
        self.btn_install.setVisible(not self._installing(serials) or bool(can_install))
        # both while some selected laptops test and others could
        self.btn_stop_tests.setVisible(bool(testing))
        self.btn_recheck.setVisible(not testing or bool(can_test))

    def _halt_targets(self, serials):
        """(pausable, resumable, cancellable): the laptops whose current task can be paused, resumed or cancelled."""
        pausable, resumable, cancellable = [], [], []
        for s in serials:
            t = self.tasks.current(s)
            if t is None or t["state"] not in _tasks.ACTIVE:
                continue
            online = self.backend.is_online(s)
            if t["state"] == "running" and online and not t.get("request"):
                pausable.append(s)
            if t["state"] == "paused" and online:
                resumable.append(s)
            if t.get("request") != "cancel" and (t["state"] != "running" or online):
                cancellable.append(s)
        return pausable, resumable, cancellable

    def _can_add(self, serials, kind):
        """The selected laptops that take a task of this kind now."""
        out = []
        for s in serials:
            try:
                self.tasks.check_add(s, kind)
            except _tasks.TaskRefused:
                continue
            out.append(s)
        return out

    def _doing(self, serials, kind):
        """The laptops that run a job of this kind, as they report it."""
        return [s for s in serials if self.backend.is_online(s) and self.backend.doing(s, kind)]

    def _wiping(self, serials):
        return self._doing(serials, J.WIPE)

    def _installing(self, serials):
        return self._doing(serials, J.INSTALL)

    def _testing(self, serials):
        return self._doing(serials, J.TESTS)

    def _context_menu(self, pos):
        """Right click on the list: copy, the laptop actions, Labdoo page, remove."""
        if not self.table.indexAt(pos).isValid():
            return
        menu = self.context_menu(self.selected_serials())
        if menu is not None:
            menu.exec(self.table.viewport().mapToGlobal(pos))

    def context_menu(self, serials):
        if not serials:
            return None
        menu = QMenu(self)
        menu.addAction(_("Copy all information"), lambda: self.copy_info(serials))
        menu.addAction(_("Copy as JSON"), lambda: self.copy_json(serials))
        menu.addSeparator()
        installing = self._installing(serials)
        testing = self._testing(serials)
        pausable, resumable, cancellable = self._halt_targets(serials)
        can_test = [s for s in serials if self.backend.is_online(s) and s not in testing]
        for b, shown in (
            (self.btn_shred, True),
            (self.btn_install, not installing or bool(self._can_add(serials, J.INSTALL))),
            (self.btn_pause, bool(pausable)),
            (self.btn_resume, bool(resumable)),
            (self.btn_cancel_task, bool(cancellable)),
            (self.btn_cmd, True),
            (self.btn_recheck, not testing or bool(can_test)),
            (self.btn_stop_tests, bool(testing)),
            (self.btn_reboot, True),
            (self.btn_shutdown, True),
        ):
            if shown:
                a = menu.addAction(b.text(), b.click)
                a.setEnabled(b.isEnabled())
        if any(self.tasks.tasks(s) for s in serials[:1]) and len(serials) == 1:
            menu.addAction(_("Show tasks"), lambda: self.open_tasks(serials[0]))
        if getattr(self.cfg, "labdoo_online", False) and len(serials) == 1:
            dev = self.db.get(serials[0]) or {}
            menu.addSeparator()
            if dev.get("labdoo_id"):
                menu.addAction(
                    _("View on Labdoo website"), lambda: QDesktopServices.openUrl(QUrl(labdoo.url(dev["labdoo_id"])))
                )
            else:
                menu.addAction(_("Tag on labdoo.org"), lambda: self.tag_on_labdoo(serials[0]))
        menu.addSeparator()
        menu.addAction(self.btn_delete.text(), self.do_delete)
        return menu

    def copy_info(self, serials):
        """All information of the laptops as text, one block each."""
        on = bool(getattr(self.cfg, "labdoo_online", False))
        blocks = []
        for s in serials:
            dev = self.db.get(s)
            if dev is not None:
                blocks.append(present.as_text(dev, self.backend.is_online(s), on))
        QGuiApplication.clipboard().setText("\n\n".join(blocks))
        self.statusBar().showMessage(_("Copied the information of {n} device(s)", n=len(blocks)), 4000)

    def copy_json(self, serials):
        """The reports as JSON: one object, or serial -> report for several."""
        reports = {s: (self.db.get(s) or {}).get("report") for s in serials}
        data = next(iter(reports.values())) if len(reports) == 1 else reports
        QGuiApplication.clipboard().setText(json.dumps(data, indent=2))
        self.statusBar().showMessage(_("Copied the report of {n} device(s) as JSON", n=len(reports)), 4000)

    def _online_selected(self):
        sel = self.selected_serials()
        online = [s for s in sel if self.backend.is_online(s)]
        if len(online) < len(sel):
            self.statusBar().showMessage(
                _("{n} selected device(s) are offline and are skipped", n=len(sel) - len(online)), 5000
            )
        return online

    # ---------------------------------------------------------- actions

    def _send(self, serials, action, **params):
        failed = [s for s in serials if self.backend.send_command(s, action, **params) is None]
        if failed:
            QMessageBox.warning(self, _("Not sent"), _("Could not send to:") + "\n" + "\n".join(failed))

    def _simple(self, action, label):
        serials = self._online_selected()
        if not serials:
            return
        if action in ("reboot", "shutdown"):
            serials = self._confirm_power(serials, action, label)
            if not serials:
                return
        self._send(serials, action)

    def _confirm_power(self, serials, action, label):
        """Ask before switching off laptops that are wiping or installing.
        Returns the laptops to send the command to."""
        wiping = set(self._wiping(serials))
        installing = set(self._installing(serials))
        busy = [s for s in serials if s in wiping or s in installing]
        if not busy:
            return serials
        if len(serials) == 1:
            text = _("This laptop is wiping its drives.") if busy[0] in wiping else _("This laptop is installing.")
        else:
            text = _("{n} of the {total} laptops are wiping or installing.", n=len(busy), total=len(serials))
        info = _("This stops the task. It shows as paused and can be resumed when the laptop is back.")
        box = QMessageBox(QMessageBox.Warning, label, text + "\n\n" + info, QMessageBox.Cancel, self)
        anyway = box.addButton(
            _("Reboot anyway") if action == "reboot" else _("Shut down anyway"), QMessageBox.DestructiveRole
        )
        others = None
        if len(busy) < len(serials):
            others = box.addButton(_("Only the others"), QMessageBox.AcceptRole)
            box.setDefaultButton(others)
        else:
            box.setDefaultButton(box.button(QMessageBox.Cancel))
        box.exec()
        clicked = box.clickedButton()
        if clicked is anyway:
            return serials
        if others is not None and clicked is others:
            return [s for s in serials if s not in busy]
        return []

    def _add_tasks(self, serials, kind, params):
        """Add a task to each laptop; params: one dict for all, or serial -> dict."""
        refused = []
        added = 0
        for s in serials:
            p = params.get(s) if isinstance(params, dict) and s in params else params
            try:
                self.tasks.add(s, kind, p)
                added += 1
                if s == self.current:
                    self.show_tasks(s)
                    self.detail.tabs.setCurrentWidget(self.detail.tasks_tab)
            except _tasks.TaskRefused as exc:
                refused.append(f"{s}: {_(str(exc))}")
        if refused:
            QMessageBox.warning(self, _("Not added"), _("These tasks were not added:") + "\n" + "\n".join(refused))
        if added:
            self.statusBar().showMessage(_("Task added for {n} laptop(s)", n=added), 5000)
        self._update_buttons()

    def _shred_conflicts(self, serials):
        """Ask before wiping laptops that install, will install or have an
        installed system. Returns the laptops to wipe."""
        lines, risky = [], []
        for s in serials:
            dev = self.db.get(s) or {}
            if self.tasks.planned(s, J.INSTALL) or self.backend.doing(s, J.INSTALL):
                lines.append(_("{serial}: an installation is planned or running; a wipe after it erases it", serial=s))
            elif dev.get("installed"):
                lines.append(
                    _(
                        "{serial}: {system} is installed; the wipe erases it",
                        serial=s,
                        system=present.installed_text(dev) or _("a system"),
                    )
                )
            elif self.tasks.planned(s, J.WIPE) or self.backend.doing(s, J.WIPE):
                lines.append(_("{serial}: a wipe is already planned or running", serial=s))
            else:
                continue
            risky.append(s)
        if not risky:
            return serials
        box = QMessageBox(QMessageBox.Warning, _("Wipe drives"), "\n".join(lines), QMessageBox.Cancel, self)
        anyway = box.addButton(_("Wipe anyway"), QMessageBox.DestructiveRole)
        others = box.addButton(_("Only the others"), QMessageBox.AcceptRole) if len(risky) < len(serials) else None
        box.setDefaultButton(others or box.button(QMessageBox.Cancel))
        box.exec()
        if box.clickedButton() is anyway:
            return serials
        if others is not None and box.clickedButton() is others:
            return [s for s in serials if s not in risky]
        return []

    def do_shred(self):
        serials = self._shred_conflicts(self._online_selected())
        if not serials:
            return
        targets = []
        ssd = False
        for s in serials:
            dev = self.db.get(s) or {}
            r = dev.get("report") or {}
            drives = [d for d in (r.get("storage") or {}).get("disks") or [] if d.get("shred_target")]
            ssd = ssd or any((d.get("type") or "HDD") != "HDD" for d in drives)
            disks = [f"{d['name']}: {d.get('size')} {d.get('type')} {d.get('model') or ''}" for d in drives]
            targets.append((s, (r.get("system") or {}).get("model"), disks or [_("(drive list not reported yet)")]))
        dlg = ShredDialog(self, targets, ssd=ssd, queued=self._would_wait(serials))
        if dlg.exec() == QDialog.Accepted:
            self._add_tasks(serials, J.WIPE, dlg.params())

    def _would_wait(self, serials):
        """A new task would not start at once (something runs or is scheduled, or the setting is off)."""
        return not self.tasks.autostart() or any(self.tasks.busy(s) for s in serials)

    def do_recheck(self):
        """The tests are no task: they start at once, also next to a wipe or installation."""
        serials = [s for s in self._online_selected() if s not in self._testing([s])]
        if serials:
            self._send(serials, "recheck")

    def do_stop_tests(self):
        serials = self._testing(self.selected_serials())
        if serials:
            self._send(serials, "stop_tests")

    def halt_selected(self, how):
        """Pause, resume or cancel the current task of the selected laptops."""
        pausable, resumable, cancellable = self._halt_targets(self.selected_serials())
        serials = {"pause": pausable, "resume": resumable, "cancel": cancellable}[how]
        self.halt_tasks(serials, how)

    def halt_tasks(self, serials, how):
        tasks = [t for t in (self.tasks.current(s) for s in serials) if t is not None]
        if tasks:
            self.halt_tasks_by_id(tasks, how)

    def _confirm_cancel(self, wipes):
        box = QMessageBox(
            QMessageBox.Warning,
            _("Cancel task"),
            _("Cancel the wipe on {n} laptop(s)?", n=len(wipes))
            + "\n\n"
            + "\n".join(t["serial"] for t in wipes)
            + "\n\n"
            + _(
                "The drives are left partly wiped. A running built-in SSD erase finishes first. "
                "The next scheduled task starts."
            ),
            QMessageBox.Yes | QMessageBox.No,
            self,
        )
        box.button(QMessageBox.Yes).setText(_("Cancel wipe"))
        box.button(QMessageBox.No).setText(_("Keep wiping"))
        box.setDefaultButton(QMessageBox.No)
        return box.exec() == QMessageBox.Yes

    def do_command(self):
        serials = self._online_selected()
        if not serials:
            return
        dlg = CommandDialog(self, len(serials))
        if dlg.exec() == QDialog.Accepted and dlg.cmd.text().strip():
            self._send(serials, "exec", cmd=dlg.cmd.text().strip(), timeout=dlg.timeout.value())

    # ---------------------------------------------------------- educational content

    def open_content_manager(self):
        if self.content_dialog is not None:
            self.content_dialog.raise_()
            self.content_dialog.activateWindow()
            return
        self.content_dialog = contentgui.ContentManagerDialog(self, self.store, self.cfg)
        try:
            self.content_dialog.exec()
        finally:
            self.content_dialog = None

    def _content_event(self, kind, info):
        """A content job was queued or finished."""
        if self.content_dialog is not None:
            self.content_dialog.refresh()
        if kind == "queued":
            self._content_timer.start(1000)
            self._show_content_job()
        elif kind == "finished":
            if info.get("error"):
                text = _("{title}: {error}", title=info.get("title"), error=info.get("error"))
            else:
                text = _("Finished: {title}", title=info.get("title"))
            self.statusBar().showMessage(text, 15000)
            if info.get("last"):
                self._content_timer.stop()
                self.content_label.hide()
                self._downloads_done(info.get("downloads") or [])

    def _downloads_done(self, downloads):
        """One notification when all started downloads are done (none for
        list updates, deletes or stopped downloads)."""
        if not downloads or any(d.get("error") == _("Stopped") for d in downloads):
            return
        failed = [d for d in downloads if d.get("error")]
        if not failed:
            text = _("All downloads are finished.")
        else:
            text = (
                _("{n} of {total} downloads failed:", n=len(failed), total=len(downloads))
                + "\n"
                + "\n".join(_("{title}: {error}", title=d["title"], error=d["error"]) for d in failed)
            )
        self._notify(_("Educational content"), text)

    def _show_content_job(self):
        job = self.store.jobs.current
        if job is None and not self.store.jobs.busy():
            self.content_label.hide()
            return
        self.content_label.setText(contentgui.job_text(job, len(self.store.jobs.pending())) if job else _("Waiting…"))
        self.content_label.show()

    def _notify(self, title, text):
        """Tell the user that background work is done, also when the window is in the background."""
        QApplication.alert(self)
        try:
            from PySide6.QtWidgets import QSystemTrayIcon

            if not QSystemTrayIcon.isSystemTrayAvailable():
                return
            if self.tray is None:
                self.tray = QSystemTrayIcon(self.windowIcon(), self)
            self.tray.show()
            self.tray.showMessage(title, text, QSystemTrayIcon.Information, 8000)
            QTimer.singleShot(12000, self.tray.hide)
        except Exception:  # only a convenience
            log.debug("tray message", exc_info=True)

    def _probe(self, serial, media, callback, disk=None):
        """Ask a laptop for its link, RAM, disks (and drives with content)."""
        params = {"media": bool(media)}
        if disk:
            params["disk"] = disk
        cid = self.backend.send_command(serial, "install_probe", **params)
        if cid is None:
            callback(None, _("offline"))
        else:
            self.waiters[cid] = callback

    def do_install(self):
        online = self._online_selected()
        serials = self._can_add(online, J.INSTALL)
        if len(serials) < len(online):
            self.statusBar().showMessage(
                _("{n} laptop(s) skipped: an installation is already planned or running", n=len(online) - len(serials)),
                8000,
            )
        if not serials:
            return
        targets = []
        for s in serials:
            dev = self.db.get(s) or {}
            targets.append(
                {
                    "serial": s,
                    "model": present.model(dev),
                    "labdoo_id": dev.get("labdoo_id"),
                    "ip": dev.get("ip"),
                    "report": dev.get("report"),
                    "installed": dev.get("installed"),
                }
            )
        dlg = contentgui.InstallDialog(
            self,
            self.store,
            self.cfg,
            targets,
            self._probe,
            self.open_content_manager,
            queued=self._would_wait(serials),
        )
        if dlg.exec() != QDialog.Accepted:
            return
        try:
            params = {s: dlg.params(s) for s in serials}
        except ValueError as exc:
            QMessageBox.warning(self, _("Install Educational Content"), str(exc))
            return
        if dlg.fragment.value() != getattr(self.cfg, "fragment_mb", 1024):
            self.cfg.fragment_mb = dlg.fragment.value()
            try:
                server_config.set_value(self.cfg.path, "fragment_mb", str(dlg.fragment.value()))
            except OSError as exc:
                log.warning("could not store fragment_mb: %s", exc)
        self._add_tasks(serials, J.INSTALL, params)

    # ---------------------------------------------------------- task list

    def task_action(self, name, task_id):
        """A button in the Tasks tab or the Tasks Monitor."""
        t = self.db.task(task_id)
        if t is None:
            return
        try:
            if name in ("pause", "resume", "cancel"):
                self.halt_tasks_by_id([t], name)
                return
            if name == "retry":
                self.tasks.retry(task_id)
            elif name == "proceed":
                self.tasks.proceed(task_id)
            elif name in ("up", "down"):
                self.tasks.move(task_id, -1 if name == "up" else 1)
            elif name == "remove":
                self.tasks.remove(task_id)
        except _tasks.TaskRefused as exc:
            QMessageBox.warning(self, _("Tasks"), _(str(exc)))
        self._update_buttons()

    def halt_tasks_by_id(self, tasks, how):
        if how == "cancel":
            wipes = [t for t in tasks if t["kind"] == J.WIPE and t["state"] in _tasks.ACTIVE]
            if wipes and not self._confirm_cancel(wipes):
                return
        for t in tasks:
            try:
                getattr(self.tasks, how)(t["id"])
            except _tasks.TaskRefused as exc:
                self.statusBar().showMessage(f"{t['serial']}: {_(str(exc))}", 8000)
        self._update_buttons()

    def task_list_action(self, name, serial):
        if name == "clear_scheduled":
            n = len(self.tasks.queued(serial))
            if not n:
                return
            box = QMessageBox(
                QMessageBox.Question,
                _("Clear scheduled"),
                _("Remove {n} scheduled task(s)? They will not run.", n=n),
                QMessageBox.Yes | QMessageBox.Cancel,
                self,
            )
            box.button(QMessageBox.Yes).setText(_("Clear scheduled"))
            box.setDefaultButton(QMessageBox.Cancel)
            if box.exec() != QMessageBox.Yes:
                return
            self.tasks.clear_scheduled(serial)
        elif name == "run_tasks":
            self.tasks.run_tasks(serial)
        elif name == "clear":
            self.tasks.clear(serial)
        self._update_buttons()

    def set_tasks_shutdown(self, serial, on):
        try:
            self.tasks.set_shutdown(serial, on)
        except _tasks.TaskRefused as exc:
            self.statusBar().showMessage(_(str(exc)), 6000)
            self.show_tasks(serial)

    def open_tasks_monitor(self):
        if self.monitor is None:
            self.monitor = TasksMonitor(self)
        self.monitor.refresh()
        self.monitor.show()
        self.monitor.raise_()
        self.monitor.activateWindow()

    def laptop_label(self, serial):
        """'000067212 - Lenovo T440' or 'Lenovo T440 (SERIAL)' for lists."""
        dev = self.db.get(serial) or {}
        model = present.model(dev) or ""
        if getattr(self.cfg, "labdoo_online", False) and dev.get("labdoo_id"):
            return f"{dev['labdoo_id']} - {model}".rstrip(" -")
        return f"{model} ({serial})" if model else serial

    def set_confirm_delete(self, on):
        on = bool(on)
        if on != bool(getattr(self.cfg, "confirm_delete", True)):
            try:
                server_config.set_value(self.cfg.path, "confirm_delete", "yes" if on else "no")
            except OSError as exc:
                log.warning("could not store confirm_delete: %s", exc)
            self.cfg.confirm_delete = on
        if self.act_confirm_delete.isChecked() != on:
            self.act_confirm_delete.setChecked(on)

    def _confirm_delete(self, serials):
        """Ask before deleting, unless the user chose not to be asked."""
        if not getattr(self.cfg, "confirm_delete", True):
            return True
        box = QMessageBox(
            QMessageBox.Question,
            _("Delete"),
            _("Delete the stored records of {n} device(s)?", n=len(serials)) + "\n\n" + "\n".join(serials),
            QMessageBox.Yes | QMessageBox.No,
            self,
        )
        box.setDefaultButton(QMessageBox.Yes)
        dont_ask = QCheckBox(_("Don't ask again"))
        box.setCheckBox(dont_ask)
        if box.exec() != QMessageBox.Yes:
            return False
        if dont_ask.isChecked():
            self.set_confirm_delete(False)
            self.statusBar().showMessage(
                _("You can turn the question back on in Settings → Ask before deleting records."), 10000
            )
        return True

    def play_sound(self, serial):
        if not self.backend.is_online(serial):
            return
        self._send([serial], "play_sound")
        self.statusBar().showMessage(_("{serial} plays a sound: first left, then right.", serial=serial), 8000)

    def set_speaker_result(self, serial, result):
        self.db.set_manual(serial, "speakers", {"result": result, "time": time.time()})
        if serial == self.current:
            self.show_detail(serial, keep_log=True)

    # ---------------------------------------------------------- markers

    def _spin(self):
        if any(r["shredding"] for r in self.model.rows):
            x = self.table.columnViewportPosition(WIPED_COL)
            self.table.viewport().update(QRect(x, 0, self.table.columnWidth(WIPED_COL), self.table.viewport().height()))

    def _marker_column(self):
        """Markers column as wide as the most markers on one laptop, hidden
        with the filter box when no laptop has one."""
        n = self.model.max_markers()
        self.table.setColumnHidden(MARKERS_COL, n == 0)
        if n:
            self.table.horizontalHeader().resizeSection(MARKERS_COL, MarkerDelegate.width_for(n))
        used = n > 0
        self.marker_filter.setVisible(used)
        if not used and self.marker_filter.currentData() != DeviceProxy.ALL:
            self.marker_filter.setCurrentIndex(0)

    def _markers_loaded(self):
        """Marker list changed or reloaded: filter box and details follow."""
        self._marker_column()
        markers = list(self.model.markers.values())
        sig = json.dumps(markers)
        if sig == getattr(self, "_marker_sig", None):
            return
        self._marker_sig = sig
        keep = self.marker_filter.currentData()
        self.marker_filter.blockSignals(True)
        self.marker_filter.clear()
        self.marker_filter.addItem(_("All markers"), DeviceProxy.ALL)
        for m in markers:
            self.marker_filter.addItem(marker_icon(m["color"], 12), m["name"], m["id"])
        self.marker_filter.addItem(_("Without marker"), DeviceProxy.NONE)
        i = self.marker_filter.findData(keep)
        self.marker_filter.setCurrentIndex(max(i, 0))
        self.marker_filter.blockSignals(False)
        self.proxy.set_marker(self.marker_filter.currentData())
        self.detail.set_marker_defs(markers)

    def set_device_markers(self, serial, ids):
        try:
            self.db.set_device_markers(serial, ids)
        except Exception as exc:
            self.statusBar().showMessage(_("Could not save the markers: {error}", error=str(exc)), 10000)
            return
        self.reload()

    def new_marker_for(self, serial, name):
        """A new name typed in the details: create it with the next pastel
        colour and set it on the laptop."""
        markers = self.db.markers()
        try:
            mid = self.db.add_marker(name, next_marker_color(markers))
        except Exception as exc:
            self.statusBar().showMessage(_("Could not save the markers: {error}", error=str(exc)), 10000)
            return
        dev = self.db.get(serial)
        if dev is not None:
            self.db.set_device_markers(serial, (dev.get("markers") or []) + [mid])
        self.reload()

    def manage_markers(self):
        MarkersDialog(self, self.db, self.reload).exec()

    def save_notes(self, serial, text):
        try:
            self.db.set_notes(serial, text)
        except Exception as exc:
            log.warning("could not store the notes of %s: %s", serial, exc)
            self.statusBar().showMessage(_("Could not save the notes: {error}", error=str(exc)), 10000)

    def closeEvent(self, event):
        if not self._confirm_quit_with_usb_job():
            event.ignore()
            return
        self.detail.save_notes()
        if self.monitor is not None:
            # a window of its own: closed and freed with the main window
            self.monitor.close()
            self.monitor.deleteLater()
            self.monitor = None
        super().closeEvent(event)

    def do_delete(self):
        serials = self.selected_serials()
        if not serials or not self._confirm_delete(serials):
            return
        for s in serials:
            self.db.delete(s)
        self.current = None
        self.reload()
        self.show_detail(None)

    def generate_client_config(self):
        """Open the USB dialog; on Windows first restart with administrator
        rights (UAC), which writing to sticks needs."""
        if needs_elevation():
            if stick.relaunch_as_admin(["--usb-dialog"]):
                QApplication.instance().quit()
            else:
                self.statusBar().showMessage(_("Preparing USB drives needs administrator rights."), 30000)
            return
        if self.usb_dialog is None:
            self.usb_dialog = UsbDialog(self, self.cfg)
            self.usb_dialog.background_done.connect(lambda text, failed: self._notify(_("USB drive"), text))
        self.usb_dialog.show()
        bring_to_front(self.usb_dialog)

    def _confirm_quit_with_usb_job(self):
        """Quitting while the USB dialog writes a stick: True to quit."""
        dlg = self.usb_dialog
        if dlg is None or not dlg.running():
            return True
        box = QMessageBox(
            QMessageBox.Warning,
            _("USB drive"),
            _("A USB drive is being prepared. Do you want to cancel it?"),
            QMessageBox.NoButton,
            self,
        )
        b_continue = box.addButton(_("Continue job"), QMessageBox.RejectRole)
        b_cancel = box.addButton(_("Cancel job"), QMessageBox.DestructiveRole)
        b_show = box.addButton(_("Show job"), QMessageBox.ActionRole)
        box.setDefaultButton(b_continue)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_cancel:
            job = dlg.job
            dlg.cancel_job()
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                job.wait(60000)
            finally:
                QApplication.restoreOverrideCursor()
            return True
        if clicked is b_show:
            self.generate_client_config()
        return False

    def export(self):
        """Choose laptops (the selected ones preselected, else all), then
        CSV or JSON. The JSON can be imported again (File → Import…)."""
        pre = self.selected_serials() or [d["serial"] for d in self.db.all()]
        dlg = DevicePickDialog(
            self,
            self.db,
            _("Export"),
            _(
                "Choose the laptops to export. CSV is for spreadsheets; JSON keeps everything and can be imported again."
            ),
            [(_("Export as CSV"), "csv"), (_("Export as JSON"), "json")],
            pre,
        )
        if not dlg.exec():
            return
        if dlg.choice == "csv":
            self.export_csv(dlg.serials)
        else:
            self.export_json(dlg.serials)

    def export_csv(self, serials):
        path, _filter = QFileDialog.getSaveFileName(self, _("Export as CSV"), "labdoo-devices.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=present.CSV_COLUMNS, delimiter=";", extrasaction="ignore")
                w.writeheader()
                names = {m["id"]: m["name"] for m in self.db.markers()}
                for s in serials:
                    d = self.db.get(s)
                    if d is not None:
                        w.writerow(present.csv_row(d, names))
        except OSError as exc:
            QMessageBox.warning(self, _("Export as CSV"), _("Could not write {path}:", path=path) + f"\n{exc}")
            return
        self.statusBar().showMessage(_("Exported to {path}", path=path), 5000)

    def export_json(self, serials):
        path, _filter = QFileDialog.getSaveFileName(self, _("Export as JSON"), "labdoo-devices.json", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(transfer.export_devices(self.db, serials), f, indent=1, ensure_ascii=False)
        except OSError as exc:
            QMessageBox.warning(self, _("Export as JSON"), _("Could not write {path}:", path=path) + f"\n{exc}")
            return
        self.statusBar().showMessage(_("Exported to {path}", path=path), 5000)

    def import_json(self):
        """Add the laptops of a JSON export; asks before overwriting."""
        path, _filter = QFileDialog.getOpenFileName(self, _("Import"), "", "JSON (*.json)")
        if not path:
            return
        try:
            data = transfer.read(path)
        except transfer.ImportError_:
            QMessageBox.warning(
                self, _("Import"), _("{path} is not an export of the Labdoo Remote Toolkit.", path=path)
            )
            return
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, _("Import"), _("Could not read {path}:", path=path) + f"\n{exc}")
            return
        overwrite = False
        known = transfer.existing(self.db, data)
        if known:
            box = QMessageBox(
                QMessageBox.Question,
                _("Import"),
                _("{n} of the laptops are already in the list.", n=len(known))
                + "\n\n"
                + _("Do you want to overwrite the values of existing devices?"),
                QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
                self,
            )
            box.button(QMessageBox.Yes).setText(_("Overwrite"))
            box.button(QMessageBox.No).setText(_("Keep existing"))
            answer = box.exec()
            if answer == QMessageBox.Cancel:
                return
            overwrite = answer == QMessageBox.Yes
        try:
            added, updated, skipped = transfer.import_devices(self.db, data, overwrite)
        except Exception as exc:
            QMessageBox.warning(self, _("Import"), _("Import failed: {error}", error=str(exc)))
            return
        self.reload()
        self.statusBar().showMessage(
            _(
                "Imported: {added} added, {updated} updated, {skipped} skipped",
                added=added,
                updated=updated,
                skipped=skipped,
            ),
            10000,
        )
