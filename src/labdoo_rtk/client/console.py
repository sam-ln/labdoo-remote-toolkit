"""Console in the log window: a status line, the client log, an input line.

``labdoo-rtk-client --console`` runs as the desktop user. It follows the log
file and sends commands to the client service over its control socket, so
they work without a server. Commands run in the background: a wipe and the
tests can run at the same time. Missing parameters are asked for in the
input line; with all parameters given nothing is asked. Program names
(zzzfm, connman, gparted, ...) open the program; any other program on the
PATH runs with its output in the log.
"""

import asyncio
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys

from ..common import fmt
from ..common import jobs as J
from . import control, shred

log = logging.getLogger(__name__)

LOG_FILE = "/tmp/labdoo-rtk-client.log"
DEBUG_LOG_FILE = "/tmp/labdoo-rtk-client-debug.log"
KEEP_LINES = 3000  # lines of log kept in the window

_CYAN, _RED, _YELLOW, _DIM, _BOLD, _RESET = "\033[36m", "\033[31m", "\033[33m", "\033[2m", "\033[1m", "\033[0m"


class Command:
    def __init__(self, name, args, text, aliases=()):
        self.name, self.args, self.text, self.aliases = name, args, text, aliases


COMMANDS = [
    Command("help", "[command]", "list the commands, or explain one", ("?",)),
    Command("status", "", "server connection and what runs on this laptop"),
    Command("test", "", "run all hardware checks and tests", ("tests", "recheck")),
    Command(
        "shred", "[all|<drive>...] [random|zeros] [<passes>] [shutdown|stay-on] [ssd-erase]", "wipe drives", ("wipe",)
    ),
    Command(
        "install",
        "[<image folder>|no-image] [<package .txt>|no-package] [to <disk>] [hostname <name>] "
        "[no-check] [shutdown|stay-on]",
        "install a Labdoo image and language package from a drive on this laptop",
    ),
    Command("pause", "", "pause the wipe or installation; resume goes on from there"),
    Command("resume", "", "go on with the paused wipe or installation"),
    Command("cancel", "", "cancel the running or paused wipe or installation"),
    Command("stop", "", "stop the running tests"),
    Command("connect", "[<IP>[:<port>]|auto]", "use this server, or find it on the network again (auto)"),
    Command("disconnect", "", "leave the server; this laptop works on its own"),
    Command("reconnect", "", "connect to the server again"),
    Command("shutdown", "", "switch the laptop off", ("poweroff",)),
    Command("restart", "", "restart the laptop", ("reboot",)),
    Command("exit", "", "close this window (the client keeps running; reopen with labdoo-rtk-log)", ("quit",)),
]
BY_NAME = {c.name: c for c in COMMANDS} | {a: c for c in COMMANDS for a in c.aliases}

SHRED_WORDS = {
    "all": "every drive that may be wiped",
    "random": "random data (Labdoo standard)",
    "zeros": "zeros",
    "shutdown": "switch off when done",
    "stay-on": "stay on when done",
    "ssd-erase": "also the SSD's built-in erase",
    "zero-pass": "a last pass with zeros",
}
INSTALL_WORDS = {
    "no-image": "only the language package",
    "no-package": "only the image",
    "to": "the disk to install on",
    "hostname": "name of the laptop",
    "no-check": "do not read the written image back",
    "check": "read the written image back (default)",
    "shutdown": "switch off when done",
    "stay-on": "stay on when done",
}
JOB_NAME = {J.WIPE: "wipe", J.INSTALL: "installation", J.TESTS: "tests"}
KEEP_NAME = "labdoo-000xxxxx"  # as on the server: leave the image's hostname


# ---------------------------------------------------------------- programs


def _terminal(cmd):
    """Run a text program in its own terminal window."""
    for term in ("lxterminal", "x-terminal-emulator", "xterm"):
        if _which(term):
            return [term, "-e"] + cmd
    return None


def _which(name):
    return shutil.which(name) or shutil.which(name, path="/usr/sbin:/sbin:/usr/local/sbin")


def _desktop_exec(name):
    """Exec line of /usr/share/applications/NAME.desktop (it knows how the
    distribution starts the program, e.g. with a root password prompt)."""
    try:
        with open(f"/usr/share/applications/{name}.desktop") as f:
            for line in f:
                if line.startswith("Exec="):
                    cmd = [a for a in shlex.split(line[5:].strip()) if not (a.startswith("%") and len(a) == 2)]
                    return cmd if cmd and _which(cmd[0]) else None
    except (OSError, ValueError):
        pass
    return None


def _first(*candidates):
    for c in candidates:
        cmd = c() if callable(c) else c
        if cmd and _which(cmd[0]):
            return cmd
    return None


