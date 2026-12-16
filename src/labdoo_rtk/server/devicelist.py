"""The laptop list: columns, model, filter and the Wiped column."""

import time

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QRectF,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
)
from PySide6.QtWidgets import (
    QStyledItemDelegate,
)

from . import present
from .i18n import _
from .widgets import GREEN, GREY, ORANGE, RED, STATE_COLOR, dot_icon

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
