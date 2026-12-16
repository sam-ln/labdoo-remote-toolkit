"""Task lists of a laptop (Tasks tab) and of all laptops (Tasks Monitor)."""

import time

from PySide6.QtCore import (
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QFont,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..common import jobs as J
from . import tasks as _tasks
from .i18n import _
from .widgets import BLUE, GREEN, GREY, ORANGE, RED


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
