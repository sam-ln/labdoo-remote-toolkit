"""Console in the log window: the client log above, an input line below.

``labdoo-rtk-client --console`` runs as the desktop user. It follows the log
file and sends commands to the client service over its control socket, so
they work without a server. Commands run in the background: a wipe and the
tests can run at the same time. Missing parameters are asked for in the
input line; with all parameters given nothing is asked.
"""

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys

from ..common import fmt
from . import control, shred

LOG_FILE = "/tmp/labdoo-rtk-client.log"
DEBUG_LOG_FILE = "/tmp/labdoo-rtk-client-debug.log"

_CYAN, _RED, _YELLOW, _DIM, _BOLD, _RESET = "\033[36m", "\033[31m", "\033[33m", "\033[2m", "\033[1m", "\033[0m"


class Command:
    def __init__(self, name, args, text, aliases=()):
        self.name, self.args, self.text, self.aliases = name, args, text, aliases


COMMANDS = [
    Command("help", "[command]", "list the commands, or explain one", ("?",)),
    Command("status", "", "server connection and what runs on this laptop"),
    Command("test", "", "run all hardware checks and tests", ("tests", "recheck")),
    Command("shred", "[all|<drive>...] [random|zeros] [<passes>] [shutdown|stay-on] [ssd-erase]",
            "wipe drives", ("wipe",)),
    Command("stop", "[tests|shred|install]", "stop running tests, a wipe or an installation"),
    Command("connect", "[<IP>[:<port>]|auto]", "use this server, or find it on the network again (auto)"),
    Command("open", "[<program>]", "open a program, e.g. connman or files"),
    Command("shutdown", "", "switch the laptop off", ("poweroff",)),
    Command("restart", "", "restart the laptop", ("reboot",)),
    Command("exit", "", "close this window (the client keeps running; reopen with labdoo-rtk-log)", ("quit",)),
]
BY_NAME = {c.name: c for c in COMMANDS} | {a: c for c in COMMANDS for a in c.aliases}

SHRED_WORDS = {"all": "every drive that may be wiped", "random": "random data (Labdoo standard)", "zeros": "zeros",
               "shutdown": "switch off when done", "stay-on": "stay on when done",
               "ssd-erase": "also the SSD's built-in erase", "zero-pass": "a last pass with zeros"}
STOP_WORDS = {"tests": "the hardware tests", "shred": "the wipe", "install": "the installation"}
JOB_OF = {"tests": "tests", "shred": "wipe", "wipe": "wipe", "install": "install"}
STOP_ACTION = {"tests": "stop_tests", "wipe": "stop_shred", "install": "stop_install"}


# ---------------------------------------------------------------- programs

def _terminal(cmd):
    """Run a text program in its own terminal window."""
    for term, flag in (("lxterminal", "-e"), ("x-terminal-emulator", "-e"), ("xterm", "-e")):
        if _which(term):
            return [term, flag] + cmd
    return None


def _which(name):
    return shutil.which(name) or shutil.which(name, path="/usr/sbin:/sbin:/usr/local/sbin")


def _desktop_exec(name):
    """Exec line of /usr/share/applications/NAME.desktop (it knows how the
    distribution starts the program, e.g. with a root password prompt)."""
    path = f"/usr/share/applications/{name}.desktop"
    try:
        with open(path) as f:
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


