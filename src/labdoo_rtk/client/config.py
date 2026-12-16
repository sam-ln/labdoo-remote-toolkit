"""Client configuration.

Values are read from labdoo-client.ini. The file is searched next to the
executable, then in /etc/labdoo-rtk/. Built-in defaults below are used for
anything missing, so the client also works without a config file.
"""

import configparser
import logging
import os
import sys
from dataclasses import dataclass

from ..common import tls
from ..common.protocol import DEFAULT_PORT, STRESS_SECONDS

log = logging.getLogger(__name__)

# Hard-coded defaults. Edit these before building if you do not want to ship
# a config file.
DEFAULTS = {
    "server": {
        "host": "192.168.1.10",
        "hosts": "",
        "port": str(DEFAULT_PORT),
        "token": "",
        "fingerprint": "",
        "discovery": "yes",
        "discovery_timeout": "6",
        "retry_interval": "5",
    },
    "wifi": {
        "ssid": "",
        "psk": "",
        "ssid_hex": "",
        "psk_hex": "",
    },
    "checks": {
        "bluetooth_scan_seconds": "8",
        "assumed_load_watts": "10",
        "battery_update_interval": "60",
        "critical_temp_c": "85",
    },
    "shred": {
        "exclude_usb": "yes",
    },
}

CONFIG_NAME = "labdoo-client.ini"


# Where a live system mounts the boot stick. A labdoo-client.ini in the root
# of the stick can be put there from any computer, so it wins over /etc.
STICK_MOUNTS = ["/live/boot-dev", "/lib/live/mount/medium", "/run/live/medium"]


# Places where the config slot of the ISO shows up on a running live system:
# /live/to-ram holds the copy of the ISO after booting with toram.
SLOT_ROOTS = ["/live/to-ram"] + STICK_MOUNTS


def _slot_config():
    """(text, path) of a filled config slot from the ISO, or None."""
    from ..common import configslot

    for root in SLOT_ROOTS:
        path = os.path.join(root, *configslot.SLOT_PARTS)
        try:
            with open(path, "rb") as f:
                data = f.read(configslot.SLOT_SIZE + 1)
        except OSError:
            continue
        text = configslot.parse_slot(data)
        if text is None:
            # edited by hand into a plain ini (e.g. on a FAT stick)
            text = data.decode("utf-8", "replace")
        if configslot.is_filled(text):
            return text, path
    return None


def _candidate_paths(explicit=None):
    if explicit:
        yield explicit
    for m in STICK_MOUNTS:
        yield os.path.join(m, CONFIG_NAME)
    yield os.path.join("/etc/labdoo-rtk", CONFIG_NAME)
    if getattr(sys, "frozen", False):
        yield os.path.join(os.path.dirname(sys.executable), CONFIG_NAME)
    else:
        yield os.path.join(os.getcwd(), CONFIG_NAME)


def _fat_partition_config():
    """Look for labdoo-client.ini on FAT partitions of the boot stick.

    The antiX stick's main partition is ext4, which Windows cannot write,
    but its small FAT (EFI) partition can be written from anywhere. It is
    not mounted on a running live system, so mount it read-only for a
    moment and copy the file to /run (RAM).
    """
    if not sys.platform.startswith("linux") or os.geteuid() != 0:
        return None
    try:
        from .collectors import storage
        from .util import run
    except ImportError:
        return None
    devices = storage._lsblk()
    boot = storage.boot_disks(devices)
    target = "/run/labdoo-rtk/stick-" + CONFIG_NAME
    mnt = "/run/labdoo-rtk/stick"
    for disk in devices:
        if disk.get("kname", disk["name"]) not in boot:
            continue
        for part in disk.get("children") or []:
            if part.get("fstype") not in ("vfat", "exfat", "ntfs"):
                continue
            dev = "/dev/" + part.get("kname", part["name"])
            if part.get("mountpoint"):
                cand = os.path.join(part["mountpoint"], CONFIG_NAME)
                if os.path.isfile(cand):
                    return cand
                continue
            os.makedirs(mnt, exist_ok=True)
            if run(["mount", "-o", "ro", dev, mnt])[0] != 0:
                continue
            try:
                src = os.path.join(mnt, CONFIG_NAME)
                if os.path.isfile(src):
                    with open(src, "rb") as f, open(target, "wb") as g:
                        g.write(f.read())
                    os.chmod(target, 0o600)
                    return target
            finally:
                run(["umount", mnt])
    return None


