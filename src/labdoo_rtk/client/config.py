"""Client configuration.

Values are read from labdoo-client.ini. The file is searched next to the
executable, then in /etc/labdoo-rtk/. Built-in defaults below are used for
anything missing, so the client also works without a config file.
"""

import configparser
import os
import sys
from dataclasses import dataclass

from ..common.protocol import DEFAULT_PORT

# Hard-coded defaults. Edit these before building if you do not want to ship
# a config file.
DEFAULTS = {
    "server": {
        "host": "192.168.1.10",
        "port": str(DEFAULT_PORT),
        "token": "change-me",
        "discovery": "yes",
        "discovery_timeout": "6",
        "retry_interval": "5",
    },
    "wifi": {
        "ssid": "",
        "psk": "",
        "interface": "",
    },
    "checks": {
        "stress_seconds": "180",
        "bluetooth_scan_seconds": "8",
        "assumed_load_watts": "10",
        "battery_update_interval": "60",
        "critical_temp_c": "95",
    },
    "shred": {
        "exclude_usb": "yes",
    },
}

CONFIG_NAME = "labdoo-client.ini"


def _candidate_paths(explicit=None):
    if explicit:
        yield explicit
    if getattr(sys, "frozen", False):
        yield os.path.join(os.path.dirname(sys.executable), CONFIG_NAME)
    else:
        yield os.path.join(os.getcwd(), CONFIG_NAME)
    yield os.path.join("/etc/labdoo-rtk", CONFIG_NAME)


@dataclass
class ClientConfig:
    host: str
    port: int
    token: str
    discovery: bool
    discovery_timeout: float
    retry_interval: float
    wifi_ssid: str
    wifi_psk: str
    wifi_interface: str
    stress_seconds: int
    bluetooth_scan_seconds: int
    assumed_load_watts: float
    battery_update_interval: int
    critical_temp_c: float
    shred_exclude_usb: bool
    source: str


def load(path=None):
    cp = configparser.ConfigParser()
    cp.read_dict(DEFAULTS)
    source = "built-in defaults"
    for p in _candidate_paths(path):
        if p and os.path.isfile(p):
            cp.read(p, encoding="utf-8")
            source = p
            break
    s, w, c = cp["server"], cp["wifi"], cp["checks"]
    return ClientConfig(
        host=s.get("host"),
        port=s.getint("port"),
        token=s.get("token"),
        discovery=s.getboolean("discovery"),
        discovery_timeout=s.getfloat("discovery_timeout"),
        retry_interval=s.getfloat("retry_interval"),
        wifi_ssid=w.get("ssid"),
        wifi_psk=w.get("psk"),
        wifi_interface=w.get("interface"),
        stress_seconds=c.getint("stress_seconds"),
        bluetooth_scan_seconds=c.getint("bluetooth_scan_seconds"),
        assumed_load_watts=c.getfloat("assumed_load_watts"),
        battery_update_interval=c.getint("battery_update_interval"),
        critical_temp_c=c.getfloat("critical_temp_c"),
        shred_exclude_usb=cp["shred"].getboolean("exclude_usb"),
        source=source,
    )
