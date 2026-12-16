import hashlib
import io
import json
import os
import pathlib
import tarfile
import urllib.error
import zipfile

import pytest

from labdoo_rtk.server import flash


def test_release_tags():
    assert flash.release_tags("0.5.0") == ["v0.5.0", "v0.5"]
    assert flash.release_tags("0.10.0") == ["v0.10.0", "v0.10"]
    assert flash.release_tags("1.2.3") == ["v1.2.3"]


ISO = {"name": "Labtix_3.01_labdoo-rtk-0.5.0.iso", "browser_download_url": "u", "size": 1}
REL = {
    "assets": [{"name": "labdoo-rtk-server-0.5.0-windows-x64.exe"}, {"name": "Labtix_3.01_labdoo-rtk-0.4.0.iso"}, ISO]
}


def test_find_release_iso():
    asked = []

    def get_json(url):
        asked.append(url.rsplit("/", 1)[1])
        if url.endswith("v0.5.0"):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return REL

    assert flash.find_release_iso("0.5.0", get_json) == ("v0.5", ISO)
    assert asked == ["v0.5.0", "v0.5"]

    def none(url):
        raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

    with pytest.raises(flash.FlashError, match="no release found for version 0.5.0"):
        flash.find_release_iso("0.5.0", none)
    with pytest.raises(flash.FlashError, match="no Labtix ISO"):
        flash.find_release_iso("0.6.0", lambda url: REL)


def test_download_checksum_and_cache(tmp_path):
    src = tmp_path / "src.bin"
    data = os.urandom(3 * 1024 * 1024 + 17)
    src.write_bytes(data)
    url = pathlib.Path(src).as_uri()
    sha = hashlib.sha256(data).hexdigest()
    dest = str(tmp_path / "out.iso")
    prog = []
    assert flash.download(url, dest, len(data), sha, prog.append) == dest
    assert open(dest, "rb").read() == data and prog[-1] == 1.0
    src.write_bytes(b"changed")  # cached copy is used, source not read again
    assert flash.download(url, dest, len(data), sha) == dest
    with pytest.raises(flash.FlashError, match="checksum"):
        flash.download(url, str(tmp_path / "x.iso"), None, sha)
    assert not os.path.exists(str(tmp_path / "x.iso.part"))
    with pytest.raises(flash.Cancelled):
        src.write_bytes(data)
        flash.download(url, str(tmp_path / "y.iso"), cancel=lambda: True)


def test_write_image_to_file(tmp_path):
    iso = tmp_path / "a.iso"
    iso.write_bytes(os.urandom(5 * 1024 * 1024 + 100))  # not sector aligned
    target = tmp_path / "disk"
    target.write_bytes(b"\xff" * (8 * 1024 * 1024))
    disk = flash.Disk(str(target), -1, "test", 8 * 1024 * 1024)
    phases = set()
    flash.write_image(str(iso), disk, lambda p, f: phases.add(p), prepare=False)
    assert phases == {"writing", "verifying"}
    written = target.read_bytes()
    assert written[: iso.stat().st_size] == iso.read_bytes()
    assert written[iso.stat().st_size : iso.stat().st_size + 412] == b"\0" * 412  # padded to 512
    with pytest.raises(flash.FlashError, match="does not fit"):
        flash.write_image(str(iso), flash.Disk(str(target), -1, "t", 1024), prepare=False)


def test_ventoy_asset_and_checksums(monkeypatch):
    rel = {
        "assets": [
            {"name": "ventoy-1.1.05-livecd.iso"},
            {"name": "ventoy-1.1.05-windows.zip"},
            {"name": "ventoy-1.1.05-linux.tar.gz"},
        ]
    }
    monkeypatch.setattr(flash, "IS_WINDOWS", True)
    assert flash.ventoy_asset(rel)["name"] == "ventoy-1.1.05-windows.zip"
    monkeypatch.setattr(flash, "IS_WINDOWS", False)
    assert flash.ventoy_asset(rel)["name"] == "ventoy-1.1.05-linux.tar.gz"
    h = "a" * 64
    assert flash.parse_sha256_list(f"{h}  ventoy-1.1.05-linux.tar.gz\njunk\n") == {"ventoy-1.1.05-linux.tar.gz": h}