@dataclass
class ClientConfig:
    port: int
    token: str
    discovery: bool
    discovery_timeout: float
    retry_interval: float
    wifi_ssid: str
    wifi_psk: str
    stress_seconds: int
    bluetooth_scan_seconds: int
    assumed_load_watts: float
    battery_update_interval: int
    critical_temp_c: float
    shred_exclude_usb: bool
    source: str
    # the server's addresses, best first
    hosts: list = None
    # stress test length set on the command line: the server's is not used
    stress_fixed: bool = False
    # SHA-256 of the server certificate: only that server is accepted.
    # "" = any server (still encrypted). None = not readable: no connection.
    fingerprint: object = ""

    @property
    def host(self):
        return self.hosts[0] if self.hosts else ""

    @host.setter
    def host(self, value):
        self.hosts = [value]


def _unhex(value):
    """Values with spaces at the ends are written hex-encoded as well."""
    try:
        return bytes.fromhex(value).decode() if value else ""
    except ValueError:
        log.warning("invalid hex value %r in the configuration", value)
        return ""


def load(path=None):
    # no interpolation: Wi-Fi passwords may contain "%"
    cp = configparser.ConfigParser(interpolation=None)
    cp.read_dict(DEFAULTS)
    source = "built-in defaults"
    paths = list(_candidate_paths(path))
    slot = None
    if not path:
        # 1. config written into the ISO by the server
        try:
            slot = _slot_config()
        except Exception:
            log.debug("config slot could not be read", exc_info=True)
            slot = None
        # 2. labdoo-client.ini on a FAT/exFAT partition of the stick (Ventoy)
        if slot is None:
            try:
                fat = _fat_partition_config()
            except Exception:
                log.debug("config on a FAT partition could not be read", exc_info=True)
                fat = None
            if fat:
                paths.insert(0, fat)
    try:
        if slot is not None:
            cp.read_string(slot[0], source=slot[1])
            source = slot[1] + " (ISO config slot)"
        else:
            for p in paths:
                if p and os.path.isfile(p):
                    cp.read(p, encoding="utf-8")
                    source = p
                    break
    except (configparser.Error, UnicodeDecodeError) as exc:
        log.error("config not readable, using what could be read: %s", exc)

    def get(section, key, kind="str"):
        """Value from the config; the built-in default when it is not valid."""
        sec = cp[section]
        try:
            return {"str": sec.get, "int": sec.getint, "float": sec.getfloat, "bool": sec.getboolean}[kind](key)
        except ValueError:
            default = DEFAULTS[section][key]
            log.warning("invalid %s.%s = %r, using %s", section, key, sec.get(key), default)
            return {"str": str, "int": int, "float": float, "bool": lambda v: v.lower() in ("1", "yes", "true", "on")}[
                kind
            ](default)

    try:
        fingerprint = tls.normalize(get("server", "fingerprint"))
    except ValueError:
        log.error(
            "server.fingerprint %r is not a SHA-256 fingerprint: not connecting to any server",
            get("server", "fingerprint"),
        )
        fingerprint = None
    hosts = [h.strip() for h in get("server", "hosts").replace(",", " ").split()] or [get("server", "host")]
    return ClientConfig(
        fingerprint=fingerprint,
        hosts=hosts,
        port=get("server", "port", "int"),
        token=get("server", "token"),
        discovery=get("server", "discovery", "bool"),
        discovery_timeout=get("server", "discovery_timeout", "float"),
        retry_interval=get("server", "retry_interval", "float"),
        wifi_ssid=_unhex(get("wifi", "ssid_hex")) or get("wifi", "ssid"),
        wifi_psk=_unhex(get("wifi", "psk_hex")) or get("wifi", "psk"),
        # the server sends its length; this one is for tests without a server
        stress_seconds=STRESS_SECONDS,
        bluetooth_scan_seconds=get("checks", "bluetooth_scan_seconds", "int"),
        assumed_load_watts=get("checks", "assumed_load_watts", "float"),
        battery_update_interval=get("checks", "battery_update_interval", "int"),
        critical_temp_c=get("checks", "critical_temp_c", "float"),
        shred_exclude_usb=get("shred", "exclude_usb", "bool"),
        source=source,
    )