# name: (aliases, description, how to find the command)
PROGRAMS = {
    "connman": (
        ("cmst",),
        "network and Wi-Fi settings",
        lambda: _first(lambda: _desktop_exec("cmst"), ["cmst"], ["connman-gtk"]),
    ),
    "zzzfm": (("files", "zzfm"), "file manager", lambda: _first(["zzzfm"], ["spacefm"], ["pcmanfm"], ["thunar"])),
    "terminal": (
        ("lxterminal",),
        "terminal window",
        lambda: _first(["lxterminal"], ["x-terminal-emulator"], ["xterm"]),
    ),
    "gparted": ((), "partitions and drives", lambda: _first(lambda: _desktop_exec("gparted"), ["gparted"])),
    "gsmartcontrol": (
        ("smart",),
        "drive health",
        lambda: _first(lambda: _desktop_exec("gsmartcontrol"), ["gsmartcontrol"]),
    ),
    "htop": (
        ("tasks", "top"),
        "running programs, CPU and memory",
        lambda: _first(lambda: _which("htop") and _terminal(["htop"]), lambda: _terminal(["top"])),
    ),
    "sound": (
        ("alsamixer", "pavucontrol"),
        "volume and speakers",
        lambda: _first(["pavucontrol"], lambda: _which("alsamixer") and _terminal(["alsamixer"])),
    ),
    "browser": (
        ("firefox",),
        "web browser",
        lambda: _first(["x-www-browser"], ["firefox-esr"], ["firefox"], ["chromium"]),
    ),
    "debuglog": ((), "the full client log", lambda: _terminal(["less", "+F", DEBUG_LOG_FILE])),
}
PROGRAM_OF = {n: n for n in PROGRAMS} | {a: n for n, (al, _t, _f) in PROGRAMS.items() for a in al}


def available_programs():
    """{name: (text, command)} of the programs found on this laptop."""
    out = {}
    for name, (_aliases, text, find) in PROGRAMS.items():
        try:
            cmd = find()
        except Exception:
            log.debug("looking for %s failed", name, exc_info=True)
            cmd = None
        if cmd:
            out[name] = (text, cmd)
    return out


def _env():
    from .util import clean_env

    return clean_env()


def launch(cmd):
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        env=_env(),
    )


# ---------------------------------------------------------------- parsing


def parse_shred(tokens, drive_names):
    """Words after "shred" -> (options, errors). Keys only for what was
    given: disks ("all" or list), pattern, passes, shutdown, secure_erase,
    zero_pass."""
    o, errors = {}, []
    for tok in tokens:
        t = tok.lower()
        name = os.path.basename(t)
        if t == "all":
            o["disks"] = "all"
        elif name in drive_names:
            if o.get("disks") != "all":
                o.setdefault("disks", [])
                if name not in o["disks"]:
                    o["disks"].append(name)
        elif t in ("random", "zeros", "zero"):
            o["pattern"] = "zeros" if t.startswith("zero") else "random"
        elif t.isdigit():
            if 1 <= int(t) <= 35:
                o["passes"] = int(t)
            else:
                errors.append(f"passes must be 1 to 35, not {t}")
        elif t in ("shutdown", "off", "poweroff"):
            o["shutdown"] = True
        elif t in ("stay-on", "stayon", "no-shutdown", "on"):
            o["shutdown"] = False
        elif t == "ssd-erase":
            o["secure_erase"] = True
        elif t == "no-ssd-erase":
            o["secure_erase"] = False
        elif t == "zero-pass":
            o["zero_pass"] = True
        elif t.startswith(("sd", "nvme", "mmcblk", "hd", "vd", "/dev/")):
            errors.append(f"not a drive to wipe: {tok}")
        else:
            errors.append(f"unknown: {tok}")
    return o, errors


def parse_install(tokens, disk_names):
    """Words after "install" -> (options, errors). image/package: a path or
    None (no-image, no-package); disk, hostname, shutdown."""
    o, errors = {}, []
    it = iter(tokens)
    for tok in it:
        t = tok.lower()
        if t == "no-image":
            o["image"] = None
        elif t == "no-package":
            o["package"] = None
        elif t in ("to", "on", "disk"):
            nxt = next(it, None)
            if nxt is None:
                errors.append(f"{t} needs a disk, e.g. {t} sda")
            elif os.path.basename(nxt) in disk_names:
                o["disk"] = os.path.basename(nxt)
            else:
                errors.append(f"not a disk to install on: {nxt}")
        elif t == "hostname":
            nxt = next(it, None)
            if nxt is None:
                errors.append("hostname needs a name, e.g. hostname labdoo-000067212")
            elif valid_hostname(nxt):
                o["hostname"] = nxt
            else:
                errors.append(f"not a valid hostname: {nxt}")
        elif t in ("shutdown", "off", "poweroff"):
            o["shutdown"] = True
        elif t in ("stay-on", "stayon", "no-shutdown"):
            o["shutdown"] = False
        elif t in ("no-check", "nocheck", "no-verify"):
            o["verify"] = False
        elif t in ("check", "verify"):
            o["verify"] = True
        elif tok.startswith(("/", ".", "~")):
            path = os.path.expanduser(tok)
            if os.path.isdir(path):
                o["image"] = path
            elif os.path.isfile(path):
                o["package"] = path
            else:
                errors.append(f"not found: {tok}")
        elif t in disk_names:
            o["disk"] = t
        else:
            errors.append(f"unknown: {tok}")
    return o, errors


def valid_hostname(name):
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", name or "") is not None


def parse_address(text):
    """ "10.0.0.5", "10.0.0.5:47810", "10.0.0.5 47810", "auto" -> (host, port or None)."""
    words = text.split()
    if not words:
        return "", None
    host, port = words[0], (words[1] if len(words) > 1 else None)
    if port is None and host.count(":") == 1:
        host, port = host.split(":")
    if port is not None and not str(port).isdigit():
        raise ValueError(f"not a port: {port}")
    return host, int(port) if port is not None else None


def disk_line(d):
    model = f" {d['model']}" if d.get("model") else ""
    return f"{d['name']} {d.get('size') or '?'} {d.get('type') or ''}{model}".strip()


