"""Network installer: partclone restore with resume, content layout,
content store with a fake FTP server, the content web server, estimate."""

import os
import threading
import time
import urllib.error
import urllib.request

import pytest

from labdoo_rtk.client import install
from labdoo_rtk.common import clonezilla
from labdoo_rtk.common import content as layout
from labdoo_rtk.server import backend, content, estimate, present

from content_fixture import IMAGE, FakeFtp, make_root, partclone_image, partition, pigz_like


class Disk:
    def __init__(self, size):
        self.data = bytearray(size)

    def write(self, off, data):
        self.data[off:off + len(data)] = data


def used_equal(disk, blocks, used, bs=4096):
    return all(disk.data[b * bs:(b + 1) * bs] == blocks[b * bs:(b + 1) * bs] for b in used)


# ---------------------------------------------------------------- partclone and gzip


def test_restore_writes_the_used_blocks():
    blocks, used = partition(96)
    gz = pigz_like(partclone_image(blocks, used))
    disk = Disk(len(blocks))
    pc = clonezilla.Partclone(disk.write, size=len(blocks))
    st = clonezilla.Stream(pc)
    for i in range(0, len(gz), 777):
        st.feed(gz[i:i + 777])
    assert st.finished and pc.done
    assert used_equal(disk, blocks, used)
    assert pc.written == len(used) * 4096
    # unused blocks are left alone
    unused = next(b for b in range(96) if b not in used)
    assert disk.data[unused * 4096:(unused + 1) * 4096] == bytes(4096)


