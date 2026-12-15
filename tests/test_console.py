"""Console in the client's log window and the client's control socket."""

import asyncio

import pytest

from labdoo_rtk.client import console, control

DRIVES = {
    "disks": [
        {"name": "sda", "size": "500 GB", "type": "HDD", "model": "WD", "target": True, "why": None},
        {"name": "nvme0n1", "size": "256 GB", "type": "SSD", "model": None, "target": True, "why": None},
        {"name": "sdb", "size": "16 GB", "type": "USB", "model": None, "target": False, "why": "boot drive"},
    ],
    "refused": None,
}


def test_parse_shred():
    names = {"sda", "nvme0n1"}
    o, err = console.parse_shred(["sda", "/dev/nvme0n1", "zeros", "1", "stay-on"], names)
    assert not err and o == {"disks": ["sda", "nvme0n1"], "pattern": "zeros", "passes": 1, "shutdown": False}
    o, err = console.parse_shred(["all", "shutdown", "ssd-erase"], names)
    assert o == {"disks": "all", "shutdown": True, "secure_erase": True}
    _o, err = console.parse_shred(["sdb", "99", "fast"], names)
    assert err == ["not a drive to wipe: sdb", "passes must be 1 to 35, not 99", "unknown: fast"]


def test_parse_address():
    assert console.parse_address("10.0.0.5") == ("10.0.0.5", None)
    assert console.parse_address("10.0.0.5:4000") == ("10.0.0.5", 4000)
    assert console.parse_address("10.0.0.5 4000") == ("10.0.0.5", 4000)
    assert console.parse_address("auto") == ("auto", None)
    with pytest.raises(ValueError):
        console.parse_address("10.0.0.5:x")


def test_completions_and_hints():
    c = console.Console(say=lambda *a: None)
    c.drive_names = {"sda"}
    c.programs = {"connman": ("network", ["cmst"]), "zzzfm": ("file manager", ["zzzfm"])}
    assert [w for w, _t in c.completions("s")] == ["status", "shred", "stop", "shutdown"]
    assert [w for w, _t in c.completions("re")] == ["resume", "reconnect", "restart"]
    assert ("zzzfm", "file manager") in c.completions("z") and ("zzfm", "file manager") in c.completions("zz")
    assert ("cmst", "network and Wi-Fi settings") in c.completions("cm")
    assert ("sda", "drive") in c.completions("shred ")
    assert [w for w, _t in c.completions("shred sda ra")] == ["random"]
    assert "sda" not in [w for w, _t in c.completions("shred sda ")]  # given already
    assert c.hint("zzzfm") == "zzzfm  - opens: file manager"
    assert c.hint("ls -l").startswith("runs ")
    assert [w for w, _t in c.completions("install no-")] == ["no-image", "no-package", "no-check"]
    assert c.hint("shred").startswith("shred [all|<drive>...]")
    assert "unknown command" in c.hint("xyz")
    assert "help" in c.hint("")


class Fake:
    """Console with scripted answers and a recorded service."""

    def __init__(self, monkeypatch, answers=(), status=None):
        self.said, self.asked, self.sent = [], [], []
        self.answers = list(answers)
        self.status = status or {"jobs": []}

        async def ask(question, choices, default, hint, paths=False):
            self.asked.append(question)
            return (self.answers.pop(0) if self.answers else "") or default or ""

        async def request(req, timeout=None):
            self.sent.append(req)
            if req["op"] == "media":
                return {"type": "result", "media": MEDIA}
            if req["op"] == "scan_paths":
                return {
                    "type": "result",
                    "media": "/m",
                    "plan": {
                        "image": {"name": "img"} if req["image"] else None,
                        "content": {"list": "de_150", "langs": []} if req["package"] else None,
                    },
                }
            if req["op"] == "drives":
                return dict(DRIVES, type="result")
            if req["op"] == "status":
                return dict(self.status, type="result")
            if req["op"] == "connect":
                return {"type": "result", "text": f"connecting to {req['host']}"}
            return {"type": "cmd_done", "rc": 0, "error": None}

        monkeypatch.setattr(console, "request", request)
        self.c = console.Console(ask=ask, say=lambda text, color="": self.said.append(text), launch_fn=self.sent.append)

    def run(self, line):
        async def go():
            await self.c.handle(line)
            await asyncio.gather(*list(self.c.tasks))

        asyncio.run(go())

    def runs(self):
        return [r for r in self.sent if isinstance(r, dict) and r.get("op") == "run"]


