"""Educational content: the content manager and the install dialog."""

import logging
import os
import shutil
import threading

from PySide6.QtCore import QObject, QRegularExpression, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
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
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..common import content as layout
from ..common import fmt
from ..common import version as versions
from . import config as server_config
from . import content, estimate
from .i18n import _

log = logging.getLogger(__name__)

STATE_TEXT = {
    "missing": "not downloaded",
    "partial": "incomplete",
    "update": "update available",
    "complete": "downloaded",
    "manual": "added manually",
    "downloading": "downloading",
    "queued": "waiting to download",
}
RAM_RESERVE = 256 * 1024 * 1024  # as the client keeps free next to a fragment
MIN_FRAGMENT_MB = 64
HOSTNAME_RE = r"[A-Za-z0-9][A-Za-z0-9-]{0,62}"
NEW_IMAGE_CLIENT = "0.18.1"  # first client with MBR, raw (dd) partitions and swap


def needs_new_client(image):
    """True when an image plan uses what clients before 0.18.1 cannot install."""
    if not image:
        return False
    return (
        (image.get("boot") or {}).get("table") == "dos"
        or any(p.get("fs") == "dd" for p in image.get("parts") or [])
        or any(n.startswith("swappt-") for n in image.get("meta") or [])
    )


def job_text(job, pending=0):
    """One line about a running content job."""
    if job is None:
        return ""
    bits = [job.title]
    if job.item and job.item not in job.title:
        bits.append(job.item)
    if job.total > 1:
        bits.append(f"{job.done * 100 / job.total:.0f} %")
    rate = job.rate()
    if rate:
        bits.append(f"{rate / 1e6:.1f} MB/s")
    left = fmt.fmt_duration(job.eta())
    if left:
        bits.append(_("{t} left", t=left))
    if pending:
        bits.append(_("{n} more waiting", n=pending))
    return " - ".join(bits)


def default_hostname(labdoo_id):
    """As Labdoo names its laptops: labdoo- and the 9-digit ID (labdoo-000067212)."""
    digits = "".join(c for c in (labdoo_id or "") if c.isdigit())
    return f"labdoo-{digits.zfill(9)}" if digits else "labdoo-000xxxxx"


# ---------------------------------------------------------------- content manager