PROGRAMS = {
    "connman": ("network and Wi-Fi settings", lambda: _first(lambda: _desktop_exec("cmst"), ["cmst"], ["connman-gtk"])),
    "files": ("file manager (zzzFM)", lambda: _first(["zzzfm"], ["spacefm"], ["pcmanfm"], ["thunar"])),
    "terminal": ("terminal window", lambda: _first(["lxterminal"], ["x-terminal-emulator"], ["xterm"])),
    "gparted": ("partitions and drives", lambda: _first(lambda: _desktop_exec("gparted"), ["gparted"])),
    "smart": ("drive health (GSmartControl)", lambda: _first(lambda: _desktop_exec("gsmartcontrol"), ["gsmartcontrol"])),
    "tasks": ("running programs, CPU and memory (htop)",
              lambda: _first(lambda: _which("htop") and _terminal(["htop"]), lambda: _terminal(["top"]))),
    "sound": ("volume and speakers", lambda: _first(["pavucontrol"], lambda: _which("alsamixer") and _terminal(["alsamixer"]))),
    "browser": ("web browser", lambda: _first(["x-www-browser"], ["firefox-esr"], ["firefox"], ["chromium"])),
    "debuglog": ("the full client log", lambda: _terminal(["less", "+F", DEBUG_LOG_FILE])),
}


def available_programs():
    """{name: (text, command)} of the programs found on this laptop."""
    out = {}
    for name, (text, find) in PROGRAMS.items():
        try:
            cmd = find()
        except Exception:
            cmd = None
        if cmd:
            out[name] = (text, cmd)
    return out


def launch(cmd):
    from .util import clean_env

    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, env=clean_env())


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


def parse_address(text):
    """"10.0.0.5", "10.0.0.5:47810", "10.0.0.5 47810", "auto" -> (host, port or None)."""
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