def test_shred_with_all_parameters_asks_nothing(monkeypatch):
    f = Fake(monkeypatch)
    f.run("shred sda zeros 1 stay-on")
    assert f.asked == []
    assert f.runs() == [
        {
            "op": "run",
            "action": "shred",
            "params": {
                "passes": 1,
                "pattern": "zeros",
                "shutdown": False,
                "secure_erase": False,
                "zero_pass": False,
                "disks": ["sda"],
            },
        }
    ]
    assert "shred: done" in f.said


def test_shred_asks_missing_parts_with_defaults(monkeypatch):
    f = Fake(monkeypatch, answers=["", "", "", "", "", "yes"])  # all defaults, then confirm
    f.run("wipe")
    assert f.asked == [
        "Which drives? ",
        "Random data or zeros? ",
        "How many passes? ",
        "Also use the SSD's built-in erase? ",
        "Shut down when done? ",
        "Wipe sda, nvme0n1 with 3x random data? Everything on the drives is lost. ",
    ]
    params = f.runs()[0]["params"]
    assert params == {"passes": 3, "pattern": "random", "shutdown": False, "secure_erase": False, "zero_pass": False}
    assert any("sdb 16 GB" in s and "boot drive" in s for s in f.said)


def test_shred_only_missing_question_and_cancel(monkeypatch):
    f = Fake(monkeypatch, answers=["no", "no"])
    f.run("shred sda random 3")  # only the shutdown is missing; no SSD chosen
    assert f.asked[0] == "Shut down when done? " and f.asked[1].startswith("Wipe sda with 3x random data?")
    assert f.runs() == [] and "cancelled" in f.said


def test_shred_rejects_wrong_drive(monkeypatch):
    f = Fake(monkeypatch, answers=["sdb", "sda", "z", "2", "yes", "y"])
    f.run("shred")
    assert any("not a drive to wipe: sdb" in s for s in f.said)
    assert f.runs()[0]["params"] | {} == {
        "passes": 2,
        "pattern": "zeros",
        "shutdown": True,
        "secure_erase": False,
        "zero_pass": False,
        "disks": ["sda"],
    }


def test_stop_power_connect_open(monkeypatch):
    f = Fake(monkeypatch, status={"jobs": ["tests"]})
    f.run("stop")  # one job running: no question
    assert f.asked == [] and f.runs()[-1]["action"] == "stop_tests"
    f.status = {"jobs": ["wipe"]}
    f.run("stop")
    assert "no tests running; pause or cancel halts a wipe or installation" in f.said
    f.run("pause")
    assert f.runs()[-1]["action"] == "pause"
    f.answers = ["no"]
    f.run("cancel")  # a wipe: asked first
    assert f.runs()[-1]["action"] == "pause" and "not cancelled" in f.said
    f.answers = ["yes"]
    f.run("cancel")
    assert f.runs()[-1]["action"] == "cancel"
    f.answers = ["no"]
    f.run("shutdown")  # a wipe runs: asked, declined
    assert f.runs()[-1]["action"] == "cancel"
    f.status = {"jobs": [], "paused": "install"}
    f.run("pause")
    assert any("the paused one goes on with resume" in x for x in f.said)
    f.run("resume")
    assert f.runs()[-1]["action"] == "resume"
    f.run("cancel")  # an installation: no question
    assert f.runs()[-1]["action"] == "cancel"
    f.status = {"jobs": []}
    f.run("resume")
    assert "nothing paused on this laptop" in f.said
    f.run("disconnect")
    assert {"op": "disconnect"} in f.sent
    f.status = {"jobs": []}
    f.run("restart")
    assert f.runs()[-1]["action"] == "reboot"
    f.run("connect 10.0.0.9:4000")
    assert {"op": "connect", "host": "10.0.0.9", "port": 4000} in f.sent and "connecting to 10.0.0.9" in f.said
    monkeypatch.setattr(console, "available_programs", lambda: {"connman": ("network", ["cmst"])})
    f.run("connman")
    assert ["cmst"] in f.sent and "opening connman" in f.said
    f.run("cmst")
    assert f.sent.count(["cmst"]) == 2
    f.run("gparted")
    assert "gparted is not installed here" in f.said


def test_other_programs_run_with_output(monkeypatch):
    f = Fake(monkeypatch)
    f.run("echo hello world")
    assert "hello world" in f.said
    f.run("false")
    assert "false: exit code 1" in f.said
    f.run("no-such-program-xyz")
    assert any("unknown command no-such-program-xyz" in s for s in f.said)


