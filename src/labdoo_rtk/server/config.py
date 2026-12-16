import configparser
import os
import re
import secrets
import sys
from dataclasses import dataclass

from ..common.protocol import DEFAULT_PORT

CONFIG_NAME = "labdoo-server.ini"
PLACEHOLDER_TOKENS = ("", "change-me")


def config_dir():
    # A config file next to the executable wins (portable mode)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        if os.path.isfile(os.path.join(exe_dir, CONFIG_NAME)):
            return exe_dir
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "LabdooRTK")
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Application Support/LabdooRTK")
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "labdoo-rtk")


@dataclass
class ServerConfig:
    bind: str
    port: int
    token: str
    advertise: bool
    db_path: str
    path: str
    token_generated: bool = False
    language: str = ""  # "", "en" or "de"; "" follows the system
    show_intro: bool = True
    labdoo_online: bool = False  # may download from platform.labdoo.org
    labdoo_user: str = ""  # last user ID in "Import from Labdoo"
    labdoo_asked: bool = False  # asked once whether to load from labdoo.org
    confirm_delete: bool = True  # ask before deleting records
    auto_test: bool = True  # untested laptops run the tests when they connect
    start_tasks: bool = True  # tasks start at once; off: they wait for "Run tasks"
    content_dir: str = ""  # educational content; "" = default_content_dir()
    content_port: int = 0  # web server for the installation; 0 = port + 2
    fragment_mb: int = 1024  # fragment size when installing over the network
    authenticate: bool = True  # laptops need the token; off: any device on the network may connect
    cert: object = None  # tls.ServerCert, set at start


def default_content_dir(cfg_path=None):
    """Where the educational content goes unless the user chose a place:
    next to a portable server, else in the home folder."""
    if (
        cfg_path
        and getattr(sys, "frozen", False)
        and os.path.dirname(os.path.abspath(cfg_path)) == os.path.dirname(sys.executable)
    ):
        return os.path.join(os.path.dirname(sys.executable), "Labdoo content")
    return os.path.join(os.path.expanduser("~"), "Labdoo content")


def new_token():
    return secrets.token_urlsafe(24)


def _write_default(path, db_path, token):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(
            "[server]\n"
            "# Address and port the server listens on\n"
            "bind = 0.0.0.0\n"
            f"port = {DEFAULT_PORT}\n"
            "# Shared secret, generated on first start. Clients need the same\n"
            "# value; use File > Prepare USB Boot Device in the server window.\n"
            f"token = {token}\n"
            "# Announce the server via mDNS and UDP broadcast\n"
            "advertise = yes\n"
            f"database = {db_path}\n"
        )


def set_value(path, key, value):
    """Set a [server] value in an existing config file, keeping comments."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    pattern = r"^\s*%s\s*=.*$" % re.escape(key)
    if re.search(pattern, text, re.MULTILINE):
        text = re.sub(pattern, lambda m: f"{key} = {value}", text, count=1, flags=re.MULTILINE)
    elif re.search(r"^\[server\]\s*$", text, re.MULTILINE):
        text = re.sub(r"^\[server\]\s*$", lambda m: f"[server]\n{key} = {value}", text, count=1, flags=re.MULTILINE)
    else:
        text = f"[server]\n{key} = {value}\n" + text
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def set_token(path, token):
    set_value(path, "token", token)


def _bool(value, default):
    v = (value or "").strip().lower()
    if v in ("yes", "true", "1", "on"):
        return True
    if v in ("no", "false", "0", "off"):
        return False
    return default


def load(path=None):
    d = config_dir()
    path = path or os.path.join(d, CONFIG_NAME)
    default_db = os.path.join(os.path.dirname(path), "devices.sqlite3")
    generated = False
    if not os.path.isfile(path):
        _write_default(path, default_db, new_token())
        generated = True

    cp = configparser.ConfigParser(interpolation=None)
    cp.read_dict(
        {
            "server": {
                "bind": "0.0.0.0",
                "port": str(DEFAULT_PORT),
                "token": "",
                "advertise": "yes",
                "database": default_db,
                "language": "",
                "show_intro": "yes",
                "labdoo_online": "no",
                "labdoo_user": "",
                "labdoo_asked": "no",
                "confirm_delete": "yes",
                "auto_test": "yes",
                "start_tasks": "yes",
                "content_dir": "",
                "content_port": "0",
                "fragment_mb": "1024",
                "authenticate": "yes",
            }
        }
    )
    cp.read(path, encoding="utf-8")
    s = cp["server"]
    token = s.get("token").strip()
    if token in PLACEHOLDER_TOKENS:
        token = new_token()
        set_token(path, token)
        generated = True
    return ServerConfig(
        bind=s.get("bind"),
        port=s.getint("port"),
        token=token,
        advertise=s.getboolean("advertise"),
        db_path=os.path.expanduser(s.get("database")),
        path=path,
        token_generated=generated,
        language=(s.get("language") or "").strip().lower(),
        show_intro=_bool(s.get("show_intro"), True),
        labdoo_online=_bool(s.get("labdoo_online"), False),
        labdoo_user=(s.get("labdoo_user") or "").strip(),
        labdoo_asked=_bool(s.get("labdoo_asked"), False),
        confirm_delete=_bool(s.get("confirm_delete"), True),
        auto_test=_bool(s.get("auto_test"), True),
        start_tasks=_bool(s.get("start_tasks"), True),
        content_dir=os.path.expanduser((s.get("content_dir") or "").strip()) or default_content_dir(path),
        content_port=_int(s.get("content_port"), 0) or s.getint("port") + 2,
        fragment_mb=max(64, _int(s.get("fragment_mb"), 1024)),
        authenticate=_bool(s.get("authenticate"), True),
    )


def _int(value, default):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


CLIENT_DEFAULTS_NAME = "client-defaults.ini"


def load_client_defaults(cfg):
    """Last Wi-Fi/host values used for client configs (for prefilling)."""
    path = os.path.join(os.path.dirname(cfg.path), CLIENT_DEFAULTS_NAME)
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(path, encoding="utf-8")
    return dict(cp["client"]) if cp.has_section("client") else {}


def save_client_defaults(cfg, values):
    path = os.path.join(os.path.dirname(cfg.path), CLIENT_DEFAULTS_NAME)
    cp = configparser.ConfigParser(interpolation=None)
    cp["client"] = {k: str(v) for k, v in values.items()}
    with open(path, "w", encoding="utf-8") as f:
        cp.write(f)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