class ContentManagerDialog(QDialog):
    """Download, update, delete and copy the Labdoo images and language
    packages. Jobs run in the background, also with the window closed."""

    def __init__(self, parent, store, cfg):
        super().__init__(parent)
        self.store = store
        self.cfg = cfg
        self.setWindowTitle(_("Educational Content Manager"))
        self.resize(900, 620)
        lay = QVBoxLayout(self)
        intro = QLabel(
            _(
                "Operating system images and language packages from the Labdoo FTP server (ftp.labdoo.org). "
                "Downloads go on in the background when you close this window."
            )
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)

        loc = QHBoxLayout()
        loc.addWidget(QLabel(_("Location:")))
        self.location = QLabel()
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        loc.addWidget(self.location, 1)
        b = QPushButton(_("Change…"))
        b.clicked.connect(self.change_location)
        loc.addWidget(b)
        b = QPushButton(_("Open folder"))
        b.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.store.root)))
        loc.addWidget(b)
        lay.addLayout(loc)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels([_("Name"), _("Languages"), _("Size"), _("Status")])
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setRootIsDecorated(False)
        h = self.tree.header()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        for c in (1, 2, 3):
            h.setSectionResizeMode(c, QHeaderView.ResizeToContents)
        self.tree.itemSelectionChanged.connect(self._selection)
        lay.addWidget(self.tree, 1)

        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.description.setMinimumHeight(60)
        self.description.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        lay.addWidget(self.description)

        jobs = QHBoxLayout()
        self.job_label = QLabel()
        self.job_label.setWordWrap(True)
        jobs.addWidget(self.job_label, 1)
        self.job_bar = QProgressBar()
        self.job_bar.setRange(0, 1000)
        self.job_bar.setMaximumWidth(220)
        jobs.addWidget(self.job_bar)
        self.btn_stop = QPushButton(_("Stop"))
        self.btn_stop.clicked.connect(self.store.jobs.cancel)
        jobs.addWidget(self.btn_stop)
        lay.addLayout(jobs)

        row = QHBoxLayout()
        self.btn_download = QPushButton(_("Download"))
        self.btn_download.clicked.connect(self.download)
        self.btn_delete = QPushButton(_("Delete"))
        self.btn_delete.clicked.connect(self.delete)
        self.btn_check = QPushButton(_("Check for updates"))
        self.btn_check.clicked.connect(self.store.check_updates)
        self.btn_update = QPushButton(_("Update all"))
        self.btn_update.clicked.connect(self.store.update_all)
        self.btn_write = QPushButton(_("Write to drive…"))
        self.btn_write.setToolTip(_("Copies the selected content to a drive in the layout of Labdoo's install disk"))
        self.btn_write.clicked.connect(self.write_to_drive)
        for w in (self.btn_download, self.btn_delete, self.btn_check, self.btn_update, self.btn_write):
            row.addWidget(w)
        row.addStretch(1)
        close = QPushButton(_("Close"))
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)

        self._busy = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.timer.start(500)
        self.refresh()
        self._poll()
        if self.store.catalog is None and not self.store.jobs.busy():
            self.store.check_updates()  # the list of the FTP server, once

    # -- rows

    def rows(self):
        images, lists = self.store.overview()
        return images, lists

    def refresh(self):
        selected = {(r["kind"], r["name"]) for r in self.selected()}
        if self.store.missing():
            self.location.setText(self.store.root + "  " + _("(not found - is the drive connected?)"))
        else:
            self.location.setText(self.store.root + self._free_text())
        self.tree.clear()
        images, lists = self.rows()
        for title, rows in ((_("Operating system images"), images), (_("Language packages"), lists)):
            head = QTreeWidgetItem([title])
            f = head.font(0)
            f.setBold(True)
            head.setFont(0, f)
            head.setFlags(Qt.ItemIsEnabled)
            self.tree.addTopLevelItem(head)
            for r in rows:
                it = QTreeWidgetItem(
                    [
                        "  " + r["name"],
                        r.get("languages") or "",
                        fmt.fmt_bytes(r["size"]) if r["size"] else "",
                        _(STATE_TEXT.get(r["state"], r["state"])),
                    ]
                )
                it.setData(0, Qt.UserRole, r)
                it.setToolTip(0, r.get("description") or "")
                if r["state"] == "update":
                    it.setForeground(3, Qt.darkYellow)
                elif r["state"] == "complete":
                    it.setForeground(3, Qt.darkGreen)
                elif r["state"] in ("downloading", "queued"):
                    it.setForeground(3, Qt.darkBlue)
                elif r["state"] == "manual":
                    it.setForeground(3, Qt.darkRed if r.get("problem") else Qt.darkCyan)
                self.tree.addTopLevelItem(it)
                if (r["kind"], r["name"]) in selected:
                    it.setSelected(True)
            if not rows:
                empty = QTreeWidgetItem(["  " + (_("Loading the list…") if self.store.jobs.busy() else _("None yet"))])
                empty.setFlags(Qt.NoItemFlags)
                self.tree.addTopLevelItem(empty)
        self.btn_update.setEnabled(any(r["state"] == "update" for r in images + lists))
        self._selection()

    def _free_text(self):
        try:
            free = shutil.disk_usage(self.store._existing_parent(self.store.root)).free
        except OSError:
            return ""
        return "  " + _("({free} free)", free=fmt.fmt_bytes(free))

    def selected(self):
        return [it.data(0, Qt.UserRole) for it in self.tree.selectedItems() if it.data(0, Qt.UserRole)]

    def _selection(self):
        rows = self.selected()
        self.btn_download.setEnabled(
            any(r["state"] in ("missing", "partial", "update") and r.get("remote") for r in rows)
        )
        self.btn_delete.setEnabled(any(r["state"] not in ("missing", "downloading", "queued") for r in rows))
        self.btn_write.setEnabled(
            any(r["state"] in ("complete", "update") or r["state"] == "manual" and not r.get("problem") for r in rows)
        )
        texts = []
        for r in rows[:3]:
            t = f"<b>{r['name']}</b><br>" + (r.get("description") or "").replace("\n", "<br>")
            if r.get("min_gb"):
                t += "<br>" + _("Needs a disk of at least {n} GB.", n=r["min_gb"])
            if r.get("missing"):
                t += "<br>" + _("Not on the server: {files}", files=", ".join(r["missing"]))
            texts.append(t)
        self.description.setText(
            "<br><br>".join(texts) or _("Select an image or language package to see what it holds.")
        )

    def _poll(self):
        job = self.store.jobs.current
        busy = self.store.jobs.busy()
        pending = len(self.store.jobs.pending())
        self.job_label.setText(job_text(job, pending) if job else (_("Waiting…") if busy else ""))
        self.job_bar.setVisible(bool(job))
        self.btn_stop.setVisible(busy)
        if job:
            if job.total > 1:
                self.job_bar.setRange(0, 1000)
                self.job_bar.setValue(int(job.done * 1000 / job.total))
            else:
                self.job_bar.setRange(0, 0)
        state = (busy, job.title if job else None, pending)
        if state != self._busy:
            if self._busy is not None:
                self.refresh()
            self._busy = state
        if job and job.download and job.key:
            # percentage of the running download in its row
            pct = f" {int(job.done * 100 / job.total)} %" if job.total > 1 else ""
            for i in range(self.tree.topLevelItemCount()):
                it = self.tree.topLevelItem(i)
                r = it.data(0, Qt.UserRole)
                if r and (r["kind"], r["name"]) == job.key and r["state"] == "downloading":
                    it.setText(3, _(STATE_TEXT["downloading"]) + pct)

    # -- actions

    def download(self):
        for r in self.selected():
            if r["state"] in ("missing", "partial", "update") and r.get("remote"):
                self.store.download(r["kind"], r["name"])
        self._poll()

    def delete(self):
        rows = [r for r in self.selected() if r["state"] not in ("missing", "downloading", "queued")]
        if not rows:
            return
        answer = QMessageBox.question(
            self,
            _("Delete"),
            _("Delete these files from this computer?") + "\n\n" + "\n".join(r["name"] for r in rows),
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            for r in rows:
                self.store.delete(r["kind"], r["name"])

    def change_location(self):
        new = QFileDialog.getExistingDirectory(self, _("Folder for the educational content"), self.store.root)
        if not new or os.path.normcase(os.path.abspath(new)) == os.path.normcase(os.path.abspath(self.store.root)):
            return
        new = os.path.abspath(new)
        real_new = os.path.normcase(os.path.realpath(new))
        real_old = os.path.normcase(os.path.realpath(self.store.root))
        if real_new == real_old:
            return
        if real_new.startswith(real_old.rstrip(os.sep) + os.sep):
            QMessageBox.warning(self, _("Change folder"), _("Choose a folder outside the current one."))
            return
        mode = "none"
        try:
            has = os.path.isdir(self.store.root) and any(os.scandir(self.store.root))
        except OSError:
            has = False
        if has:
            box = QMessageBox(
                QMessageBox.Question,
                _("Change folder"),
                _("What should happen with the content in {old}?", old=self.store.root),
                QMessageBox.NoButton,
                self,
            )
            move = box.addButton(_("Move"), QMessageBox.AcceptRole)
            copy = box.addButton(_("Copy"), QMessageBox.AcceptRole)
            keep = box.addButton(_("Leave it there"), QMessageBox.AcceptRole)
            box.addButton(_("Cancel"), QMessageBox.RejectRole)
            box.setInformativeText(_("Leave it there: the new folder starts empty or uses what is already in it."))
            box.exec()
            clicked = box.clickedButton()
            if clicked not in (move, copy, keep):
                return
            mode = "move" if clicked is move else "copy" if clicked is copy else "none"
        cfg = self.cfg

        def use(folder):
            # only once the content is there: a failed move keeps the old folder
            try:
                server_config.set_value(cfg.path, "content_dir", folder)
            except OSError as exc:
                log.warning("could not store content_dir: %s", exc)
            cfg.content_dir = folder

        self.store.must_exist = True
        self.store.relocate(new, mode, use)
        self.location.setText(new)

    def write_to_drive(self):
        rows = [
            r
            for r in self.selected()
            if r["state"] in ("complete", "update") or r["state"] == "manual" and not r.get("problem")
        ]
        if not rows:
            return
        target = QFileDialog.getExistingDirectory(self, _("Drive or folder to write to"))
        if not target:
            return
        images = [r["name"] for r in rows if r["kind"] == "image"]
        lists = [r["name"] for r in rows if r["kind"] == "list"]
        try:
            self.store.write_to_drive(target, images, lists)
        except ValueError as exc:
            QMessageBox.warning(self, _("Write to drive"), str(exc))


# ---------------------------------------------------------------- install dialog


class _Async(QObject):
    done = Signal(object, object)  # key, result


class InstallDialog(QDialog):
    """What to install on the selected laptops, from where, and how long it takes.

    targets: [{"serial", "model", "labdoo_id", "ip", "report", "installed"}]
    probe(serial, media, callback, disk): sends install_probe; callback(result, error)
    """

    def __init__(self, parent, store, cfg, targets, probe, open_manager, queued=False):
        super().__init__(parent)
        self.store = store
        self.cfg = cfg
        self.targets = targets
        self.probe = probe
        self.open_manager = open_manager
        self.probes = {}  # serial -> probe result
        self.links = {}  # client ip -> server link
        self.media = []  # drives found on the laptop
        self.setWindowTitle(_("Install Educational Content"))
        self.resize(760, 0)
        lay = QVBoxLayout(self)

        box = QGroupBox(_("Laptops"))
        bl = QVBoxLayout(box)
        self.table = QTableWidget(len(targets), 3)
        self.table.setHorizontalHeaderLabels([_("Laptop"), _("Disk"), _("Hostname")])
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.disk_combos = {}
        self.host_edits = {}
        for row, t in enumerate(targets):
            it = QTableWidgetItem(f"{t['serial']}  {t.get('model') or ''}".strip())
            it.setFlags(Qt.ItemIsEnabled)
            self.table.setItem(row, 0, it)
            combo = QComboBox()
            self._fill_disks(combo, self._report_disks(t))
            combo.currentIndexChanged.connect(self.update_info)
            self.table.setCellWidget(row, 1, combo)
            self.disk_combos[t["serial"]] = combo
            edit = QLineEdit(default_hostname(t.get("labdoo_id")))
            edit.setMinimumWidth(150)
            # letters, digits and hyphens, as a hostname allows
            edit.setValidator(QRegularExpressionValidator(QRegularExpression(HOSTNAME_RE), edit))
            self.table.setCellWidget(row, 2, edit)
            self.host_edits[t["serial"]] = edit
        self.table.resizeRowsToContents()
        rows_h = sum(self.table.rowHeight(r) for r in range(min(len(targets), 5)))
        self.table.setFixedHeight(self.table.horizontalHeader().sizeHint().height() + rows_h + 4)
        bl.addWidget(self.table)
        lay.addWidget(box)

        box = QGroupBox(_("Content"))
        form = QFormLayout(box)
        src = QHBoxLayout()
        self.src_server = QRadioButton(_("From this computer, over the network"))
        self.src_drive = QRadioButton(_("From a drive on the laptop"))
        self.src_server.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.src_server)
        group.addButton(self.src_drive)
        self.src_drive.setEnabled(len(targets) == 1)
        if len(targets) != 1:
            self.src_drive.setToolTip(_("Only for one laptop at a time"))
        src.addWidget(self.src_server)
        src.addWidget(self.src_drive)
        src.addStretch(1)
        form.addRow(_("Source:"), src)
        drive_row = QHBoxLayout()
        self.drive_combo = QComboBox()
        self.drive_combo.currentIndexChanged.connect(self._fill_content)
        drive_row.addWidget(self.drive_combo, 1)
        self.btn_scan = QPushButton(_("Search again"))
        self.btn_scan.clicked.connect(self.scan_drives)
        drive_row.addWidget(self.btn_scan)
        self.drive_widget = QWidget()
        self.drive_widget.setLayout(drive_row)
        drive_row.setContentsMargins(0, 0, 0, 0)
        form.addRow(_("Drive:"), self.drive_widget)
        self.drive_form = form
        self.src_drive.toggled.connect(self._source_changed)

        self.image = QComboBox()
        self.image.currentIndexChanged.connect(self.update_info)
        form.addRow(_("System:"), self.image)
        self.lst = QComboBox()
        self.lst.currentIndexChanged.connect(self.update_info)
        form.addRow(_("Language package:"), self.lst)
        self.description = QLabel()
        self.description.setWordWrap(True)
        self.description.setStyleSheet("color: palette(dark);")
        self.description.setMinimumHeight(self.description.fontMetrics().lineSpacing() * 4)
        self.description.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        form.addRow("", self.description)
        self.btn_manager = QPushButton(_("Educational Content Manager…"))
        self.btn_manager.setToolTip(_("Download images and language packages"))
        self.btn_manager.clicked.connect(self._manager)
        mrow = QHBoxLayout()
        mrow.addWidget(self.btn_manager)
        mrow.addStretch(1)
        form.addRow("", mrow)
        lay.addWidget(box)

        box = QGroupBox(_("Options"))
        form = QFormLayout(box)
        self.fragment = QSpinBox()
        self.fragment.setRange(MIN_FRAGMENT_MB, 16384)
        self.fragment.setSingleStep(64)
        self.fragment.setSuffix(" MB")
        self.fragment.setValue(max(MIN_FRAGMENT_MB, int(getattr(cfg, "fragment_mb", 1024) or 1024)))
        self.fragment.setToolTip(
            _(
                "The data comes in pieces of this size. Each piece is kept in the laptop's RAM, written and saved as a "
                "point to resume from. Smaller pieces need less RAM."
            )
        )
        self.fragment.valueChanged.connect(self.update_info)
        form.addRow(_("Fragment size:"), self.fragment)
        self.verify = QCheckBox(_("Check the written image (read back)"))
        self.verify.setChecked(True)
        self.verify.setToolTip(
            _(
                "After writing, the image data is read back from the disk and compared. "
                "Finds bad disks and write errors; takes a few minutes more."
            )
        )
        self.verify.toggled.connect(self.update_info)
        form.addRow("", self.verify)
        self.shutdown = QCheckBox(_("Shut down when all tasks are done"))
        form.addRow("", self.shutdown)
        lay.addWidget(box)

        box = QGroupBox(_("Estimate"))
        bl = QVBoxLayout(box)
        self.estimate = QLabel(_("Asking the laptops…"))
        self.estimate.setWordWrap(True)
        self.estimate.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bl.addWidget(self.estimate)
        lay.addWidget(box)

        self.warnings = QLabel()
        self.warnings.setWordWrap(True)
        self.warnings.setStyleSheet("color: #c62828;")
        lay.addWidget(self.warnings)
        self.erase = QCheckBox(_("All data on the selected disk will be erased"))
        self.erase.setStyleSheet("QCheckBox { color: #c62828; font-weight: bold; }")
        self.erase.toggled.connect(self.update_info)
        lay.addWidget(self.erase)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.button(QDialogButtonBox.Ok).setText(_("Add task") if queued else _("Run"))
        self.buttons.button(QDialogButtonBox.Cancel).setText(_("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

        self.async_ = _Async()
        self.async_.done.connect(self._async_done)
        self._active = {}
        self._source_changed(False)
        for t in targets:
            self._ask(t["serial"], False)
            self._link(t.get("ip"))
        # a download that finishes makes its image or package selectable
        self.downloads_timer = QTimer(self)
        self.downloads_timer.timeout.connect(self._downloads_changed)
        self.downloads_timer.start(1500)

    def _downloads_changed(self):
        if not self.src_drive.isChecked() and self.store.jobs.activity() != self._active:
            self._fill_content()

    # -- data from the laptops

    @staticmethod
    def _report_disks(t):
        disks = ((t.get("report") or {}).get("storage") or {}).get("disks") or []
        return [d for d in disks if d.get("shred_target")]

    def _fill_disks(self, combo, disks):
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        for d in disks:
            text = " ".join(str(x) for x in (d.get("name"), d.get("size"), d.get("type"), d.get("model")) if x)
            combo.addItem(text, d)
        if not disks:
            combo.addItem(_("(no disk reported)"), None)
        for i in range(combo.count()):
            if current and (combo.itemData(i) or {}).get("name") == current.get("name"):
                combo.setCurrentIndex(i)
        combo.blockSignals(False)

    def _ask(self, serial, media):
        def cb(result, error, serial=serial, media=media):
            self.async_.done.emit(("probe", serial, media), (result, error))

        # the disk to install on is left out of the search for content
        disk = (self.disk_combos[serial].currentData() or {}).get("name") if media else None
        self.probe(serial, media, cb, disk)

    def _link(self, ip):
        if not ip or ip in self.links:
            return
        self.links[ip] = None

        def run():
            try:
                link = estimate.server_link(ip)
            except Exception:  # only for the estimate
                log.debug("server link", exc_info=True)
                link = {}
            self.async_.done.emit(("link", ip), link)

        threading.Thread(target=run, daemon=True).start()

    def _async_done(self, key, result):
        if key[0] == "link":
            self.links[key[1]] = result
        else:
            _kind, serial, media = key
            res, error = result
            if error or not isinstance(res, dict):
                self.probes.setdefault(serial, {})["error"] = error or _("no answer")
            else:
                self.probes[serial] = res
                disks = [d for d in res.get("disks") or [] if not d.get("is_boot_device")]
                if disks:
                    self._fill_disks(self.disk_combos[serial], disks)
                if media:
                    self.media = res.get("media") or []
                    self._fill_drives()
        self.update_info()

    # -- source and content

    def _source_changed(self, drive):
        self.drive_form.setRowVisible(self.drive_widget, bool(drive))
        if drive and not self.media:
            self.scan_drives()
        self._fill_content()

    def scan_drives(self):
        self.drive_combo.clear()
        self.drive_combo.addItem(_("Searching the laptop's drives…"), None)
        self._ask(self.targets[0]["serial"], True)

    def _fill_drives(self):
        self.drive_combo.blockSignals(True)
        self.drive_combo.clear()
        for m in self.media:
            label = m.get("label") or os.path.basename(m.get("device") or "")
            n = len(m.get("images") or []) + len(m.get("lists") or [])
            self.drive_combo.addItem(
                _(
                    "{drive} ({fs}): {root} - {n} item(s)",
                    drive=label,
                    fs=m.get("fstype") or "?",
                    root=m.get("root"),
                    n=n,
                ),
                m,
            )
        if not self.media:
            self.drive_combo.addItem(_("No drive with Labdoo content found"), None)
        self.drive_combo.blockSignals(False)
        self._fill_content()

    def drive(self):
        return self.drive_combo.currentData() if self.src_drive.isChecked() else None

    def _fill_content(self, *_args):
        keep_img = self.image.currentData()
        keep_lst = self.lst.currentData()
        self.image.blockSignals(True)
        self.lst.blockSignals(True)
        self.image.clear()
        self.lst.clear()
        self.image.addItem(_("None - keep the system, only add content"), None)
        self.lst.addItem(_("None"), None)
        if self.src_drive.isChecked():
            m = self.drive() or {}
            for img in m.get("images") or []:
                self.image.addItem(
                    img["name"],
                    {
                        "name": img["name"],
                        "plan": img,
                        "description": content.image_description(img["name"]),
                        "boot": img.get("boot"),
                    },
                )
            for x in m.get("lists") or []:
                parsed = {
                    "langs": [
                        {
                            "lang": lg["lang"],
                            "wikis": [i["name"] for i in lg["items"] if i["kind"] == "wiki"],
                            "kiwix": [i["name"] for i in lg["items"] if i["kind"] == "kiwix"],
                        }
                        for lg in x["langs"]
                    ],
                    "info": x.get("info") or "",
                }
                self.lst.addItem(
                    x["list"],
                    {
                        "content": {"list": x["list"], "langs": x["langs"], "missing": x.get("missing") or []},
                        "description": content.list_description(parsed),
                        "name": x["list"],
                    },
                )
        else:
            active = self._active = self.store.jobs.activity()
            for img in sorted(self.store.local_images(), key=lambda i: (i["manual"], i["name"])):
                if ("image", img["name"]) in active:
                    continue  # listed below as still downloading
                label = _("{name} (added manually)", name=img["name"]) if img["manual"] else img["name"]
                self.image.addItem(
                    label,
                    {
                        "name": img["name"],
                        "description": content.image_description(img["name"]),
                        "boot": img["plan"].get("boot"),
                        "manual": img["manual"],
                    },
                )
            for x in sorted(self.store.local_lists(), key=lambda x: (x["manual"], x["name"])):
                if ("list", x["name"]) in active:
                    continue
                label = _("{name} (added manually)", name=x["name"]) if x["manual"] else x["name"]
                self.lst.addItem(
                    label,
                    {"name": x["name"], "description": content.list_description(x["parsed"]), "missing": x["missing"]},
                )
            # downloads that are running or waiting: shown, but cannot be chosen
            for kind, name in sorted(active):
                combo = self.image if kind == "image" else self.lst
                combo.addItem(_("{name} - still downloading", name=name), None)
                item = combo.model().item(combo.count() - 1)
                item.setEnabled(False)
                item.setToolTip(_("Can be chosen once the download is finished."))
        for combo, keep in ((self.image, keep_img), (self.lst, keep_lst)):
            for i in range(combo.count()):
                if keep and (combo.itemData(i) or {}).get("name") == keep.get("name"):
                    combo.setCurrentIndex(i)
        first = self.image.itemData(1) if self.image.count() > 1 else None
        if (
            self.image.currentIndex() <= 0
            and first
            and not any(t.get("installed") for t in self.targets)
            and not first.get("manual")
        ):
            self.image.setCurrentIndex(1)
        self.image.blockSignals(False)
        self.lst.blockSignals(False)
        self.update_info()

    def _manager(self):
        self.open_manager()
        self._fill_content()

    # -- the plan

    def plan(self):
        """{"image", "content"} for the laptops, or raises ValueError."""
        img = self.image.currentData()
        lst = self.lst.currentData()
        if self.src_drive.isChecked():
            return {"image": (img or {}).get("plan"), "content": (lst or {}).get("content")}
        return self.store.plan((img or {}).get("name"), (lst or {}).get("name"))

    def params(self, serial):
        disk = self.disk_combos[serial].currentData() or {}
        p = {
            "plan": self.plan(),
            "disk": disk.get("name"),
            "hostname": self.host_edits[serial].text().strip(),
            "fragment": self.fragment.value() * 1024 * 1024,
            "shutdown": self.shutdown.isChecked(),
            "verify": self.verify.isChecked(),
        }
        m = self.drive()
        if m:
            p.update(source="drive", media=m.get("root"))
        else:
            p.update(source="server", port=self.cfg.content_port)
        return p

    def update_info(self, *_args):
        img = self.image.currentData()
        lst = self.lst.currentData()
        texts = [x["description"] for x in (img, lst) if x and x.get("description")]
        if img and img.get("boot"):
            texts.insert(1, content.boot_text(img["boot"]))
        self.description.setText("\n".join(texts))
        self.erase.setVisible(bool(img))
        warnings = []
        try:
            plan = self.plan() if (img or lst) else None
        except ValueError as exc:
            plan = None
            warnings.append(str(exc))
        missing = ((plan or {}).get("content") or {}).get("missing") or []
        if missing:
            warnings.append(_("Not in the language package, installed without them: {files}", files=", ".join(missing)))
        frag = self.fragment.value() * 1024 * 1024
        lines = []
        blocked = []
        laptops = len(self.targets) if not self.src_drive.isChecked() else 1
        for t in self.targets:
            s = t["serial"]
            pr = self.probes.get(s) or {}
            disk = self.disk_combos[s].currentData() or {}
            name = f"{s}: " if len(self.targets) > 1 else ""
            if pr.get("error"):
                warnings.append(name + _("No answer from the laptop ({error})", error=pr["error"]))
            boot = (img or {}).get("boot")
            cv = (t.get("report") or {}).get("client_version")
            if needs_new_client((plan or {}).get("image")) and versions.compare(cv, NEW_IMAGE_CLIENT) == -1:
                blocked.append(s)
                warnings.append(
                    name
                    + _(
                        "The USB drive has client {client}, which cannot install this image. Update the USB drive to {server}.",
                        client=cv,
                        server=__version__,
                    )
                )
            if img and pr.get("uefi") is False and not (boot or {}).get("bios"):
                warnings.append(
                    name
                    + _(
                        "Started in legacy BIOS mode; the image needs UEFI. Switch the BIOS to UEFI and start from the USB drive again."
                    )
                )
            if img and pr.get("uefi") is False and boot and boot.get("bios") and boot.get("uefi"):
                warnings.append(
                    name
                    + _(
                        "The USB drive was started in legacy BIOS mode: no UEFI boot entry can be set, so the "
                        "laptop will start the system only in legacy mode (CSM). For UEFI, start the USB drive in UEFI mode."
                    )
                )
            if img and pr.get("uefi") and boot and boot.get("bios") and not boot.get("uefi"):
                warnings.append(
                    name
                    + _(
                        "The image starts only in legacy BIOS mode: switch the BIOS to legacy mode (CSM) after the installation."
                    )
                )
            free = pr.get("ram_free")
            if free and frag + RAM_RESERVE > free:
                most = max(MIN_FRAGMENT_MB, int((free - RAM_RESERVE) / 1024 / 1024) // 64 * 64)
                warnings.append(
                    name
                    + _(
                        "Only {free} of RAM free; choose fragments of at most {most} MB.",
                        free=fmt.fmt_bytes(free),
                        most=most,
                    )
                )
            gb = layout.min_disk_gb((lst or {}).get("name") or "")
            if gb and disk.get("size_bytes") and disk["size_bytes"] < gb * 1e9:
                warnings.append(
                    name
                    + _(
                        "The disk has {size}; the language package needs at least {n} GB.",
                        size=fmt.fmt_bytes(disk["size_bytes"]),
                        n=gb,
                    )
                )
            if not disk:
                warnings.append(name + _("No disk to install on"))
            elif img and (self.drive() or {}).get("disk") and self.drive()["disk"] == disk.get("name"):
                blocked.append(s)  # blocks the installation as well
                warnings.append(
                    name + _("The content is on {disk}; choose another disk for the image.", disk=disk["name"])
                )
            if plan and (plan.get("image") or plan.get("content")) and pr and not pr.get("error"):
                media = self.drive() or {}
                est = estimate.estimate(
                    plan,
                    disk,
                    t.get("report"),
                    "drive" if media else "server",
                    server_link=self.links.get(t.get("ip")),
                    client_link=pr.get("link"),
                    media=media,
                    laptops=laptops,
                    verify=self.verify.isChecked(),
                )
                total = fmt.fmt_duration(est["seconds"]) or _("a moment")
                if len(self.targets) == 1:
                    lines.append("<b>" + _("Time needed: {t}", t=total) + "</b>")
                    lines += est["lines"]
                else:
                    lines.append(name + _("{t} - {what} sets the pace", t=total, what=est["bottleneck"]))
        if plan and (plan.get("image") or plan.get("content")):
            size = layout.plan_bytes(plan)
            n = layout.plan_fragments(plan, frag)
            lines.append(_("{size} in {n} fragments", size=fmt.fmt_bytes(size), n=n))
        waiting = [t for t in self.targets if t["serial"] not in self.probes]
        if waiting:
            lines.append(_("Asking the laptops…"))
        self.estimate.setText("<br>".join(lines) or _("Choose what to install."))
        self.warnings.setText("\n".join(warnings))
        self.warnings.setVisible(bool(warnings))
        ok = bool(plan and (plan.get("image") or plan.get("content"))) and all(
            self.disk_combos[t["serial"]].currentData() for t in self.targets
        )
        if img and not self.erase.isChecked():
            ok = False
        if blocked:
            ok = False
        if self.src_drive.isChecked() and not self.drive():
            ok = False
        self.buttons.button(QDialogButtonBox.Ok).setEnabled(ok)
