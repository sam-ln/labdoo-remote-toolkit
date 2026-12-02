"""Qt main window: device list on the left, details on the right."""

import csv
import json
import os
import subprocess

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QSortFilterProxyModel,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPainter,
    QPixmap,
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
    QButtonGroup,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyledItemDelegate,
    QStyleOption,
    QStyleOptionProgressBar,
    QTableView,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..common import fmt
from ..common import version as versions
from ..common.discovery import local_ipv4_addresses
from . import clientconfig, flash, present, stick
from . import config as server_config

COLUMNS = [
    ("serial", "Serial"),
    ("model", "Model"),
    ("status", "Status"),
]
STATUS_COL = 2

GREEN = QColor("#2e7d32")
GREY = QColor("#9e9e9e")
RED = QColor("#c62828")
ORANGE = QColor("#ef6c00")
BLUE = QColor("#1565c0")

STATE_COLOR = {
    present.PASS: GREEN,
    present.FAIL: RED,
    present.WARN: ORANGE,
    present.RUNNING: BLUE,
    present.MISSING: GREY,
    present.NA: GREY,
}
STATE_MARK = {
    present.PASS: "✔",
    present.FAIL: "✘",
    present.WARN: "⚠",
    present.RUNNING: "…",
    present.MISSING: "–",
    present.NA: "–",
}


def dot_icon(color, size=10):
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(color)
    p.setPen(Qt.NoPen)
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    return QIcon(pm)


class Bridge(QObject):
    """Carries backend events (from its thread) into the GUI thread."""

    event = Signal(str, str, object)

    def notify(self, kind, serial, payload):
        self.event.emit(kind, serial, payload)


# ---------------------------------------------------------------- device list


class DeviceModel(QAbstractTableModel):
    def __init__(self, db, backend):
        super().__init__()
        self.db = db
        self.backend = backend
        self.rows = []
        self.icons = {True: dot_icon(GREEN), False: dot_icon(GREY)}

    def reload(self):
        self.beginResetModel()
        online = self.backend.online()
        self.rows = []
        for d in self.db.all():
            s = present.summary(
                d, d["serial"] in online, self.backend.progress.get(d["serial"]), getattr(self.backend, "eta", {}).get(d["serial"])
            )
            s["problems"] = present.problems(d)
            self.rows.append(s)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section][1]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        key = COLUMNS[index.column()][0]
        if role == Qt.DisplayRole:
            return row[key]
        if role == Qt.UserRole:
            if key == "status":
                return f"{int(row['online'])} {row['status']}"
            return row[key]
        if role == Qt.DecorationRole and key == "serial":
            return self.icons[row["online"]]
        if role == Qt.ForegroundRole:
            if key == "status":
                if not row["online"] and row["state"] != present.FAIL:
                    return QBrush(GREY)
                return QBrush(STATE_COLOR[row["state"]])
            if key == "serial" and row["problems"]:
                return QBrush(RED)
        if role == Qt.ToolTipRole:
            tip = "online" if row["online"] else "offline"
            if row["problems"]:
                tip += "\n" + "\n".join(row["problems"])
            return tip
        return None

    def serial_at(self, row):
        return self.rows[row]["serial"] if 0 <= row < len(self.rows) else None

    def row_for(self, row):
        return self.rows[row] if 0 <= row < len(self.rows) else None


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
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = os.path.join(base, "Mozilla Firefox", "firefox.exe")
            if os.path.isfile(p):
                return p
    return None


class StatusDelegate(QStyledItemDelegate):
    """Draws a progress bar in the status column while a laptop is wiping."""

    def __init__(self, view, proxy, model):
        super().__init__(view)
        self.proxy = proxy
        self.model = model

    def paint(self, painter, option, index):
        row = self.model.row_for(self.proxy.mapToSource(index).row())
        if not row or not row["shredding"]:
            return super().paint(painter, option, index)
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, option.palette.highlight())
        bar = QStyleOptionProgressBar()
        bar.rect = option.rect.adjusted(2, 3, -2, -3)
        bar.minimum = 0
        bar.textVisible = True
        # the bar text is the whole status, so the test score stays visible
        bar.text = row["status"]
        if row["progress"] is None:
            bar.maximum = 0  # busy indicator
            bar.progress = 0
        else:
            bar.maximum = 1000
            bar.progress = int(row["progress"] * 1000)
        bar.state = QStyle.State_Enabled | QStyle.State_Horizontal
        QApplication.style().drawControl(QStyle.CE_ProgressBar, bar, painter)


# ---------------------------------------------------------------- detail panel


