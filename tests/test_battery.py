from labdoo_rtk.client.collectors import battery
from labdoo_rtk.common.batteryeval import evaluate

GOOD = {
    "name": "BAT0", "present": True, "status": "Charging", "full_mah": 3510, "design_mah": 3690,
    "health_percent": 95.1, "full_wh": 53.9, "charge_percent": 87, "cycle_count": 212,
}


SEEN = {"minutes": 4, "start_percent": 80, "delta_percent": 2}


def test_used_battery_ok():
    assert evaluate(dict(GOOD, charge_trend=SEEN)) == ("ok", [])
    # falling on battery counts as well
    assert evaluate(dict(GOOD, discharge_trend={"minutes": 3, "delta_percent": 0, "delta_mah": -40}))[0] == "ok"


def test_not_seen_working_is_unverified():
    verdict, reasons = evaluate(GOOD)
    assert verdict == "unverified" and reasons == ["not seen charging or discharging yet"]
    # full on AC: nothing moves yet
    b = dict(GOOD, charge_percent=100, charge_trend={"minutes": 10, "start_percent": 100, "delta_percent": 0, "delta_mah": 0})
    assert evaluate(b)[0] == "unverified"


def test_new_looking_values_are_fine():
    b = dict(GOOD, full_mah=3690, design_mah=3690, health_percent=100.0, cycle_count=0, charge_trend=SEEN)
    assert evaluate(b) == ("ok", [])


def test_broken_battery():
    # seen on a real laptop: charging at 0 %, 7 Wh
    b = dict(GOOD, full_mah=480, design_mah=480, health_percent=100.0, full_wh=7.1, charge_percent=0, cycle_count=0)
    verdict, reasons = evaluate(b)
    assert verdict == "defect" and any("7.1 Wh" in r for r in reasons)


def test_short_runtime_fails():
    verdict, reasons = evaluate(dict(GOOD, charge_trend=SEEN, runtime_estimate_h=0.4))
    assert verdict == "defect" and reasons == ["estimated runtime only 24 min"]
    assert evaluate(dict(GOOD, charge_trend=SEEN, runtime_estimate_h=0.5))[0] == "ok"


def test_does_not_charge():
    b = dict(GOOD, charge_percent=40, charge_trend={"minutes": 6, "start_percent": 40, "delta_percent": 0, "delta_mah": 0})
    assert evaluate(b)[0] == "defect"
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


def test_discharge_trend():
    battery._bat_start.clear()
    b = {"name": "BAT9", "charge_percent": 80, "now_mah": 3000}
    assert battery._discharge_trend(b, True, now=0) is None
    assert battery._discharge_trend(b, False, now=0)["delta_percent"] == 0
    b = {"name": "BAT9", "charge_percent": 78, "now_mah": 2900}
    t = battery._discharge_trend(b, False, now=300)
    assert t["minutes"] == 5 and t["delta_percent"] == -2 and t["delta_mah"] == -100


def test_capacity_limit_20_percent():
    worn = dict(GOOD, health_percent=18.5, charge_trend=SEEN)
    verdict, reasons = evaluate(worn)
    assert verdict == "defect" and "only 18.5 % of its original capacity left" in reasons
    # 25 %: weak, but above Labdoo's limit, also when an older client called it defect
    old = dict(GOOD, health_percent=25, charge_trend=SEEN, reported_defect=True,
               defect_reasons=["only 25% of design capacity left"])
    assert evaluate(old) == ("ok", [])
    assert battery._judge(dict(GOOD, health_percent=25))[0] is False
    assert battery._judge(dict(GOOD, health_percent=19))[0] is True
