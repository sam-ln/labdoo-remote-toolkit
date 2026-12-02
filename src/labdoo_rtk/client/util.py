import logging
import os
import shutil
import subprocess
import sys

log = logging.getLogger(__name__)

IS_LINUX = sys.platform.startswith("linux")
IS_WINDOWS = sys.platform == "win32"


def clean_env():
    """Environment for child processes.

    PyInstaller sets LD_LIBRARY_PATH to its bundle directory, which breaks
    system binaries like smartctl or nmcli. Restore the original value.
    """
    env = dict(os.environ)
    if getattr(sys, "frozen", False):
        orig = env.get("LD_LIBRARY_PATH_ORIG")
        if orig is not None:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    env.setdefault("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin")
    for p in ("/usr/sbin", "/sbin"):
        if p not in env["PATH"].split(os.pathsep):
            env["PATH"] += os.pathsep + p
    env["LC_ALL"] = "C"
    return env


_said = set()


def info_once(logger, msg, *args):
    """INFO the first time this exact line comes up, DEBUG after that, so the
    log window does not repeat the same status on every reconnect."""
    text = msg % args if args else msg
    if text in _said:
        logger.debug(msg, *args)
    else:
        _said.add(text)
        logger.info(msg, *args)


def which(name):
    return shutil.which(name, path=clean_env()["PATH"])


def run(cmd, timeout=30, check=False, input=None):
    """Run a command, return (rc, stdout, stderr). Never raises on failure."""
    if isinstance(cmd, str):
        args = cmd
        shell = True
    else:
        args = list(cmd)
        shell = False
        if not which(args[0]) and not os.path.exists(args[0]):
            return 127, "", f"{args[0]}: not found"
    try:
        p = subprocess.run(
            args,
            shell=shell,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=clean_env(),
            input=input,
            errors="replace",
        )
        _log_cmd(cmd, p.returncode, p.stdout, p.stderr)
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        cmdlog.debug("$ %s -> timeout after %s s", _fmt(cmd), timeout)
        return 124, "", "timeout"
    except OSError as exc:
        cmdlog.debug("$ %s -> %s", _fmt(cmd), exc)
        return 126, "", str(exc)


cmdlog = logging.getLogger("labdoo_rtk.cmd")


def _fmt(cmd):
    return cmd if isinstance(cmd, str) else " ".join(cmd)


def _log_cmd(cmd, rc, out, err):
    if not cmdlog.isEnabledFor(logging.DEBUG):
        return
    text = " | ".join(x.strip() for x in (out, err) if x and x.strip())
    text = " / ".join(text.splitlines())
    if len(text) > 400:
        text = text[:400] + " ..."
    cmdlog.debug("$ %s -> rc=%s%s", _fmt(cmd), rc, f": {text}" if text else "")


def read_file(path, default=None):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def read_int(path, default=None):
    v = read_file(path)
    if v is None:
        return default
    try:
        return int(v)
    except ValueError:
        return default


JUNK_VALUES = {
    "",
    "none",
    "null",
    "n/a",
    "na",
    "not applicable",
    "not specified",
    "to be filled by o.e.m.",
    "to be filled by oem",
    "default string",
    "system serial number",
    "system product name",
    "system manufacturer",
    "system version",
    "0123456789",
    "123456789",
    "00000000",
    "0000000000",
    "000000000000",
    "invalid",
    "unknown",
    "oem",
    "o.e.m.",
    "chassis serial number",
    "base board serial number",
    "type1productconfigid",
    "sku",
}


def clean_dmi(value):
    if value is None:
        return None
    v = value.strip().strip("\x00").strip()
    if v.lower() in JUNK_VALUES:
        return None
    if set(v) <= {"0", " ", "-", "F", "f", "X", "x", "."}:
        return None
    return v
