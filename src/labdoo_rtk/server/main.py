"""Labdoo Remote Toolkit Server."""

import argparse
import logging
import os
import sqlite3
import sys
import time

from .. import __version__
from . import config, i18n
from .backend import Backend, PortInUse
from .db import Database
from .i18n import _

log = logging.getLogger(__name__)

LABDOO_ORANGE = "#f14e00"


def _load_qt_translation(app, lang):
    """Qt's own texts (Yes, Cancel, file dialogs) in the chosen language."""
    if lang == "en":
        return
    try:
        from PySide6.QtCore import QLibraryInfo, QTranslator

        tr = QTranslator(app)
        if tr.load(f"qtbase_{lang}", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
            app.installTranslator(tr)
            app._qt_translator = tr  # keep a reference
    except Exception:
        log.exception("could not load the Qt translation")


def set_accent(app):
    """Labdoo orange for selections, progress bars and links instead of the
    system accent colour."""
    from PySide6.QtGui import QColor, QPalette

    pal = app.palette()
    orange = QColor(LABDOO_ORANGE)
    for group in (QPalette.Active, QPalette.Inactive):
        pal.setColor(group, QPalette.Highlight, orange)
        pal.setColor(group, QPalette.HighlightedText, QColor("white"))
        pal.setColor(group, QPalette.Link, orange.darker(115))
        if hasattr(QPalette, "Accent"):  # Qt 6.6+
            pal.setColor(group, QPalette.Accent, orange)
    app.setPalette(pal)


def set_aside(path):
    """Rename a damaged database (and its WAL files) so a new one can start."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for ext in ("", "-wal", "-shm"):
        if os.path.exists(path + ext):
            os.replace(path + ext, f"{path}.damaged-{stamp}{ext}")
    return f"{path}.damaged-{stamp}"


def wait_for_ports(bind, ports, seconds):
    """Wait until nothing holds these TCP ports (or the time is up)."""
    import socket

    end = time.monotonic() + seconds
    for port in ports:
        while True:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                try:
                    s.bind((bind or "0.0.0.0", port))
                    break
                except OSError:
                    if time.monotonic() > end:
                        return False
            time.sleep(0.25)
    return True


def open_database(path):
    """The database, or None when it cannot be used (message shown)."""
    from PySide6.QtWidgets import QMessageBox

    title = "Labdoo Remote Toolkit Server"
    try:
        return Database(path)
    except sqlite3.OperationalError as exc:
        if "locked" in str(exc):
            QMessageBox.critical(
                None,
                title,
                _("The database {path} is in use by another program. Is the server already running?", path=path),
            )
            return None
        error = exc
    except sqlite3.DatabaseError as exc:
        error = exc
    log.error("cannot open %s: %s", path, error)
    answer = QMessageBox.question(
        None,
        title,
        _(
            "The database {path} cannot be opened ({error}). Keep it under another name and start with an empty list?",
            path=path,
            error=error,
        ),
    )
    if answer != QMessageBox.Yes:
        return None
    try:
        kept = set_aside(path)
        log.warning("damaged database kept as %s", kept)
        return Database(path)
    except (OSError, sqlite3.DatabaseError) as exc:
        QMessageBox.critical(None, title, str(exc))
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(prog="labdoo-rtk-server", description="Labdoo Remote Toolkit Server")
    ap.add_argument("-c", "--config", help="path to labdoo-server.ini")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--version", action="version", version=__version__)
    # set by "Restart as administrator": reopen the USB dialog with these settings
    ap.add_argument("--usb-dialog", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    cfg = config.load(args.config)
    handlers = []
    try:
        handlers.append(logging.FileHandler(os.path.join(os.path.dirname(cfg.path), "server.log"), encoding="utf-8"))
    except OSError:
        pass
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    logging.getLogger("websockets").setLevel(logging.WARNING)

    from PySide6.QtWidgets import QApplication, QMessageBox

    from .gui import Bridge, MainWindow

    app = QApplication(sys.argv if argv is None else ["labdoo-rtk-server"] + list(argv))
    app.setApplicationName("Labdoo Remote Toolkit Server")
    set_accent(app)
    lang = i18n.set_language(cfg.language)
    _load_qt_translation(app, lang)
    try:
        from .icon import app_icon

        app.setWindowIcon(app_icon())
    except Exception:
        log.exception("could not load the icon")

    if args.usb_dialog:
        # restarted with administrator rights: the old server may still be closing
        wait_for_ports(cfg.bind, (cfg.port, cfg.content_port), 30)
    db = open_database(cfg.db_path)
    if db is None:
        return 1
    try:
        from . import firefox

        firefox.register(cfg.db_path)
    except Exception:  # the extension is optional, never block the server
        log.exception("could not register the Firefox helper")
    from .tls import ServerCert

    try:
        cfg.cert = ServerCert.load_or_create(os.path.dirname(cfg.path))
    except (OSError, ValueError, ImportError) as exc:
        log.exception("no server certificate")
        QMessageBox.critical(None, "Labdoo Remote Toolkit Server", f"Cannot create the server certificate: {exc}")
        return 1
    bridge = Bridge()
    backend = Backend(cfg, db, bridge.notify)
    try:
        backend.start()
    except PortInUse as exc:
        QMessageBox.critical(
            None,
            "Labdoo Remote Toolkit Server",
            _("Port {port} is in use. Is the server already running?", port=exc.port),
        )
        return 1
    except RuntimeError as exc:
        QMessageBox.critical(None, "Labdoo Remote Toolkit Server", str(exc))
        return 1
    if cfg.token_generated:
        log.info("generated a new token in %s", cfg.path)

    # educational content: the store and the web server the laptops install from
    from .content import ContentServer, Store

    store = Store(cfg.content_dir, notify=lambda kind, info: bridge.notify("content_" + kind, "", info))
    store.must_exist = os.path.normcase(os.path.abspath(cfg.content_dir)) != os.path.normcase(
        os.path.abspath(config.default_content_dir(cfg.path))
    )
    content_server = ContentServer(
        lambda: store.root,
        cfg.token,
        cfg.bind,
        cfg.content_port,
        cfg.cert.context,
        lambda: getattr(cfg, "authenticate", True),
    )
    content_server.start()

    win = MainWindow(cfg, db, backend, bridge, open_usb=args.usb_dialog, store=store)
    win.show()
    # in front of the other windows, also when Windows opened it behind them;
    # again once the start (network, firewall question) has settled
    from PySide6.QtCore import QTimer

    from .widgets import bring_to_front

    QTimer.singleShot(0, lambda: bring_to_front(win))
    QTimer.singleShot(1500, lambda: bring_to_front(win) if not QApplication.activeWindow() else None)
    rc = app.exec()
    store.jobs.cancel()
    content_server.stop()
    backend.stop()
    return rc


if __name__ == "__main__":
    sys.exit(main())