def status_lines(st):
    if st.get("connected"):
        server = f"connected to {st.get('server')}"
    elif st.get("server"):
        server = f"not connected (trying {st.get('server')})"
    else:
        server = "not connected (looking for the server)"
    if st.get("override"):
        server += f", set by connect to {st['override']}"
    lines = [f"server     {server}", f"laptop     {st.get('serial')}, client {st.get('version')}"]
    addrs = st.get("addresses") or {}
    lines.append("network    " + (", ".join(f"{k} {' '.join(v)}" for k, v in sorted(addrs.items())) or "no address"))
    jobs = st.get("jobs") or []
    running = []
    for j in jobs:
        if j == "tests":
            running.append("tests")
        else:
            p = st.get("progress")
            left = fmt.fmt_duration(st.get("eta"))
            running.append(("wipe" if j == "wipe" else "installation")
                           + (f" {p * 100:.0f} %" if isinstance(p, (int, float)) else "")
                           + (f", {left} left" if left else ""))
    lines.append("running    " + (", ".join(running) or "nothing"))
    lines.append(f"stage      {st.get('stage') or '-'}")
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
        self.ask = ask  # async (question, choices, default, hint) -> answer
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
            return "Tab completes   help: all commands   exit: close this window"
        cmd = BY_NAME.get(words[0].lower())
        if cmd is None:
            names = [c.name for c in COMMANDS if c.name.startswith(words[0].lower())]
            return ("commands: " + " ".join(names)) if names else f"unknown command {words[0]} - help lists the commands"
        return f"{cmd.name} {cmd.args}  - {cmd.text}" if cmd.args else f"{cmd.name}  - {cmd.text}"

    def completions(self, text):
        """[(word, description)] for the word being typed."""
        words = text.split()
        if not words or (len(words) == 1 and not text.endswith(" ")):
            prefix = words[0].lower() if words else ""
            return [(c.name, c.text) for c in COMMANDS if c.name.startswith(prefix)]
        cmd = BY_NAME.get(words[0].lower())
        current = "" if text.endswith(" ") else words[-1].lower()
        options = []
        if cmd is None:
            return []
        if cmd.name == "shred":
            options = [(n, "drive") for n in sorted(self.drive_names)] + list(SHRED_WORDS.items()) + [("3", "passes")]
        elif cmd.name == "stop":
            options = list(STOP_WORDS.items())
        elif cmd.name == "open":
            options = [(n, t) for n, (t, _c) in self.programs.items()]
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
        if cmd is None:
            self.error(f"unknown command {words[0]} - help lists the commands")
            return True
        args = words[1:]
        if cmd.name == "exit":
            return False
        try:
            await getattr(self, "cmd_" + cmd.name)(args)
        except ServiceError as exc:
            self.error(str(exc))
        except (KeyboardInterrupt, EOFError, asyncio.CancelledError):
            self.info("cancelled")
        return True

    def background(self, title, req):
        """Send a command and report its end without blocking the input."""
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
            else:
                self.info(f"{title}: done")

        task = asyncio.ensure_future(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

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
                self.info("  missing parts are asked for, e.g. shred sda zeros 1 stay-on asks nothing")
            if cmd.name == "open":
                for n, (t, _c) in self.programs.items():
                    self.info(f"  {n:<10} {t}")
            return
        width = max(len(c.name) for c in COMMANDS)
        for c in COMMANDS:
            self.info(f"{c.name:<{width}}  {c.text}" + (f"   ({c.name} {c.args})" if c.args else ""))
        self.info("Tab completes; commands run in the background; Ctrl+C cancels a question.")

    async def cmd_status(self, args):
        st = await request({"op": "status"}, timeout=10)
        for line in status_lines(st):
            self.info(line)

    async def cmd_test(self, args):
        self.info("tests started")
        self.background("tests", {"op": "run", "action": "recheck"})

    async def cmd_shutdown(self, args):
        await self._power("shutdown", "Shut down")

    async def cmd_restart(self, args):
        await self._power("reboot", "Restart")

    async def _power(self, action, verb):
        st = await request({"op": "status"}, timeout=10)
        busy = [j for j in st.get("jobs") or [] if j in ("wipe", "install")]
        if busy:
            what = "A wipe" if busy[0] == "wipe" else "An installation"
            if not _yes(await self.ask(f"{what} is running. {verb} anyway? ", ["yes", "no"], "no", "yes or no")):
                self.info("cancelled")
                return
        self.background(verb.lower(), {"op": "run", "action": action})

    async def cmd_stop(self, args):
        st = await request({"op": "status"}, timeout=10)
        jobs = st.get("jobs") or []
        if args:
            job = JOB_OF.get(args[0].lower())
            if job is None:
                self.error(f"stop what? {args[0]} - tests, shred or install")
                return
        elif not jobs:
            self.info("nothing is running")
            return
        elif len(jobs) == 1:
            job = jobs[0]
        else:
            names = ["shred" if j == "wipe" else j for j in jobs]
            answer = await self.ask("Stop what? ", names, names[0], " or ".join(names))
            job = JOB_OF.get(answer.lower())
            if job is None:
                self.error(f"not running: {answer}")
                return
        if job not in jobs:
            self.info({"tests": "no tests running", "wipe": "no wipe running", "install": "no installation running"}[job])
            return
        self.background(f"stop {'shred' if job == 'wipe' else job}", {"op": "run", "action": STOP_ACTION[job]})

    async def cmd_connect(self, args):
        text = " ".join(args)
        if not args:
            text = await self.ask("Server address: ", ["auto"], "auto", "IP or IP:port, auto = find the server on the network")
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

    async def cmd_open(self, args):
        self.programs = available_programs()
        if not self.programs:
            self.error("none of the programs is installed")
            return
        name = args[0].lower() if args else None
        if name is None:
            for n, (t, _c) in self.programs.items():
                self.info(f"  {n:<10} {t}")
            name = (await self.ask("Open which program? ", list(self.programs), None, " ".join(self.programs))).lower()
        if name not in self.programs:
            known = ", ".join(self.programs)
            self.error(f"{name} is not installed here" if name in PROGRAMS else f"unknown program {name} - {known}")
            return
        try:
            self.launch(self.programs[name][1])
            self.info(f"opening {name}")
        except OSError as exc:
            self.error(f"could not open {name}: {exc}")

    async def load_drives(self):
        res = await request({"op": "drives"}, timeout=60)
        self.drive_names = {d["name"] for d in res.get("disks") or [] if d.get("target")}
        return res

    async def cmd_shred(self, args):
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
                answer = await self.ask("Which drives? ", ["all"] + sorted(self.drive_names), "all",
                                        "Enter = all drives that may be wiped, or names, e.g. sda")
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
        params = {"passes": o["passes"], "pattern": o["pattern"], "shutdown": o["shutdown"],
                  "secure_erase": bool(o.get("secure_erase")), "zero_pass": bool(o.get("zero_pass"))}
        if o["disks"] != "all":
            params["disks"] = o["disks"]
        names = ", ".join(d["name"] for d in chosen)
        what = f"{names} with {shred.describe(shred.options(params))}" + (", then shut down" if o["shutdown"] else "")
        if asked and not _yes(await self.ask(f"Wipe {what}? Everything on the drives is lost. ", ["yes", "no"], "no",
                                             "yes starts the wipe")):
            self.info("cancelled")
            return
        self.info(f"wiping {what}")
        self.background("shred", {"op": "run", "action": "shred", "params": params})

    async def _choice(self, question, choices, default):
        while True:
            answer = (await self.ask(question, choices, default, " or ".join(choices))).lower()
            matches = [c for c in choices if c.startswith(answer)] if answer else [default]
            if len(matches) == 1:
                return matches[0]
            self.error(" or ".join(choices))


def _yes(answer):
    return (answer or "").strip().lower() in ("y", "yes", "j", "ja")


# ---------------------------------------------------------------- terminal

async def follow(path, out, stop=None, poll=0.3):
    """Print the file from the start and then each new line, like tail -F."""
    f, ino, pending = None, None, ""
    while stop is None or not stop.is_set():
        try:
            st = os.stat(path)
            if f is None or st.st_ino != ino or st.st_size < f.tell():
                if f is not None:
                    f.close()
                f, ino, pending = open(path, errors="replace"), st.st_ino, ""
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


def main():
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.completion import Completer, Completion
        from prompt_toolkit.formatted_text import ANSI
        from prompt_toolkit.patch_stdout import patch_stdout
    except ImportError:
        return plain_follow(LOG_FILE)
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return plain_follow(LOG_FILE)

    class Words(Completer):
        def __init__(self, fn):
            self.fn = fn

        def get_completions(self, document, complete_event):
            text = document.text_before_cursor
            current = "" if not text or text.endswith(" ") else text.split()[-1]
            for word, meta in self.fn(text):
                yield Completion(word, start_position=-len(current), display_meta=meta)

    console = Console()
    question = {"hint": None}
    main_session = PromptSession(
        completer=Words(console.completions), complete_while_typing=True,
        bottom_toolbar=lambda: console.hint(main_session.default_buffer.text))
    ask_session = PromptSession(bottom_toolbar=lambda: question["hint"] or "")

    async def ask(text, choices, default, hint):
        question["hint"] = (hint or "") + "   (Ctrl+C cancels)"
        shown = f"{text}[{default}] " if default else text
        words = list(choices or [])
        answer = await ask_session.prompt_async(
            ANSI(f"{_YELLOW}{shown}{_RESET}"),
            completer=Words(lambda t: [(w, "") for w in words if w.startswith(t.strip().lower())]),
            complete_while_typing=True)
        return answer.strip() or (default or "")

    console.ask = ask

    async def run():
        stop = asyncio.Event()
        with patch_stdout(raw=True):
            print(f"{_DIM}Labdoo Remote Toolkit Client - log {LOG_FILE}{_RESET}\n")
            tail = asyncio.ensure_future(follow(LOG_FILE, print, stop))
            try:
                await console.load_drives()
            except ServiceError:
                pass
            while True:
                try:
                    line = await main_session.prompt_async(ANSI(f"{_BOLD}labdoo>{_RESET} "))
                except KeyboardInterrupt:
                    continue
                except EOFError:
                    console.info("exit closes this window")
                    await asyncio.sleep(0.5)
                    continue
                if not await console.handle(line):
                    break
            stop.set()
            tail.cancel()

    import signal

    # Ctrl+C cancels a question or clears the line (prompt_toolkit reads it
    # as a key); between prompts it must not close the window
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
