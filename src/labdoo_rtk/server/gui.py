"""Qt main window: device list on the left, details on the right."""

import csv
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import time

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QPoint,
    QStringListModel,
    QRect,
    QRectF,
    QSize,
    QItemSelection,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QRegularExpression,
    QSortFilterProxyModel,
    QTimer,
    QUrl,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QDesktopServices,
    QFont,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QShortcut,
    QPainter,
    QPixmap,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOption,
    QStyleOptionProgressBar,
    QStyledItemDelegate,
    QTabWidget,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..common import fmt
from ..common import jobs as J
from ..common import version as versions
from ..common.discovery import local_ipv4_addresses
from . import clientconfig, contentgui, firefox, flash, labdoo, present, stick, transfer
from . import content as content_store
from . import config as server_config
from . import labels as labelsheet
from . import tasks as _tasks
from . import i18n
from .i18n import _

log = logging.getLogger(__name__)

COLUMNS = [
    ("markers", ""),  # dots only, as wide as the most markers on a laptop
    ("labdoo_id", "Labdoo ID"),
    ("labdoo_status", "Labdoo status"),
    ("model", "Model"),
    ("serial", "Serial"),
    ("status", "Status"),
    ("wiped", "Wiped"),
]
COLUMN_WIDTHS = {"labdoo_id": 75, "labdoo_status": 85, "model": 190, "serial": 125, "wiped": 70}
MARKERS_COL = [k for k, _l in COLUMNS].index("markers")
STATUS_COL = [k for k, _l in COLUMNS].index("status")
WIPED_COL = [k for k, _l in COLUMNS].index("wiped")

GREEN = QColor("#2e7d32")
GREY = QColor("#9e9e9e")
RED = QColor("#c62828")
ORANGE = QColor("#ef6c00")
BLUE = QColor("#1565c0")
YELLOW = QColor("#f9a825")

STATE_COLOR = {
    present.PASS: GREEN,
    present.FAIL: RED,
    present.WARN: ORANGE,
    present.RUNNING: BLUE,
    present.MISSING: GREY,
    present.NA: GREY,
    present.UNVERIFIED: YELLOW,
}
STATE_MARK = {
    present.PASS: "✔",
    present.FAIL: "✘",
    present.WARN: "⚠",
    present.RUNNING: "…",
    present.MISSING: "–",
    present.NA: "–",
    present.UNVERIFIED: "?",
}


def _hidpi_pixmap(size):
    """Transparent pixmap drawn at the screen's pixel ratio, so small
    icons stay sharp on scaled displays."""
    app = QGuiApplication.instance()
    ratio = max(2.0, app.devicePixelRatio() if app else 1.0)
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    return pm