def _job_text(job, act):
    act = act or {}
    if job == "info":
        return "reading the information"
    if job == "tests":
        detail = act.get("detail") or ""
        if act.get("stage") == "stress_test":
            detail = f"stress test {detail}"
        return "testing" + (f": {detail}" if detail else "")
    p = act.get("progress")
    left = fmt.fmt_duration(act.get("eta"))
    step = install_step(act.get("install")) if job == "install" else ""
    return (
        ("wiping" if job == "wipe" else "installing")
        + (f" {p * 100:.0f} %" if isinstance(p, (int, float)) else "")
        + (f" ({step})" if step else "")
        + (f", {left} left" if left else "")
    )


def install_step(info):
    """'step 3/6 checking sda2 40 %' from the installer's progress info."""
    if not isinstance(info, dict) or not info.get("step") or info.get("step") == "done":
        return ""
    text = info["step"]
    if isinstance(info.get("step_fraction"), (int, float)):
        text += f" {info['step_fraction'] * 100:.0f} %"
    if info.get("phase_no") and info.get("phases"):
        text = f"step {info['phase_no']}/{info['phases']} {text}"
    return text


def server_text(st):
    if st.get("configured") is False:
        return "Local only - not set up for a server"
    if st.get("offline"):
        return "Server - disconnected (reconnect connects again)"
    if st.get("connected"):
        return f"Server {st.get('server')} - connected"
    if st.get("override"):
        return f"Server {st['override']} - not connected"
    if st.get("server"):
        return f"Server - not connected, trying {st['server']}"
    return "Server - not connected, looking for it"


def status_bar(st):
    """The line at the top of the window."""
    if st is None:
        return "Client service not running"
    parts = [server_text(st)] + [_job_text(j, (st.get("activity") or {}).get(j)) for j in st.get("jobs") or []]
    return "   ".join(parts)


def status_lines(st):
    lines = [f"server     {server_text(st)}", f"laptop     {st.get('serial')}, client {st.get('version')}"]
    addrs = st.get("addresses") or {}
    lines.append("network    " + (", ".join(f"{k} {' '.join(v)}" for k, v in sorted(addrs.items())) or "no address"))
    running = [_job_text(j, (st.get("activity") or {}).get(j)) for j in st.get("jobs") or []]
    lines.append("running    " + (", ".join(running) or "nothing"))
    if st.get("paused"):
        lines.append(f"paused     {JOB_NAME.get(st['paused'], st['paused'])} (resume goes on, cancel drops it)")
    done = ["tested" if st.get("tested") else "not tested"]
    if st.get("wiped") is not None:
        done.append("wiped" if st["wiped"] else "wipe failed")
    lines.append("results    " + ", ".join(done))
    return lines


# ---------------------------------------------------------------- service


def socket_path():
    for p in control.SOCKETS:
        if os.path.exists(p):
            return p
    return None


class ServiceError(Exception):
    pass


async def request(req, timeout=None):
    """Send one request, return the last answer (result or cmd_done)."""
    path = socket_path()
    if path is None:
        raise ServiceError("the client service is not running yet")
    try:
        reader, writer = await asyncio.open_unix_connection(path)
    except PermissionError:
        raise ServiceError(f"no access to {path}") from None
    except OSError as exc:
        raise ServiceError(f"the client service does not answer ({exc.strerror or exc})") from None
    try:
        writer.write(json.dumps(req).encode() + b"\n")
        await writer.drain()
        while True:
            line = await (asyncio.wait_for(reader.readline(), timeout) if timeout else reader.readline())
            if not line:
                raise ServiceError("the client service ended the connection")
            ev = json.loads(line)
            if ev.get("type") in ("result", "cmd_done"):
                return ev
    finally:
        writer.close()


# ---------------------------------------------------------------- console


