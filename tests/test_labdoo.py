import copy
import os

import pytest

from labdoo_rtk.server import firefox, labdoo, present
from labdoo_rtk.server.db import Database

from sample_report import SAMPLE

ROW = (
    '["<!--{id} (comment)--><a href=/content/{id}>{id}</a>","{st}","Hub","","Germany","{sn}","no","{model}",'
    '"2026-12-02",0,"","",1,0,0,0,0,0,0,0," id:{id} hub:Hub edoovillage: status:{st} notes: tagger:x '
    'serialnumber:{sn} pickmeup:no  model:{model} createddate:2026-12-02 wh:0 link:<!--{id}--> s0:1",""],'
)


def dashboard(rows):
    head = "var data = google.visualization.arrayToDataTable([\n['Labdoo ID', 'Status', 'Serial number'], "
    return head + "".join(ROW.format(id=i, st=st, sn=sn, model=m) for i, st, sn, m in rows) + "]);"


PAGE = (
    '<title>000067212 | Labdoo</title><div class="field field-name-field-status field-type-list-text">'
    '<div class="field-label">Status:&nbsp;</div><div class="field-items"><div class="field-item even">'
    "[S1] Donated, waiting to pass quality assurance</div></div></div>"
    '<div class="field field-name-field-model"><div class="field-label">Model:&nbsp;</div><div class="field-items">'
    '<div class="field-item even">MacBookAir6,2</div></div></div><div class="field field-name-field-serial-number">'
    '<div class="field-label">Serial number:&nbsp;</div><div class="field-items"><div class="field-item even">'
    "C02NK77BG086</div></div></div>"
)

LIST = [
    ("000067212", "S1", "C02NK77BG086", "MacBookAir6,2"),
    ("000067208", "S0", "HF7QDC2 - ACE17193", "DELL Latitude 5470"),
    ("000067201", "S0", "R91159G0", "Lenovo"),
    ("000067202", "S0", "R91159G0", "Lenovo"),
    ("000000500", "S4", "unknown", "HP"),
    ("000012345", "S2", "PF0ABCDE", "ThinkPad"),
]


def test_ids():
    assert labdoo.normalize_id("67212") == "000067212"
    assert labdoo.normalize_id(" 000067212 ") == "000067212"
    for bad in ("", "0", "abc", "1234567890", "-5"):
        with pytest.raises(ValueError):
            labdoo.normalize_id(bad)
    assert labdoo.short_id("000067212") == "67212"
    assert labdoo.url("67212") == "https://platform.labdoo.org/content/000067212"
    assert present.labdoo_status_text("S1") == "[S1] Donated, waiting to pass quality assurance"


def test_parse_and_match():
    ix = labdoo.Index(labdoo.parse_dashboard(dashboard(LIST)))
    assert ix.get("000067212")["model"] == "MacBookAir6,2"
    assert [e["id"] for e in ix.find("c02nk77bg086")] == ["000067212"]
    assert [e["id"] for e in ix.find("HF7QDC2")] == ["000067208"]  # serial with extra text
    assert len(ix.find("R91159G0")) == 2  # entered twice
    assert ix.find("UNKNOWN") == []  # placeholder
    assert labdoo.parse_page(PAGE, "000067212") == {
        "id": "000067212",
        "serial": "C02NK77BG086",
        "model": "MacBookAir6,2",
        "status": "S1",
    }
    with pytest.raises(labdoo.LabdooError):
        labdoo.parse_dashboard("<html>maintenance</html>")


def test_download_apply_import(tmp_path, monkeypatch):
    monkeypatch.setattr(labdoo.config, "config_dir", lambda: str(tmp_path))
    ix = labdoo.download_list(get=lambda url, timeout=0: dashboard(LIST))
    assert labdoo.cached_index().get("000067212")
    db = Database(str(tmp_path / "d.sqlite3"))
    for serial in ("HF7QDC2", "R91159G0", "NOTONLABDOO"):
        db.touch(serial)
    db.touch("PF0ABCDE")
    db.update_report("PF0ABCDE", copy.deepcopy(SAMPLE))
    db.set_labdoo("PF0ABCDE", "000012345", "S1")
    done = labdoo.apply(db, ix)
    assert done["ids"] == [("HF7QDC2", "000067208")] or ("HF7QDC2", "000067208") in done["ids"]
    assert done["statuses"] == 1 and db.get("PF0ABCDE")["labdoo_status"] == "S2"
    assert done["several"] == [("R91159G0", ["000067201", "000067202"])]
    assert db.get("NOTONLABDOO")["labdoo_id"] is None

    # imported from the site: grey until it connects
    assert db.import_device("C02NK77BG086", "MacBookAir6,2", "000067212", "S1")
    dev = db.get("C02NK77BG086")
    s = present.summary(dev, False)
    assert (s["labdoo_id"], s["labdoo_status"], s["model"], s["connected"]) == ("67212", "S1", "MacBookAir6,2", False)
    assert s["status"] == "not connected yet"
    assert present.summary(db.get("NOTONLABDOO"), False)["labdoo_id"] == "untagged"

    # the laptop connects with its serial in another spelling and takes the entry over
    db.import_device("XA0512118H - extra", "HP", "000000777", None)
    assert db.adopt_import("XA0512118H", labdoo.same_serial)
    db.touch("XA0512118H")
    assert db.get("XA0512118H")["labdoo_id"] == "000000777"