def test_restore_resumes_from_a_checkpoint():
    blocks, used = partition(96, seed=7)
    gz = pigz_like(partclone_image(blocks, used), every=8192)
    disk = Disk(len(blocks))
    pc = clonezilla.Partclone(disk.write, size=len(blocks))
    st = clonezilla.Stream(pc)
    st.feed(gz[: len(gz) * 2 // 3])
    cp = st.checkpoint()
    assert cp and cp["c"] > 0 and cp["sink"]["u"] >= pc.header.data_start
    head = pc.head_bytes()

    # a fresh start (e.g. after the laptop restarted), from the checkpoint,
    # onto the same disk; scramble what came after the checkpoint first
    end = pc.written
    for b in sorted(used)[-3:]:
        disk.data[b * 4096:(b + 1) * 4096] = b"\xaa" * 4096
    pc2 = clonezilla.Partclone(disk.write, size=len(blocks), head=head, state=cp["sink"])
    st2 = clonezilla.Stream(pc2, resume=cp)
    st2.feed(gz[cp["c"]:])
    assert st2.finished and pc2.done
    assert used_equal(disk, blocks, used)
    assert 0 < pc2.written < len(used) * 4096 and end > 0  # only the rest was written again


def test_damaged_image_is_detected():
    blocks, used = partition(64)
    raw = bytearray(partclone_image(blocks, used))
    raw[-10] ^= 0xFF  # inside the last block group
    pc = clonezilla.Partclone(Disk(len(blocks)).write)
    with pytest.raises(clonezilla.ImageError, match="checksum"):
        pc.feed(bytes(raw))


def test_partition_too_small_is_refused():
    blocks, used = partition(64)
    used.add(63)
    pc = clonezilla.Partclone(Disk(len(blocks)).write, size=10 * 4096)
    with pytest.raises(clonezilla.ImageError, match="too small"):
        pc.feed(partclone_image(blocks, used))


def test_damaged_gzip_is_detected():
    blocks, used = partition(32)
    gz = bytearray(pigz_like(partclone_image(blocks, used)))
    gz[-6] ^= 1  # gzip CRC in the trailer
    st = clonezilla.Stream(clonezilla.Partclone(Disk(len(blocks)).write))
    with pytest.raises(clonezilla.ImageError, match="gzip"):
        st.feed(bytes(gz))


def test_names():
    assert clonezilla.part_number("sda2", "sda") == "2"
    assert clonezilla.part_number("nvme0n1p3", "nvme0n1") == "3"
    assert clonezilla.partition_device("/dev/sdb", 2) == "/dev/sdb2"
    assert clonezilla.partition_device("/dev/nvme0n1", 2) == "/dev/nvme0n1p2"
    assert clonezilla.partition_device("/dev/mmcblk0", 1) == "/dev/mmcblk0p1"
    parts = clonezilla.image_parts(["sda1.vfat-ptcl-img.gz.aa", "sda2.ext4-ptcl-img.gz.ab", "sda2.ext4-ptcl-img.gz.aa", "MD5SUM"])
    assert parts == {"sda1": {"fs": "vfat", "slices": ["sda1.vfat-ptcl-img.gz.aa"]},
                     "sda2": {"fs": "ext4", "slices": ["sda2.ext4-ptcl-img.gz.aa", "sda2.ext4-ptcl-img.gz.ab"]}}
    assert clonezilla.parse_md5sum("0123456789abcdef0123456789ABCDEF  disk\n") == {"disk": "0123456789abcdef0123456789abcdef"}


# ---------------------------------------------------------------- layout


LIST = """####lang_1
EN

####wikis_1
en-afristory.tar.gz
# a comment
en-books.tar.gz

####kiwix_1
/wikipedia_en_for_schools_*.zim

####homepages_1
file:///a|file:///b

####lang_2
DE

####wikis_2
de-wiki.tar.gz

####info
Needs 250 GB
"""


def test_parse_and_resolve_list():
    parsed = layout.parse_list(LIST)
    assert [x["lang"] for x in parsed["langs"]] == ["EN", "DE"]
    assert parsed["langs"][0]["wikis"] == ["en-afristory.tar.gz", "en-books.tar.gz"]
    assert parsed["langs"][0]["homepages"] == "file:///a|file:///b"
    assert parsed["info"] == "Needs 250 GB"
    wikis = {"EN": {"en-afristory.tar.gz": 10, "en-books.tar.gz": 20}}
    kiwix = {"EN": {"wikipedia_en_for_schools_2024-01.zim": 30, "other.zim": 1}}
    langs, missing = layout.resolve_list(parsed, wikis, kiwix)
    assert missing == ["DE/de-wiki.tar.gz"]
    items = [i["path"] for i in langs[0]["items"]]
    assert items == ["wiki-archive/wikis/EN/en-afristory.tar.gz", "wiki-archive/wikis/EN/en-books.tar.gz",
                     "wiki-archive/kiwix/wikis/EN/wikipedia_en_for_schools_2024-01.zim"]
    assert layout.min_disk_gb("EN_DE_250") == 250
    assert layout.min_disk_gb("EN") is None


def test_image_plan_and_fragments(tmp_path):
    data = make_root(str(tmp_path))
    rel = f"GENERIC_images/{IMAGE}"
    files = {n: len(v) for k, v in data["files"].items() if k.startswith(rel + "/") for n in [k.rsplit("/", 1)[1]]}
    plan = layout.image_plan(rel, files)
    assert plan["name"] == IMAGE
    assert [p["part"] for p in plan["parts"]] == ["sda1", "sda2"]
    assert "MD5SUM" in plan["meta"] and "disk" in plan["meta"]
    full = {"image": plan, "content": None}
    total = layout.plan_bytes(full)
    assert total == sum(s["size"] for p in plan["parts"] for s in p["slices"])
    # one fragment per slice when the fragment is larger than a slice
    assert layout.plan_fragments(full, 1 << 30) == sum(len(p["slices"]) for p in plan["parts"])
    assert layout.plan_fragments(full, 4096) > layout.plan_fragments(full, 1 << 30)
    with pytest.raises(clonezilla.ImageError):
        layout.image_plan("x", {"readme.txt": 1})


def test_zim_check(tmp_path):
    data = make_root(str(tmp_path))
    rel = "wiki-archive/kiwix/wikis/EN/wikipedia_en_test_2026-01.zim"
    p = tmp_path.joinpath(*rel.split("/"))
    assert layout.zim_ok(str(p)) is True
    raw = bytearray(data["files"][rel])
    raw[100] ^= 1
    p.write_bytes(bytes(raw))
    assert layout.zim_ok(str(p)) is False
    other = tmp_path / "x.zim"
    other.write_bytes(b"not a zim file at all" * 10)
    assert layout.zim_ok(str(other)) is None


# ---------------------------------------------------------------- content store


def wait_jobs(store, timeout=20):
    t0 = time.time()
    while store.jobs.busy():
        assert time.time() - t0 < timeout, "content job did not finish"
        time.sleep(0.05)


@pytest.fixture
def ftp(tmp_path):
    data = make_root(str(tmp_path / "ftp"))
    return FakeFtp(data["files"])


@pytest.fixture
def store(tmp_path, ftp):
    events = []
    s = content.Store(str(tmp_path / "content"), notify=lambda kind, info: events.append((kind, info)), get=ftp.get,
                      opener=ftp.opener)
    s.events = events
    return s


def test_store_downloads_checks_and_plans(store, ftp):
    store.check_updates()
    wait_jobs(store)
    images, lists = store.overview()
    assert [(r["name"], r["state"]) for r in images] == [(IMAGE, "missing")]
    assert [(r["name"], r["state"]) for r in lists] == [("EN_1", "missing")]
    assert "English" in lists[0]["languages"] or "EN" in lists[0]["languages"]

    store.download("image", IMAGE)
    store.download("list", "EN_1")
    wait_jobs(store)
    finished = [i for k, i in store.events if k == "finished"]
    assert [f["error"] for f in finished] == [None, None, None]
    assert finished[-1]["last"]
    images, lists = store.overview()
    assert images[0]["state"] == "complete" and lists[0]["state"] == "complete"

    plan = store.plan(IMAGE, "EN_1")
    assert [p["part"] for p in plan["image"]["parts"]] == ["sda1", "sda2"]
    # the size of the data on the partitions, read from the partclone headers
    assert plan["image"]["data_bytes"] == 4096 * sum(len(u) for _b, u in make_parts().values())
    assert [i["kind"] for i in plan["content"]["langs"][0]["items"]] == ["wiki", "kiwix"]
    assert not plan["content"]["missing"]
    with pytest.raises(ValueError):
        store.plan("other")


def make_parts():
    from content_fixture import partition as part

    return {"sda1": part(32, seed=2), "sda2": part(96, seed=3)}


def test_store_update_and_delete(store, ftp):
    store.check_updates()
    store.download("list", "EN_1")
    wait_jobs(store)
    assert store.overview()[1][0]["state"] == "complete"
    # a newer file on the server
    ftp_date = "2026-02-01 08:00"
    import content_fixture

    content_fixture.DATE = ftp_date
    try:
        store.check_updates()
        wait_jobs(store)
        assert store.overview()[1][0]["state"] == "update"
        store.update_all()
        wait_jobs(store)
        assert store.overview()[1][0]["state"] == "complete"
    finally:
        content_fixture.DATE = "2026-01-10 12:00"
    store.delete("list", "EN_1")
    wait_jobs(store)
    assert store.overview()[1][0]["state"] == "missing"
    assert not os.path.exists(store.path("wiki-archive/wikis/EN/en-test.tar.gz"))


def test_damaged_download_is_deleted(store, ftp):
    ftp.files["wiki-archive/wikis/EN/en-test.tar.gz"] = b"\x1f\x8b\x08\x00broken"
    store.check_updates()
    store.download("list", "EN_1")
    wait_jobs(store)
    errors = [i["error"] for k, i in store.events if k == "finished" and i["error"]]
    assert errors and "damaged" in errors[0]
    assert store.overview()[1][0]["state"] in ("missing", "partial")


def test_relocate_and_write_to_drive(store, tmp_path, monkeypatch):
    store.check_updates()
    store.download("list", "EN_1")
    wait_jobs(store)
    old = store.root
    blocked = tmp_path / "blocked"
    blocked.write_text("a file, not a folder")
    used = []
    store.relocate(str(blocked / "x"), "copy", used.append)
    wait_jobs(store)
    assert store.root == old and not used  # a failed copy keeps the old folder
    new = str(tmp_path / "moved")
    store.relocate(new, "move", used.append)
    wait_jobs(store)
    assert store.root == new and used == [new]
    assert store.overview()[1][0]["state"] == "complete"
    assert not os.path.exists(str(tmp_path / "content"))

    drive = tmp_path / "drive"
    drive.mkdir()
    store.write_to_drive(str(drive), [], ["EN_1"])
    wait_jobs(store)
    assert (drive / "wiki-archive" / "content_list" / "EN_1.txt").exists()
    assert (drive / "wiki-archive" / "kiwix" / "wikis" / "EN" / "wikipedia_en_test_2026-01.zim").exists()
    monkeypatch.setattr(content, "is_fat", lambda p: True)
    with pytest.raises(ValueError, match="FAT"):
        store.write_to_drive(str(drive), [], ["EN_1"])


# ---------------------------------------------------------------- content web server and sources


@pytest.fixture
def served(tmp_path):
    data = make_root(str(tmp_path / "root"))
    srv = content.ContentServer(lambda: str(tmp_path / "root"), "tok", "127.0.0.1", 0)
    assert srv.start()
    port = srv.httpd.server_address[1]
    yield data, port
    srv.stop()


def get(port, path, token="tok", rng=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/{path}", headers={content.TOKEN_HEADER: token})
    if rng:
        req.add_header("Range", rng)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=5) as r:
        return r.status, r.read()


def test_content_server_token_range_and_paths(served):
    data, port = served
    rel = "wiki-archive/content_list/EN_1.txt"
    assert get(port, rel) == (200, data["files"][rel])
    assert get(port, rel, rng="bytes=4-9") == (206, data["files"][rel][4:10])
    for bad in (dict(token="wrong"), dict(path="../etc/passwd"), dict(path=".labdoo-rtk/manifest.json"),
                dict(path="wiki-archive"), dict(path="nothing.txt")):
        with pytest.raises(urllib.error.HTTPError) as exc:
            get(port, bad.get("path", rel), token=bad.get("token", "tok"))
        assert exc.value.code in (403, 404)


def test_sources_and_fragments_restore_a_partition(served, tmp_path):
    data, port = served
    stop = threading.Event()
    blocks, used = data["parts"]["sda2"]
    for source in (install.HttpSource(f"http://127.0.0.1:{port}/", "tok", stop), install.DirSource(str(tmp_path / "root"), stop)):
        disk = Disk(len(blocks))
        pc = clonezilla.Partclone(disk.write)
        st = clonezilla.Stream(pc)
        frags = install.Fragments.__new__(install.Fragments)  # without the RAM check
        frags.size = 8192
        frags.buf = bytearray(8192)
        names = sorted(k for k in data["files"] if "/sda2." in k)
        for rel in names:
            size = len(data["files"][rel])
            for start in range(0, size, 8192):
                for b in frags.read(source, rel, start, min(size, start + 8192)):
                    st.feed(b)
        assert st.finished and pc.done
        assert used_equal(disk, blocks, used)


def test_http_source_refuses_wrong_token(served):
    _data, port = served
    src = install.HttpSource(f"http://127.0.0.1:{port}/", "bad", threading.Event())
    with pytest.raises(install.InstallError, match="403"):
        list(src.chunks("wiki-archive/content_list/EN_1.txt", 0, 10))


def test_sources_notice_a_shorter_file(served, tmp_path):
    data, port = served
    rel = "wiki-archive/content_list/EN_1.txt"
    size = len(data["files"][rel])
    stop = threading.Event()
    with pytest.raises(install.InstallError, match="changed"):
        list(install.HttpSource(f"http://127.0.0.1:{port}/", "tok", stop).chunks(rel, size + 5, size + 10))
    with pytest.raises(install.InstallError, match="shorter"):
        list(install.DirSource(str(tmp_path / "root"), stop).chunks(rel, 0, size + 10))


def test_fragment_must_fit_in_ram(monkeypatch):
    monkeypatch.setattr(install, "mem_available", lambda: 512 * 1024 * 1024)
    install.check_fragment_fits(128 * 1024 * 1024)
    with pytest.raises(install.InstallError, match="RAM"):
        install.check_fragment_fits(1 << 30)


def test_scan_root_finds_images_and_lists(tmp_path):
    make_root(str(tmp_path / "drive" / "labdoo"))
    roots = install.find_roots(str(tmp_path / "drive"))
    assert roots == [str(tmp_path / "drive" / "labdoo")]
    found = install.scan_root(roots[0])
    assert [i["name"] for i in found["images"]] == [IMAGE]
    assert [x["list"] for x in found["lists"]] == ["EN_1"] and not found["lists"][0]["missing"]


# ---------------------------------------------------------------- estimate


def test_network_rates():
    cable = {"kind": "ethernet", "speed_mbit": 1000}
    wifi5 = {"kind": "wifi", "band": "5"}
    wifi24 = {"kind": "wifi", "band": "2.4"}
    rate, _s, _c = estimate.network_rate(cable, wifi5)
    assert rate == estimate.WIFI_BAND_RATE["5"]
    both, _s, _c = estimate.network_rate(wifi5, wifi5)
    assert both == pytest.approx(estimate.WIFI_BAND_RATE["5"] / 2)  # every byte twice over the air
    slow, _s, _c = estimate.network_rate(cable, wifi24)
    assert slow < rate
    shared, _s, _c = estimate.network_rate({"kind": "ethernet", "speed_mbit": 100}, cable, laptops=4)
    assert shared == pytest.approx(100 * 0.94 / 8 * 1e6 / 4)


def test_estimate_names_the_bottleneck():
    plan = {"image": {"parts": [{"slices": [{"size": 4e9}]}], "data_bytes": 8e9}, "content": None}
    hdd = {"name": "sda", "type": "HDD"}
    report = {"cpu": {"max_ghz": 2.5}}
    slow = estimate.estimate(plan, hdd, report, "server", {"kind": "ethernet", "speed_mbit": 1000}, {"kind": "wifi", "band": "2.4"})
    assert slow["bottleneck"] == "the network"
    fast = estimate.estimate(plan, hdd, report, "server", {"kind": "ethernet", "speed_mbit": 1000}, {"kind": "ethernet", "speed_mbit": 1000})
    assert fast["bottleneck"] == "the laptop's disk"
    assert fast["seconds"] < slow["seconds"]
    usb2 = estimate.estimate(plan, {"name": "sda", "type": "SSD"}, report, "drive", media={"usb_mbit": 480})
    usb3 = estimate.estimate(plan, {"name": "sda", "type": "SSD"}, report, "drive", media={"usb_mbit": 5000})
    assert usb2["bottleneck"] == "the drive" and usb3["seconds"] < usb2["seconds"]
    # the speed measured while wiping counts
    wiped = {"shred": {"disks": [{"disk": "sda", "mb_per_s": 20}]}}
    measured = estimate.estimate(plan, hdd, wiped, "server", {"kind": "ethernet"}, {"kind": "ethernet"})
    assert measured["seconds"] > fast["seconds"]
    assert any("20 MB/s" in line for line in measured["lines"])


# ---------------------------------------------------------------- what is installed


def test_installed_after():
    img = {"plan": {"image": {"name": IMAGE}, "content": {"list": "EN_1"}}, "os": "Linux Mint 22 MATE"}
    first = backend.installed_after(None, img)
    assert first["image"] == IMAGE and first["content"] == ["EN_1"] and first["os"] == "Linux Mint 22 MATE"
    more = backend.installed_after(first, {"plan": {"image": None, "content": {"list": "DE_1"}}})
    assert more["content"] == ["EN_1", "DE_1"] and more["image"] == IMAGE
    again = backend.installed_after(more, img)
    assert again["content"] == ["EN_1"]


def test_present_install_texts():
    dev = {"serial": "S", "installed": {"os": "Linux Mint 22 MATE", "image": IMAGE, "content": ["EN_1", "DE_1"]}}
    assert present.installed_text(dev) == "Linux Mint 22 MATE (EN_1, DE_1)"
    assert present.install_status(dev) == "installed"
    dev["install_state"] = {"finished": False, "error": "stopped", "plan": {"image": {"name": IMAGE}}, "done": ["partition"]}
    assert present.install_status(dev) == "installation interrupted"
    sections = dict(present.info_sections(dev, False))
    rows = {r["label"]: r for r in sections["Installation"]}
    assert rows["Installed"]["value"] == "Linux Mint 22 MATE (EN_1, DE_1)"
    assert IMAGE in rows["Interrupted"]["value"]
    assert present.install_step_text({"step": "writing sda2"}) == "Writing partition sda2"
    assert present.csv_row(dev)["installed"] == "Linux Mint 22 MATE (EN_1, DE_1)"
    st = present.status({"serial": "S", "stage": "installing", "last_seen": 1}, True, 0.25, 600)
    assert st["installing"] and "Installing 25 %" in st["text"] and st["state"] == present.RUNNING


def test_extension_gets_the_installed_system():
    import copy

    from labdoo_rtk.server import firefox

    from sample_report import SAMPLE

    dev = {"serial": "S", "report": copy.deepcopy(SAMPLE),
           "installed": {"os": "Linux Mint 22 MATE", "image": IMAGE, "content": ["EN_DE_250"]}}
    assert firefox.form_values(dev)["os"] == "Linux Mint 22 MATE (EN_DE_250)"


def test_empty_none_list_is_not_offered(tmp_path):
    """Labdoo's FTP server has an empty none.txt: its installer's "no content" choice."""
    data = make_root(str(tmp_path / "ftp"))
    data["files"]["wiki-archive/content_list/none.txt"] = b""
    ftp = FakeFtp(data["files"])
    s = content.Store(str(tmp_path / "content"), get=ftp.get, opener=ftp.opener)
    s.check_updates()
    wait_jobs(s)
    assert [r["name"] for r in s.overview()[1]] == ["EN_1"]
    (tmp_path / "ftp" / "wiki-archive" / "content_list" / "none.txt").write_bytes(b"")
    assert [x["list"] for x in install.scan_root(str(tmp_path / "ftp"))["lists"]] == ["EN_1"]


def test_newest_kiwix_file_of_a_pattern():
    parsed = layout.parse_list("####lang_1\nEN\n\n####kiwix_1\nwiktionary_en_simple_all_maxi_*.zim\n")
    kiwix = {"EN": {"wiktionary_en_simple_all_maxi_2023-11.zim": 5, "wiktionary_en_simple_all_maxi_2024-06.zim": 6}}
    langs, missing = layout.resolve_list(parsed, {}, kiwix)
    assert [i["name"] for i in langs[0]["items"]] == ["wiktionary_en_simple_all_maxi_2024-06.zim"] and not missing
    assert layout.version_stem("phet_en_all_2026-05.zim") == "phet_en_all_*.zim"
    assert layout.version_stem("en-afristory.tar.gz") == "en-afristory.tar.gz"


def test_newer_kiwix_file_is_an_update_and_replaces_the_old_one(store, ftp):
    store.check_updates()
    store.download("list", "EN_1")
    wait_jobs(store)
    old = "wiki-archive/kiwix/wikis/EN/wikipedia_en_test_2026-01.zim"
    new = "wiki-archive/kiwix/wikis/EN/wikipedia_en_test_2026-05.zim"
    from content_fixture import zim

    ftp.files[new] = zim(b"y" * 6000)
    store.check_updates()
    wait_jobs(store)
    assert store.overview()[1][0]["state"] == "update"
    store.update_all()
    wait_jobs(store)
    assert [e for k, e in store.events if k == "finished"][-1]["error"] is None
    assert store.overview()[1][0]["state"] == "complete"
    assert os.path.exists(store.path(new)) and not os.path.exists(store.path(old))
    items = [i["path"] for i in store.plan(lst="EN_1")["content"]["langs"][0]["items"]]
    assert new in items and old not in items


# ---------------------------------------------------------------- images added by hand (legacy BIOS, own images)


def test_boot_mode_of_an_image():
    assert layout.image_boot("label: dos\n\n/dev/sda1 : start=2048, size=10, type=83, bootable\n") == \
        {"table": "dos", "bios": True, "uefi": False}
    assert layout.image_boot("label: gpt\n\n/dev/sda1 : start=2048, size=10, type=C12A7328-F81F-11D2-BA4B-00A0C93EC93B\n") == \
        {"table": "gpt", "bios": False, "uefi": True}
    # old sfdisk dump without a label line
    assert layout.image_boot("# partition table of /dev/sda\nunit: sectors\n\n/dev/sda1 : start=     2048, size=  10, Id=83, bootable\n")["table"] == "dos"
    assert layout.image_boot("") is None
    assert layout.image_problem(["parts", "sda1.ext4-ptcl-img.gz.aa"]) is None
    assert layout.image_problem(["lvm_vg_dev.list", "sda1.ext4-ptcl-img.gz.aa"]) == "lvm"
    assert layout.image_problem(["sda1.ext4-ptcl-img.zst.aa"]) == "compression"
    assert layout.image_problem(["sda1.ntfs-img.aa"]) == "old"


def test_manual_images_are_listed_and_installable(store, tmp_path):
    from content_fixture import HYBRID_IMAGE, LVM_IMAGE, MBR_IMAGE, make_manual

    data = make_manual(store.root)
    rows = {r["name"]: r for r in store.overview()[0]}
    assert {n: r["state"] for n, r in rows.items()} == {MBR_IMAGE: "manual", HYBRID_IMAGE: "manual", LVM_IMAGE: "manual"}
    assert "legacy BIOS mode only" in rows[MBR_IMAGE]["description"]
    assert "22_04_LTS_archive/CAT_Catalan_images/" + MBR_IMAGE in rows[MBR_IMAGE]["description"]
    assert "UEFI and in legacy BIOS" in rows[HYBRID_IMAGE]["description"]
    assert rows[LVM_IMAGE]["problem"] == "lvm" and "LVM" in rows[LVM_IMAGE]["description"]
    assert {i["name"] for i in store.local_images()} == {MBR_IMAGE, HYBRID_IMAGE}

    plan = store.plan(MBR_IMAGE)["image"]
    assert plan["path"] == f"22_04_LTS_archive/CAT_Catalan_images/{MBR_IMAGE}"
    assert plan["boot"]["table"] == "dos" and "sda-hidden-data-after-mbr" in plan["meta"] and "swappt-sda2.info" in plan["meta"]
    _blocks, used = data["parts"]["mbr"]
    assert plan["data_bytes"] == 4096 * len(used)
    hyb = store.plan(HYBRID_IMAGE)["image"]
    assert [p["fs"] for p in hyb["parts"]] == ["dd", "vfat"]
    assert hyb["data_bytes"] == len(data["raw"]) + 4096 * len(data["parts"]["hybrid"][1])
    with pytest.raises(ValueError):
        store.plan(LVM_IMAGE)

    # written to a drive into GENERIC_images, where the installers look
    drive = tmp_path / "drive"
    drive.mkdir()
    store.write_to_drive(str(drive), [MBR_IMAGE], [])
    wait_jobs(store)
    assert (drive / "GENERIC_images" / MBR_IMAGE / "sda-mbr").exists()
    found = install.scan_root(str(drive))
    assert [i["name"] for i in found["images"]] == [MBR_IMAGE]

    store.delete("image", MBR_IMAGE)
    wait_jobs(store)
    assert not os.path.exists(store.path(f"22_04_LTS_archive/CAT_Catalan_images/{MBR_IMAGE}"))
    assert MBR_IMAGE not in {r["name"] for r in store.overview()[0]}


def test_scan_finds_images_outside_generic_images(tmp_path):
    from content_fixture import HYBRID_IMAGE, MBR_IMAGE, make_manual

    make_root(str(tmp_path / "drive" / "labdoo"))
    make_manual(str(tmp_path / "drive" / "labdoo"))
    roots = install.find_roots(str(tmp_path / "drive"))
    assert str(tmp_path / "drive" / "labdoo") in roots
    names = []
    seen = set()
    for root in roots:
        for i in install.scan_root(root)["images"]:
            full = os.path.join(root, i["path"])
            if full not in seen:
                seen.add(full)
                names.append(i["name"])
    assert sorted(names) == sorted([IMAGE, MBR_IMAGE, HYBRID_IMAGE])


def test_raw_partition_restore_and_resume():
    from content_fixture import pigz_like as gz

    raw = os.urandom(300000)
    stream = gz(raw, every=16384)
    disk = Disk(len(raw))
    sink = clonezilla.Raw(disk.write, size=len(raw))
    st = clonezilla.Stream(sink)
    half = len(stream) // 2
    st.feed(stream[:half])
    cp = st.checkpoint()
    assert cp and cp["sink"]["u"] > 0
    # go on from the checkpoint with a fresh writer
    disk2 = Disk(len(raw))
    disk2.data[:cp["sink"]["u"]] = disk.data[:cp["sink"]["u"]]
    sink2 = clonezilla.Raw(disk2.write, size=len(raw), state=cp["sink"])
    st2 = clonezilla.Stream(sink2, resume=cp)
    st2.feed(stream[cp["c"]:])
    assert st2.finished and bytes(disk2.data) == raw
    import zlib

    assert sink2.data_crc == zlib.crc32(raw) and sink2.header.data_bytes == len(raw)
    with pytest.raises(clonezilla.ImageError, match="too small"):
        clonezilla.Stream(clonezilla.Raw(Disk(10).write, size=10)).feed(stream)


def test_boot_code_and_hidden_data(tmp_path, monkeypatch):
    from content_fixture import make_manual

    data = make_manual(str(tmp_path / "c"))
    disk = tmp_path / "disk.img"
    disk.write_bytes(b"\x00" * 446 + b"T" * 64 + b"\x55\xaa" + b"\xee" * (4096 * 4))
    inst = install.Installer.__new__(install.Installer)
    inst.meta_dir = str(tmp_path / "meta")
    os.makedirs(inst.meta_dir)
    for rel, v in data["files"].items():
        if "/PAE64" in rel and not rel.endswith(tuple("abcdefgh")):
            (tmp_path / "meta" / rel.rsplit("/", 1)[1]).write_bytes(v)
    inst.meta = {"disk": "sda"}
    inst.out = lambda t: None
    inst.boot = {"table": "dos", "bios": True, "uefi": False}
    monkeypatch.setattr(install, "partition_starts", lambda d: [8])  # 7 sectors free after the MBR
    inst._boot_code(str(disk))
    out = disk.read_bytes()
    mbr = data["files"]["22_04_LTS_archive/CAT_Catalan_images/PAE64_20_04_LTS_CAT_TEST/sda-mbr"]
    hidden = data["files"]["22_04_LTS_archive/CAT_Catalan_images/PAE64_20_04_LTS_CAT_TEST/sda-hidden-data-after-mbr"]
    assert out[:446] == mbr[:446] and out[446:512] == b"T" * 64 + b"\x55\xaa"  # the new partition table stays
    assert out[512:512 + len(hidden)] == hidden
    # does not fit: left out
    disk.write_bytes(b"\x00" * 512 + b"\xee" * 4096)
    monkeypatch.setattr(install, "partition_starts", lambda d: [3])
    inst._boot_code(str(disk))
    assert disk.read_bytes()[512:1024] == b"\xee" * 512


def test_manual_language_package(store, tmp_path):
    import gzip as gz

    root = store.root
    files = {
        "wiki-archive/content_list/TEST_EN_1.txt": b"####lang_1\nEN\n\n####wikis_1\nmy-wiki.tar.gz\n\n####kiwix_1\nmy_kiwix_*.zim\n\n"
                                                   b"####homepages_1\nfile:///home/labdoo/Public/wikis/EN/my-wiki/index.html\n\n",
        "wiki-archive/wikis/EN/my-wiki.tar.gz": gz.compress(b"x"),
    }
    for rel, data in files.items():
        p = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(data)
    row = next(r for r in store.overview()[1] if r["name"] == "TEST_EN_1")
    assert row["state"] == "manual" and "Added by hand" in row["description"]
    assert row["missing"] == ["EN/my_kiwix_*.zim"]
    from content_fixture import zim

    open(os.path.join(root, "wiki-archive", "kiwix", "wikis", "EN", "my_kiwix_2026-12.zim") if os.path.isdir(
        os.path.join(root, "wiki-archive", "kiwix", "wikis", "EN")) else _mk(root), "wb").write(zim(b"y" * 100))
    entry = next(x for x in store.local_lists() if x["name"] == "TEST_EN_1")
    assert entry["manual"] and entry["complete"] and not entry["missing"]
    plan = store.plan(None, "TEST_EN_1")
    assert [i["name"] for i in plan["content"]["langs"][0]["items"]] == ["my-wiki.tar.gz", "my_kiwix_2026-12.zim"]


def _mk(root):
    d = os.path.join(root, "wiki-archive", "kiwix", "wikis", "EN")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "my_kiwix_2026-12.zim")


def test_homepages_replace_and_add(tmp_path):
    from types import SimpleNamespace

    from labdoo_rtk.client import install

    a = tmp_path / "home/labdoo/.mozilla/firefox-esr/x.default-esr"
    b = tmp_path / "home/student/.mozilla/firefox-esr/y.default-esr"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    (a / "prefs.js").write_text('user_pref("a", 1);\nuser_pref("browser.startup.homepage", "about:blank");\n')
    (b / "prefs.js").write_text('user_pref("a", 1);')
    fake = SimpleNamespace(out=lambda *_: None)
    install.Installer._homepages(fake, str(tmp_path), 'file:///a|file:///b"c')
    want = 'user_pref("browser.startup.homepage", "file:///a|file:///b\\"c");'
    for d in (a, b):
        text = (d / "prefs.js").read_text()
        assert text.count("browser.startup.homepage") == 1 and want in text
        assert 'user_pref("a", 1);' in text


def test_resume_finds_renamed_disk(monkeypatch):
    import threading

    from labdoo_rtk.client import install
    from labdoo_rtk.client.collectors import storage

    disk = {"name": "sdb", "path": "/dev/sdb", "serial": "W1", "size_bytes": 500, "is_boot_device": False}
    stick = {"name": "sda", "path": "/dev/sda", "serial": "U1", "size_bytes": 16, "is_boot_device": True}
    monkeypatch.setattr(storage, "list_disks", lambda _smart: [stick, disk])
    state = {"plan": {"image": None, "content": None}, "done": [], "options": {},
             "disk": {"name": "sda", "path": "/dev/sda", "serial": "W1", "size_bytes": 500}}
    states, lines = [], []
    inst = install.Installer({"resume": state}, None, states.append, None, lines.append, threading.Event())
    assert inst._target_disk() == "/dev/sdb"
    assert inst.state["disk"]["name"] == "sdb" and states
    disk["serial"] = "OTHER"
    with pytest.raises(install.InstallError, match="not the one"):
        inst._target_disk()


def test_missing_chosen_folder_is_not_created(store):
    store.must_exist = True  # a folder the user chose, its drive not connected
    assert store.missing()
    store.check_updates()
    wait_jobs(store)
    errors = [i["error"] for k, i in store.events if k == "finished" and i["error"]]
    assert errors and "not found" in errors[0]
    assert not os.path.exists(store.root)
    store.must_exist = False
    store.check_updates()
    wait_jobs(store)
    assert os.path.isdir(store.root)


def test_source_on_target_disk(monkeypatch):
    from labdoo_rtk.client import install

    monkeypatch.setattr(install, "lsblk", lambda dev=None: [
        {"path": "/dev/sdb", "children": [{"path": "/dev/sdb1"}]}])
    monkeypatch.setattr(install, "mounts", lambda: {"/dev/sdb1": ["/media/usb"], "/dev/sda1": ["/media/other"]})
    assert install.source_on_disk("/media/usb/content", "/dev/sdb")
    assert not install.source_on_disk("/media/usb2/content", "/dev/sdb")
    assert not install.source_on_disk("/media/other", "/dev/sdb")
    assert not install.source_on_disk(None, "/dev/sdb")


def test_overview_shows_running_and_waiting_downloads(store):
    store.check_updates()
    wait_jobs(store)
    gate = threading.Event()
    store.jobs.add("blocker", lambda job: gate.wait(10))
    store.download("list", "EN_1")
    state = {r["name"]: r["state"] for r in store.overview()[1]}
    assert state["EN_1"] == "queued"
    gate.set()
    t0 = time.time()
    while store.jobs.busy() and time.time() - t0 < 20:
        states = {r["state"] for r in store.overview()[1] if r["name"] == "EN_1"}
        assert states <= {"queued", "downloading", "complete"}
        time.sleep(0.01)
    wait_jobs(store)
    assert {r["name"]: r["state"] for r in store.overview()[1]}["EN_1"] == "complete"


def test_install_from_paths_on_two_drives(tmp_path):
    """Console "install <image folder> <package .txt>": one plan with paths
    relative to a common folder, also when image and package are on
    different drives."""
    from labdoo_rtk.client import config, main

    make_root(str(tmp_path / "a" / "labdoo"))
    make_root(str(tmp_path / "b" / "content"))
    client = main.Client.__new__(main.Client)
    client.cfg = config.load(str(tmp_path / "none.ini"))
    img = tmp_path / "a" / "labdoo" / "GENERIC_images" / IMAGE
    lst = tmp_path / "b" / "content" / "wiki-archive" / "content_list" / "EN_1.txt"
    got = client.scan_paths(str(img), str(lst))
    root, plan = got["media"], got["plan"]
    assert root == str(tmp_path)
    assert plan["image"]["name"] == IMAGE and os.path.isdir(os.path.join(root, plan["image"]["path"]))
    items = [i for lang in plan["content"]["langs"] for i in lang["items"]]
    assert items and all(os.path.isfile(os.path.join(root, i["path"])) for i in items)
    assert plan["content"]["list"] == "EN_1"
    one = client.scan_paths(str(img), None)  # only the image: its install-disk folder
    assert one["media"] == str(tmp_path / "a" / "labdoo") and one["plan"]["content"] is None
    with pytest.raises(ValueError, match="no Clonezilla image"):
        client.scan_paths(str(tmp_path / "b"), None)
    with pytest.raises(ValueError, match="not in a wiki-archive/content_list folder"):
        client.scan_paths(None, str(img / "disk"))


def test_progress_counts_each_byte_once_and_stops_at_100():
    import threading

    from labdoo_rtk.client import install

    plan = {"image": {"name": "IMG", "path": "i", "parts": [
                {"part": "sda1", "fs": "vfat", "slices": [{"name": "a", "size": 100}]},
                {"part": "sda2", "fs": "ext4", "slices": [{"name": "b", "size": 300}]}]},
            "content": {"list": "EN_1", "langs": [{"lang": "EN", "homepages": "", "items": [
                {"kind": "wiki", "name": "w.tar.gz", "path": "w", "size": 100, "lang": "EN"}]}]}}
    seen = []
    inst = install.Installer({"plan": plan}, None, lambda s: None,
                             lambda d, f, e, i: seen.append((d, f, i)), lambda t: None, threading.Event())
    assert inst.steps == ["partition", "write", "check", "boot", "system", "content", "permissions"]
    inst.state["done"] += ["data:sda1"]
    inst.report("writing sda2", "b", 150, phase="write", step_fraction=0.5)
    d, f, i = seen[-1]
    assert i["bytes_done"] == 250 and i["bytes_total"] == 500 and d.startswith("step 2/7 - writing sda2 50 %")
    inst.state["done"] += ["data:sda2", "verify:sda1"]
    inst.report("checking sda2", check=150, phase="check", step_fraction=0.5)
    d, f, i = seen[-1]
    # transfer 400 of 500, check 100 + 150 of 400
    assert i["bytes_done"] == 400 and abs(f - 650 / 900) < 1e-9 and i["phase_no"] == 3
    inst.state["done"] += ["verify:sda2", "content:w"]
    inst.report("done", phase="permissions")
    assert seen[-1][1] == 1.0

    # without the check: no check step, all work is the transfer
    inst = install.Installer({"plan": plan, "verify": False}, None, lambda s: None,
                             lambda d, f, e, i: seen.append((d, f, i)), lambda t: None, threading.Event())
    assert "check" not in inst.steps and inst.total_work == 500 and inst.state["options"]["verify"] is False


def test_install_step_line():
    from labdoo_rtk.server import present

    line = present.install_step_line({"step": "checking sda2", "phase_no": 3, "phases": 7, "step_fraction": 0.4})
    assert line == "Step 3 of 7: Checking partition sda2 - 40 %"
    assert present.install_step_line({"step": "done", "phase_no": 7, "phases": 7}) == "Finished"


def test_hostname_replaces_the_whole_old_name(tmp_path):
    import threading

    from labdoo_rtk.client import install
    from labdoo_rtk.server.contentgui import default_hostname

    assert default_hostname("000067209") == "labdoo-000067209"
    etc = tmp_path / "etc"
    etc.mkdir()
    (etc / "hostname").write_text("labdoo-000xxxxx\n")
    (etc / "hosts").write_text("127.0.0.1 localhost\n127.0.1.1 labdoo-000xxxxx\n")
    inst = install.Installer({"plan": {"image": None, "content": None}, "hostname": "labdoo-000067209"}, None,
                             lambda s: None, None, lambda t: None, threading.Event())
    inst._hostname(str(tmp_path))
    assert (etc / "hostname").read_text() == "labdoo-000067209\n"
    assert "127.0.1.1 labdoo-000067209\n" in (etc / "hosts").read_text()


# ---------------------------------------------------------------- UEFI fallback loader


def _esp(tmp_path, files):
    for rel, data in files.items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
    return str(tmp_path)


def test_fallback_loader_from_ubuntu(tmp_path):
    root = _esp(tmp_path, {"EFI/ubuntu/shimx64.efi": b"shim", "EFI/ubuntu/grubx64.efi": b"grub",
                           "EFI/ubuntu/mmx64.efi": b"mm", "EFI/ubuntu/grub.cfg": b"cfg",
                           "EFI/ubuntu/BOOTX64.CSV": b"csv", "EFI/debian/grubx64.efi": b"other"})
    said = []
    text = install.fallback_loader(root, said.append)
    boot = tmp_path / "EFI" / "BOOT"
    assert text == "UEFI fallback loader: EFI/BOOT/BOOTX64.EFI from EFI/ubuntu/shimx64.efi (starts without a boot entry)"
    assert said == [text]
    assert (boot / "BOOTX64.EFI").read_bytes() == b"shim"
    assert sorted(p.name for p in boot.iterdir()) == ["BOOTX64.EFI", "grub.cfg", "grubx64.efi", "mmx64.efi"]
    assert (boot / "grubx64.efi").read_bytes() == b"grub"


def test_fallback_loader_already_there(tmp_path):
    root = _esp(tmp_path, {"efi/boot/bootx64.efi": b"own", "efi/ubuntu/shimx64.efi": b"shim"})
    said = []
    assert install.fallback_loader(root, said.append) is None
    assert (tmp_path / "efi" / "boot" / "bootx64.efi").read_bytes() == b"own" and "already" in said[0]
    assert sorted(p.name for p in (tmp_path / "efi" / "boot").iterdir()) == ["bootx64.efi"]


def test_fallback_loader_grub_only_and_existing_boot_folder(tmp_path):
    root = _esp(tmp_path, {"EFI/Boot/fbx64.efi": b"fb", "EFI/fedora/grubx64.efi": b"grub", "EFI/fedora/fbx64.efi": b"x"})
    text = install.fallback_loader(root)
    assert "EFI/Boot/BOOTX64.EFI from EFI/fedora/grubx64.efi" in text
    assert (tmp_path / "EFI" / "Boot" / "BOOTX64.EFI").read_bytes() == b"grub"
    assert (tmp_path / "EFI" / "Boot" / "fbx64.efi").read_bytes() == b"fb"  # untouched, not copied over


def test_fallback_loader_without_efi_folder(tmp_path):
    assert install.fallback_loader(str(tmp_path)) is None
    _esp(tmp_path, {"EFI/tools/shell.efi": b"x"})
    assert install.fallback_loader(str(tmp_path)) is None
