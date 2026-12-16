"""Dialogs that talk to labdoo.org: import dootronics and print labels."""

import logging
import re

from PySide6.QtCore import (
    QItemSelection,
    QItemSelectionModel,
    QRegularExpression,
    Qt,
    QUrl,
)
from PySide6.QtGui import (
    QGuiApplication,
    QRegularExpressionValidator,
)
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import config as server_config
from . import labdoo, present
from . import labels as labelsheet
from .i18n import _
from .pickers import PickList
from .widgets import Job

log = logging.getLogger(__name__)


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