class Console:
    def __init__(self, ask=None, say=None, launch_fn=launch):
        self.ask = ask  # async (question, choices, default, hint, paths=False) -> answer
        self.say = say or (lambda text, color="": print(f"{color}{text}{_RESET if color else ''}"))
        self.launch = launch_fn
        self.drive_names = set()
        self.programs = available_programs()
        self.tasks = set()

    def info(self, text):
        self.say(text, _CYAN)

    def error(self, text):
        self.say(text, _RED)

    # ---------------------------------------------- input line helpers

    def hint(self, text):
        words = text.split()
        if not words:
            return "Tab completes   help: all commands   program names open the program, e.g. zzzfm"
        first = words[0].lower()
        cmd = BY_NAME.get(first)
        if cmd is not None:
            return f"{cmd.name} {cmd.args}  - {cmd.text}" if cmd.args else f"{cmd.name}  - {cmd.text}"
        prog = PROGRAM_OF.get(first)
        if prog:
            return f"{prog}  - opens: {PROGRAMS[prog][1]}"
        if len(words) == 1 and not text.endswith(" "):
            names = [n for n, _t in self.completions(text)]
            if names:
                return "  ".join(names[:12])
        path = _which(words[0])
        if path:
            return f"runs {path}, its output appears above"
        return f"unknown command {words[0]} - help lists the commands"

    def completions(self, text):
        """[(word, description)] for the word being typed."""
        words = text.split()
        if not words or (len(words) == 1 and not text.endswith(" ")):
            prefix = words[0].lower() if words else ""
            out = [(c.name, c.text) for c in COMMANDS if c.name.startswith(prefix)]
            out += [(n, t) for n, (t, _c) in self.programs.items() if n.startswith(prefix)]
            if prefix:
                out += [
                    (a, PROGRAMS[n][1])
                    for a, n in PROGRAM_OF.items()
                    if a != n and a.startswith(prefix) and n in self.programs
                ]
            return out
        cmd = BY_NAME.get(words[0].lower())
        current = "" if text.endswith(" ") else words[-1].lower()
        if cmd is None:
            return []
        options = []
        if cmd.name == "shred":
            options = [(n, "drive") for n in sorted(self.drive_names)] + list(SHRED_WORDS.items()) + [("3", "passes")]
        elif cmd.name == "install":
            if current.startswith(("/", "~", ".")):
                return _path_completions(words[-1])
            options = list(INSTALL_WORDS.items())
        elif cmd.name == "connect":
            options = [("auto", "find the server on the network")]
        elif cmd.name == "help":
            options = [(c.name, c.text) for c in COMMANDS]
        used = {w.lower() for w in words[1:]}
        return [(w, t) for w, t in options if w.startswith(current) and (w not in used or w == current)]

    # ---------------------------------------------- commands

    async def handle(self, line):
        """Run one input line. Returns False for exit."""
        words = line.split()
        if not words:
            return True
        cmd = BY_NAME.get(words[0].lower())
        try:
            if cmd is None:
                await self.program(line)
                return True
            if cmd.name == "exit":
                return False
            await getattr(self, "cmd_" + cmd.name)(words[1:])
        except ServiceError as exc:
            self.error(str(exc))
        except (KeyboardInterrupt, EOFError, asyncio.CancelledError):
            self.info("cancelled")
        return True

    def background(self, title, req, done_text="done"):
        """Send a command and report its end without blocking the input
        (done_text None: nothing on success, e.g. when only the start is confirmed)."""

        async def run():
            try:
                done = await request(req)
            except ServiceError as exc:
                self.error(f"{title}: {exc}")
                return
            if done.get("error"):
                self.error(f"{title}: {done['error']}")
            elif done.get("rc") not in (0, None):
                self.error(f"{title}: ended with code {done.get('rc')}")
            elif done_text:
                self.info(f"{title}: {done_text}")

        return self._spawn(run())

    def _spawn(self, coro):
        task = asyncio.ensure_future(coro)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    async def program(self, line):
        """A program name: open it (known programs) or run it and show its output."""
        try:
            argv = shlex.split(line)
        except ValueError as exc:
            self.error(str(exc))
            return
        name = PROGRAM_OF.get(argv[0].lower())
        if name:
            self.programs = available_programs()
            if name not in self.programs:
                self.error(f"{argv[0]} is not installed here")
                return
            try:
                self.launch(self.programs[name][1] + argv[1:])
                self.info(f"opening {argv[0]}")
            except OSError as exc:
                self.error(f"could not open {argv[0]}: {exc}")
            return
        if not _which(argv[0]):
            self.error(f"unknown command {argv[0]} - help lists the commands")
            return
        self._spawn(self.run_program(argv))

    async def run_program(self, argv):
        try:
            proc = await asyncio.create_subprocess_exec(
                _which(argv[0]),
                *argv[1:],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=_env(),
                start_new_session=True,
            )
        except OSError as exc:
            self.error(f"{argv[0]}: {exc}")
            return
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            self.say(line.decode(errors="replace").rstrip("\n"))
        rc = await proc.wait()
        if rc:
            self.error(f"{argv[0]}: exit code {rc}")

    async def cmd_help(self, args):
        if args:
            cmd = BY_NAME.get(args[0].lower())
            if cmd is None:
                self.error(f"unknown command {args[0]}")
                return
            self.info(f"{cmd.name} {cmd.args}".strip() + f"  - {cmd.text}")
            if cmd.aliases:
                self.info("also: " + ", ".join(cmd.aliases))
            if cmd.name == "shred":
                for w, t in SHRED_WORDS.items():
                    self.info(f"  {w:<10} {t}")
                self.info("  <drive>    e.g. sda or nvme0n1; <passes> 1 to 35 (Labdoo standard: 3)")
                self.info("  missing parts are asked for; shred sda zeros 1 stay-on asks nothing")
            if cmd.name == "install":
                self.info("  <image folder>   a folder with a Clonezilla image, e.g. .../GENERIC_images/<image>")
                self.info("  <package .txt>   a language package, e.g. .../wiki-archive/content_list/<name>.txt")
                for w, t in INSTALL_WORDS.items():
                    self.info(f"  {w:<16} {t}")
                self.info("  install alone looks for images and language packages on the drives and lets you choose")
            return
        width = max(len(c.name) for c in COMMANDS)
        for c in COMMANDS:
            self.info(f"{c.name:<{width}}  {c.text}")
        self.info("Programs: " + ", ".join(f"{n} ({t})" for n, (t, _c) in self.programs.items()))
        self.info("Other program names run the program and show its output.")
        self.info(
            "Tab completes; help <command> shows the parameters; Ctrl+C cancels a question; PageUp/PageDown scroll."
        )

    async def cmd_status(self, args):
        st = await request({"op": "status"}, timeout=10)
        for line in status_lines(st):
            self.info(line)

    async def cmd_test(self, args):
        self.background("tests", {"op": "run", "action": "recheck"}, done_text="started")

    async def cmd_shutdown(self, args):
        await self._power("shutdown", "Shut down")

    async def cmd_restart(self, args):
        await self._power("reboot", "Restart")

    async def _power(self, action, verb):
        st = await request({"op": "status"}, timeout=10)
        busy = [j for j in st.get("jobs") or [] if j in ("wipe", "install")]
        if busy:
            what = (
                "A wipe is running; it stops (the server can resume it later)."
                if busy[0] == "wipe"
                else "An installation is running; it stops (the server can resume it later)."
            )
            if not _yes(await self.ask(f"{what} {verb} anyway? ", ["yes", "no"], "no", "yes or no")):
                self.info("cancelled")
                return
        self.background(verb.lower(), {"op": "run", "action": action})

    async def cmd_stop(self, args):
        st = await request({"op": "status"}, timeout=10)
        if J.TESTS not in (st.get("jobs") or []) and J.INFO not in (st.get("jobs") or []):
            if any(j in J.EXCLUSIVE for j in st.get("jobs") or []):
                self.info("no tests running; pause or cancel halts a wipe or installation")
            else:
                self.info("no tests running")
            return
        self.background("stop tests", {"op": "run", "action": "stop_tests"})

    async def _halt(self, how):
        st = await request({"op": "status"}, timeout=10)
        job = next((j for j in st.get("jobs") or [] if j in J.EXCLUSIVE), None)
        if job is None and how == "cancel" and st.get("paused"):
            job = st["paused"]
        if job is None:
            self.info(
                "no wipe or installation running"
                + (" (the paused one goes on with resume)" if st.get("paused") else "")
            )
            return
        name = JOB_NAME[job]
        if (
            how == "cancel"
            and job == J.WIPE
            and not _yes(
                await self.ask("Cancel the wipe? The drives stay only partly wiped. ", ["yes", "no"], "no", "yes or no")
            )
        ):
            self.info("not cancelled")
            return
        done = "paused - resume goes on from here" if how == "pause" else "cancelled"
        self.background(f"{how} {name}", {"op": "run", "action": how}, done_text=done)

    async def cmd_pause(self, args):
        await self._halt("pause")

    async def cmd_cancel(self, args):
        await self._halt("cancel")

    async def cmd_resume(self, args):
        st = await request({"op": "status"}, timeout=10)
        if not st.get("paused"):
            self.info("nothing paused on this laptop")
            return
        busy = await self._busy("resume")
        if busy:
            self.error(busy)
            return
        name = JOB_NAME[st["paused"]]
        self.background(
            name,
            {"op": "run", "action": "resume"},
            done_text="all drives wiped" if st["paused"] == J.WIPE else "installed",
        )

    async def cmd_disconnect(self, args):
        await self._connection("disconnect")

    async def cmd_reconnect(self, args):
        await self._connection("reconnect")

    async def _connection(self, op):
        res = await request({"op": op}, timeout=10)
        if res.get("error"):
            self.error(res["error"])
        else:
            self.info(res.get("text") or "ok")

    async def cmd_connect(self, args):
        text = " ".join(args)
        if not args:
            text = await self.ask(
                "Server address: ", ["auto"], "auto", "IP or IP:port, auto = find the server on the network"
            )
        try:
            host, port = parse_address(text)
        except ValueError as exc:
            self.error(str(exc))
            return
        res = await request({"op": "connect", "host": host, "port": port}, timeout=10)
        if res.get("error"):
            self.error(res["error"])
        else:
            self.info(res.get("text") or "ok")

    async def load_drives(self):
        res = await request({"op": "drives"}, timeout=60)
        self.drive_names = {d["name"] for d in res.get("disks") or [] if d.get("target")}
        return res

    async def _busy(self, what):
        """Error text when a wipe or installation runs already (one at a time)."""
        st = await request({"op": "status"}, timeout=10)
        for job in st.get("jobs") or []:
            if job in ("wipe", "install"):
                return f"{what} not possible: {'a wipe' if job == 'wipe' else 'an installation'} is running"
        return None

    async def cmd_shred(self, args):
        busy = await self._busy("wipe")
        if busy:
            self.error(busy)
            return
        res = await self.load_drives()
        disks = res.get("disks") or []
        targets = [d for d in disks if d.get("target")]
        o, errors = parse_shred(args, self.drive_names)
        if errors:
            for e in errors:
                self.error(e)
            if res.get("refused"):
                self.error(f"wipe not possible: {res['refused']}")
            return
        if res.get("refused"):
            self.error(f"wipe not possible: {res['refused']}")
            return
        asked = False
        if "disks" not in o:
            asked = True
            for d in disks:
                self.info(f"  {disk_line(d)}" + (f"  (not wiped: {d['why']})" if not d.get("target") else ""))
            while True:
                answer = await self.ask(
                    "Which drives? ",
                    ["all"] + sorted(self.drive_names),
                    "all",
                    "Enter = all drives that may be wiped, or names, e.g. sda",
                )
                got, errs = parse_shred(answer.split() or ["all"], self.drive_names)
                if errs or "disks" not in got or set(got) - {"disks"}:
                    self.error("; ".join(errs) or "names of drives, or all")
                    continue
                o["disks"] = got["disks"]
                break
        chosen = targets if o["disks"] == "all" else [d for d in targets if d["name"] in o["disks"]]
        if "pattern" not in o:
            asked = True
            o["pattern"] = await self._choice("Random data or zeros? ", ["random", "zeros"], "random")
        if "passes" not in o:
            asked = True
            while True:
                answer = await self.ask("How many passes? ", ["1", "3"], "3", "1 to 35, Labdoo standard: 3")
                if answer.isdigit() and 1 <= int(answer) <= 35:
                    o["passes"] = int(answer)
                    break
                self.error("a number from 1 to 35")
        if asked and "secure_erase" not in o and any(d.get("type") == "SSD" for d in chosen):
            o["secure_erase"] = _yes(await self._choice("Also use the SSD's built-in erase? ", ["yes", "no"], "no"))
        if "shutdown" not in o:
            asked = True
            o["shutdown"] = _yes(await self._choice("Shut down when done? ", ["yes", "no"], "no"))
        params = {
            "passes": o["passes"],
            "pattern": o["pattern"],
            "shutdown": o["shutdown"],
            "secure_erase": bool(o.get("secure_erase")),
            "zero_pass": bool(o.get("zero_pass")),
        }
        if o["disks"] != "all":
            params["disks"] = o["disks"]
        names = ", ".join(d["name"] for d in chosen)
        what = f"{names} with {shred.describe(shred.options(params))}" + (", then shut down" if o["shutdown"] else "")
        if asked and not _yes(
            await self.ask(
                f"Wipe {what}? Everything on the drives is lost. ", ["yes", "no"], "no", "yes starts the wipe"
            )
        ):
            self.info("cancelled")
            return
        self.info(f"wiping {what}")
        self.background("shred", {"op": "run", "action": "shred", "params": params})

    async def cmd_install(self, args):
        busy = await self._busy("installation")
        if busy:
            self.error(busy)
            return
        res = await request({"op": "drives"}, timeout=60)
        disks = [d for d in res.get("disks") or [] if d.get("why") != "boot drive"]
        o, errors = parse_install(args, {d["name"] for d in disks})
        if errors:
            for e in errors:
                self.error(e)
            return
        asked = False
        media_disk, roots = None, None
        if "image" not in o and "package" not in o:
            # nothing named: look on the drives and let the user choose
            asked = True
            chosen = await self._pick_media()
            if chosen is None:
                return
            root, media_disk, image_plan, content_plan = chosen
            plan = {"image": image_plan, "content": content_plan}
        else:
            for key, question, hint in (
                ("image", "Image folder: ", "a folder with a Clonezilla image, or none"),
                ("package", "Language package: ", "a list file in wiki-archive/content_list, or none"),
            ):
                if key not in o:
                    asked = True
                    answer = await self.ask(question, ["none"], "none", hint, paths=True)
                    o[key] = None if answer.lower() in ("", "none") else os.path.expanduser(answer)
            if not o["image"] and not o["package"]:
                self.info("nothing to install")
                return
            self.info("reading " + " and ".join(p for p in (o["image"], o["package"]) if p))
            got = await request({"op": "scan_paths", "image": o["image"], "package": o["package"]}, timeout=600)
            if got.get("error"):
                self.error(got["error"])
                return
            root, plan, roots = got["media"], got["plan"], got.get("roots")
        image, package = plan.get("image"), plan.get("content")
        candidates = [d for d in disks if d["name"] != media_disk]
        if "disk" not in o:
            asked = True
            if not candidates:
                self.error("no disk to install on")
                return
            for d in candidates:
                self.info(f"  {disk_line(d)}")
            default = next((d["name"] for d in candidates if d.get("transport") != "usb"), candidates[0]["name"])
            names = [d["name"] for d in candidates]
            while True:
                answer = await self.ask("Install on which disk? ", names, default, "everything on it is replaced")
                if answer in names:
                    o["disk"] = answer
                    break
                self.error("one of: " + " ".join(names))
        elif o["disk"] == media_disk:
            self.error(f"the image and language package are on {media_disk}; choose another disk")
            return
        if image and "hostname" not in o:
            asked = True
            while True:
                answer = await self.ask(
                    "Hostname: ",
                    [KEEP_NAME],
                    KEEP_NAME,
                    "labdoo- and the 9-digit Labdoo ID, e.g. labdoo-000067212; Enter keeps the image's name",
                )
                if valid_hostname(answer):
                    o["hostname"] = answer
                    break
                self.error("letters, digits and -, up to 63")
        if "shutdown" not in o:
            asked = True
            o["shutdown"] = _yes(await self._choice("Shut down when done? ", ["yes", "no"], "no"))
        from ..common import content

        disk = next((d for d in disks if d["name"] == o["disk"]), {})
        what = " and ".join(x for x in ((image or {}).get("name"), (package or {}).get("list")) if x)
        gb = content.min_disk_gb((package or {}).get("list"))
        size = _size_gb(disk.get("size"))
        warn = f" The language package needs at least {gb} GB." if gb and size and size < gb else ""
        if asked:
            q = (
                f"Install {what} on {o['disk']}? Everything on {o['disk']} is lost.{warn} "
                if image
                else f"Install {what} into the system on {o['disk']}?{warn} "
            )
            if not _yes(await self.ask(q, ["yes", "no"], "no", "yes starts the installation")):
                self.info("cancelled")
                return
        elif warn:
            self.error(warn.strip())
        params = {
            "plan": plan,
            "disk": o["disk"],
            "hostname": o.get("hostname") or KEEP_NAME,
            "shutdown": o["shutdown"],
            "source": "drive",
            "media": root,
            "verify": o.get("verify", True),
        }
        if roots:
            params["media_roots"] = roots  # the image and the package on different drives
        self.info(
            f"installing {what} on {o['disk']}" + ("" if o.get("verify", True) or not image else ", without the check")
        )
        self.background("install", {"op": "run", "action": "install", "params": params})

    async def _pick_media(self):
        """(root, disk, image plan, content plan) chosen from the drives, or None."""
        self.info("looking for Labdoo images and language packages on the drives ...")
        res = await request({"op": "media"}, timeout=600)
        media = [m for m in res.get("media") or [] if m.get("images") or m.get("lists")]
        if not media:
            self.error(
                "no Labdoo images or language packages found on the drives; plug in the drive, "
                "or give the paths: install <image folder> <package .txt>"
            )
            return None
        if len(media) == 1:
            m = media[0]
        else:
            for i, m in enumerate(media, 1):
                self.info(f"  {i}  {_media_line(m)}")
            m = media[await self._number("Which drive? ", len(media), 1)]
        self.info(f"on {_media_line(m)}:")
        image = None
        if m.get("images"):
            for i, img in enumerate(m["images"], 1):
                self.info(f"  {i}  {img['name']}")
            n = await self._number("Image (number, or none)? ", len(m["images"]), 1, none=True)
            image = None if n is None else m["images"][n]
        lst = None
        if m.get("lists"):
            for i, x in enumerate(m["lists"], 1):
                missing = f"  ({len(x['missing'])} files missing)" if x.get("missing") else ""
                self.info(f"  {i}  {x['list']}{missing}")
            n = await self._number(
                "Language package (number, or none)? ", len(m["lists"]), 1 if len(m["lists"]) == 1 else None, none=True
            )
            if n is not None:
                x = m["lists"][n]
                lst = {"list": x["list"], "langs": x["langs"], "missing": x.get("missing") or []}
        if not image and not lst:
            self.info("nothing to install")
            return None
        return m["root"], m.get("disk"), image, lst

    async def _number(self, question, count, default, none=False):
        choices = [str(i) for i in range(1, count + 1)] + (["none"] if none else [])
        hint = f"1 to {count}" + (", or none" if none else "")
        while True:
            answer = (await self.ask(question, choices, str(default) if default else None, hint)).lower()
            if none and answer == "none":
                return None
            if answer.isdigit() and 1 <= int(answer) <= count:
                return int(answer) - 1
            self.error(hint)

    async def _choice(self, question, choices, default):
        while True:
            answer = (await self.ask(question, choices, default, " or ".join(choices))).lower()
            matches = [c for c in choices if c.startswith(answer)] if answer else [default]
            if len(matches) == 1:
                return matches[0]
            self.error(" or ".join(choices))