def test_unpack_rejects_unsafe_paths(tmp_path):
    z = tmp_path / "bad.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../evil.txt", "x")
    with pytest.raises(flash.FlashError):
        flash.unpack(str(z), str(tmp_path / "out"))
    t = tmp_path / "ok.tar.gz"
    with tarfile.open(t, "w:gz") as f:
        info = tarfile.TarInfo("ventoy-1.0/Ventoy2Disk.sh")
        body = b"echo hi\n"
        info.size = len(body)
        info.mode = 0o755
        f.addfile(info, io.BytesIO(body))
    flash.unpack(str(t), str(tmp_path / "out"))
    assert (tmp_path / "out" / "ventoy-1.0" / "Ventoy2Disk.sh").read_bytes() == b"echo hi\n"


def test_disk_describe():
    d = flash.Disk(r"\\.\PhysicalDrive2", 2, "SanDisk Ultra", 32_000_000_000)
    assert d.describe() == "disk 2: SanDisk Ultra, 32.0 GB" and not d.looks_like_hdd
    assert flash.Disk("/dev/sdc", -1, "", 1_000_000_000_000).looks_like_hdd


def test_ventoy_detection():
    assert flash.is_ventoy(["Ventoy", "VTOYEFI"])
    assert flash.is_ventoy([None, "vtoyefi"])
    assert not flash.is_ventoy(["Labtix", "EFI"])
    assert not flash.is_ventoy(None)
    assert flash.Disk("/dev/sdb", -1, "Stick", 32_000_000_000, True).describe().endswith("- Ventoy")


def test_ventoy_add_only_keeps_stick(tmp_path, monkeypatch):
    iso = tmp_path / "labtix.iso"
    iso.write_bytes(b"x" * 1000)
    root = tmp_path / "ventoy"
    root.mkdir()
    (root / "other.iso").write_bytes(b"keep")
    calls = []
    monkeypatch.setattr(flash, "install_ventoy", lambda *a, **k: calls.append("install"))
    monkeypatch.setattr(flash, "ventoy_mount", lambda disk: (str(root), lambda: calls.append("cleanup")))
    disk = flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000, True)
    dest = flash.ventoy_flash(None, str(iso), disk, install=False, keep_mounted=False)
    assert "install" not in calls and "cleanup" in calls
    assert (root / "other.iso").read_bytes() == b"keep"
    assert open(dest, "rb").read() == b"x" * 1000


def test_mac_usb_disks():
    listing = {
        "AllDisksAndPartitions": [
            {
                "DeviceIdentifier": "disk4",
                "Size": 16008609792,
                "Partitions": [
                    {"DeviceIdentifier": "disk4s1", "VolumeName": "Ventoy", "MountPoint": "/Volumes/Ventoy"},
                    {"DeviceIdentifier": "disk4s2", "VolumeName": "VTOYEFI"},
                ],
            },
            {"DeviceIdentifier": "disk5", "Size": 4e9, "Partitions": []},  # SD card reader
            {"DeviceIdentifier": "disk6", "Size": 5e11, "Partitions": []},  # system on USB
        ]
    }
    info = {
        "disk4": {"BusProtocol": "USB", "MediaName": "SanDisk Cruzer ", "TotalSize": 16008609792, "Internal": False},
        "disk5": {"BusProtocol": "Secure Digital", "TotalSize": 4e9},
        "disk6": {"BusProtocol": "USB", "TotalSize": 5e11},
    }
    disks = flash.mac_usb_disks(listing, info.get, boot={"disk6"})
    assert [(d.path, d.name, d.size, d.ventoy, d.mounts) for d in disks] == [
        ("/dev/rdisk4", "SanDisk Cruzer", 16008609792, True, ("/Volumes/Ventoy",)),
        ("/dev/rdisk5", "", 4000000000, False, ()),  # SD cards count too
    ]
    assert flash.mac_whole_disk("/dev/rdisk4") == "disk4"
    assert flash.mac_whole_disk("disk12s1") == "disk12"