def dot_icon(color, size=10):
    pm = _hidpi_pixmap(size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(color)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------- markers

# The user's own markers for laptops ("Waiting for pickup", ...), only in the
# local database. Called markers, not tags: "tag" means registering a
# dootronic on labdoo.org.
MARKER_COLORS = [
    "#f4a6a6",  # rose
    "#f9c48d",  # apricot
    "#f7e07e",  # butter
    "#b9e4a0",  # mint
    "#9fdcc8",  # aqua
    "#a7c7f2",  # sky
    "#c3b4f0",  # lavender
    "#f2b3dc",  # pink
    "#d9c3a5",  # sand
    "#c9ced6",  # grey
]


def example_markers():
    """Created once in a new database, in the language of that moment."""
    return [
        (_("Waiting for pickup"), MARKER_COLORS[1]),
        (_("Needs power adapter"), MARKER_COLORS[5]),
        (_("Needs replacement battery"), MARKER_COLORS[0]),
    ]


def marker_dot(painter, x, y, size, color):
    """A pastel dot with a darker ring, so it shows on white rows too."""
    c = QColor(color)
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setBrush(c)
    pen = painter.pen()
    pen.setColor(c.darker(150))
    pen.setWidthF(1.0)
    painter.setPen(pen)
    painter.drawEllipse(QRectF(x + 0.5, y + 0.5, size - 1.0, size - 1.0))
    painter.restore()


def check_icon(size=12):
    """The tick on a set marker (its dot would vanish in the chip colour)."""
    pm = _hidpi_pixmap(size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = p.pen()
    pen.setColor(QColor("#222222"))
    pen.setWidthF(size / 6)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    p.drawPolyline(
        [
            QPoint(int(size * 0.15), int(size * 0.55)),
            QPoint(int(size * 0.42), int(size * 0.8)),
            QPoint(int(size * 0.88), int(size * 0.22)),
        ]
    )
    p.end()
    return QIcon(pm)


def marker_icon(color, size=12):
    pm = _hidpi_pixmap(size)
    p = QPainter(pm)
    marker_dot(p, 0, 0, size, color)
    p.end()
    return QIcon(pm)


class MarkerDelegate(QStyledItemDelegate):
    """The markers column: one coloured dot per marker."""

    SIZE = 11
    GAP = 4
    PAD = 6

    @classmethod
    def width_for(cls, count):
        return cls.PAD * 2 + count * cls.SIZE + max(0, count - 1) * cls.GAP

    def __init__(self, view, proxy, model):
        super().__init__(view)
        self.proxy = proxy
        self.model = model

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        row = self.model.row_for(self.proxy.mapToSource(index).row())
        if not row:
            return
        r = option.rect
        x = r.x() + self.PAD
        y = r.y() + (r.height() - self.SIZE) / 2
        painter.save()
        painter.setClipRect(r)
        for i in row["markers"]:
            marker_dot(painter, x, y, self.SIZE, self.model.markers[i]["color"])
            x += self.SIZE + self.GAP
        painter.restore()


class DeviceProxy(QSortFilterProxyModel):
    """Filters by text (any column and the marker names) and by marker."""

    ALL = None
    NONE = -1  # laptops without a marker

    def __init__(self):
        super().__init__()
        self.text = ""
        self.marker = self.ALL

    def _refilter(self, change):
        # Qt 6.10 replaced invalidateFilter() by begin/endFilterChange()
        if hasattr(self, "beginFilterChange"):
            self.beginFilterChange()
            change()
            self.endFilterChange()
        else:
            change()
            self.invalidateFilter()

    def set_text(self, text):
        self._refilter(lambda: setattr(self, "text", text.strip().lower()))

    def set_marker(self, marker):
        self._refilter(lambda: setattr(self, "marker", marker))

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        row = model.row_for(source_row)
        if row is None:
            return False
        if self.marker == self.NONE and row["markers"]:
            return False
        if self.marker not in (self.ALL, self.NONE) and self.marker not in row["markers"]:
            return False
        if not self.text:
            return True
        texts = [model.data(model.index(source_row, c), Qt.DisplayRole) for c in range(model.columnCount())]
        texts += model.marker_names(source_row)
        return any(self.text in str(t).lower() for t in texts if t)


class FlowLayout(QLayout):
    """Lays the widgets out in rows, wrapping like text."""

    def __init__(self, parent=None, spacing=6, margin=0):
        super().__init__(parent)
        self.items = []
        self.setSpacing(spacing)
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, i):
        return self.items[i] if 0 <= i < len(self.items) else None

    def takeAt(self, i):
        return self.items.pop(i) if 0 <= i < len(self.items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._layout(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._layout(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self.items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _layout(self, rect, test):
        m = self.contentsMargins()
        outer = rect
        rect = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line = rect.x(), rect.y(), 0
        sp = self.spacing()
        for item in self.items:
            hint = item.sizeHint()
            if x + hint.width() > rect.right() + 1 and line > 0:
                x = rect.x()
                y += line + sp
                line = 0
            if not test:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + sp
            line = max(line, hint.height())
        return y + line + m.bottom() - outer.y()


def marker_chip_style(color):
    c = QColor(color)
    return (
        "QToolButton { border: 1px solid palette(mid); border-radius: 11px; padding: 3px 10px; }"
        f"QToolButton:checked {{ background: {c.name()}; border-color: {c.darker(150).name()}; color: #222; }}"
    )


class MarkerField(QFrame):
    """The markers of one laptop, like tags in Zotero: the set markers as
    chips with a remove button, then a field to add one by name (from a
    list, or a new name creates a marker). Clicking the row focuses it."""

    changed = Signal(list)  # marker ids
    create = Signal(str)  # name of a new marker

    def __init__(self):
        super().__init__()
        self.setObjectName("marker_field")
        self.setFrameShape(QFrame.StyledPanel)
        self.setStyleSheet(
            "QFrame#marker_field { background: palette(base); border: 1px solid palette(mid); border-radius: 3px; }"
        )
        self.setCursor(Qt.IBeamCursor)
        self.flow = FlowLayout(self, margin=6, spacing=6)
        # as high as the rows of chips need, never squeezed by the notes below
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.defs = []
        self.ids = []
        self.chips = []
        self.edit = QLineEdit()
        self.edit.setFrame(False)
        self.edit.setPlaceholderText(_("Add marker…"))
        # the whole placeholder, also in longer translations
        self.edit.setMinimumWidth(max(130, self.edit.fontMetrics().horizontalAdvance(self.edit.placeholderText()) + 24))
        self.edit.setStyleSheet("QLineEdit { background: transparent; padding: 3px 2px; }")
        self.names = QStringListModel()
        self.completer = QCompleter(self.names, self)
        self.completer.setCaseSensitivity(Qt.CaseInsensitive)
        self.completer.setFilterMode(Qt.MatchContains)
        self.completer.setCompletionMode(QCompleter.PopupCompletion)
        self.completer.activated.connect(self._picked)
        self.edit.setCompleter(self.completer)
        self.edit.returnPressed.connect(lambda: self._picked(self.edit.text()))
        self.edit.installEventFilter(self)

    def eventFilter(self, obj, event):
        # show every marker to choose from on click or focus
        if obj is self.edit and event.type() in (QEvent.FocusIn, QEvent.MouseButtonPress) and not self.edit.text():
            QTimer.singleShot(0, self._popup)
        return False

    def _popup(self):
        if self.edit.hasFocus() and self.names.rowCount():
            self.completer.setCompletionPrefix("")
            self.completer.complete()

    def mousePressEvent(self, event):
        self.edit.setFocus()
        self._popup()

    def set_markers(self, defs, ids):
        self.defs = defs
        self.ids = [i for i in ids if any(m["id"] == i for m in defs)]
        while self.flow.count():
            w = self.flow.takeAt(0).widget()
            if w is not None and w is not self.edit:
                w.deleteLater()
        self.chips = []
        by_id = {m["id"]: m for m in defs}
        for i in self.ids:
            chip = self._chip(by_id[i])
            self.flow.addWidget(chip)
            self.chips.append(chip)
        self.flow.addWidget(self.edit)
        self.names.setStringList([m["name"] for m in defs if m["id"] not in self.ids])
        self.updateGeometry()

    def _chip(self, m):
        c = QColor(m["color"])
        chip = QFrame()
        chip.setObjectName("chip")
        chip.setCursor(Qt.ArrowCursor)
        chip.setStyleSheet(
            f"QFrame#chip {{ background: {c.name()}; border: 1px solid {c.darker(140).name()}; border-radius: 11px; }}"
            "QLabel { color: #222; background: transparent; }"
            "QToolButton { border: none; color: #444; background: transparent; font-weight: bold; padding: 0 2px; }"
            "QToolButton:hover { color: #000; }"
        )
        lay = QHBoxLayout(chip)
        lay.setContentsMargins(10, 2, 4, 2)
        lay.setSpacing(2)
        label = QLabel(m["name"])
        lay.addWidget(label)
        x = QToolButton()
        x.setText("×")
        x.setToolTip(_("Remove this marker"))
        x.setCursor(Qt.PointingHandCursor)
        x.clicked.connect(lambda _c=False, i=m["id"]: self._remove(i))
        lay.addWidget(x)
        chip.setProperty("marker_id", m["id"])
        chip.setProperty("marker_name", m["name"])
        chip.remove_button = x
        return chip

    def _remove(self, mid):
        self.changed.emit([i for i in self.ids if i != mid])

    def _picked(self, text):
        name = (text or "").strip()
        QTimer.singleShot(0, self.edit.clear)  # after the completer filled it in
        if not name:
            return
        m = next((m for m in self.defs if m["name"].casefold() == name.casefold()), None)
        if m is None:
            self.create.emit(name)
        elif m["id"] not in self.ids:
            self.changed.emit(self.ids + [m["id"]])


class MarkerEditDialog(QDialog):
    """Name and colour of a marker: one of the pastel colours or any other."""

    def __init__(self, parent, existing_names, name="", color=None, title=None):
        super().__init__(parent)
        self.setWindowTitle(title or _("New marker"))
        self.existing = {n.strip().lower() for n in existing_names}
        self.color = color or MARKER_COLORS[0]
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit(name)
        self.name.setPlaceholderText(_("e.g. Waiting for pickup"))
        self.name.setMaxLength(60)
        form.addRow(_("Name:"), self.name)
        swatches = QWidget()
        sl = QHBoxLayout(swatches)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(4)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for c in MARKER_COLORS:
            b = QToolButton()
            b.setCheckable(True)
            b.setFixedSize(26, 26)
            b.setStyleSheet(
                f"QToolButton {{ background: {c}; border: 1px solid {QColor(c).darker(150).name()}; border-radius: 13px; }}"
                "QToolButton:checked { border: 3px solid palette(text); }"
            )
            b.setToolTip(c)
            b.clicked.connect(lambda _checked=False, col=c: self._set_color(col))
            self.group.addButton(b)
            sl.addWidget(b)
        self.custom = QToolButton()
        self.custom.setText(_("Other…"))
        self.custom.setCheckable(True)
        self.custom.clicked.connect(self._pick)
        self.group.addButton(self.custom)
        sl.addWidget(self.custom)
        sl.addStretch(1)
        form.addRow(_("Colour:"), swatches)
        lay.addLayout(form)
        self.error = QLabel()
        self.error.setStyleSheet("color: #c62828")
        lay.addWidget(self.error)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Cancel).setText(_("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.name.textChanged.connect(self._check)
        self._set_color(self.color)
        self._check()

    def _set_color(self, color):
        self.color = QColor(color).name()
        for b, c in zip(self.group.buttons(), MARKER_COLORS):
            if c == self.color:
                b.setChecked(True)
                break
        else:
            self.custom.setChecked(True)
        self.custom.setIcon(marker_icon(self.color, 14) if self.color not in MARKER_COLORS else QIcon())

    def _pick(self):
        c = QColorDialog.getColor(QColor(self.color), self, _("Marker colour"))
        self._set_color(c.name() if c.isValid() else self.color)

    def _check(self):
        name = self.value()[0]
        taken = name.lower() in self.existing
        self.error.setText(_("A marker with this name exists already.") if taken else "")
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(bool(name) and not taken)

    def value(self):
        return self.name.text().strip(), self.color


class MarkersDialog(QDialog):
    """Create, edit and delete markers."""

    def __init__(self, parent, db, changed):
        super().__init__(parent)
        self.db = db
        self.changed = changed  # called after every change
        self.setWindowTitle(_("Manage markers"))
        self.resize(420, 360)
        lay = QVBoxLayout(self)
        hint = QLabel(
            _("Your own markers for laptops, e.g. what is still missing. They are only stored on this computer.")
        )
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda _item: self.edit())
        self.list.currentRowChanged.connect(self._update_buttons)
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.btn_new = QPushButton(_("New…"))
        self.btn_edit = QPushButton(_("Edit…"))
        self.btn_delete = QPushButton(_("Delete"))
        self.btn_new.clicked.connect(self.new)
        self.btn_edit.clicked.connect(self.edit)
        self.btn_delete.clicked.connect(self.delete)
        for b in (self.btn_new, self.btn_edit, self.btn_delete):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton(_("Close"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.refresh()

    def refresh(self, select=None):
        self.markers = self.db.markers()
        self.list.clear()
        for m in self.markers:
            item = QListWidgetItem(marker_icon(m["color"], 14), m["name"])
            item.setData(Qt.UserRole, m["id"])
            self.list.addItem(item)
            if m["id"] == select:
                self.list.setCurrentItem(item)
        self._update_buttons()

    def _current(self):
        item = self.list.currentItem()
        mid = item.data(Qt.UserRole) if item else None
        return next((m for m in self.markers if m["id"] == mid), None)

    def _update_buttons(self, *_):
        on = self._current() is not None
        self.btn_edit.setEnabled(on)
        self.btn_delete.setEnabled(on)

    def new(self):
        dlg = MarkerEditDialog(self, [m["name"] for m in self.markers], color=next_marker_color(self.markers))
        if dlg.exec() == QDialog.Accepted:
            mid = self.db.add_marker(*dlg.value())
            self.refresh(mid)
            self.changed()

    def edit(self):
        m = self._current()
        if not m:
            return
        others = [x["name"] for x in self.markers if x["id"] != m["id"]]
        dlg = MarkerEditDialog(self, others, m["name"], m["color"], title=_("Edit marker"))
        if dlg.exec() == QDialog.Accepted:
            self.db.update_marker(m["id"], *dlg.value())
            self.refresh(m["id"])
            self.changed()

    def delete(self):
        m = self._current()
        if not m:
            return
        n = self.db.marker_count(m["id"])
        text = _("Delete the marker “{name}”?", name=m["name"])
        if n:
            text += "\n\n" + _("It is removed from {n} laptop(s).", n=n)
        if (
            QMessageBox.question(self, _("Delete marker"), text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            != QMessageBox.Yes
        ):
            return
        self.db.delete_marker(m["id"])
        self.refresh()
        self.changed()


def next_marker_color(markers):
    """The first pastel colour not used yet."""
    used = {m["color"] for m in markers}
    return next((c for c in MARKER_COLORS if c not in used), MARKER_COLORS[len(markers) % len(MARKER_COLORS)])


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
        self.markers = {}  # id -> {"id", "name", "color"}
        self.icons = {True: dot_icon(GREEN), False: dot_icon(GREY)}

    def reload(self):
        self.beginResetModel()
        self.markers = {m["id"]: m for m in self.db.markers()}
        online = self.backend.online()
        overview = self.db.task_overview()
        self.rows = []
        for d in self.db.all():
            s = present.summary(
                d,
                d["serial"] in online,
                self.backend.progress.get(d["serial"]),
                getattr(self.backend, "eta", {}).get(d["serial"]),
                install=getattr(self.backend, "install", {}).get(d["serial"]),
                tasks=overview.get(d["serial"]),
            )
            s["problems"] = present.problems(d)
            s["markers"] = [i for i in d.get("markers") or [] if i in self.markers]
            self.rows.append(s)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            label = COLUMNS[section][1]
            return _(label) if label else ""
        if orientation == Qt.Horizontal and role == Qt.ToolTipRole and COLUMNS[section][0] == "markers":
            return _("Markers")
        return None

    def max_markers(self):
        return max((len(r["markers"]) for r in self.rows), default=0)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        key = COLUMNS[index.column()][0]
        if key == "markers":
            names = [self.markers[i]["name"] for i in row["markers"]]
            if role == Qt.UserRole:
                return "; ".join(names) or "\uffff"  # laptops without markers last
            if role == Qt.ToolTipRole:
                return "\n".join(names) or None
            return None  # drawn by MarkerDelegate
        if key == "wiped":
            if role == Qt.UserRole:
                order = {"ok": 3, "stopped": 1, "failed": 1}
                return 2 if row["shredding"] else order.get(row["wiped"], 0)
            if role == Qt.ToolTipRole:
                return row["status"] if row["shredding"] else row["wiped_text"] or None
            return None  # drawn by WipeDelegate
        if role == Qt.DisplayRole:
            return row[key]
        if role == Qt.UserRole:
            if key == "status":
                return f"{int(row['online'])} {row['status']}"
            if key == "labdoo_id":
                return row["labdoo_id_sort"]
            return row[key]
        if role == Qt.DecorationRole and key == "status" and row["connected"]:
            return self.icons[row["online"]]
        if role == Qt.ForegroundRole:
            # imported from labdoo.org, never connected
            if not row["connected"] or (key == "labdoo_id" and not row["tagged"]):
                return QBrush(GREY)
            if key == "status":
                if not row["online"] and row["state"] != present.FAIL:
                    return QBrush(GREY)
                return QBrush(STATE_COLOR[row["state"]])
            if key == "serial" and row["problems"]:
                return QBrush(RED)
        if role == Qt.ToolTipRole:
            if key == "labdoo_status" and row["labdoo_status"]:
                return present.labdoo_status_text(row["labdoo_status"])
            if not row["connected"]:
                return _("Imported from labdoo.org, not connected yet")
            tip = _("online") if row["online"] else _("offline")
            if row["problems"]:
                tip += "\n" + "\n".join(row["problems"])
            return tip
        return None

    def serial_at(self, row):
        return self.rows[row]["serial"] if 0 <= row < len(self.rows) else None

    def marker_names(self, row):
        return [self.markers[i]["name"] for i in self.rows[row]["markers"]]

    def row_for(self, row):
        return self.rows[row] if 0 <= row < len(self.rows) else None


DOOTRONIC_URL = "https://platform.labdoo.org/de/node/add/laptop"
REPO_URL = "https://github.com/sam-ln/labdoo-remote-toolkit"
QUICK_START_URL = "https://github.com/sam-ln/labdoo-remote-toolkit#quick-start"
MANUAL_URL = "https://github.com/sam-ln/labdoo-remote-toolkit/blob/main/docs/MANUAL.md"


def version_tuple(v):
    """'v0.16.0' -> (0, 16, 0); unknown parts count as 0."""
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+]", (v or "").lstrip("v"))[:3])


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


class WipeDelegate(QStyledItemDelegate):
    """The Wiped column: a tick when wiped, a spinner and the percentage
    while wiping, a red cross when a wipe failed or was stopped."""

    def __init__(self, view, proxy, model):
        super().__init__(view)
        self.proxy = proxy
        self.model = model

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        row = self.model.row_for(self.proxy.mapToSource(index).row())
        if not row:
            return
        r = option.rect
        painter.save()
        painter.setClipRect(r)
        painter.setRenderHint(QPainter.Antialiasing)
        if row["shredding"]:
            size = min(14, r.height() - 6)
            box = QRectF(r.x() + 6, r.y() + (r.height() - size) / 2, size, size)
            pen = painter.pen()
            pen.setWidthF(2.0)
            pen.setCapStyle(Qt.RoundCap)
            pen.setColor(QColor("#d0d0d0"))
            painter.setPen(pen)
            painter.drawEllipse(box)
            pen.setColor(QColor(ORANGE))
            painter.setPen(pen)
            angle = int(time.monotonic() * 360) % 360  # one turn per second
            painter.drawArc(box, -angle * 16, 100 * 16)
            if row["progress"] is not None:
                painter.setPen(option.palette.color(option.palette.ColorRole.Text))
                text_rect = r.adjusted(int(size + 10), 0, -2, 0)
                painter.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, f"{row['progress'] * 100:.0f} %")
        elif row["wiped"]:
            painter.setPen(GREEN if row["wiped"] == "ok" else RED)
            f = QFont(option.font)
            f.setBold(True)
            f.setPointSizeF(f.pointSizeF() * 1.3)
            painter.setFont(f)
            painter.drawText(
                r.adjusted(6, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, "✔" if row["wiped"] == "ok" else "✘"
            )
        painter.restore()


# ---------------------------------------------------------------- detail panel


class ValueLine(QWidget):
    """label | value | copy button that appears on hover."""

    copied = Signal(str)
    clicked = Signal()

    def __init__(
        self, label, value, indent=0, mark=None, mark_color=None, bold=False, value_color=None, value_bold=False
    ):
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
        if value_bold:
            f = self.val.font()
            f.setBold(True)
            self.val.setFont(f)
        lay.addWidget(self.val, 1)
        self.copy = QToolButton()
        self.copy.setText(_("Copy"))
        self.copy.setAutoRaise(True)
        self.copy.setCursor(Qt.PointingHandCursor)
        self.copy.setToolTip(_("Copy value"))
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
        self.copy.setText(_("Copied"))
        QTimer.singleShot(800, lambda: self.copy.setText(_("Copy")))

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
    tag_requested = Signal(str)  # serial
    notes_changed = Signal(str, str)  # serial, text
    play_sound = Signal(str)  # serial
    speaker_result = Signal(str, str)  # serial, "ok" or "fail"
    markers_set = Signal(str, list)  # serial, marker ids
    new_marker = Signal(str, str)  # serial, name: create a marker and set it on this laptop

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(_("No device selected"))
        f = QFont()
        f.setPointSize(f.pointSize() + 3)
        f.setBold(True)
        self.title.setFont(f)
        self.title.setWordWrap(True)
        outer.addWidget(self.title)

        btns = QHBoxLayout()
        self.labdoo_view = QPushButton(_("View on Labdoo website"))
        self.labdoo_view.hide()
        self.labdoo_view.clicked.connect(self._labdoo_open)
        self.labdoo_tag = QPushButton(_("Tag on labdoo.org"))
        self.labdoo_tag.setToolTip(
            _("Opens Create Dootronic on labdoo.org; with the Firefox extension the form is filled in with this laptop")
        )
        self.labdoo_tag.hide()
        self.labdoo_tag.clicked.connect(lambda: self.dev and self.tag_requested.emit(self.dev["serial"]))
        btns.addWidget(self.labdoo_view)
        btns.addWidget(self.labdoo_tag)
        btns.addStretch(1)
        outer.addLayout(btns)

        self.marker_defs = []
        self.marker_sig = None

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

        # the running installation: step, item, fragments, rate, time left
        self.install_box = QWidget()
        il = QVBoxLayout(self.install_box)
        il.setContentsMargins(0, 4, 0, 4)
        self.install_bar = QProgressBar()
        self.install_bar.setRange(0, 1000)
        self.install_label = QLabel()
        self.install_label.setWordWrap(True)
        self.install_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        il.addWidget(self.install_bar)
        il.addWidget(self.install_label)
        self.install_box.hide()
        outer.addWidget(self.install_box)

        split = QSplitter(Qt.Vertical)
        self.tabs = QTabWidget()
        self.info_scroll, self.info_layout = self._scroll_page()
        self.tests_scroll, self.tests_layout = self._scroll_page()
        self.tabs.addTab(self.info_scroll, _("Information"))
        self.tabs.addTab(self.tests_scroll, _("Tests"))
        self.tasks_tab = TasksTab()
        self.tabs.addTab(self.tasks_tab, _("Tasks"))
        split.addWidget(self.tabs)

        # personal notes: only in the local database, never sent to labdoo.org
        self.notes_box = QWidget()
        nl = QVBoxLayout(self.notes_box)
        nl.setContentsMargins(0, 0, 0, 0)
        # the user's own markers, between the information and the notes
        nl.addWidget(QLabel(_("Markers")))
        self.marker_field = MarkerField()
        self.marker_field.setToolTip(
            _("Type to add a marker, or a new name to create one. Edit all markers under File → Manage markers…")
        )
        self.marker_field.changed.connect(lambda ids: self.dev and self.markers_set.emit(self.dev["serial"], ids))
        self.marker_field.create.connect(lambda name: self.dev and self.new_marker.emit(self.dev["serial"], name))
        nl.addWidget(self.marker_field)
        nl.addWidget(QLabel(_("Personal notes")))
        self.notes = QPlainTextEdit()
        self.notes.setPlaceholderText(_("Personal note, only stored on your computer"))
        self.notes.textChanged.connect(self._notes_edited)
        nl.addWidget(self.notes)
        self.notes_box.hide()
        split.addWidget(self.notes_box)
        self.notes_serial = None
        self.notes_dirty = False
        self.notes_timer = QTimer(self)
        self.notes_timer.setSingleShot(True)
        self.notes_timer.setInterval(600)
        self.notes_timer.timeout.connect(self.save_notes)

        logw = QWidget()
        ll = QVBoxLayout(logw)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(QLabel(_("Command log")))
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
        split.setStretchFactor(2, 1)
        split.setSizes([560, 100, 120])
        outer.addWidget(split, 1)

        self.dev = None
        self.labdoo_on = False  # show Labdoo ID and status
        self.online = False
        self.signature = None
        self.expanded = set()  # keys of expanded rows, kept across devices

    def _notes_edited(self):
        if self.notes_serial:
            self.notes_dirty = True
            self.notes_timer.start()

    def save_notes(self):
        """Store pending notes (also called before another laptop shows)."""
        self.notes_timer.stop()
        if self.notes_dirty and self.notes_serial:
            self.notes_dirty = False
            self.notes_changed.emit(self.notes_serial, self.notes.toPlainText().strip())

    def _show_notes(self, dev):
        serial = dev["serial"] if dev else None
        if serial != self.notes_serial:
            self.save_notes()
        elif self.notes_dirty or self.notes.hasFocus():
            return  # being edited, keep the text
        text = (dev or {}).get("notes") or ""
        self.notes_serial = None  # no save for this change
        if self.notes.toPlainText() != text:
            self.notes.setPlainText(text)
        self.notes_serial = serial
        self.notes_box.setVisible(dev is not None)

    def _speaker_buttons(self, dev, online):
        """Play sound, then say whether it was audible."""
        serial = dev["serial"]
        result = ((dev.get("manual") or {}).get("speakers") or {}).get("result")
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(22, 0, 4, 4)
        self.btn_play_sound = QPushButton(_("Play sound"))
        self.btn_play_sound.setToolTip(
            _("Plays a short sound at 35 % volume, first on the left, then on the right speaker")
        )
        self.btn_play_sound.setEnabled(online)
        self.btn_play_sound.clicked.connect(lambda: self.play_sound.emit(serial))
        self.btn_audible = QPushButton(_("Audible"))
        self.btn_not_audible = QPushButton(_("Not audible"))
        for b, value in ((self.btn_audible, "ok"), (self.btn_not_audible, "fail")):
            b.setCheckable(True)
            b.setChecked(result == value)
            b.clicked.connect(lambda _c=False, v=value: self.speaker_result.emit(serial, v))
        lay.addWidget(self.btn_play_sound)
        lay.addWidget(self.btn_audible)
        lay.addWidget(self.btn_not_audible)
        lay.addStretch(1)
        return w

    @staticmethod
    def _warning_line(text):
        """Yellow warning sign and a short text below a row (Labdoo minimum
        requirements)."""
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(22, 0, 4, 4)
        lay.setSpacing(6)
        sign = QLabel("\u26a0")
        sign.setStyleSheet(f"color: {YELLOW.name()}; font-weight: bold;")
        lay.addWidget(sign, 0, Qt.AlignTop)
        label = QLabel(text)
        label.setWordWrap(True)
        label.setStyleSheet("color: #8a6d00;")
        lay.addWidget(label, 1)
        w.setObjectName("requirement_warning")
        w.setToolTip(_("Below Labdoo's minimum requirements"))
        return w

    def _labdoo_open(self):
        lid = (self.dev or {}).get("labdoo_id")
        if lid:
            QDesktopServices.openUrl(QUrl(labdoo.url(lid)))

    def set_labdoo_on(self, on):
        self.labdoo_on = bool(on)
        self.signature = None
        self.show_device(self.dev, self.online)

    def _scroll_page(self):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll, lay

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

    def set_marker_defs(self, markers):
        self.marker_defs = markers
        self._show_markers(self.dev)

    def _show_markers(self, dev):
        if dev is None:
            self.marker_sig = None
            return
        sig = json.dumps([dev["serial"], dev.get("markers"), self.marker_defs])
        if sig == self.marker_sig:
            return
        self.marker_sig = sig
        self.marker_field.set_markers(self.marker_defs, dev.get("markers") or [])

    def show_device(self, dev, online, progress=None, eta=None, install=None):
        self.dev = dev
        self.online = online
        self._show_markers(dev)
        # tagged: view its page (only with Labdoo data on); not yet: tag it
        tagged = bool(dev and dev.get("labdoo_id"))
        self.labdoo_view.setVisible(tagged and self.labdoo_on)
        self.labdoo_tag.setVisible(bool(dev) and not tagged)
        self._show_notes(dev)
        if dev is None:
            self.signature = None
            self._clear(self.info_layout)
            self._clear(self.tests_layout)
            self.wipe_box.hide()
            self.install_box.hide()
            self.title.setText(_("No device selected"))
            return
        self._show_wipe(dev, online, progress, eta)
        self._show_install(dev, online, progress, eta, install)
        shredding = online and dev.get("stage") in ("shredding", "installing")
        sig = json.dumps(
            [
                dev["serial"],
                dev.get("report"),
                dev.get("stage"),
                None if shredding else dev.get("stage_detail"),
                dev.get("lost_during"),
                dev.get("ip"),
                online,
                self.labdoo_on and [dev.get("labdoo_id"), dev.get("labdoo_status")],
                dev.get("manual"),
            ],
            sort_keys=True,
            default=str,
        )
        if sig == self.signature:
            return  # only the progress changed, keep the widgets
        self.signature = sig
        model = present.model(dev)
        self.title.setText(f"{model or _('Unknown model')} - {dev['serial']}")
        bars = (self.info_scroll.verticalScrollBar().value(), self.tests_scroll.verticalScrollBar().value())

        self._clear(self.info_layout)
        pos = 0
        for title, rows in present.info_sections(dev, online, labdoo_on=self.labdoo_on):
            if not rows:
                continue
            box = QGroupBox(title)
            bl = QVBoxLayout(box)
            bl.setSpacing(0)
            for r in rows:
                key = f"info:{title}:{r['label']}"
                head = self._line(r["label"], r["value"])
                kids = [self._line(k, v, indent=16, value_bold=bold) for k, v, bold in r["children"]]
                er = ExpandableRow(key, head, kids, key in self.expanded)
                er.toggled.connect(self._on_toggle)
                bl.addWidget(er)
                for w in r.get("warnings") or []:
                    bl.addWidget(self._warning_line(w))
            self.info_layout.insertWidget(pos, box)
            pos += 1

        self._clear(self.tests_layout)
        results = present.tests(dev, online)
        passed, counted, failed, running = present.test_counts(results)
        head = QLabel(
            _("{passed} of {counted} tests passed", passed=passed, counted=counted)
            + (_(", {n} running", n=running) if running else "")
        )
        f = head.font()
        f.setBold(True)
        head.setFont(f)
        self.tests_layout.insertWidget(0, head)
        pos = 1
        for t in results + present.optional_tests(dev, online):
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
            kids = [self._line(k, v, indent=40, value_bold=bold) for k, v, bold in t["details"]]
            er = ExpandableRow(key, line, kids, key in self.expanded)
            er.toggled.connect(self._on_toggle)
            frame = QFrame()
            frame.setFrameShape(QFrame.StyledPanel)
            fl = QVBoxLayout(frame)
            fl.setContentsMargins(2, 2, 2, 2)
            fl.addWidget(er)
            if t["key"] == "speakers":
                fl.addWidget(self._speaker_buttons(dev, online))
            self.tests_layout.insertWidget(pos, frame)
            pos += 1
        incidents = (dev.get("report") or {}).get("incidents") or []
        if incidents:
            box = QGroupBox(_("Events"))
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
                self.wipe_bar.setFormat(_("Wiping"))
            else:
                self.wipe_bar.setRange(0, 1000)
                self.wipe_bar.setValue(int(progress * 1000))
                self.wipe_bar.setFormat(_("Wiping {pct} %", pct=f"{progress * 100:.1f}"))
            left = fmt.fmt_duration(eta)
            self.wipe_label.setText(
                " - ".join(
                    x
                    for x in (
                        dev.get("stage_detail"),
                        _("{t} left", t=left) if left else _("about to estimate the time left"),
                    )
                    if x
                )
            )
        else:
            self.wipe_box.hide()

    def _show_install(self, dev, online, progress, eta, info):
        if not (online and dev.get("stage") == "installing"):
            self.install_box.hide()
            return
        self.install_box.show()
        info = info or {}
        finished = info.get("step") == "done"
        if progress is None:
            self.install_bar.setRange(0, 0)
            self.install_bar.setFormat(_("Installing"))
        else:
            progress = min(1.0, progress)
            self.install_bar.setRange(0, 1000)
            self.install_bar.setValue(int(progress * 1000))
            self.install_bar.setFormat(_("Installing {pct} %", pct=f"{progress * 100:.1f}"))
        lines = []
        step = present.install_step_line(info) or dev.get("stage_detail") or ""
        lines.append(" - ".join(x for x in (step, info.get("item")) if x))
        checking = info.get("phase") == "check"
        if info.get("fragment") and info.get("fragments") and not checking and not finished:
            lines.append(
                _(
                    "Fragment {n} of {total} - {left} to go",
                    n=info["fragment"],
                    total=info["fragments"],
                    left=info.get("fragments_left", 0),
                )
            )
        bits = []
        if checking and info.get("read_total"):
            bits.append(
                _(
                    "{done} of {total} read back",
                    done=fmt.fmt_bytes(info.get("read") or 0),
                    total=fmt.fmt_bytes(info["read_total"]),
                )
            )
        elif info.get("bytes_total"):
            bits.append(
                _(
                    "{done} of {total} transferred",
                    done=fmt.fmt_bytes(min(info.get("bytes_done") or 0, info["bytes_total"])),
                    total=fmt.fmt_bytes(info["bytes_total"]),
                )
            )
        if info.get("rate") and not finished:
            bits.append(f"{info['rate'] / 1e6:.1f} MB/s")
        if not finished:
            left = fmt.fmt_duration(eta)
            bits.append(_("{t} left", t=left) if left else _("about to estimate the time left"))
        lines.append(" - ".join(bits))
        self.install_label.setText("\n".join(x for x in lines if x))

    def show_log(self, commands):
        self.log.clear()
        for c in commands:
            self.append_header(c)
            if c.get("output"):
                self.log.appendPlainText(c["output"].rstrip("\n"))
            if c["status"] != "sent":
                self.log.appendPlainText(
                    f"-- {c['status']}"
                    + (f" rc={c['rc']}" if c.get("rc") is not None else "")
                    + (f" {c['error']}" if c.get("error") else "")
                )

    def append_header(self, c):
        params = json.loads(c["params"]) if isinstance(c.get("params"), str) else (c.get("params") or {})
        if c["action"] == "shred":
            extra = describe_shred(params) + (_(", then shut down") if params.get("shutdown") else "")
        else:
            extra = params.get("cmd") or ""
        self.log.appendPlainText(f"\n=== {present.fmt_time(c['ts'])} {c['action']} {extra}".rstrip())


def describe_shred(p):
    passes = p.get("passes", 3)
    txt = f"{passes}x " + (_("zeros") if p.get("pattern") == "zeros" else _("random data"))
    if p.get("zero_pass"):
        txt += _(" + zero pass")
    if p.get("secure_erase"):
        txt += _(", built-in erase on SSDs")
    return txt


def task_title(t):
    """'Wipe drives - 3x random data' for a task in the list."""
    p = t.get("params") or {}
    if t["kind"] == J.WIPE:
        text = _("Wipe drives") + (" - " + describe_shred(p) if p.get("passes") else "")
    else:
        plan = p.get("plan") or (t.get("checkpoint") or {}).get("plan") or {}
        what = " + ".join(
            x for x in ((plan.get("image") or {}).get("name"), (plan.get("content") or {}).get("list")) if x
        )
        text = _("Install") + (f" - {what}" if what else "")
    if t.get("origin") == "laptop":
        text += " " + _("(started on the laptop)")
    return text


TASK_STATE = {
    "queued": "Planned",
    "running": "Running",
    "lost": "Connection lost",
    "paused": "Paused",
    "done": "Done",
    "failed": "Failed",
    "cancelled": "Cancelled",
}
TASK_COLOR = {
    "running": BLUE,
    "lost": ORANGE,
    "paused": ORANGE,
    "done": GREEN,
    "failed": RED,
    "cancelled": GREY,
    "queued": GREY,
}


def task_state_text(t, progress=None):
    """'Running 40 %', 'Pausing…', 'Failed - check it'."""
    if t["state"] == "running" and t.get("request"):
        return _("Pausing…") if t["request"] == "pause" else _("Cancelling…")
    text = _(TASK_STATE.get(t["state"], t["state"]))
    if t["state"] == "running" and isinstance(progress, (int, float)):
        text += f" {min(progress, 1.0) * 100:.0f} %"
    if t["state"] == "failed" and not t.get("reviewed"):
        text += " - " + _("check it")
    return text


def _time_text(ts):
    if not ts:
        return ""
    today = time.strftime("%Y-%m-%d") == time.strftime("%Y-%m-%d", time.localtime(ts))
    return time.strftime("%H:%M" if today else "%Y-%m-%d %H:%M", time.localtime(ts))


class TaskTable(QTableWidget):
    """One section of the Tasks tab."""

    def __init__(self, time_header, fit=True):
        super().__init__(0, 4)
        self.fit = fit
        self.setHorizontalHeaderLabels([_("Task"), _("State"), time_header, _("Duration")])
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.verticalHeader().hide()
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            self.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeToContents)

    def fill(self, tasks, when, progress=None):
        self.setRowCount(len(tasks))
        for i, t in enumerate(tasks):
            items = [
                QTableWidgetItem(task_title(t)),
                QTableWidgetItem(task_state_text(t, progress)),
                QTableWidgetItem(_time_text(t.get(when))),
                QTableWidgetItem(_tasks.duration(t)),
            ]
            items[0].setToolTip(task_title(t))
            if t.get("error"):
                items[1].setToolTip(t["error"])
            items[1].setForeground(QBrush(TASK_COLOR.get(t["state"], GREY)))
            for c, it in enumerate(items):
                it.setData(Qt.UserRole, t["id"])
                self.setItem(i, c, it)
        if not self.fit:
            return
        # as high as its rows, the previous tasks get the rest
        h = self.horizontalHeader().height() + sum(self.rowHeight(r) for r in range(self.rowCount())) + 4
        self.setFixedHeight(min(max(h, self.horizontalHeader().height() + 30), 180))

    def ids(self):
        return [self.item(r, 0).data(Qt.UserRole) for r in range(self.rowCount())]

    def selected_id(self):
        rows = self.selectionModel().selectedRows()
        return self.item(rows[0].row(), 0).data(Qt.UserRole) if rows else None


class TasksTab(QWidget):
    """The laptop's tasks: the active one, the scheduled ones and the
    previous ones. The selected task's messages show below."""

    action = Signal(str, int)  # pause, resume, cancel, proceed, retry, up, down, remove
    list_action = Signal(str, str)  # clear_scheduled, run_tasks, clear (serial)
    shutdown_set = Signal(str, bool)

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet("color: #c62828; font-weight: bold;")
        self.notice.hide()
        lay.addWidget(self.notice)

        def button(text, slot, row):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
            return b

        def on_task(name):
            return lambda: self.selected_id is not None and self.action.emit(name, self.selected_id)

        def on_list(name):
            return lambda: self.serial and self.list_action.emit(name, self.serial)

        self.active_title = QLabel(_("Active"))
        self.active_title.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.active_title)
        self.active = TaskTable(_("Started"))
        lay.addWidget(self.active)
        row = QHBoxLayout()
        self.btn_pause = button(_("Pause"), on_task("pause"), row)
        self.btn_pause.setToolTip(_("The laptop stops at the next point it can go on from"))
        self.btn_resume = button(_("Resume"), on_task("resume"), row)
        self.btn_cancel = button(_("Cancel task"), on_task("cancel"), row)
        self.btn_cancel.setToolTip(_("Ends the task; the next one starts"))
        self.btn_proceed = button(_("Continue with the next tasks"), on_task("proceed"), row)
        self.btn_proceed.setToolTip(_("You have looked at the failed task: run the scheduled tasks"))
        self.btn_retry_active = button(_("Retry"), on_task("retry"), row)
        row.addStretch(1)
        lay.addLayout(row)

        self.scheduled_title = QLabel(_("Scheduled"))
        self.scheduled_title.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.scheduled_title)
        self.scheduled = TaskTable(_("Added"))
        lay.addWidget(self.scheduled)
        row = QHBoxLayout()
        self.btn_up = button(_("Up"), on_task("up"), row)
        self.btn_down = button(_("Down"), on_task("down"), row)
        self.btn_unschedule = button(_("Cancel task"), on_task("cancel"), row)
        self.btn_unschedule.setToolTip(_("Removes the task from the list"))
        self.btn_clear_scheduled = button(_("Clear scheduled"), on_list("clear_scheduled"), row)
        self.btn_run = button(_("Run tasks"), on_list("run_tasks"), row)
        self.btn_run.setToolTip(_('Starts the scheduled tasks (setting "Start tasks immediately" is off)'))
        row.addStretch(1)
        lay.addLayout(row)

        self.previous_title = QLabel(_("Previous"))
        self.previous_title.setStyleSheet("font-weight: bold;")
        lay.addWidget(self.previous_title)
        self.previous = TaskTable(_("Ended"), fit=False)
        lay.addWidget(self.previous, 1)
        row = QHBoxLayout()
        self.btn_retry = button(_("Retry"), on_task("retry"), row)
        self.btn_retry.setToolTip(_("Schedules the task again with the same settings"))
        self.btn_remove = button(_("Remove"), on_task("remove"), row)
        self.btn_clear = button(_("Clear"), on_list("clear"), row)
        self.btn_clear.setToolTip(_("Removes the previous tasks with their messages"))
        row.addStretch(1)
        lay.addLayout(row)

        self.shutdown = QCheckBox(_("Shut down when all tasks are done"))
        self.shutdown.setToolTip(_("Switches the laptop off after the last task has finished without errors"))
        self.shutdown.toggled.connect(
            lambda on: self.serial and not self._filling and self.shutdown_set.emit(self.serial, on)
        )
        lay.addWidget(self.shutdown)
        lay.addWidget(QLabel(_("Messages of the selected task")))
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        mono = QFont("Monospace")
        mono.setStyleHint(QFont.TypeWriter)
        self.log.setFont(mono)
        lay.addWidget(self.log, 1)
        self.serial = None
        self.tasks = []
        self.online = False
        self._filling = False
        self.selected_id = None
        for table in (self.active, self.scheduled, self.previous):
            table.itemSelectionChanged.connect(lambda t=table: self._selected(t))

    def current_id(self):
        return self.selected_id

    def current(self):
        return next((t for t in self.tasks if t["id"] == self.selected_id), None)

    def show_tasks(self, serial, tasks, shutdown=False, online=False, progress=None, waiting=False):
        """waiting: the scheduled tasks wait for "Run tasks"."""
        if serial != self.serial:
            self.selected_id = None
        self.serial = serial
        self.tasks = list(tasks or [])
        self.online = online
        active = [
            t for t in self.tasks if t["state"] in _tasks.ACTIVE or (t["state"] == "failed" and not t.get("reviewed"))
        ]
        scheduled = [t for t in self.tasks if t["state"] == "queued"]
        previous = [t for t in self.tasks if t not in active and t not in scheduled]
        open_ = [t for t in self.tasks if t["state"] in _tasks.OPEN]
        self._filling = True
        try:
            self.shutdown.setEnabled(bool(open_))
            self.shutdown.setChecked(bool(shutdown) and bool(open_))
            self.active.fill(active, "started", progress)
            self.scheduled.fill(scheduled, "created")
            self.previous.fill(list(reversed(previous)), "finished")
            ids = [t["id"] for t in self.tasks]
            if self.selected_id not in ids:
                # the active task, else the next one, else the last one
                pick = active or scheduled or previous[-1:]
                self.selected_id = pick[0]["id"] if pick else None
            for table in (self.active, self.scheduled, self.previous):
                if self.selected_id in table.ids():
                    table.selectRow(table.ids().index(self.selected_id))
                else:
                    table.clearSelection()
        finally:
            self._filling = False
        for title, table, items in (
            (self.active_title, self.active, active),
            (self.scheduled_title, self.scheduled, scheduled),
        ):
            title.setVisible(bool(items))
            table.setVisible(bool(items))
        self.previous_title.setVisible(bool(previous))
        self.previous.setVisible(bool(previous))
        self.btn_clear_scheduled.setVisible(bool(scheduled))
        self.btn_run.setVisible(bool(scheduled) and waiting)
        self.btn_run.setEnabled(online)
        self.btn_clear.setVisible(bool(previous))
        self._notice(active, scheduled, waiting)
        self._selected()

    def _notice(self, active, scheduled, waiting):
        t = active[0] if active else None
        text = ""
        if t is not None and t["state"] == "failed":
            text = _(
                '"{task}" failed. Check its messages below, then continue with the next tasks, retry it or remove it.',
                task=task_title(t),
            )
            if scheduled:
                text += " " + _("{n} scheduled task(s) wait.", n=len(scheduled))
        elif t is not None and t["state"] == "lost":
            text = _(
                'The connection was lost while "{task}" ran. When the laptop connects again, '
                "it says how the task went.",
                task=task_title(t),
            )
        elif t is not None and t["state"] == "paused":
            text = _(
                '"{task}" is paused. Resume goes on from where it stopped; the scheduled tasks wait.',
                task=task_title(t),
            )
        elif scheduled and waiting:
            text = _('The scheduled tasks wait for "Run tasks".')
        self.notice.setText(text)
        self.notice.setVisible(bool(text))

    def _selected(self, table=None):
        if not self._filling and table is not None:
            tid = table.selected_id()
            if tid is not None:
                self.selected_id = tid
                self._filling = True
                try:
                    for other in (self.active, self.scheduled, self.previous):
                        if other is not table:
                            other.clearSelection()
                finally:
                    self._filling = False
        t = self.current()
        text = (t or {}).get("log") or ""
        if self.log.toPlainText() != text:
            self.log.setPlainText(text)
            self.log.moveCursor(self.log.textCursor().MoveOperation.End)
        state = (t or {}).get("state")
        review = state == "failed" and not t.get("reviewed")
        # active section
        in_active = t is not None and (state in _tasks.ACTIVE or review)
        self.btn_pause.setVisible(in_active and state == "running")
        self.btn_pause.setEnabled(self.online and not t.get("request") if in_active else False)
        self.btn_resume.setVisible(in_active and state == "paused")
        self.btn_resume.setEnabled(self.online)
        self.btn_cancel.setVisible(in_active and state in _tasks.ACTIVE)
        self.btn_cancel.setEnabled(in_active and t.get("request") != "cancel" and (state != "running" or self.online))
        self.btn_proceed.setVisible(review)
        self.btn_retry_active.setVisible(review)
        self.btn_retry_active.setEnabled(self.online)
        # scheduled section
        queued = [x["id"] for x in self.tasks if x["state"] == "queued"]
        is_queued = state == "queued"
        self.btn_up.setVisible(bool(queued))
        self.btn_down.setVisible(bool(queued))
        self.btn_unschedule.setVisible(bool(queued))
        self.btn_up.setEnabled(is_queued and queued.index(t["id"]) > 0)
        self.btn_down.setEnabled(is_queued and queued.index(t["id"]) < len(queued) - 1)
        self.btn_unschedule.setEnabled(is_queued)
        # previous section
        ended = state in _tasks.ENDED and not review
        self.btn_retry.setText(_("Run again") if state == "done" else _("Retry"))
        self.btn_retry.setVisible(any(x["state"] in _tasks.ENDED for x in self.tasks))
        self.btn_retry.setEnabled(ended and self.online)
        self.btn_remove.setVisible(self.btn_retry.isVisible())
        self.btn_remove.setEnabled(ended)


# ---------------------------------------------------------------- dialogs


class ShredDialog(QDialog):
    """ssd: a laptop to wipe has an SSD (NVMe, SATA SSD or eMMC); only
    then the built-in erase is offered."""

    def __init__(self, parent, targets, ssd=False, queued=False):
        super().__init__(parent)
        self.setWindowTitle(_("Wipe drives"))
        lay = QVBoxLayout(self)
        txt = [_("All drives except the boot USB stick will be wiped on:")]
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


class Job(QObject):
    """Runs fn(progress, cancel) in a thread. progress(phase, fraction).
    The signals arrive in the GUI thread. A Python daemon thread, not a
    QThread: quitting while a download still runs must not abort the
    program ("QThread: Destroyed while thread is still running")."""

    progressed = Signal(str, float)
    finished_with = Signal(object, str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.cancelled = False
        self.exc = None  # the exception, if fn failed
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def wait(self, msecs=None):
        """Wait for the thread (msecs: at most this long); True when it ended."""
        if self.thread.ident is None:
            return True
        self.thread.join(None if msecs is None else msecs / 1000)
        return not self.thread.is_alive()

    def isRunning(self):
        return self.thread.is_alive()

    def run(self):
        try:
            result = self.fn(
                lambda phase, f: self.progressed.emit(phase, -1.0 if f is None else float(f)), lambda: self.cancelled
            )
            self.finished_with.emit(result, "")
        except flash.Cancelled:
            self.finished_with.emit(None, _("Cancelled."))
        except Exception as exc:
            self.exc = exc
            self.finished_with.emit(None, str(exc) or type(exc).__name__)


def labdoo_error_text(exc, error=""):
    """What went wrong loading from labdoo.org, in plain words."""
    log.warning("loading from labdoo.org failed: %s", error or exc)
    kind = getattr(exc, "kind", None)
    if kind == "offline":
        reason = _("No connection to labdoo.org. Check the internet connection and try again.")
    elif kind == "timeout":
        reason = _("labdoo.org did not answer in time. Try again later.")
    elif kind == "broken":
        reason = _("The connection to labdoo.org broke off. Try again.")
    elif kind == "http":
        reason = _("labdoo.org answered with error {code}. The site may be down; try again later.", code=exc.code)
    elif kind == "page":
        reason = _("labdoo.org sent a page this version cannot read. The site may have changed; please report it.")
    else:
        reason = error or str(exc)
    return _("Could not load the data from labdoo.org.") + "\n" + reason


class PickList(QWidget):
    """Table of dootronics (first column the Labdoo ID) to pick several
    from: Shift/Ctrl+click, select all or none, all newer or older than
    the current one. Rows carry a dict with at least "id"."""

    changed = Signal()

    def __init__(self, cols, widths=(), parent=None):
        super().__init__(parent)
        self.cols = cols
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(cols))
        self.table.setHorizontalHeaderLabels([_(c) for c in cols])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        self.table.setContextMenuPolicy(Qt.ActionsContextMenu)
        h = self.table.horizontalHeader()
        h.setStretchLastSection(True)
        for col, width in enumerate(widths):
            h.resizeSection(col, width)
        self.table.itemSelectionChanged.connect(self.changed)
        self.table.currentCellChanged.connect(lambda *a: self.update_buttons(self._enabled))
        lay.addWidget(self.table, 1)

        sel = QHBoxLayout()
        self.btn_all = QPushButton(_("Select all"))
        self.btn_none = QPushButton(_("Select none"))
        self.btn_newer = QPushButton(_("All newer than this"))
        self.btn_older = QPushButton(_("All older than this"))
        self.btn_newer.setToolTip(_("Selects this dootronic and all with a higher Labdoo ID"))
        self.btn_older.setToolTip(_("Selects this dootronic and all with a lower Labdoo ID"))
        self.buttons = (self.btn_all, self.btn_none, self.btn_newer, self.btn_older)
        for b, fn in zip(
            self.buttons,
            (
                self.table.selectAll,
                self.table.clearSelection,
                lambda: self.select_from(newer=True),
                lambda: self.select_from(newer=False),
            ),
        ):
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            sel.addWidget(b)
            act = QAction(b.text(), self.table)
            act.triggered.connect(fn)
            self.table.addAction(act)
        sel.addStretch(1)
        tip = QLabel(_("Shift+click selects a range, Ctrl+click adds single ones."))
        tip.setStyleSheet("color: #666;")
        sel.addWidget(tip)
        lay.addLayout(sel)
        self._enabled = True
        self.update_buttons()

    def set_rows(self, rows):
        """rows: (entry, values after the ID, grey tooltip or None), shown
        newest (highest ID) first."""
        self.table.setSortingEnabled(False)
        self.table.clearContents()
        self.table.setRowCount(len(rows))
        status_col = list(self.cols).index("Labdoo status") if "Labdoo status" in self.cols else -1
        for r, (e, values, grey) in enumerate(rows):
            for c, v in enumerate((labdoo.short_id(e["id"]),) + tuple(values)):
                item = QTableWidgetItem(v)
                if c == 0:
                    item.setData(Qt.UserRole, e)
                    item.setData(Qt.DisplayRole, int(e["id"]))
                if c == status_col and v:
                    item.setToolTip(present.labdoo_status_text(v))
                if grey:
                    item.setForeground(QBrush(GREY))
                    item.setToolTip(grey)
                self.table.setItem(r, c, item)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.DescendingOrder)
        if rows:
            self.table.setCurrentCell(0, 0, QItemSelectionModel.NoUpdate)
        self.update_buttons(self._enabled)

    def selected_rows(self):
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    def entry_at(self, row):
        item = self.table.item(row, 0)
        return item.data(Qt.UserRole) if item else None

    def selected_entries(self):
        return [self.entry_at(r) for r in self.selected_rows()]

    def select_from(self, newer):
        """Select the current dootronic and all newer (higher ID) or older ones."""
        cur = self.entry_at(self.table.currentRow())
        if not cur:
            return
        sel = QItemSelection()
        for r in range(self.table.rowCount()):
            e = self.entry_at(r)
            if e and (int(e["id"]) >= int(cur["id"]) if newer else int(e["id"]) <= int(cur["id"])):
                sel.select(self.table.model().index(r, 0), self.table.model().index(r, len(self.cols) - 1))
        self.table.selectionModel().select(sel, QItemSelectionModel.ClearAndSelect)

    def update_buttons(self, enabled=True):
        self._enabled = enabled
        has_rows = self.table.rowCount() > 0
        current = self.table.currentRow() >= 0
        for b in (self.btn_all, self.btn_none):
            b.setEnabled(has_rows and enabled)
        for b in (self.btn_newer, self.btn_older):
            b.setEnabled(has_rows and current and enabled)
        for a, b in zip(self.table.actions(), self.buttons):
            a.setEnabled(b.isEnabled())


class LabdooImportDialog(QDialog):
    """Import dootronics from labdoo.org: a list of Labdoo IDs, or all
    dootronics of one user, picked from a list. After exec(), entries holds
    the dootronics to import and missing the IDs that were not found."""

    COLS = ("Labdoo ID", "Labdoo status", "Model", "Serial", "Created")

    def __init__(self, parent, cfg, db):
        super().__init__(parent)
        self.cfg = cfg
        self.db = db
        self.job = None
        self.user_entries = []
        self.entries, self.missing = [], []
        self.setWindowTitle(_("Import from Labdoo"))
        self.resize(820, 560)
        lay = QVBoxLayout(self)

        self.tabs = QTabWidget()
        # ---- by Labdoo IDs
        ids = QWidget()
        il = QVBoxLayout(ids)
        il.addWidget(
            QLabel(_("One or more Labdoo IDs, separated by spaces, commas or new lines. Leading zeros are optional."))
        )
        self.ids = QPlainTextEdit()
        self.ids.setPlaceholderText("67212, 67213\n000067220")
        self.ids.textChanged.connect(self._update_buttons)
        il.addWidget(self.ids, 1)
        self.tabs.addTab(ids, _("Labdoo IDs"))

        # ---- all of a user
        user = QWidget()
        ul = QVBoxLayout(user)
        row = QHBoxLayout()
        row.addWidget(QLabel(_("User ID:")))
        self.user = QLineEdit(getattr(cfg, "labdoo_user", "") or "")
        self.user.setValidator(QRegularExpressionValidator(QRegularExpression(r"\d{0,10}")))
        self.user.setFixedWidth(self.user.fontMetrics().horizontalAdvance("0" * 14))
        self.user.returnPressed.connect(self.load_user)
        self.btn_load = QPushButton(_("Load"))
        self.btn_load.setAutoDefault(False)
        self.btn_load.clicked.connect(self.load_user)
        row.addWidget(self.user)
        row.addWidget(self.btn_load)
        hint = QLabel(_("The number in the link to the user's profile, e.g. 0001 in platform.labdoo.org/user/0001."))
        hint.setStyleSheet("color: #666;")
        hint.setWordWrap(True)
        row.addWidget(hint, 1)
        ul.addLayout(row)

        self.pick = PickList(self.COLS, (90, 110, 260, 170))
        self.pick.changed.connect(self._update_buttons)
        self.table = self.pick.table
        self.btn_all, self.btn_none = self.pick.btn_all, self.pick.btn_none
        self.btn_newer, self.btn_older = self.pick.btn_newer, self.pick.btn_older
        ul.addWidget(self.pick, 1)
        self.tabs.addTab(user, _("All of a user"))
        self.tabs.currentChanged.connect(self._update_buttons)
        lay.addWidget(self.tabs, 1)

        self.status = QLabel()
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_import = QPushButton(_("Import"))
        self.btn_import.setAutoDefault(False)
        self.btn_import.clicked.connect(self.do_import)
        self.btn_cancel = QPushButton(_("Cancel"))
        self.btn_cancel.setAutoDefault(False)
        self.btn_cancel.clicked.connect(self.reject)
        bottom.addWidget(self.btn_import)
        bottom.addWidget(self.btn_cancel)
        lay.addLayout(bottom)
        if self.user.text():
            self.tabs.setCurrentIndex(1)
        self._update_buttons()

    # -- helpers

    def _known(self):
        """Serials and Labdoo IDs already in the server's list."""
        devs = self.db.all()
        return [d["serial"] for d in devs], {d.get("labdoo_id") for d in devs if d.get("labdoo_id")}

    def _selected_rows(self):
        return self.pick.selected_rows()

    def _entry_at(self, row):
        return self.pick.entry_at(row)

    def _update_buttons(self):
        busy = self.job is not None
        if self.tabs.currentIndex() == 0:
            n = len(re.findall(r"[^\s,;]+", self.ids.toPlainText()))
            enabled = n > 0
            self.btn_import.setText(_("Import"))
        else:
            n = len(self._selected_rows())
            enabled = n > 0
            self.btn_import.setText(_("Import {n}", n=n) if n else _("Import"))
        self.btn_import.setEnabled(enabled and not busy)
        self.pick.update_buttons(not busy)
        self.btn_load.setEnabled(not busy)

    def _run(self, fn, done, text):
        self.job = Job(fn)
        self.job.finished_with.connect(lambda r, e: self._job_done(done, r, e))
        self.status.setStyleSheet("")
        self.status.setText(text)
        QGuiApplication.setOverrideCursor(Qt.BusyCursor)
        self._update_buttons()
        self.job.start()

    def _job_done(self, done, result, error):
        self.job.wait()
        exc, self.job = self.job.exc, None
        QGuiApplication.restoreOverrideCursor()
        self.status.setText("")
        self._update_buttons()
        done(result, labdoo_error_text(exc, error) if error else "")

    def _error(self, text):
        self.status.setStyleSheet("color: #c62828;")
        self.status.setText(text)

    def reject(self):
        if self.job is None:
            super().reject()

    def closeEvent(self, event):
        if self.job is not None:
            event.ignore()
            return
        super().closeEvent(event)

    # -- user list

    def load_user(self):
        uid = self.user.text().strip()
        if not uid or self.job is not None:
            return
        self._run(
            lambda progress, cancel: labdoo.fetch_user(uid),
            lambda r, e: self._user_loaded(uid, r, e),
            _("Loading the dootronics of user {id} from labdoo.org …", id=uid),
        )

    def _user_loaded(self, uid, entries, error):
        if error:
            self._error(error)
            return
        if uid != getattr(self.cfg, "labdoo_user", ""):
            try:
                server_config.set_value(self.cfg.path, "labdoo_user", uid)
                self.cfg.labdoo_user = uid
            except OSError:
                pass
        self.user_entries = entries
        serials, ids = self._known()
        rows = []
        for e in entries:
            known = e["id"] in ids or any(labdoo.same_serial(s, e.get("serial") or "") for s in serials)
            values = (e.get("status") or "", e.get("model") or "", e.get("serial") or "", e.get("created") or "")
            rows.append(
                (e, values, _("Already in the list; importing updates its Labdoo ID and status") if known else None)
            )
        self.pick.set_rows(rows)
        if entries:
            self.status.setStyleSheet("")
            self.status.setText(_("{n} dootronics of user {id}. Select the ones to import.", n=len(entries), id=uid))
        else:
            self._error(_("No dootronics found for user {id}.", id=uid))
        self._update_buttons()

    def select_from(self, newer):
        self.pick.select_from(newer)

    # -- import

    def do_import(self):
        if self.tabs.currentIndex() == 1:
            self.entries = [self._entry_at(r) for r in self._selected_rows()]
            self.missing = []
            if self.entries:
                self.accept()
            return
        try:
            ids = labdoo.parse_ids(self.ids.toPlainText())
        except ValueError as exc:
            self._error(_("Not a Labdoo ID: {value}", value=str(exc)))
            return
        if not ids:
            return

        def work(progress, cancel):
            found, missing = [], []
            for i, lid in enumerate(ids):
                if cancel():
                    break
                progress(lid, i / len(ids))
                e = labdoo.fetch_entry(lid)
                (found.append(e) if e else missing.append(lid))
            return found, missing

        self._run(work, self._ids_loaded, _("Loading {n} dootronic(s) from labdoo.org …", n=len(ids)))

    def _ids_loaded(self, result, error):
        if error:
            self._error(error)
            return
        self.entries, self.missing = result
        self.accept()


class DevicePickDialog(QDialog):
    """Choose laptops from the list, then one of several buttons
    (Export as CSV / as JSON). After exec(): serials and choice."""

    def __init__(self, parent, db, title, text, buttons, preselect=()):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 560)
        self.serials = []
        self.choice = None
        lay = QVBoxLayout(self)
        info = QLabel(text)
        info.setWordWrap(True)
        lay.addWidget(info)
        devs = db.all()
        self.table = QTableWidget(len(devs), 4)
        self.table.setHorizontalHeaderLabels([_("Model"), _("Serial"), _("Labdoo ID"), _("Date added")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.MultiSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        h = self.table.horizontalHeader()
        h.setStretchLastSection(True)
        for col, width in enumerate((260, 170, 100)):
            h.resizeSection(col, width)
        pre = set(preselect)
        for r, d in enumerate(devs):
            values = (
                present.model(d),
                d["serial"],
                labdoo.short_id(d["labdoo_id"]) if d.get("labdoo_id") else "",
                present.fmt_time(d.get("first_seen")) or "",
            )
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setData(Qt.UserRole, d["serial"])
                self.table.setItem(r, c, item)
            if d["serial"] in pre:
                self.table.selectRow(r)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        lay.addWidget(self.table, 1)
        sel = QHBoxLayout()
        for text_, fn in ((_("Select all"), self.table.selectAll), (_("Select none"), self.table.clearSelection)):
            b = QPushButton(text_)
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            sel.addWidget(b)
        sel.addStretch(1)
        self.count = QLabel()
        sel.addWidget(self.count)
        lay.addLayout(sel)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.choice_buttons = []
        for label, key in buttons:
            b = QPushButton(label)
            b.clicked.connect(lambda _c=False, k=key: self._choose(k))
            bottom.addWidget(b)
            self.choice_buttons.append(b)
        cancel = QPushButton(_("Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        bottom.addWidget(cancel)
        lay.addLayout(bottom)
        self._update_buttons()

    def selected(self):
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.table.item(r, 0).data(Qt.UserRole) for r in rows]

    def _update_buttons(self):
        n = len(self.selected())
        self.count.setText(_("{n} of {total} selected", n=n, total=self.table.rowCount()))
        for b in self.choice_buttons:
            b.setEnabled(n > 0)

    def _choose(self, key):
        self.serials = self.selected()
        if self.serials:
            self.choice = key
            self.accept()


class PrintLabelsDialog(QDialog):
    """Pick laptops with a Labdoo ID whose labels to print. After exec(),
    ids holds the chosen Labdoo IDs and choice "pdf" or "print"."""

    COLS = ("Labdoo ID", "Labdoo status", "Model", "Serial", "Date added")

    def __init__(self, parent, db, preselect=()):
        super().__init__(parent)
        self.ids = []
        self.choice = None
        self.setWindowTitle(_("Print labels"))
        self.resize(820, 560)
        lay = QVBoxLayout(self)
        devs = db.all()
        tagged = [d for d in devs if d.get("labdoo_id")]
        text = _("Select the laptops whose labels you want to print.")
        if len(tagged) < len(devs):
            text += " " + _("{n} laptop(s) without Labdoo ID are not listed.", n=len(devs) - len(tagged))
        info = QLabel(text)
        info.setWordWrap(True)
        lay.addWidget(info)
        self.pick = PickList(self.COLS, (90, 110, 260, 170))
        self.pick.set_rows(
            [
                (
                    {"id": d["labdoo_id"], "serial": d["serial"]},
                    (
                        d.get("labdoo_status") or "",
                        present.model(d),
                        d["serial"],
                        present.fmt_time(d.get("first_seen")) or "",
                    ),
                    None,
                )
                for d in tagged
            ]
        )
        pre = set(preselect)
        sel = QItemSelection()
        for r in range(self.pick.table.rowCount()):
            e = self.pick.entry_at(r)
            if e and e["serial"] in pre:
                sel.select(self.pick.table.model().index(r, 0), self.pick.table.model().index(r, len(self.COLS) - 1))
        self.pick.table.selectionModel().select(sel, QItemSelectionModel.ClearAndSelect)
        self.pick.changed.connect(self._update_buttons)
        lay.addWidget(self.pick, 1)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        self.btn_pdf = QPushButton(_("Save as PDF…"))
        self.btn_pdf.clicked.connect(lambda: self._choose("pdf"))
        self.btn_print = QPushButton(_("Print…"))
        self.btn_print.setDefault(True)
        self.btn_print.clicked.connect(lambda: self._choose("print"))
        cancel = QPushButton(_("Cancel"))
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.btn_pdf)
        bottom.addWidget(self.btn_print)
        bottom.addWidget(cancel)
        lay.addLayout(bottom)
        self._update_buttons()

    def _update_buttons(self):
        n = len(self.pick.selected_rows())
        for b in (self.btn_pdf, self.btn_print):
            b.setEnabled(n > 0)

    def _choose(self, choice):
        self.ids = [e["id"] for e in self.pick.selected_entries()]
        if self.ids:
            self.choice = choice
            self.accept()


def label_document(labels, logo):
    """QTextDocument with the label sheet (labels.sheet_html), laid out at
    the width of the tables on labdoo.org."""
    from PySide6.QtGui import QImage, QTextDocument

    doc = QTextDocument()
    doc.setDocumentMargin(0)
    for name, data in label_resources(labels, logo).items():
        doc.addResource(QTextDocument.ImageResource, QUrl(name), QImage.fromData(data))
    doc.setHtml(labelsheet.sheet_html(labels, logo=bool(logo)))
    doc.setTextWidth(labelsheet.PAGE_WIDTH)
    return doc


def bring_to_front(win):
    """Show the window in front of the others. On Windows a window of a
    process the user did not click directly (the one-file exe starts the
    program as a second process) opens behind the window in front, e.g.
    Explorer; attaching to that window's input thread lets us take over."""
    if win.isMinimized():
        win.showNormal()
    win.raise_()
    win.activateWindow()
    if sys.platform != "win32":
        return
    try:
        import ctypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        hwnd = int(win.winId())
        front = user32.GetForegroundWindow()
        if not front or front == hwnd:
            return
        front_thread = user32.GetWindowThreadProcessId(front, None)
        me = kernel32.GetCurrentThreadId()
        attached = front_thread != me and user32.AttachThreadInput(front_thread, me, True)
        try:
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
        finally:
            if attached:
                user32.AttachThreadInput(front_thread, me, False)
    except Exception:  # only a convenience
        log.debug("could not bring the window to the front", exc_info=True)


def print_label_document(doc, printer):
    """Print as a browser does: the page's 780 px at 96 dpi, made smaller
    to fit the paper (never larger), pages without headers or numbers."""
    from PySide6.QtCore import QRectF, QSizeF
    from PySide6.QtGui import QPainter
    from PySide6.QtPrintSupport import QPrinter

    rect = printer.pageRect(QPrinter.DevicePixel)
    scale = min(rect.width() / labelsheet.PAGE_WIDTH, printer.resolution() / 96.0)
    page_h = rect.height() / scale
    doc.setPageSize(QSizeF(labelsheet.PAGE_WIDTH, page_h))
    painter = QPainter()
    if not painter.begin(printer):  # e.g. the PDF cannot be written there
        return False
    try:
        painter.scale(scale, scale)
        for i in range(doc.pageCount()):
            if i:
                printer.newPage()
            painter.save()
            painter.translate(0, -i * page_h)
            doc.drawContents(painter, QRectF(0, i * page_h, labelsheet.PAGE_WIDTH, page_h))
            painter.restore()
    finally:
        painter.end()
    return True


def label_resources(labels, logo):
    return labelsheet.resources(labels, logo)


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
        self._get_extension = get_extension
        usb = QPushButton(_("Prepare USB Boot Device…"))
        usb.clicked.connect(self._usb)
        step(
            1,
            _("Flash and configure a USB stick with Labtix"),
            _(
                "Plug a USB stick into this computer and click the button. Labtix (the system the laptops start from) "
                "and your Wi-Fi name and password are written to it. Everything on the stick is erased. "
                "One stick is enough for any number of laptops."
            ),
            usb,
        )
        step(
            2,
            _("Collect laptop information and shred the data"),
            _(
                "Start a laptop from the stick: switch it on and press the boot menu key (often F12, F9 or Esc). "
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


# ---------------------------------------------------------------- main window


class TasksMonitor(QDialog):
    """File → Tasks Monitor: the laptops with open tasks, or with tasks in
    this session of the server. A click opens the laptop's Tasks tab."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle(_("Tasks Monitor"))
        self.setModal(False)
        self.resize(720, 360)
        lay = QVBoxLayout(self)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([_("Laptop"), _("Active task"), _("Scheduled")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.verticalHeader().hide()
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.itemClicked.connect(lambda it: self.main.open_tasks(it.data(Qt.UserRole)))
        self.table.itemSelectionChanged.connect(self._buttons)
        lay.addWidget(self.table)
        self.empty = QLabel(_("No tasks in this session."))
        self.empty.setStyleSheet("color: palette(dark);")
        lay.addWidget(self.empty)
        row = QHBoxLayout()

        def button(text, slot):
            b = QPushButton(text)
            b.clicked.connect(slot)
            row.addWidget(b)
            return b

        self.btn_pause = button(_("Pause"), lambda: self._halt("pause"))
        self.btn_resume = button(_("Resume"), lambda: self._halt("resume"))
        self.btn_cancel = button(_("Cancel task"), lambda: self._halt("cancel"))
        self.btn_clear = button(_("Clear scheduled"), lambda: self._list("clear_scheduled"))
        self.btn_run = button(_("Run tasks"), lambda: self._list("run_tasks"))
        row.addStretch(1)
        self.btn_cancel_all = button(_("Cancel all tasks"), self.cancel_all)
        self.btn_cancel_all.setStyleSheet(
            "QPushButton { color: #c62828; } QPushButton:disabled { color: palette(mid); }"
        )
        lay.addLayout(row)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.button(QDialogButtonBox.Close).setText(_("Close"))
        close.rejected.connect(self.close)
        lay.addWidget(close)
        self.rows = []
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(300)
        self._timer.timeout.connect(self.refresh)

    def schedule_refresh(self):
        if self.isVisible():
            self._timer.start()

    def refresh(self):
        tasks = self.main.tasks
        selected = self.selected_serial()
        self.rows = tasks.monitor()
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            serial = r["serial"]
            t = r["current"]
            online = self.main.backend.is_online(serial)
            if t is not None:
                progress = self.main.backend.progress.get(serial) if online else None
                active = f"{task_title(t)}: {task_state_text(t, progress)}"
                color = TASK_COLOR.get(t["state"], GREY)
            elif r["queued"]:
                active = _('Waiting for "Run tasks"') if tasks.waiting_for_run(serial) else _("Waiting")
                color = GREY
            else:
                last = r["last"]
                active = _(
                    "All tasks ended - last: {task}: {state}", task=task_title(last), state=task_state_text(last)
                )
                color = GREY
            items = [
                QTableWidgetItem(self.main.laptop_label(serial) + ("" if online else " - " + _("offline"))),
                QTableWidgetItem(active),
                QTableWidgetItem(_("+{n} more tasks scheduled", n=r["queued"]) if r["queued"] else ""),
            ]
            items[1].setForeground(QBrush(color))
            items[1].setToolTip(active)
            for c, it in enumerate(items):
                it.setData(Qt.UserRole, serial)
                self.table.setItem(i, c, it)
        serials = [r["serial"] for r in self.rows]
        if selected in serials:
            self.table.selectRow(serials.index(selected))
        self.empty.setVisible(not self.rows)
        self._buttons()

    def selected_serial(self):
        rows = self.table.selectionModel().selectedRows()
        return self.table.item(rows[0].row(), 0).data(Qt.UserRole) if rows else None

    def _buttons(self):
        serial = self.selected_serial()
        tasks = self.main.tasks
        if serial is None:
            for b in (self.btn_pause, self.btn_resume, self.btn_cancel, self.btn_clear, self.btn_run):
                b.setEnabled(False)
        else:
            pausable, resumable, cancellable = self.main._halt_targets([serial])
            self.btn_pause.setEnabled(bool(pausable))
            self.btn_resume.setEnabled(bool(resumable))
            self.btn_cancel.setEnabled(bool(cancellable))
            self.btn_clear.setEnabled(bool(tasks.queued(serial)))
            self.btn_run.setEnabled(tasks.waiting_for_run(serial) and self.main.backend.is_online(serial))
        self.btn_run.setVisible(not tasks.autostart())
        self.btn_cancel_all.setEnabled(any(r["open"] for r in self.rows))

    def _halt(self, how):
        serial = self.selected_serial()
        if serial:
            self.main.halt_tasks([serial], how)
            self.refresh()

    def _list(self, name):
        serial = self.selected_serial()
        if serial:
            self.main.task_list_action(name, serial)
            self.refresh()

    def cancel_all(self):
        serials = [r["serial"] for r in self.rows if r["open"]]
        if not serials:
            return
        box = QMessageBox(
            QMessageBox.Warning,
            _("Cancel all tasks"),
            _("Cancel all tasks of {n} laptop(s)? Running wipes leave the drives partly wiped.", n=len(serials)),
            QMessageBox.Yes | QMessageBox.No,
            self,
        )
        box.button(QMessageBox.Yes).setText(_("Cancel all tasks"))
        box.button(QMessageBox.No).setText(_("Keep them"))
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        self.main.tasks.cancel_all(serials)
        self.refresh()
        self.main._update_buttons()


class MainWindow(QMainWindow):
    def __init__(self, cfg, db, backend, bridge, usb_state=None, store=None):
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
        state = load_usb_state(usb_state) if usb_state else None
        if state is not None:
            QTimer.singleShot(300, lambda: self.generate_client_config(state=state))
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
            self.generate_client_config(first_start=True)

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
        a = QAction(_("Prepare USB Boot Device…"), self)
        a.setShortcut(QKeySequence("Ctrl+G"))
        a.triggered.connect(self.generate_client_config)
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
        if version_tuple(tag) <= version_tuple(__version__):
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
        dlg = IntroDialog(
            self, lambda: self.generate_client_config(first_start=self.cfg.token_generated), self.get_extension
        )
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
        from PySide6.QtGui import QPageLayout, QPageSize
        from PySide6.QtCore import QMarginsF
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
        except Exception:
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
        self.marker_filter.setCurrentIndex(i if i >= 0 else 0)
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

    def generate_client_config(self, first_start=False, state=None):
        dlg = UsbDialog(self, self.cfg, first_start, state)
        dlg.exec()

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