class ValueLine(QWidget):
    """label | value | copy button that appears on hover."""

    copied = Signal(str)
    clicked = Signal()

    def __init__(self, label, value, indent=0, mark=None, mark_color=None, bold=False, value_color=None):
        super().__init__()
        self.value = value
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4 + indent, 1, 4, 1)
        lay.setSpacing(6)
        self.arrow = QLabel("")
        self.arrow.setFixedWidth(12)
        lay.addWidget(self.arrow)
        if mark:
            m = QLabel(mark)
            f = m.font()
            f.setPointSize(f.pointSize() + 3)
            f.setBold(True)
            m.setFont(f)
            m.setFixedWidth(22)
            m.setStyleSheet(f"color: {mark_color.name()};")
            lay.addWidget(m)
        key = QLabel(label)
        key.setMinimumWidth(150 - indent if not mark else 110)
        key.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        if bold:
            key.setStyleSheet("font-weight: bold;")
        else:
            key.setStyleSheet("color: palette(dark);")
        lay.addWidget(key)
        self.val = QLabel(value)
        self.val.setWordWrap(True)
        self.val.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if value_color is not None:
            self.val.setStyleSheet(f"color: {value_color.name()};")
        lay.addWidget(self.val, 1)
        self.copy = QToolButton()
        self.copy.setText("Copy")
        self.copy.setAutoRaise(True)
        self.copy.setCursor(Qt.PointingHandCursor)
        self.copy.setToolTip("Copy value")
        sp = self.copy.sizePolicy()
        sp.setRetainSizeWhenHidden(True)
        self.copy.setSizePolicy(sp)
        self.copy.hide()
        self.copy.clicked.connect(self._copy)
        lay.addWidget(self.copy, 0, Qt.AlignTop)

    def set_expandable(self, expanded):
        self.arrow.setText("▾" if expanded else "▸")
        self.setCursor(Qt.PointingHandCursor)

    def _copy(self):
        QGuiApplication.clipboard().setText(self.value)
        self.copied.emit(self.value)
        self.copy.setText("Copied")
        QTimer.singleShot(800, lambda: self.copy.setText("Copy"))

    def enterEvent(self, event):
        self.copy.show()
        self.setStyleSheet("ValueLine { background: palette(midlight); border-radius: 3px; }")
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.copy.hide()
        self.setStyleSheet("")
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        # make the style sheet background work on a plain QWidget subclass
        opt = QStyleOption()
        opt.initFrom(self)
        p = QPainter(self)
        self.style().drawPrimitive(QStyle.PE_Widget, opt, p, self)


class ExpandableRow(QWidget):
    """A ValueLine that shows more lines below it when clicked."""

    toggled = Signal(str, bool)

    def __init__(self, key, head, children, expanded):
        super().__init__()
        self.key = key
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.head = head
        lay.addWidget(head)
        self.box = QWidget()
        bl = QVBoxLayout(self.box)
        bl.setContentsMargins(0, 0, 0, 4)
        bl.setSpacing(0)
        for c in children:
            bl.addWidget(c)
        lay.addWidget(self.box)
        self.has_children = bool(children)
        if self.has_children:
            head.clicked.connect(self.toggle)
        self.set_expanded(expanded)

    def set_expanded(self, on):
        on = on and self.has_children
        self.box.setVisible(on)
        if self.has_children:
            self.head.set_expandable(on)

    def toggle(self):
        on = not self.box.isVisible()
        self.set_expanded(on)
        self.toggled.emit(self.key, on)


