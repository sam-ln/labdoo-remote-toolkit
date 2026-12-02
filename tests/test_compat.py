"""Different versions of server, client and extension must not crash each other."""

import copy

from labdoo_rtk import __version__
from labdoo_rtk.common import version
from labdoo_rtk.server import firefox, present

from sample_report import SAMPLE


def test_version_compare():
    assert version.compare("0.6.0", "v0.6") == 0
    assert version.compare("0.5.9", "0.6.0") == -1
    assert version.compare("0.10.0", "0.9.1") == 1
    assert version.compare("0.6.0.dev1", "0.6") == 0
    assert version.compare(None, "0.6.0") is None
    assert version.compare("garbage", "0.6.0") is None
    assert version.note("0.6.0", "0.6.0") is None
    assert "outdated" in version.note("0.5.0", "0.6.0")
    assert "update the server" in version.note("0.7.0", "0.6.0")


def _dev(report):
    return {"serial": "X1", "report": report, "stage": "done", "first_seen": 1}


def _all(dev):
    present.summary(dev, True, 0.5)
    present.summary(dev, False)
    present.problems(dev)
    present.info_sections(dev, True)
    present.as_text(dev, False)
    present.csv_row(dev)
    firefox.safe_entry(dev)


def test_extra_and_missing_fields():
    r = copy.deepcopy(SAMPLE)
    r["new_section"] = {"anything": [1, 2]}
    r["cpu"]["new_field"] = "x"
    for d in r["storage"]["disks"]:
        del d["name"]
    for b in r["battery"]["batteries"]:
        b.pop("name", None)
    del r["memory"]
    _all(_dev(r))
    assert present.tests(_dev(r), True)  # still has results


def test_wrong_types_do_not_crash():
    for bad in ({"cpu": "fast"}, {"storage": [1, 2]}, {"battery": {"batteries": "none"}}, {"system": None}, {"shred": "yes"}):
        r = copy.deepcopy(SAMPLE)
        r.update(bad)
        dev = _dev(r)
        _all(dev)
        assert present.summary(dev, True)["serial"] == "X1"
    dev = _dev(SAMPLE)
    dev["stage"] = "some_future_stage"
    _all(dev)
    assert present.summary(dev, True, progress="45%")["serial"] == "X1"


def test_client_version_row():
    r = copy.deepcopy(SAMPLE)
    r["client_version"] = "0.1.0"
    rows = {x["label"]: x for _, rs in present.info_sections(_dev(r), True) for x in rs}
    assert "outdated" in rows["Client version"]["value"]
    r["client_version"] = __version__
    rows = {x["label"]: x for _, rs in present.info_sections(_dev(r), True) for x in rs}
    assert rows["Client version"]["value"] == __version__
