"""Judge a battery from the values the client reported.

A battery passes only when it is seen working: its charge rises on AC or
falls on battery. Until then it is "unverified". Values that look brand
new (100 % health, 0 cycles) are not held against it.
"""

import re

LOW_WH = 10.0  # a laptop battery holding less than this is close to dead
CHARGE_WATCH_MIN = 5  # minutes on AC without the charge rising
MIN_RUNTIME_H = 0.5  # estimated runtime below this fails
MIN_HEALTH = 20  # % of the design capacity; Labdoo: below, the battery should be replaced


def _changed(trend):
    trend = trend or {}
    return any(isinstance(trend.get(k), (int, float)) and trend[k] != 0 for k in ("delta_percent", "delta_mah"))


def seen_working(b):
    """The charge was seen rising on AC or falling on battery (any change
    counts: a laptop without an AC sensor reports "on battery" always)."""
    return _changed(b.get("charge_trend")) or _changed(b.get("discharge_trend"))


def evaluate(b):
    """Return (verdict, reasons). verdict is "ok", "unverified" or
    "defect"; reasons is a list of short texts."""
    # older clients failed batteries under 30 % health; the limit is MIN_HEALTH here
    defect = [
        r for r in (b.get("defect_reasons") or []) if not re.fullmatch(r"only .+% of design capacity left", r)
    ] if b.get("reported_defect") else []
    notes = []

    wh = b.get("full_wh")
    if wh is not None and 0 < wh < LOW_WH:
        defect.append(f"very low capacity ({wh:g} Wh)")

    health = b.get("health_percent")
    if isinstance(health, (int, float)) and 0 < health < MIN_HEALTH:
        defect.append(f"only {health:g} % of its original capacity left")

    runtime = b.get("runtime_estimate_h")
    if isinstance(runtime, (int, float)) and runtime < MIN_RUNTIME_H:
        defect.append(f"estimated runtime only {round(runtime * 60):d} min")

    trend = b.get("charge_trend") or {}
    if trend.get("minutes", 0) >= CHARGE_WATCH_MIN and trend.get("start_percent", 100) < 95:
        if (trend.get("delta_percent") or 0) <= 0 and (trend.get("delta_mah") or 0) <= 0:
            defect.append(f"does not charge (no increase in {trend['minutes']:g} min on AC)")
    if (b.get("status") or "").lower() == "charging" and b.get("charge_percent") == 0:
        notes.append("charging but at 0 %")

    if defect:
        return "defect", defect + notes
    if not seen_working(b):
        return "unverified", ["not seen charging or discharging yet"] + notes
    return "ok", notes