def _media_line(m):
    where = " ".join(x for x in (m.get("device"), m.get("label"), f"({m['fstype']})" if m.get("fstype") else None) if x)
    return (
        f"{where}: {len(m.get('images') or [])} image(s), {len(m.get('lists') or [])} language package(s)"
        f" in {m.get('root')}"
    )


def _size_gb(text):
    """ "500 GB" -> 500.0 (sizes as fmt.fmt_bytes writes them)."""
    try:
        n, unit = (text or "").split()
        return float(n) * {"TB": 1000, "GB": 1, "MB": 0.001}.get(unit, 0)
    except ValueError:
        return None


def _path_completions(current):
    path = os.path.expanduser(current)
    folder, start = os.path.split(path)
    try:
        names = sorted(os.listdir(folder or "/"))
    except OSError:
        return []
    out = []
    for n in names:
        if n.startswith(start) and not n.startswith("."):
            full = os.path.join(folder, n)
            shown = current[: len(current) - len(start)] + n
            is_dir = os.path.isdir(full)
            out.append((shown + ("/" if is_dir else ""), "folder" if is_dir else "file"))
    return out[:200]


def _yes(answer):
    return (answer or "").strip().lower() in ("y", "yes", "j", "ja")


# ---------------------------------------------------------------- terminal


