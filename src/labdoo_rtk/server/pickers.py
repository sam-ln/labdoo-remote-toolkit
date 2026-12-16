"""Choose laptops from a list with checkboxes."""

from PySide6.QtCore import (
    QItemSelection,
    QItemSelectionModel,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QAction,
    QBrush,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import labdoo, present
from .i18n import _
from .widgets import GREY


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