def _ventoy_root(tmp_path, monkeypatch):
    root = tmp_path / "ventoy"
    (root / "old").mkdir(parents=True)
    (root / "Labtix_3.01_labdoo-rtk-0.11.0.iso").write_bytes(b"old")
    (root / "old" / "Labtix_3.01_labdoo-rtk-0.10.0.iso").write_bytes(b"older")
    (root / "other.iso").write_bytes(b"keep")
    monkeypatch.setattr(flash, "ventoy_mount", lambda disk: (str(root), lambda: None))
    iso = tmp_path / "Labtix_3.01_labdoo-rtk-0.11.0.iso"
    iso.write_bytes(b"new")
    return root, str(iso), flash.Disk("/dev/sdz", -1, "Stick", 16_000_000_000, True)


def test_ventoy_labtix_isos(tmp_path, monkeypatch):
    root, iso, disk = _ventoy_root(tmp_path, monkeypatch)
    assert flash.ventoy_labtix_isos(disk) == sorted(
        ["Labtix_3.01_labdoo-rtk-0.11.0.iso", os.path.join("old", "Labtix_3.01_labdoo-rtk-0.10.0.iso")]
    )


def test_ventoy_replace(tmp_path, monkeypatch):
    root, iso, disk = _ventoy_root(tmp_path, monkeypatch)
    dest = flash.ventoy_flash(None, iso, disk, install=False, keep_mounted=False, replace=True)
    assert open(dest, "rb").read() == b"new"
    assert flash.labtix_isos(str(root)) == ["Labtix_3.01_labdoo-rtk-0.11.0.iso"]
    assert (root / "other.iso").read_bytes() == b"keep"


def test_ventoy_keep_both(tmp_path, monkeypatch):
    root, iso, disk = _ventoy_root(tmp_path, monkeypatch)
    dest = flash.ventoy_flash(None, iso, disk, install=False, keep_mounted=False, replace=False)
    assert os.path.basename(dest) == "Labtix_3.01_labdoo-rtk-0.11.0-2.iso"
    assert (root / "Labtix_3.01_labdoo-rtk-0.11.0.iso").read_bytes() == b"old"
    assert len(flash.labtix_isos(str(root))) == 3
    conf = json.loads((root / "ventoy" / "ventoy.json").read_text())
    assert conf["control"] == [
        {"VTOY_DEFAULT_IMAGE": "/Labtix_3.01_labdoo-rtk-0.11.0-2.iso"},
        {"VTOY_MENU_TIMEOUT": "5"},
        {"VTOY_SECONDARY_TIMEOUT": "5"},
    ]


def test_ventoy_autoboot_keeps_other_settings(tmp_path):
    (tmp_path / "ventoy").mkdir()
    path = tmp_path / "ventoy" / "ventoy.json"
    path.write_text(
        json.dumps(
            {
                "theme": {"file": "/t.txt"},
                "control": [{"VTOY_MENU_TIMEOUT": "30"}, {"VTOY_DEFAULT_SEARCH_ROOT": "/iso"}],
            }
        )
    )
    assert flash.ventoy_autoboot(str(tmp_path), "a.iso")
    conf = json.loads(path.read_text())
    assert conf["theme"] == {"file": "/t.txt"}
    assert conf["control"] == [
        {"VTOY_DEFAULT_SEARCH_ROOT": "/iso"},
        {"VTOY_DEFAULT_IMAGE": "/a.iso"},
        {"VTOY_MENU_TIMEOUT": "5"},
        {"VTOY_SECONDARY_TIMEOUT": "5"},
    ]
    path.write_text("{ broken")
    assert not flash.ventoy_autoboot(str(tmp_path), "a.iso")
    assert path.read_text() == "{ broken"


def test_rate_meter():
    now = [0.0]
    m = flash.RateMeter(clock=lambda: now[0])
    assert m.update(0, 100_000_000) == (None, None)
    now[0] = 2.0
    rate, left = m.update(20_000_000, 100_000_000)
    assert rate == 10_000_000 and left == 8


