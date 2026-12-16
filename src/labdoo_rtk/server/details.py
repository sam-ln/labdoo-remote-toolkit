"""Detail panel on the right of the main window."""

import json

from PySide6.QtCore import (
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QDesktopServices,
    QFont,
    QGuiApplication,
    QPainter,
)
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStyle,
    QStyleOption,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..common import fmt
from . import labdoo, present
from .i18n import _
from .markers import MarkerField
from .taskview import TasksTab, describe_shred
from .widgets import STATE_COLOR, STATE_MARK, YELLOW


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
