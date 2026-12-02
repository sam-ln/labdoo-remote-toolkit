"""Judge a battery from the values the client reported.

All laptops are used, so a battery that looks brand new is suspicious:
broken packs and cheap controllers often report full capacity equal to
design capacity, 100 % health and 0 cycles. Signs are split into strong
ones (enough on their own) and weak ones (two are needed).
"""

LOW_WH = 10.0  # a laptop battery holding less than this is close to dead
CHARGE_WATCH_MIN = 5  # minutes on AC without the charge rising


def evaluate(b):
    """Return (verdict, reasons). verdict is "ok", "likely defect" or
    "defect"; reasons is a list of short texts."""
    defect = list(b.get("defect_reasons") or []) if b.get("reported_defect") else []
    strong, weak = [], []

    wh = b.get("full_wh")
    if wh is not None and 0 < wh < LOW_WH:
        strong.append(f"very low capacity ({wh:g} Wh)")

    status = (b.get("status") or "").lower()
    charge = b.get("charge_percent")
    trend = b.get("charge_trend") or {}
    if trend.get("minutes", 0) >= CHARGE_WATCH_MIN and trend.get("start_percent", 100) < 95:
        if (trend.get("delta_percent") or 0) <= 0 and (trend.get("delta_mah") or 0) <= 0:
            strong.append(f"does not charge (no increase in {trend['minutes']:g} min on AC)")
    if status == "charging" and charge == 0:
        weak.append("charging but at 0 %")

    health = b.get("health_percent")
    full, design = b.get("full_mah"), b.get("design_mah")
    if health is None:
        weak.append("health not reported")
    elif health >= 99.5 or (full and design and full == design):
        weak.append("reports 100 % health (unusual for a used battery)")
    cycles = b.get("cycle_count")
    if cycles == 0:
        weak.append("0 charge cycles")

    if defect:
        return "defect", defect + strong + weak
    if strong or len(weak) >= 2:
        return "likely defect", strong + weak
    return "ok", weak
