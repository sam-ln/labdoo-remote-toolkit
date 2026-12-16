"""The user's own markers per laptop: dots, chips field and the dialogs to manage them."""

from PySide6.QtCore import (
    QEvent,
    QRectF,
    QStringListModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QIcon,
    QPainter,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QCompleter,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .i18n import _
from .widgets import FlowLayout, hidpi_pixmap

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


def marker_icon(color, size=12):
    pm = hidpi_pixmap(size)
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
