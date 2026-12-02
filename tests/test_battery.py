from labdoo_rtk.client.collectors import battery
from labdoo_rtk.common.batteryeval import evaluate

GOOD = {
    "name": "BAT0", "present": True, "status": "Charging", "full_mah": 3510, "design_mah": 3690,
    "health_percent": 95.1, "full_wh": 53.9, "charge_percent": 87, "cycle_count": 212,
}


def test_used_battery_ok():
    assert evaluate(GOOD) == ("ok", [])


def test_broken_battery_that_looks_new():
    # seen on a real laptop: charging at 0 %, 100 % health, 7 Wh, 0 cycles
    b = dict(GOOD, full_mah=480, design_mah=480, health_percent=100.0, full_wh=7.1, charge_percent=0, cycle_count=0)
    verdict, reasons = evaluate(b)
    assert verdict == "likely defect"
    assert any("7.1 Wh" in r for r in reasons)
    assert any("0 charge cycles" in r for r in reasons)


def test_pristine_values_alone():
    b = dict(GOOD, full_mah=3690, health_percent=100.0, cycle_count=0)
    assert evaluate(b)[0] == "likely defect"
    # 100 % health alone is only a note
    b = dict(GOOD, full_mah=3690, health_percent=100.0)
    verdict, reasons = evaluate(b)
    assert verdict == "ok" and reasons


def test_does_not_charge():
    b = dict(GOOD, charge_percent=40, charge_trend={"minutes": 6, "start_percent": 40, "delta_percent": 0, "delta_mah": 0})
    assert evaluate(b)[0] == "likely defect"
    b["charge_trend"] = {"minutes": 6, "start_percent": 40, "delta_percent": 3}
    assert evaluate(b)[0] == "ok"


def test_reported_defect_wins():
    b = dict(GOOD, reported_defect=True, defect_reasons=["health reported as Dead"])
    assert evaluate(b) == ("defect", ["health reported as Dead"])


def test_charge_trend():
    battery._ac_start.clear()
    b = {"name": "BAT9", "charge_percent": 50, "now_mah": 1000}
    assert battery._charge_trend(b, True, now=0) == {"minutes": 0.0, "start_percent": 50, "delta_percent": 0, "delta_mah": 0}
    b = {"name": "BAT9", "charge_percent": 55, "now_mah": 1100}
    t = battery._charge_trend(b, True, now=600)
    assert t["minutes"] == 10 and t["delta_percent"] == 5 and t["delta_mah"] == 100
    assert battery._charge_trend(b, False, now=700) is None
    assert "BAT9" not in battery._ac_start
