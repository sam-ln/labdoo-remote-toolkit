"""Battery state from /sys/class/power_supply.

Units in sysfs: charge_* in uAh, energy_* in uWh, voltage_* in uV,
current_* in uA, power_* in uW.
"""

import glob
import os
import time

from ..util import IS_LINUX, read_file, read_int

PS = "/sys/class/power_supply"


def _batteries():
    out = []
    for path in sorted(glob.glob(os.path.join(PS, "*"))):
        if read_file(os.path.join(path, "type")) == "Battery":
            # skip peripherals (wireless mice etc.)
            if read_file(os.path.join(path, "scope")) == "Device":
                continue
            out.append(path)
    return out


def ac_online():
    for path in glob.glob(os.path.join(PS, "*")):
        if read_file(os.path.join(path, "type")) == "Mains":
            if read_file(os.path.join(path, "online")) == "1":
                return True
    return False


def adapter_voltage():
    """Voltage the power adapter delivers, where the kernel knows it: USB-C
    (Power Delivery / UCSI) chargers. Classic barrel-plug adapters report
    no voltage. Returns volts or None."""
    best = None
    for path in glob.glob(os.path.join(PS, "*")):
        kind = read_file(os.path.join(path, "type")) or ""
        if not kind.startswith("USB") and kind != "Mains":
            continue
        if read_file(os.path.join(path, "online")) != "1":
            continue
        for name in ("voltage_now", "voltage_max"):
            uv = read_int(os.path.join(path, name))
            if uv and 5_000_000 <= uv <= 48_000_000:  # 5-48 V: a laptop charger
                v = round(uv / 1e6, 1)
                best = max(best or 0, v)
                break
    return best


def _mah(uah):
    return round(uah / 1000) if uah else None


def read_battery(path, assumed_load_watts=10.0):
    r = lambda name: read_int(os.path.join(path, name))  # noqa: E731
    s = lambda name: read_file(os.path.join(path, name))  # noqa: E731

    present = s("present")
    info = {
        "name": os.path.basename(path),
        "present": present != "0",
        "status": s("status"),
        "health": s("health"),
        "capacity_level": s("capacity_level"),
        "manufacturer": s("manufacturer"),
        "model": s("model_name"),
        "technology": s("technology"),
        "cycle_count": r("cycle_count"),
        "charge_percent": r("capacity"),
    }
    if not info["present"]:
        info["reported_defect"] = None
        return info

    v_now = r("voltage_now")
    v_design = r("voltage_min_design") or r("voltage_max_design")
    info["voltage_now_v"] = round(v_now / 1e6, 2) if v_now else None
    info["voltage_design_v"] = round(v_design / 1e6, 2) if v_design else None
    v_calc = v_design or v_now

    full = r("charge_full")
    design = r("charge_full_design")
    now = r("charge_now")
    if full is None and r("energy_full") is not None and v_calc:
        # convert uWh to uAh using the design voltage
        full = int(r("energy_full") / (v_calc / 1e6))
        design = int(r("energy_full_design") / (v_calc / 1e6)) if r("energy_full_design") else None
        now = int(r("energy_now") / (v_calc / 1e6)) if r("energy_now") is not None else None
    info["full_mah"] = _mah(full)
    info["design_mah"] = _mah(design)
    info["now_mah"] = _mah(now)
    if full and design:
        info["health_percent"] = round(100 * full / design, 1)
    else:
        info["health_percent"] = None

    energy_full_wh = None
    if r("energy_full"):
        energy_full_wh = r("energy_full") / 1e6
    elif full and v_calc:
        energy_full_wh = (full / 1e6) * (v_calc / 1e6)
    info["full_wh"] = round(energy_full_wh, 1) if energy_full_wh else None

    # Current draw
    power_w = None
    if r("power_now"):
        power_w = r("power_now") / 1e6
    elif r("current_now") and v_now:
        power_w = (r("current_now") / 1e6) * (v_now / 1e6)
    discharging = (info["status"] or "").lower() == "discharging"
    info["power_now_w"] = round(power_w, 2) if power_w else None
    info["current_now_ma"] = round(r("current_now") / 1000) if r("current_now") else None

    if energy_full_wh:
        if discharging and power_w and power_w > 0.5:
            hours = energy_full_wh / power_w
            info["runtime_basis"] = f"measured draw {power_w:.1f} W on battery"
        else:
            hours = energy_full_wh / assumed_load_watts
            info["runtime_basis"] = (
                f"assumed {assumed_load_watts:g} W average draw "
                "(unplug AC for a measured value)"
            )
        info["runtime_estimate_h"] = round(hours, 1)
    else:
        info["runtime_estimate_h"] = None
        info["runtime_basis"] = None

    y = r("manufacture_year")
    info["manufacture_year"] = y if y and 1995 < y < 2100 else None

    info["reported_defect"], info["defect_reasons"] = _judge(info)
    return info


def _judge(info):
    reasons = []
    health = (info.get("health") or "").lower()
    if health and health not in ("good", "unknown"):
        reasons.append(f"health reported as {info['health']}")
    level = (info.get("capacity_level") or "").lower()
    status = (info.get("status") or "").lower()
    if not info.get("full_mah"):
        reasons.append("full charge capacity is 0 / not reported")
    hp = info.get("health_percent")
    if hp is not None and hp < 30:
        reasons.append(f"only {hp}% of design capacity left")
    if status == "unknown" and level == "unknown" and not info.get("charge_percent"):
        reasons.append("status unknown, no charge reported")
    if status == "not charging" and (info.get("charge_percent") or 0) < 90:
        reasons.append("not charging although not full")
    return bool(reasons), reasons


# battery name -> first sample taken while on AC: (time, percent, mAh)
_ac_start = {}


def _charge_trend(b, on_ac, now=None):
    """How the charge changed since AC was connected (or the client
    started). Lets the server spot batteries that do not charge."""
    now = time.monotonic() if now is None else now
    name = b["name"]
    if not on_ac or b.get("charge_percent") is None:
        _ac_start.pop(name, None)
        return None
    if name not in _ac_start:
        _ac_start[name] = (now, b.get("charge_percent"), b.get("now_mah"))
    t0, p0, m0 = _ac_start[name]
    trend = {
        "minutes": round((now - t0) / 60, 1),
        "start_percent": p0,
        "delta_percent": b["charge_percent"] - p0,
    }
    if m0 is not None and b.get("now_mah") is not None:
        trend["delta_mah"] = b["now_mah"] - m0
    return trend


def collect(assumed_load_watts=10.0):
    if not IS_LINUX:
        return {"installed": None, "batteries": [], "ac_online": None}
    bats = [read_battery(p, assumed_load_watts) for p in _batteries()]
    installed = any(b["present"] for b in bats)
    ac = ac_online()
    for b in bats:
        if b["present"]:
            b["charge_trend"] = _charge_trend(b, ac)
    return {"installed": installed, "ac_online": ac, "adapter_voltage_v": adapter_voltage() if ac else None, "batteries": bats}