MEDIA = [
    {
        "root": "/m/labdoo",
        "disk": "sdb",
        "device": "/dev/sdb1",
        "label": "LABDOO",
        "fstype": "exfat",
        "images": [{"name": "ubuntu-labdoo", "path": "GENERIC_images/ubuntu-labdoo"}],
        "lists": [
            {"list": "de_150", "langs": [{"lang": "de", "items": []}], "missing": []},
            {"list": "en_150", "langs": [{"lang": "en", "items": []}], "missing": []},
        ],
    }
]
INSTALL_DRIVES = {
    "disks": [
        {"name": "sda", "size": "500 GB", "type": "HDD", "transport": "sata", "target": True, "why": None},
        {"name": "sdb", "size": "1 TB", "type": "HDD", "transport": "usb", "target": False, "why": "USB drive"},
        {"name": "sdc", "size": "16 GB", "type": "USB", "transport": "usb", "target": False, "why": "boot drive"},
    ]
}


def test_install_from_the_drive_interactive(monkeypatch):
    f = Fake(monkeypatch, answers=["", "2", "", "labdoo-000067212", "", "yes"])
    monkeypatch.setitem(DRIVES, "disks", INSTALL_DRIVES["disks"])
    f.run("install")
    assert f.asked == [
        "Image (number, or none)? ",
        "Language package (number, or none)? ",
        "Install on which disk? ",
        "Hostname: ",
        "Shut down when done? ",
        "Install ubuntu-labdoo and en_150 on sda? Everything on sda is lost. ",
    ]
    p = f.runs()[0]["params"]
    assert p["disk"] == "sda" and p["media"] == "/m/labdoo" and p["source"] == "drive"  # not sdb: the content is there
    assert p["plan"]["image"]["name"] == "ubuntu-labdoo" and p["plan"]["content"]["list"] == "en_150"
    assert p["hostname"] == "labdoo-000067212" and p["shutdown"] is False


def test_install_with_paths_asks_nothing(monkeypatch, tmp_path):
    img = tmp_path / "img"
    img.mkdir()
    lst = tmp_path / "de_150.txt"
    lst.write_text("x")
    f = Fake(monkeypatch)
    monkeypatch.setitem(DRIVES, "disks", INSTALL_DRIVES["disks"])
    f.run(f"install {img} {lst} to sda hostname labdoo-00000001 shutdown")
    assert f.asked == []
    assert {"op": "scan_paths", "image": str(img), "package": str(lst)} in f.sent
    p = f.runs()[0]["params"]
    assert p["disk"] == "sda" and p["hostname"] == "labdoo-00000001" and p["shutdown"] is True and p["media"] == "/m"
    f.run("install no-image /nowhere.txt to sdc")
    assert "not found: /nowhere.txt" in f.said and "not a disk to install on: sdc" in f.said


def test_install_content_only_asks_rest(monkeypatch, tmp_path):
    lst = tmp_path / "de_150.txt"
    lst.write_text("x")
    f = Fake(monkeypatch, answers=["", "", "", "yes"])
    monkeypatch.setitem(DRIVES, "disks", INSTALL_DRIVES["disks"])
    f.run(f"install {lst}")
    assert f.asked == [
        "Image folder: ",
        "Install on which disk? ",
        "Shut down when done? ",
        "Install de_150 into the system on sda? ",
    ]  # no hostname without an image
    assert f.runs()[0]["params"]["plan"]["image"] is None


def test_wipe_and_install_not_together(monkeypatch):
    f = Fake(monkeypatch, status={"jobs": ["tests", "install"]})
    f.run("shred all random 3 stay-on")
    assert "wipe not possible: an installation is running" in f.said
    f.status = {"jobs": ["wipe"]}
    f.run("install")
    assert "installation not possible: a wipe is running" in f.said
    assert f.runs() == []


def test_help_and_unknown(monkeypatch):
    f = Fake(monkeypatch)
    f.run("help")
    assert any(s.startswith("shred") for s in f.said)
    f.run("frobnicate")
    assert any("unknown command frobnicate" in s for s in f.said)
    assert asyncio.run(f.c.handle("exit")) is False


def test_status_bar():
    assert console.status_bar(None) == "Client service not running"
    assert console.status_bar({"configured": False, "jobs": []}) == "Local only - not set up for a server"
    bar = console.status_bar(
        {
            "configured": True,
            "connected": True,
            "server": "10.0.0.5:47810",
            "jobs": ["tests", "wipe"],
            "activity": {
                "tests": {"stage": "stress_test", "detail": "30/60s"},
                "wipe": {"stage": "shredding", "progress": 0.5, "eta": None},
            },
        }
    )
    assert bar == "Server 10.0.0.5:47810 - connected   testing: stress test 30/60s   wiping 50 %"
    assert console.status_bar({"jobs": ["install"], "activity": {"install": {"progress": 0.19}}}).endswith(
        "installing 19 %"
    )