class DetailPanel(QWidget):
    copied = Signal(str)

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel("No device selected")
        f = QFont()
        f.setPointSize(f.pointSize() + 3)
        f.setBold(True)
        self.title.setFont(f)
        self.title.setWordWrap(True)
        outer.addWidget(self.title)

        btns = QHBoxLayout()
        self.copy_all = QPushButton("Copy all")
        self.copy_json = QPushButton("Copy JSON")
        btns.addWidget(self.copy_all)
        btns.addWidget(self.copy_json)
        btns.addStretch(1)
        outer.addLayout(btns)

        self.wipe_box = QWidget()
        wl = QVBoxLayout(self.wipe_box)
        wl.setContentsMargins(0, 4, 0, 4)
        self.wipe_bar = QProgressBar()
        self.wipe_bar.setRange(0, 1000)
        self.wipe_label = QLabel()
        self.wipe_label.setWordWrap(True)
        wl.addWidget(self.wipe_bar)
        wl.addWidget(self.wipe_label)
        self.wipe_box.hide()
        outer.addWidget(self.wipe_box)

        split = QSplitter(Qt.Vertical)
        self.tabs = QTabWidget()
        self.info_scroll, self.info_layout = self._scroll_page()
        self.tests_scroll, self.tests_layout = self._scroll_page()
        self.tabs.addTab(self.info_scroll, "Information")
        self.tabs.addTab(self.tests_scroll, "Tests")
        split.addWidget(self.tabs)

        logw = QWidget()
        ll = QVBoxLayout(logw)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel("Command log"))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        mono = QFont("Monospace")
        mono.setStyleHint(QFont.TypeWriter)
        self.log.setFont(mono)
        ll.addWidget(self.log)
        split.addWidget(logw)
        split.setStretchFactor(0, 4)
        split.setStretchFactor(1, 1)
        split.setSizes([620, 140])
        outer.addWidget(split, 1)

        self.dev = None
        self.online = False
        self.signature = None
        self.expanded = set()  # keys of expanded rows, kept across devices
        self.copy_all.clicked.connect(self._copy_all)
        self.copy_json.clicked.connect(self._copy_json)

    def _scroll_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll, lay

    def _copy_all(self):
        if self.dev:
            QGuiApplication.clipboard().setText(present.as_text(self.dev, self.online))
            self.copied.emit("all details")

    def _copy_json(self):
        if self.dev:
            QGuiApplication.clipboard().setText(json.dumps(self.dev.get("report"), indent=2))
            self.copied.emit("JSON report")

    @staticmethod
    def _clear(layout):
        while layout.count() > 1:
            item = layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _on_toggle(self, key, on):
        (self.expanded.add if on else self.expanded.discard)(key)

    def _line(self, label, value, indent=0, **kw):
        w = ValueLine(label, value, indent, **kw)
        w.copied.connect(self.copied)
        return w

    def show_device(self, dev, online, progress=None, eta=None):
        self.dev = dev
        self.online = online
        if dev is None:
            self.signature = None
            self._clear(self.info_layout)
            self._clear(self.tests_layout)
            self.wipe_box.hide()
            self.title.setText("No device selected")
            return
        self._show_wipe(dev, online, progress, eta)
        shredding = online and dev.get("stage") == "shredding"
        sig = json.dumps(
            [
                dev["serial"],
                dev.get("report"),
                dev.get("stage"),
                None if shredding else dev.get("stage_detail"),
                dev.get("lost_during"),
                dev.get("ip"),
                online,
            ],
            sort_keys=True,
            default=str,
        )
        if sig == self.signature:
            return  # only the progress changed, keep the widgets
        self.signature = sig
        model = ((dev.get("report") or {}).get("system") or {}).get("model")
        self.title.setText(f"{model or 'Unknown model'}  ·  {dev['serial']}")
        bars = (self.info_scroll.verticalScrollBar().value(), self.tests_scroll.verticalScrollBar().value())

        self._clear(self.info_layout)
        pos = 0
        for title, rows in present.info_sections(dev, online):
            if not rows:
                continue
            box = QGroupBox(title)
            bl = QVBoxLayout(box)
            bl.setSpacing(0)
            for r in rows:
                key = f"info:{title}:{r['label']}"
                head = self._line(r["label"], r["value"])
                kids = [self._line(k, v, indent=16) for k, v in r["children"]]
                er = ExpandableRow(key, head, kids, key in self.expanded)
                er.toggled.connect(self._on_toggle)
                bl.addWidget(er)
            self.info_layout.insertWidget(pos, box)
            pos += 1

        self._clear(self.tests_layout)
        results = present.tests(dev, online)
        passed, counted, failed, running = present.test_counts(results)
        head = QLabel(f"{passed} of {counted} tests passed" + (f", {running} running" if running else ""))
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        self.tests_layout.insertWidget(0, head)
        pos = 1
        for t in results:
            key = f"test:{t['key']}"
            color = STATE_COLOR[t["state"]]
            line = self._line(
                t["name"],
                t["summary"],
                mark=STATE_MARK[t["state"]],
                mark_color=color,
                bold=True,
                value_color=color if t["state"] in (present.FAIL, present.WARN) else None,
            )
            kids = [self._line(k, v, indent=40) for k, v in t["details"]]
            er = ExpandableRow(key, line, kids, key in self.expanded)
            er.toggled.connect(self._on_toggle)
            frame = QFrame()
            frame.setFrameShape(QFrame.StyledPanel)
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(2, 2, 2, 2)
            fl.addWidget(er)
            self.tests_layout.insertWidget(pos, frame)
            pos += 1
        incidents = (dev.get("report") or {}).get("incidents") or []
        if incidents:
            box = QGroupBox("Events")
            bl = QVBoxLayout(box)
            for i in incidents:
                bl.addWidget(self._line("", i))
            self.tests_layout.insertWidget(pos, box)

        QTimer.singleShot(0, lambda: self.info_scroll.verticalScrollBar().setValue(bars[0]))
        QTimer.singleShot(0, lambda: self.tests_scroll.verticalScrollBar().setValue(bars[1]))

    def _show_wipe(self, dev, online, progress, eta=None):
        if online and dev.get("stage") == "shredding":
            self.wipe_box.show()
            if progress is None:
                self.wipe_bar.setRange(0, 0)
                self.wipe_bar.setFormat("Wiping")
            else:
                self.wipe_bar.setRange(0, 1000)
                self.wipe_bar.setValue(int(progress * 1000))
                self.wipe_bar.setFormat(f"Wiping {progress * 100:.1f} %")
            left = fmt.fmt_duration(eta)
            self.wipe_label.setText(
                " · ".join(x for x in (dev.get("stage_detail"), f"{left} left" if left else "about to estimate the time left") if x)
            )
        else:
            self.wipe_box.hide()

    def show_log(self, commands):
        self.log.clear()
        for c in commands:
            self.append_header(c)
            if c.get("output"):
                self.log.appendPlainText(c["output"].rstrip("\n"))
            if c["status"] != "sent":
                self.log.appendPlainText(
                    f"-- {c['status']}" + (f" rc={c['rc']}" if c.get("rc") is not None else "") + (f" {c['error']}" if c.get("error") else "")
                )

    def append_header(self, c):
        params = json.loads(c["params"]) if isinstance(c.get("params"), str) else (c.get("params") or {})
        if c["action"] == "shred":
            extra = describe_shred(params) + (", then shut down" if params.get("shutdown") else "")
        else:
            extra = params.get("cmd") or ""
        self.log.appendPlainText(f"\n=== {present.fmt_time(c['ts'])} {c['action']} {extra}".rstrip())