def test_backend_takes_id_from_cache(tmp_path, monkeypatch):
    from labdoo_rtk.server.backend import Backend

    monkeypatch.setattr(labdoo.config, "config_dir", lambda: str(tmp_path))
    labdoo.download_list(get=lambda url, timeout=0: dashboard(LIST))
    db = Database(str(tmp_path / "d.sqlite3"))
    be = Backend(
        type("C", (), {"bind": "127.0.0.1", "port": 0, "token": "t", "advertise": False, "labdoo_online": True}),
        db,
        lambda *a: None,
    )
    db.touch("C02NK77BG086")
    be._labdoo_id_from_cache("C02NK77BG086")
    assert db.get("C02NK77BG086")["labdoo_id"] == "000067212"
    db.touch("R91159G0")
    be._labdoo_id_from_cache("R91159G0")  # two dootronics: no guess
    assert db.get("R91159G0")["labdoo_id"] is None


def test_firefox_helper_stores_id(tmp_path):
    path = str(tmp_path / "d.sqlite3")
    db = Database(path)
    db.touch("PF0ABCDE")
    db.update_report("PF0ABCDE", copy.deepcopy(SAMPLE))
    r = firefox.handle({"cmd": "set_labdoo_id", "serial": "PF0ABCDE", "id": "67300", "status": "S0"}, path)
    assert r == {"ok": True, "updated": 1}
    assert (db.get("PF0ABCDE")["labdoo_id"], db.get("PF0ABCDE")["labdoo_status"]) == ("000067300", "S0")
    assert firefox.handle({"cmd": "set_labdoo_id", "serial": "PF0ABCDE", "id": "x"}, path)["ok"] is False
    [e] = firefox.handle({"cmd": "list"}, path)["devices"]
    assert e["labdoo_id"] == "000067300"


def test_old_database_gets_columns(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.sqlite3")
    c = sqlite3.connect(path)
    c.execute(
        "CREATE TABLE devices (serial TEXT PRIMARY KEY, hostname TEXT, ip TEXT, first_seen REAL, last_seen REAL,"
        " stage TEXT, stage_detail TEXT, lost_during TEXT, report TEXT NOT NULL DEFAULT '{}')"
    )
    c.execute("INSERT INTO devices(serial, first_seen, last_seen) VALUES('OLD1', 1, 1)")
    c.commit()
    c.close()
    db = Database(path)
    db.set_labdoo("OLD1", "000000001")
    assert db.get("OLD1")["labdoo_id"] == "000000001"
    assert os.path.isfile(path)


def test_parse_ids():
    assert labdoo.parse_ids("67212, 67213\n000067212; https://platform.labdoo.org/content/000000500") == [
        "000067212",
        "000067213",
        "000000500",
    ]
    assert labdoo.parse_ids("  ") == []
    with pytest.raises(ValueError, match="abc"):
        labdoo.parse_ids("67212 abc")


def test_fetch_user():
    urls = []

    def get(url, timeout=0):
        urls.append(url)
        return dashboard(LIST)

    entries = labdoo.fetch_user("999999", get=get)
    assert urls == ["https://platform.labdoo.org/content/dootronics-dashboard?u=999999"]
    assert [e["id"] for e in entries][:2] == ["000067212", "000067208"]  # newest first
    assert labdoo.fetch_user("1", get=lambda url, timeout=0: dashboard([])) == []
    with pytest.raises(ValueError):
        labdoo.fetch_user("999999&x=1", get=get)


def test_get_errors(monkeypatch):
    import socket
    import urllib.error

    def fail(exc):
        def urlopen(*a, **k):
            raise exc

        monkeypatch.setattr(labdoo.urllib.request, "urlopen", urlopen)
        with pytest.raises(labdoo.LabdooError) as info:
            labdoo._get("https://platform.labdoo.org/x")
        return info.value

    assert fail(urllib.error.URLError(socket.gaierror(-2, "Name or service not known"))).kind == "offline"
    assert fail(urllib.error.URLError(TimeoutError("timed out"))).kind == "timeout"
    assert fail(TimeoutError("timed out")).kind == "timeout"
    assert fail(ConnectionResetError(104, "reset")).kind == "broken"
    e = fail(urllib.error.HTTPError("u", 503, "Service Unavailable", {}, None))
    assert (e.kind, e.code) == ("http", 503)
    with pytest.raises(labdoo.LabdooError) as info:
        labdoo.parse_dashboard("<html>maintenance</html>")
    assert info.value.kind == "page"


def test_labels_urls():
    base = "https://platform.labdoo.org/content/tag-one-dooject?"
    assert labdoo.labels_urls(["67220", "000067212", "67220"]) == [base + "id=000067220&id=000067212"]
    assert labdoo.labels_urls([]) == []
    urls = labdoo.labels_urls([str(n) for n in range(1, 251)])
    assert len(urls) == 3 and urls[2].count("id=") == 50 and all(len(u) < 2000 for u in urls)


def test_parse_labels():
    import os

    page = open(os.path.join(os.path.dirname(__file__), "data", "labels_tables.html"), encoding="utf-8").read()
    labels = labdoo.parse_labels("<header>site</header>" + page)
    assert [e["id"] for e in labels] == ["000067212", "000067220"]
    assert labels[0]["tags"] == ["Device tag", "Power adap. tag", "Batt. comp. tag"]
    assert labels[0]["battery"] == ["Not available"] and "donations" in labels[0]["note"]
    assert labdoo.parse_labels("<html>no labels</html>") == []
    pages = []
    assert labdoo.fetch_labels(["67212"], get=lambda u: pages.append(u) or page)[0]["id"] == "000067212"
    assert pages == [labdoo.labels_urls(["67212"])[0]]
