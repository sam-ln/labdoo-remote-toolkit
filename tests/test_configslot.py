import shutil
import subprocess

import pytest

from labdoo_rtk.client import config as client_config
from labdoo_rtk.common import configslot
from labdoo_rtk.server import clientconfig, stick

INI = clientconfig.render("10.0.0.2", 47810, "tok", "Net 1", "pa%%ss#word", 30)


def test_slot_roundtrip():
    empty = configslot.make_slot()
    assert len(empty) == configslot.SLOT_SIZE and b"\0" not in empty
    assert configslot.parse_slot(empty) == ""
    filled = configslot.make_slot(INI)
    assert len(filled) == configslot.SLOT_SIZE
    assert configslot.parse_slot(filled) == INI
    assert configslot.parse_slot(b"something else") is None
    with pytest.raises(configslot.SlotError):
        configslot.make_slot("x" * configslot.SLOT_SIZE)


@pytest.mark.skipif(not shutil.which("xorriso"), reason="xorriso not installed")
def test_find_and_write_slot_in_iso(tmp_path):
    tree = tmp_path / "tree"
    (tree / "boot" / "labdoo-rtk").mkdir(parents=True)
    (tree / "boot" / "grub").mkdir()
    (tree / "boot" / "grub" / "x.cfg").write_bytes(b"y" * configslot.SLOT_SIZE)
    (tree / "antiX").mkdir()
    (tree / "antiX" / "linuxfs").write_bytes(b"x" * 100000)
    (tree / "boot" / "labdoo-rtk" / "client.ini").write_bytes(configslot.make_slot())
    iso = tmp_path / "test.iso"
    subprocess.run(
        ["xorriso", "-as", "mkisofs", "-R", "-J", "-o", str(iso), str(tree)],
        check=True,
        capture_output=True,
    )
    t = stick.probe_iso(str(iso))
    assert t is not None and t.current == ""
    before = iso.read_bytes()
    stick.write(t, INI)
    after = iso.read_bytes()
    assert len(before) == len(after)
    # only the slot changed
    changed = [i for i in range(0, len(before), 2048) if before[i : i + 2048] != after[i : i + 2048]]
    assert changed and min(changed) >= t.offset and max(changed) < t.offset + configslot.SLOT_SIZE
    assert stick.probe_iso(str(iso)).current == INI
    assert "configured (Wi-Fi: Net 1)" in stick.probe_iso(str(iso)).describe()


def test_iso_without_slot(tmp_path):
    p = tmp_path / "x.iso"
    p.write_bytes(b"\0" * 40000)
    assert stick.probe_iso(str(p)) is None


def test_client_reads_slot_first(tmp_path, monkeypatch):
    root = tmp_path / "to-ram"
    (root / "boot" / "labdoo-rtk").mkdir(parents=True)
    (root / "boot" / "labdoo-rtk" / "client.ini").write_bytes(configslot.make_slot(INI))
    monkeypatch.setattr(client_config, "SLOT_ROOTS", [str(root)])
    monkeypatch.setattr(client_config, "_fat_partition_config", lambda: None)
    cfg = client_config.load()
    assert cfg.token == "tok" and cfg.wifi_ssid == "Net 1" and cfg.wifi_psk == "pa%%ss#word"
    assert "config slot" in cfg.source


def test_client_ignores_empty_slot(tmp_path, monkeypatch):
    root = tmp_path / "to-ram"
    (root / "boot" / "labdoo-rtk").mkdir(parents=True)
    (root / "boot" / "labdoo-rtk" / "client.ini").write_bytes(configslot.make_slot())
    monkeypatch.setattr(client_config, "SLOT_ROOTS", [str(root)])
    monkeypatch.setattr(client_config, "_fat_partition_config", lambda: None)
    monkeypatch.setattr(client_config, "_candidate_paths", lambda explicit=None: iter([]))
    assert client_config.load().source == "built-in defaults"


def test_mac_finds_stick_by_its_labtix_volume(tmp_path, monkeypatch):
    from labdoo_rtk.server import stick

    vol = tmp_path / "LABTIX"
    (vol / "boot" / "labdoo-rtk").mkdir(parents=True)
    (vol / "boot" / "labdoo-rtk" / "client.ini").write_bytes(configslot.make_slot("[server]\nhost = 1.2.3.4\n"))
    monkeypatch.setattr(stick, "_mount_points", lambda: [(str(vol), "cd9660", "/dev/disk4s1")])
    monkeypatch.setattr(stick, "_usb_disks", lambda: [("/dev/rdisk4", "/dev/rdisk4: SanDisk, 16.0 GB")])
    monkeypatch.setattr(stick, "probe_iso", lambda *a, **k: None)
    [t] = stick.discover()
    assert (t.kind, t.path, t.usable) == ("raw-disk", "/dev/rdisk4", True)
    assert "1.2.3.4" in t.current