def describe_shred(p):
    passes = p.get("passes", 2)
    txt = f"{passes}x {'zeros' if p.get('pattern') == 'zeros' else 'random data'}"
    if p.get("zero_pass"):
        txt += " + zero pass"
    if p.get("secure_erase"):
        txt += ", built-in erase on SSDs"
    return txt


# ---------------------------------------------------------------- dialogs


class ShredDialog(QDialog):
    def __init__(self, parent, targets):
        super().__init__(parent)
        self.setWindowTitle("Wipe drives")
        lay = QVBoxLayout(self)
        txt = ["All drives except the boot USB stick will be wiped on:"]
        for serial, model, disks in targets:
            txt.append(f"\n• {serial}  {model or ''}")
            for d in disks:
                txt.append(f"     {d}")
        info = QLabel("\n".join(txt))
        info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(info)

        box = QGroupBox("Method")
        form = QFormLayout(box)
        self.passes = QSpinBox()
        self.passes.setRange(1, 35)
        self.passes.setValue(2)
        form.addRow("Passes:", self.passes)
        self.pattern = QComboBox()
        self.pattern.addItem("Random data", "random")
        self.pattern.addItem("Zeros", "zeros")
        form.addRow("Write:", self.pattern)
        self.zero_pass = QCheckBox("Finish with a pass of zeros")
        form.addRow("", self.zero_pass)
        self.pattern.currentIndexChanged.connect(
            lambda _: self.zero_pass.setEnabled(self.pattern.currentData() == "random")
        )
        self.secure = QCheckBox("Use the drive's built-in erase on SSDs")
        self.secure.setToolTip("SATA SSDs: the laptop may suspend for a few seconds to unlock the drive.")
        form.addRow("SSDs:", self.secure)
        hint = QLabel(
            "NVMe format, ATA Secure Erase or eMMC secure discard; also clears spare areas.\n"
            "Falls back to overwriting. Hard disks are always overwritten."
        )
        hint.setStyleSheet("color: palette(dark);")
        form.addRow("", hint)
        lay.addWidget(box)

        warn = QLabel("This cannot be undone.")
        warn.setStyleSheet("color: #c62828; font-weight: bold;")
        lay.addWidget(warn)
        self.shutdown = QCheckBox("Shut down after the wipe")
        self.shutdown.setChecked(True)
        lay.addWidget(self.shutdown)
        form = QFormLayout()
        self.confirm = QLineEdit()
        self.confirm.setPlaceholderText("SHRED")
        form.addRow("Type SHRED to confirm:", self.confirm)
        lay.addLayout(form)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText("Wipe")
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
            "secure_erase": self.secure.isChecked(),
            "shutdown": self.shutdown.isChecked(),
        }


