from labdoo_rtk.client import shred


def test_options_defaults_and_limits():
    assert shred.options({}) == {"passes": 2, "pattern": "random", "zero_pass": False, "secure_erase": False}
    o = shred.options({"passes": 99, "pattern": "zeros", "zero_pass": True, "secure_erase": True})
    assert o == {"passes": 35, "pattern": "zeros", "zero_pass": False, "secure_erase": True}
    assert shred.options({"passes": "x", "pattern": "bogus"})["passes"] == 2
    assert shred.describe(shred.options({})) == "2x random data"


def test_shred_progress():
    assert shred.shred_progress("shred: /dev/sda: pass 1/2 (random)...") == 0.0
    assert shred.shred_progress("shred: /dev/sda: pass 1/2 (random)...5.0GiB/10GiB 50%") == 0.25
    assert shred.shred_progress("shred: /dev/sda: pass 2/2 (random)...10GiB/10GiB 100%") == 1.0
    assert shred.shred_progress("shred: /dev/sda: pass 3/3 (000000)...1.0GiB/10GiB 10%") == (2 + 0.1) / 3
    assert shred.shred_progress("something else") is None


HDPARM = """
Security:
	Master password revision code = 65534
		supported
	not	enabled
	not	locked
	not	frozen
	not	expired: security count
		supported: enhanced erase
	2min for SECURITY ERASE UNIT. 4min for ENHANCED SECURITY ERASE UNIT.
Logical Unit WWN Device Identifier: 5002538d00000000
"""


def test_ata_security_parse(monkeypatch):
    monkeypatch.setattr(shred, "run", lambda *a, **k: (0, HDPARM, ""))
    s = shred.ata_security("/dev/sda")
    assert s == {
        "supported": True, "enabled": False, "frozen": False, "locked": False,
        "enhanced": True, "minutes": 2, "enhanced_minutes": 4,
    }
    monkeypatch.setattr(shred, "run", lambda *a, **k: (0, HDPARM.replace("not\tfrozen", "\tfrozen"), ""))
    assert shred.ata_security("/dev/sda")["frozen"] is True


def test_overwrite_progress(monkeypatch):
    seen = []

    def fake_stream(cmd, say, on_line=None, **kw):
        seen.append(cmd)
        for ln in ("shred: x: pass 1/1 (000000)...", "shred: x: pass 1/1 (000000)...1/2 50%"):
            on_line(ln)
        return 0

    monkeypatch.setattr(shred, "_stream", fake_stream)
    prog = []
    rc, method = shred.overwrite({"path": "/dev/x"}, shred.options({"passes": 2, "pattern": "zeros"}), print, prog.append)
    assert rc == 0 and method == "overwrite 2x zeros"
    assert seen == [["shred", "-v", "-n", "0", "-z", "/dev/x"]] * 2
    assert prog == [0.0, 0.25, 0.5, 0.75]
    seen.clear()
    rc, method = shred.overwrite({"path": "/dev/x"}, shred.options({"zero_pass": True}), print, prog.append)
    assert seen == [["shred", "-v", "-n", "2", "-z", "/dev/x"]]
    assert method == "overwrite 2x random + zeros"


def test_partition_matching():
    from labdoo_rtk.client.shred import _on_disk

    assert _on_disk("/dev/sda1", "sda") and _on_disk("/dev/sda", "sda")
    assert not _on_disk("/dev/sdaa", "sda")
    assert _on_disk("/dev/nvme0n1p2", "nvme0n1") and not _on_disk("/dev/nvme0n10", "nvme0n1")
    assert _on_disk("/dev/mmcblk0p1", "mmcblk0") and not _on_disk("/dev/mmcblk0boot0", "mmcblk0")
