import configparser
import os
import secrets
import sys
from dataclasses import dataclass

from ..common.protocol import DEFAULT_PORT

CONFIG_NAME = "labdoo-server.ini"


def config_dir():
    # A config file next to the executable wins (portable mode)
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        if os.path.isfile(os.path.join(exe_dir, CONFIG_NAME)):
            return exe_dir
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "LabdooRTK")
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


def load(path=None):
    d = config_dir()
    path = path or os.path.join(d, CONFIG_NAME)
    cp = configparser.ConfigParser()
    cp.read_dict(
        {
            "server": {
                "bind": "0.0.0.0",
                "port": str(DEFAULT_PORT),
                "token": "change-me",
                "advertise": "yes",
                "database": os.path.join(os.path.dirname(path), "devices.sqlite3"),
            }
        }
    )
    if os.path.isfile(path):
        cp.read(path, encoding="utf-8")
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(
                "[server]\n"
                "# Address and port the server listens on\n"
                "bind = 0.0.0.0\n"
                f"port = {DEFAULT_PORT}\n"
                "# Must match 'token' in labdoo-client.ini\n"
                "token = change-me\n"
                "# Announce the server via mDNS and UDP broadcast\n"
                "advertise = yes\n"
                f"database = {cp['server']['database']}\n"
                f"# example of a random token: {secrets.token_urlsafe(16)}\n"
            )
    s = cp["server"]
    return ServerConfig(
        bind=s.get("bind"),
        port=s.getint("port"),
        token=s.get("token"),
        advertise=s.getboolean("advertise"),
        db_path=os.path.expanduser(s.get("database")),
        path=path,
    )