class Job(QThread):
    """Runs fn(progress, cancel) in a thread. progress(phase, fraction)."""

    progressed = Signal(str, float)
    finished_with = Signal(object, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.cancelled = False

    def run(self):
        try:
            result = self.fn(lambda phase, f: self.progressed.emit(phase, -1.0 if f is None else float(f)), lambda: self.cancelled)
            self.finished_with.emit(result, "")
        except flash.Cancelled:
            self.finished_with.emit(None, "Cancelled.")
        except Exception as exc:
            self.finished_with.emit(None, str(exc) or type(exc).__name__)


class UsbDialog(QDialog):
    """Prepare a Labtix USB stick: 1. flash the image, 2. write the client
    configuration into it."""

    def __init__(self, parent, cfg, first_start=False):
        super().__init__(parent)
        self.cfg = cfg
        self.extra_isos = []
        self.targets = []
        self.disks = []
        self.job = None
        self.setWindowTitle("Prepare USB Boot Device")
        self.resize(760, 720)
        defaults = server_config.load_client_defaults(cfg)
        lay = QVBoxLayout(self)
        if first_start:
            lay.addWidget(
                QLabel(
                    "New access token created. Prepare a stick so the laptops can connect."
                )
            )

        # ---- step 1
        s1 = QGroupBox("1. Flash image")
        f1 = QFormLayout(s1)
        self.src_release = QRadioButton(f"Download from GitHub (Labtix ISO for server {__version__})")
        self.src_file = QRadioButton("ISO file:")
        self.src_release.setChecked(True)
        self.iso_path = QLineEdit()
        self.iso_path.setPlaceholderText("Labtix_…_labdoo-rtk-….iso")
        browse = QPushButton("Browse…")
        file_row = QHBoxLayout()
        file_row.addWidget(self.src_file)
        file_row.addWidget(self.iso_path, 1)
        file_row.addWidget(browse)
        src = QVBoxLayout()
        src.addWidget(self.src_release)
        src.addLayout(file_row)
        f1.addRow("Image:", src)
        self.m_direct = QRadioButton("Write directly to the stick")
        self.m_ventoy = QRadioButton("Ventoy (the stick can hold other ISOs too)")
        self.m_direct.setChecked(True)
        # all radio buttons share one parent, so they need explicit groups
        self.src_group = QButtonGroup(self)
        self.src_group.addButton(self.src_release)
        self.src_group.addButton(self.src_file)
        self.method_group = QButtonGroup(self)
        self.method_group.addButton(self.m_direct)
        self.method_group.addButton(self.m_ventoy)
        m = QVBoxLayout()
        m.addWidget(self.m_direct)
        m.addWidget(self.m_ventoy)
        f1.addRow(self._separator())
        f1.addRow("Method:", m)
        f1.addRow(self._separator())
        disk_row = QHBoxLayout()
        self.disk_combo = QComboBox()
        self.btn_disks = QPushButton("Refresh")
        self.btn_eject = QPushButton("Eject")
        self.btn_eject.setToolTip("Safely remove the selected USB stick")
        disk_row.addWidget(self.disk_combo, 1)
        disk_row.addWidget(self.btn_disks)
        disk_row.addWidget(self.btn_eject)
        f1.addRow("USB stick:", disk_row)
        self.disk_hint = QLabel()
        self.disk_hint.setWordWrap(True)
        self.disk_hint.hide()
        f1.addRow("", self.disk_hint)
        self.btn_flash = QPushButton("Flash…")
        f1.addRow("", self.btn_flash)
        lay.addWidget(s1)

        # ---- step 2
        s2 = QGroupBox("2. Configure client")
        l2 = QVBoxLayout(s2)
        form = QFormLayout()
        self.ssid = QLineEdit(defaults.get("ssid", ""))
        self.ssid.setPlaceholderText("network name")
        form.addRow("Wi-Fi name (SSID):", self.ssid)
        pw_row = QHBoxLayout()
        self.psk = QLineEdit(defaults.get("psk", ""))
        self.psk.setEchoMode(QLineEdit.Password)
        self.psk.setPlaceholderText("leave empty for an open network")
        show = QCheckBox("show")
        show.toggled.connect(lambda on: self.psk.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        pw_row.addWidget(self.psk, 1)
        pw_row.addWidget(show)
        form.addRow("Wi-Fi password:", pw_row)
        l2.addLayout(form)
        l2.addWidget(QLabel("Sticks found:"))
        self.list = QListWidget()
        self.list.setMinimumHeight(70)
        l2.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.btn_write = QPushButton("Write configuration")
        self.btn_write.setDefault(True)
        self.btn_refresh = QPushButton("Refresh")
        row.addWidget(self.btn_write)
        row.addWidget(self.btn_refresh)
        row.addStretch(1)
        l2.addLayout(row)

        self.adv_toggle = QToolButton()
        self.adv_toggle.setText("Advanced")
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
        self.host.setToolTip("Fallback address, used if the server is not found automatically")
        fa.addRow("Server address:", self.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(cfg.port)
        fa.addRow("Server port:", self.port)
        self.stress = QSpinBox()
        self.stress.setRange(0, 3600)
        self.stress.setValue(int(defaults.get("stress_seconds", 180)))
        self.stress.setSuffix(" s")
        self.stress.setToolTip("0 disables the stress test")
        fa.addRow("Stress test:", self.stress)
        token = QLineEdit(cfg.token)
        token.setReadOnly(True)
        fa.addRow("Token:", token)
        adv_btns = QHBoxLayout()
        self.btn_browse = QPushButton("Configure an ISO file…")
        self.btn_save = QPushButton("Save as labdoo-client.ini…")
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
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.hide()
        prow.addWidget(self.bar, 1)
        prow.addWidget(self.btn_cancel)
        lay.addLayout(prow)
        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        bottom = QHBoxLayout()
        self.btn_admin = QPushButton("Restart as administrator")
        self.btn_admin.setVisible(False)
        bottom.addWidget(self.btn_admin)
        bottom.addStretch(1)
        self.btn_close = QPushButton("Close")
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
        QTimer.singleShot(0, self.refresh_all)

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

    def _disk_changed(self):
        d = self._disk()
        if d is not None and d.ventoy:
            self.m_ventoy.setChecked(True)
        self._update_disk_hint()
        self._update_buttons()

    def _update_disk_hint(self):
        d = self._disk()
        text, color = "", "#555"
        if d is not None and d.ventoy:
            if self.m_ventoy.isChecked():
                text = "Ventoy found: the image is added next to the other ISOs, nothing is erased."
            else:
                text = "Ventoy found: writing directly erases it and all its ISOs."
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
            {"ssid": ssid, "psk": psk, "host": self.host.currentText().strip(), "stress_seconds": self.stress.value()},
        )
        return clientconfig.render(
            self.host.currentText().strip(), self.port.value(), self.cfg.token, ssid, psk, self.stress.value()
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
            self.disk_combo.addItem("no USB stick found - plug one in and press Refresh")
        self._disk_changed()
        self._update_admin()
        self._update_buttons()

    def browse_flash_iso(self):
        path, _ = QFileDialog.getOpenFileName(self, "Labtix ISO", "", "ISO image (*.iso)")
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
                self._message("Select an ISO file first.", error=True)
                return
        ventoy = self.m_ventoy.isChecked()
        add_only = ventoy and disk.ventoy  # keep Ventoy and the ISOs on it
        if not stick.is_admin():
            self._message(
                "Needs administrator rights. Use \"Restart as administrator\"."
                if stick.IS_WINDOWS
                else "Needs root. Start the server with sudo.",
                error=True,
            )
            self.btn_admin.setVisible(stick.IS_WINDOWS)
            return
        if add_only:
            if QMessageBox.question(
                self,
                "Add to Ventoy stick",
                f"Add the Labtix image to this Ventoy stick?\n\n    {disk.describe()}\n\n"
                "Other ISOs stay.",
                QMessageBox.Ok | QMessageBox.Cancel,
            ) != QMessageBox.Ok:
                return
        else:
            text = (
                f"Erase this device?\n\n    {disk.describe()}\n\n"
                "All data on it is lost."
            )
            if disk.ventoy:
                text += "\n\nThis includes Ventoy and its ISOs."
            if disk.looks_like_hdd:
                text += "\n\nLarger than 256 GB: is this really not an external hard disk?"
            box = QMessageBox(QMessageBox.Warning, "Erase USB stick", text, QMessageBox.Yes | QMessageBox.Cancel, self)
            box.button(QMessageBox.Yes).setText("Erase and flash")
            box.setDefaultButton(QMessageBox.Cancel)
            if box.exec() != QMessageBox.Yes:
                return
        if ventoy and not add_only and not flash.ventoy_cached():
            if QMessageBox.question(
                self,
                "Download Ventoy",
                "Download Ventoy from github.com/ventoy/Ventoy (about 20 MB)?\n"
                f"It is kept in {os.path.join(server_config.config_dir(), 'ventoy')}",
                QMessageBox.Ok | QMessageBox.Cancel,
            ) != QMessageBox.Ok:
                return

        def work(progress, cancel):
            path = iso
            if path is None:
                path = flash.download_release_iso(lambda f: progress("downloading image", f), cancel)
            if add_only:
                return flash.ventoy_flash(None, path, disk, progress, cancel, install=False)
            if ventoy:
                tool = flash.ventoy_cached() or flash.fetch_ventoy(lambda f: progress("downloading Ventoy", f), cancel)
                return flash.ventoy_flash(tool, path, disk, progress, cancel)
            flash.write_image(path, disk, progress, cancel)
            return None

        self._run(work, self._flash_done, f"Flashing {disk.describe()}")

    def eject(self):
        disk = self._disk()
        if disk is None:
            return

        def work(progress, cancel):
            progress("ejecting", -1)
            flash.eject(disk)

        def done(result, error):
            if error:
                self._message(f"Eject failed: {error}", error=True)
                return
            # ISOs on the stick are gone with it
            self.extra_isos = [p for p in self.extra_isos if os.path.exists(p)]
            self.refresh_all()
            self._message(f"{disk.describe()} can be removed now.")

        self._run(work, done, f"Ejecting {disk.describe()}")

    def _flash_done(self, result, error):
        if error:
            self._message(f"Flashing failed: {error}", error=True)
            return
        if result and not stick.IS_WINDOWS:
            self.extra_isos.append(result)
        self.refresh_all()
        self._message("The stick is flashed. Now write the configuration (step 2).")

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
            self.status.setText("Cancelling …")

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
        if usable:
            self.list.setCurrentRow(usable[0])
        self._update_admin()
        if not self.targets:
            self.list.addItem("No Labtix stick found. Flash one in step 1 or plug one in.")
            self.list.item(0).setForeground(QBrush(GREY))
            self.list.item(0).setFlags(Qt.NoItemFlags)
        self._update_buttons()

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Labtix ISO", "", "ISO image (*.iso)")
        if not path:
            return
        if stick.probe_iso(path) is None:
            self._message("This ISO has no configuration slot. Use the Labtix ISO from the release.", error=True)
            return
        self.extra_isos.append(path)
        self.refresh()

    def restart_admin(self):
        if stick.relaunch_as_admin():
            QGuiApplication.instance().quit()
        else:
            self._message("Could not restart as administrator.", error=True)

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
            self._message(f"Writing failed: {exc}", error=True)
            return
        row = self.list.currentRow()
        self.list.item(row).setText(t.describe())
        self._message(f"Written to {t.label}. Eject the stick and boot the laptops from it.")

    def save_file(self):
        text = self._ini_text()
        if text is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save client config", "labdoo-client.ini", "Config (*.ini)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
        except OSError as exc:
            self._message(f"Could not write file: {exc}", error=True)
            return
        self._message(f"Saved {path}")


class CommandDialog(QDialog):
    def __init__(self, parent, count):
        super().__init__(parent)
        self.setWindowTitle("Run command")
        lay = QFormLayout(self)
        lay.addRow(QLabel(f"Runs as root via /bin/sh on {count} device(s)."))
        self.cmd = QLineEdit()
        self.cmd.setMinimumWidth(420)
        self.cmd.setPlaceholderText("e.g. lsusb; uptime")
        lay.addRow("Command:", self.cmd)
        self.timeout = QSpinBox()
        self.timeout.setRange(5, 86400)
        self.timeout.setValue(600)
        self.timeout.setSuffix(" s")
        lay.addRow("Timeout:", self.timeout)
        b = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        b.accepted.connect(self.accept)
        b.rejected.connect(self.reject)
        lay.addRow(b)


# ---------------------------------------------------------------- main window


class MainWindow(QMainWindow):
    def __init__(self, cfg, db, backend, bridge):
        super().__init__()
        self.cfg = cfg
        self.db = db
        self.backend = backend
        self.setWindowTitle(f"Labdoo Remote Toolkit Server {__version__}")
        self.resize(1400, 820)

        self.model = DeviceModel(db, backend)
        self.proxy = QSortFilterProxyModel()
        self.proxy.setSourceModel(self.model)
        self.proxy.setSortRole(Qt.UserRole)
        self.proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.proxy.setFilterKeyColumn(-1)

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
        self.table.setItemDelegateForColumn(STATUS_COL, StatusDelegate(self.table, self.proxy, self.model))
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(True)
        h.resizeSection(0, 150)
        h.resizeSection(1, 260)

        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter (serial, model, status ...)")
        self.filter.textChanged.connect(self.proxy.setFilterFixedString)

        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(self.filter, 1)
        self.btn_clientcfg = QPushButton("Prepare USB Boot Device…")
        self.btn_clientcfg.clicked.connect(lambda: self.generate_client_config())
        top.addWidget(self.btn_clientcfg)
        ll.addLayout(top)
        ll.addWidget(self.table)

        actions = QHBoxLayout()
        self.btn_shred = QPushButton("Wipe drives…")
        self.btn_shred.setStyleSheet("QPushButton { color: #c62828; font-weight: bold; }")
        self.btn_stop = QPushButton("Stop wipe")
        self.btn_stop.setStyleSheet("QPushButton { color: #c62828; font-weight: bold; }")
        self.btn_stop.setVisible(False)
        self.btn_cmd = QPushButton("Run command…")
        self.btn_recheck = QPushButton("Re-run checks")
        self.btn_reboot = QPushButton("Reboot")
        self.btn_shutdown = QPushButton("Shut down")
        self.btn_delete = QPushButton("Delete record")
        for b in (self.btn_shred, self.btn_stop, self.btn_cmd, self.btn_recheck, self.btn_reboot, self.btn_shutdown):
            actions.addWidget(b)
        actions.addStretch(1)
        actions.addWidget(self.btn_delete)
        ll.addLayout(actions)

        self.detail = DetailPanel()
        self.detail.copied.connect(lambda t: self.statusBar().showMessage(f"Copied: {t[:80]}", 2500))

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.detail)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setSizes([680, 720])
        self.setCentralWidget(split)

        self._menu()
        self.server_label = QLabel()
        self.version_label = QLabel()
        self.version_label.setStyleSheet("color: #b9770e")
        self.version_label.hide()
        self.statusBar().addPermanentWidget(self.version_label)
        self.statusBar().addPermanentWidget(self.server_label)

        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.btn_shred.clicked.connect(self.do_shred)
        self.btn_stop.clicked.connect(self.do_stop_shred)
        self.btn_cmd.clicked.connect(self.do_command)
        self.btn_recheck.clicked.connect(lambda: self._simple("recheck", "Re-run all checks"))
        self.btn_reboot.clicked.connect(lambda: self._simple("reboot", "Reboot"))
        self.btn_shutdown.clicked.connect(lambda: self._simple("shutdown", "Shut down"))
        self.btn_delete.clicked.connect(self.do_delete)

        bridge.event.connect(self.on_event)
        self._pending_reload = False
        self.current = None
        self.reload()
        self._update_buttons()
        if cfg.token_generated:
            QTimer.singleShot(300, lambda: self.generate_client_config(first_start=True))

    def _menu(self):
        m = self.menuBar().addMenu("&File")
        a = QAction("Prepare USB Boot Device…", self)
        a.setShortcut(QKeySequence("Ctrl+G"))
        a.triggered.connect(self.generate_client_config)
        m.addAction(a)
        a = QAction("Export CSV…", self)
        a.setShortcut(QKeySequence("Ctrl+E"))
        a.triggered.connect(self.export_csv)
        m.addAction(a)
        a = QAction("Open data folder", self)
        a.triggered.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(self.cfg.path))))
        m.addAction(a)
        m.addSeparator()
        a = QAction("Quit", self)
        a.setShortcut(QKeySequence.Quit)
        a.triggered.connect(self.close)
        m.addAction(a)
        h = self.menuBar().addMenu("&Help")
        a = QAction("Get browser extension…", self)
        a.triggered.connect(self.get_extension)
        h.addAction(a)
        a = QAction("About", self)
        a.triggered.connect(
            lambda: QMessageBox.about(
                self,
                "About",
                f"Labdoo Remote Toolkit Server {__version__}\n"
                "Independent tool for Labdoo volunteers, not an official Labdoo product.\n\n"
                f"Config: {self.cfg.path}\nDatabase: {self.cfg.db_path}\n\n"
                "Icon based on the Labdoo logo, © Labdoo.org, CC BY-SA 3.0 (globe removed, redrawn).",
            )
        )
        h.addAction(a)

    def get_extension(self):
        """Open the Firefox extension of this server's release in Firefox,
        which then offers to install it."""
        url = extension_url()
        ff = find_firefox()
        if ff:
            try:
                subprocess.Popen([ff, url])
                self.statusBar().showMessage("Opened the extension download in Firefox. Open the file there to install it.", 10000)
                return
            except OSError:
                pass
        QDesktopServices.openUrl(QUrl(url))
        self.statusBar().showMessage("Download the extension and open it in Firefox to install it.", 10000)

    # ---------------------------------------------------------- data

    def reload(self):
        selected = set(self.selected_serials())
        current = self.current
        self.model.reload()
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
            f"Listening on {ips} port {self.cfg.port}  ·  {online} online / {len(self.model.rows)} devices"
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
            self.version_label.setText(f"⚠ {serial} runs client {client_version}, server {__version__} is outdated")
            self.version_label.setToolTip("Download the matching server from the releases page.")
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
        if kind in ("command_sent", "command_done") and serial == self.current:
            self.detail.show_log(self.db.commands(serial))
        if kind == "command_done" and payload.get("error"):
            self.statusBar().showMessage(f"{serial}: {payload['error']}", 8000)
        if kind in ("stage", "online", "offline"):
            self._update_buttons()  # "Stop wipe" while wiping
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

    def show_detail(self, serial, keep_log=False):
        if serial is None:
            self.detail.show_device(None, False)
            self.detail.log.clear()
            return
        dev = self.db.get(serial)
        if dev is None:
            self.current = None
            self.detail.show_device(None, False)
            return
        self.detail.show_device(
            dev, self.backend.is_online(serial), self.backend.progress.get(serial), getattr(self.backend, "eta", {}).get(serial)
        )
        if not keep_log:
            self.detail.show_log(self.db.commands(serial))

    def _update_buttons(self):
        serials = self.selected_serials()
        any_online = any(self.backend.is_online(s) for s in serials)
        for b in (self.btn_shred, self.btn_cmd, self.btn_recheck, self.btn_reboot, self.btn_shutdown):
            b.setEnabled(any_online)
        wiping = bool(self._wiping(serials))
        self.btn_stop.setVisible(wiping)
        self.btn_shred.setVisible(not wiping)
        self.btn_delete.setEnabled(bool(serials))

    def _wiping(self, serials):
        return [s for s in serials if self.backend.is_online(s) and self.backend.stages.get(s) == "shredding"]

    def _online_selected(self):
        sel = self.selected_serials()
        online = [s for s in sel if self.backend.is_online(s)]
        if len(online) < len(sel):
            self.statusBar().showMessage(f"{len(sel) - len(online)} selected device(s) are offline and are skipped", 5000)
        return online

    # ---------------------------------------------------------- actions

    def _send(self, serials, action, **params):
        failed = [s for s in serials if self.backend.send_command(s, action, **params) is None]
        if failed:
            QMessageBox.warning(self, "Not sent", "Could not send to:\n" + "\n".join(failed))

    def _simple(self, action, label):
        serials = self._online_selected()
        if not serials:
            return
        if action != "recheck":
            if QMessageBox.question(self, label, f"{label} {len(serials)} device(s)?\n\n" + "\n".join(serials)) != QMessageBox.Yes:
                return
        self._send(serials, action)

    def do_shred(self):
        serials = self._online_selected()
        if not serials:
            return
        targets = []
        for s in serials:
            dev = self.db.get(s) or {}
            r = dev.get("report") or {}
            disks = [
                f"{d['name']}: {d.get('size')} {d.get('type')} {d.get('model') or ''}"
                for d in (r.get("storage") or {}).get("disks") or []
                if d.get("shred_target")
            ]
            targets.append((s, (r.get("system") or {}).get("model"), disks or ["(drive list not reported yet)"]))
        dlg = ShredDialog(self, targets)
        if dlg.exec() == QDialog.Accepted:
            self._send(serials, "shred", **dlg.params())

    def do_stop_shred(self):
        serials = self._wiping(self.selected_serials())
        if not serials:
            return
        box = QMessageBox(
            QMessageBox.Warning,
            "Stop wipe",
            f"Stop the wipe on {len(serials)} device(s)?\n\n" + "\n".join(serials) + "\n\n"
            "The drives are left partly wiped. A running built-in SSD erase finishes first.",
            QMessageBox.Yes | QMessageBox.Cancel,
            self,
        )
        box.button(QMessageBox.Yes).setText("Stop wipe")
        box.setDefaultButton(QMessageBox.Cancel)
        if box.exec() == QMessageBox.Yes:
            self._send(serials, "stop_shred")

    def do_command(self):
        serials = self._online_selected()
        if not serials:
            return
        dlg = CommandDialog(self, len(serials))
        if dlg.exec() == QDialog.Accepted and dlg.cmd.text().strip():
            self._send(serials, "exec", cmd=dlg.cmd.text().strip(), timeout=dlg.timeout.value())

    def do_delete(self):
        serials = self.selected_serials()
        if not serials:
            return
        if QMessageBox.question(
            self, "Delete", f"Delete the stored records of {len(serials)} device(s)?\n\n" + "\n".join(serials)
        ) != QMessageBox.Yes:
            return
        for s in serials:
            self.db.delete(s)
        self.current = None
        self.reload()
        self.show_detail(None)

    def generate_client_config(self, first_start=False):
        dlg = UsbDialog(self, self.cfg, first_start)
        dlg.exec()

    def export_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "labdoo-devices.csv", "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=present.CSV_COLUMNS, delimiter=";", extrasaction="ignore")
                w.writeheader()
                for d in self.db.all():
                    w.writerow(present.csv_row(d))
        except OSError as exc:
            QMessageBox.warning(self, "Export CSV", f"Could not write {path}:\n{exc}")
            return
        self.statusBar().showMessage(f"Exported to {path}", 5000)