def _range_server(data):
    """HTTP server for one file that honours Range (as GitHub's CDN does)."""
    import http.server
    import threading

    hits = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            start = 0
            rng = self.headers.get("Range")
            if rng:
                start = int(rng.split("=")[1].split("-")[0])
            hits.append(start)
            body = data[start:]
            self.send_response(206 if rng else 200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/x.iso", hits


def test_download_goes_on_after_an_interruption(tmp_path):
    data = os.urandom(2 * 1024 * 1024 + 5)
    srv, url, hits = _range_server(data)
    try:
        dest = str(tmp_path / "a.iso")
        with open(dest + ".part", "wb") as f:
            f.write(data[:700000])
        sha = hashlib.sha256(data).hexdigest()
        assert flash.download(url, dest, len(data), sha) == dest
        assert hits == [700000] and open(dest, "rb").read() == data
        # a cancelled download keeps what it has
        with pytest.raises(flash.Cancelled):
            flash.download(url, str(tmp_path / "b.iso"), cancel=lambda: True)
    finally:
        srv.shutdown()


def test_release_iso_is_downloaded_once(tmp_path, monkeypatch):
    data = os.urandom(1024 * 1024)
    srv, url, hits = _range_server(data)
    monkeypatch.setattr(flash.config, "config_dir", lambda: str(tmp_path / "cfg"))
    monkeypatch.delenv("SUDO_USER", raising=False)
    old = tmp_path / "cfg" / "images" / "Labtix_3.01_labdoo-rtk-0.4.0.iso"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"old")
    asset = {
        "name": "Labtix_3.01_labdoo-rtk-0.5.0.iso",
        "browser_download_url": url,
        "size": len(data),
        "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
    }
    asked = []
    monkeypatch.setattr(flash, "find_release_iso", lambda version: asked.append(version) or ("v0.5.0", asset))
    try:
        path = flash.download_release_iso(version="0.5.0")
        assert open(path, "rb").read() == data and not old.exists()
        # second time: no GitHub lookup, no download (works offline)
        assert flash.download_release_iso(version="0.5.0") == path
        assert asked == ["0.5.0"] and hits == [0]
        assert flash.cached_iso("0.6.0") is None
        # a changed file is not trusted
        with open(path, "ab") as f:
            f.write(b"x")
        assert flash.cached_iso("0.5.0") is None
    finally:
        srv.shutdown()


def test_image_must_fit_before_anything_is_written(tmp_path, monkeypatch):
    from collections import namedtuple

    root, iso, disk = _ventoy_root(tmp_path, monkeypatch)
    usage = namedtuple("usage", "total used free")
    # 1 byte free; replacing frees the old 3-byte ISOs, but the new one would not fit
    big = tmp_path / "big.iso"
    big.write_bytes(b"x" * 100)
    monkeypatch.setattr(flash.shutil, "disk_usage", lambda p: usage(0, 0, 1))
    with pytest.raises(flash.FlashError, match="does not fit"):
        flash.ventoy_flash(None, str(big), disk, install=False, keep_mounted=False, replace=True)
    assert len(flash.labtix_isos(str(root))) == 2  # nothing deleted
    # the old ones make room
    monkeypatch.setattr(flash.shutil, "disk_usage", lambda p: usage(0, 0, 0))
    flash.ventoy_flash(None, iso, disk, install=False, keep_mounted=False, replace=True)
    # Ventoy is not installed when the image will not fit afterwards
    installed = []
    monkeypatch.setattr(flash, "install_ventoy", lambda *a, **k: installed.append(1))
    tiny = flash.Disk("/dev/sdz", -1, "Stick", flash.VENTOY_RESERVED + 50)
    with pytest.raises(flash.FlashError, match="does not fit"):
        flash.ventoy_flash("tool", str(big), tiny, keep_mounted=False)
    assert not installed
    with pytest.raises(flash.FlashError, match="does not fit"):
        flash.write_image(str(big), flash.Disk(str(tmp_path / "dev"), -1, "t", 50), prepare=False)
    assert not (tmp_path / "dev").exists()
