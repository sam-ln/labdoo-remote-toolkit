"""Small Qt building blocks shared by the server's windows."""

import logging
import sys
import threading

from PySide6.QtCore import (
    QObject,
    QPoint,
    QRect,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QIcon,
    QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QLayout,
)

from . import flash, present
from .i18n import _

log = logging.getLogger(__name__)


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


def hidpi_pixmap(size):
    """Transparent pixmap drawn at the screen's pixel ratio, so small
    icons stay sharp on scaled displays."""
    app = QGuiApplication.instance()
    ratio = max(2.0, app.devicePixelRatio() if app else 1.0)
    pm = QPixmap(int(size * ratio), int(size * ratio))
    pm.setDevicePixelRatio(ratio)
    pm.fill(Qt.transparent)
    return pm


def dot_icon(color, size=10):
    pm = hidpi_pixmap(size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(color)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(1, 1, size - 2, size - 2))
    p.end()
    return QIcon(pm)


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