def test_status_lines():
    lines = console.status_lines(
        {
            "connected": False,
            "server": "10.0.0.5:47810",
            "serial": "S",
            "version": "1",
            "addresses": {"wlan0": ["10.0.0.7"]},
            "jobs": ["tests", "wipe"],
            "activity": {"wipe": {"progress": 0.5, "eta": 3600}},
            "stage": "wiping: sda 50%",
            "tested": False,
            "wiped": None,
        }
    )
    assert lines[0] == "server     Server - not connected, trying 10.0.0.5:47810"
    assert lines[3].startswith("running    testing, wiping") and "left" in lines[3]


def test_follow_reads_new_lines_and_restarts(tmp_path):
    p = tmp_path / "log"
    p.write_text("a\nb\n")
    got = []

    async def go():
        stop = asyncio.Event()
        t = asyncio.ensure_future(console.follow(str(p), got.append, stop, poll=0.01))
        await asyncio.sleep(0.05)
        with open(p, "a") as f:
            f.write("c\npart")
        await asyncio.sleep(0.05)
        p.unlink()
        p.write_text("new\n")  # client restarted: a new file
        await asyncio.sleep(0.05)
        stop.set()
        await t

    asyncio.run(go())
    assert got == ["a", "b", "c", "new"]


def test_control_socket_with_the_client(tmp_path, monkeypatch):
    from labdoo_rtk.client import config, main, shred

    monkeypatch.setattr(main.system, "serial_number", lambda: ("SER", "dmi"))
    client = main.Client(config.load(str(tmp_path / "none.ini")))
    path = str(tmp_path / "c.sock")
    monkeypatch.setattr(control, "SOCKETS", (path,))
    monkeypatch.setattr(
        main.storage,
        "list_disks",
        lambda ex: [
            {
                "name": "sda",
                "size": "1 GB",
                "type": "HDD",
                "model": None,
                "transport": "sata",
                "is_boot_device": False,
                "shred_target": True,
            },
            {
                "name": "sdb",
                "size": "8 GB",
                "type": "HDD",
                "model": None,
                "transport": "usb",
                "is_boot_device": True,
                "shred_target": False,
            },
        ],
    )
    monkeypatch.setattr(shred, "plan", lambda ex: [{"name": "sda"}])

    async def go():
        client.loop = asyncio.get_running_loop()
        client.wake = asyncio.Event()
        srv, _p = await control.serve(client)
        try:
            st = await console.request({"op": "status"})
            assert st["serial"] == "SER" and st["connected"] is False and st["jobs"] == []
            drives = await console.request({"op": "drives"})
            assert [(d["name"], d["target"], d["why"]) for d in drives["disks"]] == [
                ("sda", True, None),
                ("sdb", False, "boot drive"),
            ]
            done = await console.request({"op": "run", "action": "stop_tests"})
            assert done["type"] == "cmd_done" and done["error"] == "no tests running"
            done = await console.request({"op": "run", "action": "shred", "params": {"disks": ["sdc"]}})
            assert done["error"] == "refused: not a drive to wipe: sdc"
            done = await console.request({"op": "run", "action": "exec", "params": {"cmd": "id"}})
            assert "unknown command" in done["error"]
            res = await console.request({"op": "connect", "host": "10.0.0.9", "port": 4000})
            assert "not set up for a server" in res["error"]  # no token: no server would accept us
            st = await console.request({"op": "status"})
            assert st["configured"] is False
            client.cfg.token = "t"
            res = await console.request({"op": "connect", "host": "10.0.0.9", "port": 4000})
            assert res["text"] == "connecting to 10.0.0.9:4000" and client.override == ("10.0.0.9", 4000)
            assert client.wake.is_set() and client.resolve_server() == [("10.0.0.9", 4000)]
            res = await console.request({"op": "connect", "host": "10.0.0.9", "port": 99999})
            assert res["error"] == "not a port: 99999"
            await console.request({"op": "connect", "host": "auto"})
            assert client.override is None
            assert client.local == {}  # answered commands are forgotten
        finally:
            srv.close()

    asyncio.run(go())


def test_shred_select():
    from labdoo_rtk.client import shred

    t = [{"name": "sda"}, {"name": "nvme0n1"}]
    assert shred.select(t) == t and shred.select(t, ["/dev/nvme0n1"]) == [t[1]]
    with pytest.raises(shred.ShredRefused):
        shred.select(t, ["sdb"])