async def follow(path, out, stop=None, poll=0.3):
    """Pass the file from the start and then each new line, like tail -F."""
    f, ino, pending = None, None, ""
    while stop is None or not stop.is_set():
        try:
            st = os.stat(path)
            if f is None or st.st_ino != ino or st.st_size < f.tell():
                if f is not None:
                    f.close()
                f, ino, pending = open(path, errors="replace"), st.st_ino, ""  # noqa: SIM115
            chunk = f.read()
        except OSError:
            chunk = ""
        if chunk:
            pending += chunk
            *lines, pending = pending.split("\n")
            for line in lines:
                out(line)
        else:
            await asyncio.sleep(poll)


def plain_follow(path):
    """Without a terminal or prompt_toolkit: only the log."""
    try:
        asyncio.run(follow(path, lambda line: print(line, flush=True)))
    except KeyboardInterrupt:
        pass
    return 0


class Screen:
    """Full-screen layout: status line, log, input line, hint line."""

    def __init__(self, console):
        from prompt_toolkit.application import Application
        from prompt_toolkit.buffer import Buffer
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.data_structures import Point
        from prompt_toolkit.formatted_text import ANSI, to_formatted_text
        from prompt_toolkit.history import InMemoryHistory
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import Float, FloatContainer, HSplit, Layout, VSplit, Window
        from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
        from prompt_toolkit.layout.menus import CompletionsMenu
        from prompt_toolkit.styles import Style

        self.ANSI, self.to_ft, self.Point = ANSI, to_formatted_text, Point
        self.console = console
        self.lines = []  # formatted text per log line
        self.scroll = 0  # lines above the end
        self.status = None
        self.question = None  # (future, text, choices, hint, paths, default)
        screen = self

        class Words(Completer):
            def get_completions(self, document, complete_event):
                text = document.text_before_cursor
                current = "" if not text or text.endswith(" ") else text.split()[-1]
                for word, meta in screen.completions(text):
                    yield Completion(word, start_position=-len(current), display_meta=meta)

        self.buffer = Buffer(
            completer=Words(),
            complete_while_typing=True,
            history=InMemoryHistory(),
            multiline=False,
            accept_handler=self._accept,
        )
        self.log_window = Window(
            FormattedTextControl(self._log_text, focusable=False, get_cursor_position=self._log_cursor),
            wrap_lines=True,
            always_hide_cursor=True,
        )
        kb = KeyBindings()

        @kb.add("c-c")
        def _cancel(event):
            if self.question and not self.question[0].done():
                self.question[0].set_exception(KeyboardInterrupt())
            self.buffer.reset()

        @kb.add("c-d")
        def _ignore(event):
            pass

        @kb.add("pageup")
        def _up(event):
            self.scroll = min(max(0, len(self.lines) - 1), self.scroll + max(1, self._height() - 3))

        @kb.add("pagedown")
        def _down(event):
            self.scroll = max(0, self.scroll - max(1, self._height() - 3))

        body = HSplit(
            [
                Window(
                    FormattedTextControl(lambda: [("class:status", " " + status_bar(self.status))]),
                    height=1,
                    style="class:status",
                ),
                self.log_window,
                VSplit(
                    [
                        Window(FormattedTextControl(self._prompt_text), dont_extend_width=True, height=1),
                        Window(BufferControl(self.buffer), height=1),
                    ]
                ),
                Window(
                    FormattedTextControl(lambda: [("class:hint", " " + self._hint_text())]),
                    height=1,
                    style="class:hint",
                ),
            ]
        )
        menu = Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=10, scroll_offset=1))
        self.app = Application(
            layout=Layout(FloatContainer(body, floats=[menu]), focused_element=self.buffer),
            key_bindings=kb,
            full_screen=True,
            mouse_support=False,
            style=Style.from_dict(
                {
                    "status": "bg:#d84600 #ffffff bold",
                    "hint": "bg:#3a3a3a #d0d0d0",
                    "prompt": "bold",
                    "question": "#e0b000 bold",
                    "completion-menu.completion.current": "bg:#d84600 #ffffff",
                }
            ),
        )

    # -- log

    def add(self, text):
        for line in text.split("\n"):
            self.lines.append(self.to_ft(self.ANSI(line.expandtabs())))
            if self.scroll:
                self.scroll += 1  # keep the view while scrolled up
        if len(self.lines) > KEEP_LINES:
            del self.lines[: len(self.lines) - KEEP_LINES]
            self.scroll = min(self.scroll, len(self.lines) - 1)
        self.app.invalidate()

    def say(self, text, color=""):
        self.add(f"{color}{text}{_RESET if color else ''}")

    def _log_text(self):
        out = []
        for i, frag in enumerate(self.lines):
            if i:
                out.append(("", "\n"))
            out.extend(frag)
        return out

    def _log_cursor(self):
        return self.Point(0, max(0, len(self.lines) - 1 - self.scroll))

    def _height(self):
        info = self.log_window.render_info
        return info.window_height if info else 20

    # -- input line

    def _prompt_text(self):
        if self.question:
            text, default = self.question[1], self.question[5]
            return [("class:question", f"{text}[{default}] " if default else text)]
        return [("class:prompt", "labdoo> ")]

    def _hint_text(self):
        if self.scroll:
            return "scrolled up - PageDown goes back to the end"
        if self.question:
            return (self.question[3] or "") + "   (Ctrl+C cancels)"
        return self.console.hint(self.buffer.text)

    def completions(self, text):
        if self.question:
            if self.question[4] and text.strip().startswith(("/", "~", ".")):
                return _path_completions(text.strip())
            return [(w, "") for w in self.question[2] if w.startswith(text.strip().lower())]
        return self.console.completions(text)

    def _accept(self, buf):
        text = buf.text
        if self.question:
            if not self.question[0].done():
                self.question[0].set_result(text)
            return False
        self.scroll = 0
        if text.strip():
            self.say(f"labdoo> {text.strip()}", _BOLD)
        self.console._spawn(self._run(text))
        return False

    async def _run(self, text):
        if not await self.console.handle(text):
            self.app.exit()

    async def ask(self, text, choices, default, hint, paths=False):
        if self.question:
            raise ServiceError("answer the open question first")
        fut = asyncio.get_running_loop().create_future()
        self.question = (fut, text, list(choices or []), hint, paths, default)
        self.buffer.reset()
        self.app.invalidate()
        try:
            answer = await fut
        finally:
            self.question = None
            self.app.invalidate()
        self.say(f"{text}{answer.strip() or default or ''}", _YELLOW)
        return answer.strip() or (default or "")

    async def poll_status(self):
        while True:
            try:
                self.status = await request({"op": "status"}, timeout=3)
            except (ServiceError, OSError, ValueError, asyncio.TimeoutError):
                self.status = None
            self.app.invalidate()
            await asyncio.sleep(1)


def main():
    try:
        import prompt_toolkit  # noqa: F401
    except ImportError:
        return plain_follow(LOG_FILE)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return plain_follow(LOG_FILE)
    import signal

    # Ctrl+C is a key here (cancels a question, clears the line); it must
    # never close the window
    signal.signal(signal.SIGINT, signal.SIG_IGN)

    async def run():
        console = Console()
        screen = Screen(console)
        console.say, console.ask = screen.say, screen.ask
        stop = asyncio.Event()

        async def drives():
            try:
                await console.load_drives()
            except (ServiceError, asyncio.TimeoutError):
                pass

        tasks = [
            asyncio.ensure_future(follow(LOG_FILE, screen.add, stop)),
            asyncio.ensure_future(screen.poll_status()),
            asyncio.ensure_future(drives()),
        ]
        try:
            await screen.app.run_async()
        finally:
            stop.set()
            for t in tasks:
                t.cancel()

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
