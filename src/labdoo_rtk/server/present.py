"""Turn a stored device report into what the GUI shows: the status line,
the information rows, the test results and the CSV export."""

import functools
import logging
import re
import time

from .. import __version__
from ..common import age, batteryeval, fmt
from ..common import version as versions
from . import labdoo
from .i18n import _, language

log = logging.getLogger(__name__)
UNREADABLE = "data not readable (different version?)"


def _safe(fallback):
    """Data written by an older or newer client may look different. Show
    what is possible instead of failing; fallback(dev, *args) is used
    when the normal path raises."""

    def wrap(fn):
        @functools.wraps(fn)
        def inner(dev, *args, **kw):
            try:
                return fn(dev, *args, **kw)
            except Exception:
                log.exception("%s failed for %s", fn.__name__, (dev or {}).get("serial"))
                return fallback(dev, *args, **kw)

        return inner

    return wrap


# test states
PASS, FAIL, WARN, RUNNING, MISSING, NA = "pass", "fail", "warn", "running", "missing", "na"
UNVERIFIED = "unverified"  # nothing wrong found, but not seen working either
RUNNING_STAGES = ("connected", "collecting", "stress_test")


def _v(x, suffix=""):
    if x is None or x == "":
        return None
    return f"{x}{suffix}"


def _yn(x):
    if x is None:
        return None
    return _("yes") if x else _("no")


def _join(*parts, sep=" "):
    return sep.join(str(p) for p in parts if p not in (None, "")) or None


def fmt_time(ts):
    if not ts:
        return None
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def _pairs(items):
    """(label, value) or (label, value, {"bold": True}) -> (label, text, bold)."""
    out = []
    for item in items or []:
        k, v = item[0], item[1]
        if v not in (None, ""):
            out.append((k, str(v), bool(len(item) > 2 and item[2].get("bold"))))
    return out


def row(label, value, children=None, warning=None):
    """One line in the information tab. children are (label, value) pairs
    shown when the row is expanded; a third element {"bold": True}
    highlights the value. warning: short text shown below the row with a
    yellow warning sign (Labdoo minimum requirements)."""
    kids = _pairs(children)
    warnings = [w for w in (warning if isinstance(warning, (list, tuple)) else [warning]) if w]
    return {
        "label": label,
        "value": None if value in (None, "") else str(value),
        "children": kids,
        "warnings": warnings,
    }


# ---------------------------------------------------------------- Labdoo minimum requirements
# From the Labdoo FAQ and the Labtix guide: at least 3 GB RAM (4 GB better),
# at least 120 GB disk, at most 12 years old, sold with Windows 8 or newer,
# 64-bit and more than one core (the Labdoo system is 64-bit only).

MIN_RAM_MB = 2800  # 3 GB, with what the firmware reserves
MIN_DISK_BYTES = 120 * 10**9
MAX_AGE_YEARS = 12


def manufacture_info(r):
    """(year, basis, sources) from a report."""
    y = r.get("manufacture_year") or {}
    sources = dict(y.get("sources") or {})
    year, basis, _low = age.estimate(sources, (r.get("cpu") or {}).get("model"))
    return year, basis, sources


def requirement_warnings(r, now_year=None):
    """{row key: warning text} for values below Labdoo's minimum."""
    now_year = now_year or time.localtime().tm_year
    out = {}
    cpu = r.get("cpu") or {}
    if cpu.get("cores") == 1:
        out["cpu"] = _("Single-core CPU: too old for Labdoo")
    elif cpu.get("flags_64bit") is False:
        out["cpu"] = _("32-bit CPU: the Labdoo system needs 64-bit")
    mb = (r.get("memory") or {}).get("installed_mb")
    if isinstance(mb, (int, float)) and mb < MIN_RAM_MB:
        out["ram"] = _("Less than 3 GB: Labdoo needs at least 3 GB, better 4 GB")
    st = r.get("storage") or {}
    total = st.get("internal_total_bytes")
    if st.get("disks") is not None and not internal_disks(r):
        out["storage"] = _("No internal drive")
    elif isinstance(total, (int, float)) and total < MIN_DISK_BYTES:
        out["storage"] = _("Smaller than 120 GB: Labdoo needs at least 120 GB")
    year, basis, _s = manufacture_info(r)
    if year and now_year - year > MAX_AGE_YEARS:
        out["year"] = _("About {n} years old: Labdoo takes laptops up to 12 years", n=now_year - year)
    if (r.get("manufacture_year") or {}).get("windows_license") == "SLIC":
        out["windows"] = _("Sold with Windows 7 or older: Labdoo takes laptops sold with Windows 8 or newer")
    return out


BASIS_TEXT = {
    "panel_edid": "display panel",
    "battery": "battery",
    "cpu": "CPU launch, earliest possible",
    "bios_date": "BIOS date, rough",
}


def year_row(r, warning=None):
    year, basis, sources = manufacture_info(r)
    value = None
    if year:
        value = _("{year} or later", year=year) if basis == "cpu" else str(year)
    week = sources.get("panel_week")
    lic = (r.get("manufacture_year") or {}).get("windows_license")
    return row(
        _("Manufacturing year"),
        value,
        [
            (_("Based on"), _(BASIS_TEXT[basis]) if basis in BASIS_TEXT else None),
            (
                _("Display panel made"),
                _join(sources.get("panel_edid"), _("week {n}", n=week) if week else None, sep=", "),
            ),
            (_("Battery made"), sources.get("battery")),
            (_("CPU launched"), sources.get("cpu")),
            (_("BIOS date"), sources.get("bios_date")),
            (_("Original Windows"), {"MSDM": _("Windows 8 or newer"), "SLIC": _("Windows 7 or older")}.get(lic)),
        ],
        warning,
    )


def present_batteries(report):
    return [b for b in (report.get("battery") or {}).get("batteries") or [] if b.get("present")]


def primary_battery(report):
    bats = present_batteries(report)
    return bats[0] if bats else None


def internal_disks(report):
    return [d for d in (report.get("storage") or {}).get("disks") or [] if not d.get("is_boot_device")]


# ---------------------------------------------------------------- tests


def _test(key, name, state, summary, details=()):
    return {
        "key": key,
        "name": name,
        "state": state,
        "summary": summary,
        "details": _pairs(details),
    }


def _lost_during(dev, stage):
    return any(f"lost during {stage}" in i for i in (dev.get("report") or {}).get("incidents") or [])


def _missing(dev, online, name, waiting=None):
    if online and (dev.get("stage") or "connected") in RUNNING_STAGES:
        return RUNNING, waiting or _("waiting")
    return MISSING, _("not run")


# Drive limits
WEAR_WARN = 90  # % of the rated write endurance used
WEAR_FAIL = 100
ERROR_LOG_WARN = 10  # errors in the drive's own error log (SATA)
CRC_WARN = 50  # transfer errors: connector or cable
SLOW_MB_S = 20  # average write speed while wiping; eMMC: SLOW_MB_S_EMMC
SLOW_MB_S_EMMC = 5
WEAR_ATTRIBUTE = re.compile(r"Wear_Leveling|Life_Left|Wearout|Lifetime_Remain|Remaining_Lifetime", re.IGNORECASE)


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def wear_used(s):
    """% of the rated endurance used: the standard value (NVMe, SATA device
    statistics) or, for SATA SSDs without it, 100 minus the vendor's life-left attribute."""
    used = _num(s.get("percentage_used"))
    if used is not None:
        return used
    a = s.get("wear_attribute") or {}
    norm = _num(a.get("normalized"))
    if norm is not None and 0 <= norm <= 100 and WEAR_ATTRIBUTE.search(a.get("name") or ""):
        return 100 - norm
    return None


def _same_disk(d, rec):
    if d.get("serial") and rec.get("serial"):
        return d["serial"] == rec["serial"]
    return (d.get("name") or None) == (rec.get("disk") or rec.get("name"))


def _record_for(d, records):
    return next((x for x in records or [] if isinstance(x, dict) and _same_disk(d, x)), None)


def drive_findings(d, selftest=None, wipe=None):
    """Problems of one drive as [(state, text)]: SMART before and after the
    wipe, the self-test and the wipe itself."""
    out = []
    before = d.get("smart") or {}
    after = (wipe or {}).get("smart_after") or {}
    cur = after if after.get("available") else before
    if not before.get("available") and not after.get("available"):
        return [(WARN, _("SMART not available"))]
    if before.get("passed") is False or after.get("passed") is False:
        out.append((FAIL, _("SMART health check failed")))
    crit = _num(cur.get("critical_warning")) or 0
    if crit & 0x0D:  # spare used up, reliability degraded, read-only
        out.append((FAIL, _("the drive reports a critical condition")))
    elif crit:
        out.append((WARN, _("the drive reports a warning")))
    if (selftest or {}).get("result") == "failed":
        out.append((FAIL, _("self-test failed")))

    io = _num((wipe or {}).get("io_errors")) or 0
    if io:
        out.append((FAIL, _("{n} I/O errors during the wipe", n=io)))

    pending = _num(cur.get("pending_sectors")) or 0
    if pending and after.get("available"):
        out.append((FAIL, _("{n} unreadable sectors left after the wipe", n=pending)))
    elif pending:
        out.append((WARN, _("{n} unreadable sectors", n=pending)))
    realloc = _num(cur.get("reallocated_sectors")) or 0
    grown = realloc - (_num(before.get("reallocated_sectors")) or 0) if after.get("available") else 0
    if realloc and grown > 0:
        out.append((WARN, _("{n} reallocated sectors, {new} new during the wipe", n=realloc, new=grown)))
    elif realloc:
        out.append((WARN, _("{n} reallocated sectors", n=realloc)))
    unc = max(_num(cur.get("offline_uncorrectable")) or 0, _num(cur.get("reported_uncorrectable")) or 0)
    if unc:
        out.append((WARN, _("{n} uncorrectable errors", n=unc)))
    media = _num(cur.get("media_errors")) or 0
    if media:
        out.append((WARN, _("{n} media errors", n=media)))
    if _num(cur.get("spin_retries")):
        out.append((WARN, _("trouble spinning up ({n} retries)", n=cur["spin_retries"])))
    if (_num(cur.get("crc_errors")) or 0) >= CRC_WARN:
        out.append((WARN, _("{n} transfer errors (connector or cable)", n=cur["crc_errors"])))
    if (_num(cur.get("error_log_count")) or 0) >= ERROR_LOG_WARN:
        out.append((WARN, _("{n} errors in the drive's error log", n=cur["error_log_count"])))
    for a in cur.get("failed_attributes") or []:
        out.append((WARN, _("SMART attribute {n} below its limit", n=a)))

    used = wear_used(cur)
    if used is not None and used >= WEAR_FAIL:
        out.append((FAIL, _("worn out, {n} % of its rated life used", n=f"{used:g}")))
    elif used is not None and used >= WEAR_WARN:
        out.append((WARN, _("{n} % of its rated life used", n=f"{used:g}")))

    speed = _num((wipe or {}).get("mb_per_s"))
    limit = SLOW_MB_S_EMMC if d.get("type") == "eMMC" else SLOW_MB_S
    if speed is not None and speed < limit:
        out.append((WARN, _("very slow: {v} MB/s while wiping", v=f"{speed:g}")))
    return out


def _selftest_text(result):
    return {
        "passed": _("passed"),
        "aborted": _("interrupted"),
        "timeout": _("not finished"),
        "unsupported": _("not supported by the drive"),
    }.get(result, result)


def _selftest_value(st, rec, running):
    if rec:
        if rec.get("result") == "failed":
            return _join(_("failed"), f"({rec['text']})" if rec.get("text") else None)
        return _selftest_text(rec.get("result"))
    if st.get("running"):
        return _("running") if running else _("not finished")
    return None


def _before_after(before, after, after_known):
    """'5' or '7 (5 before the wipe)'."""
    now = after if after_known else before
    if now is None:
        return None
    if after_known and before is not None and before != after:
        return _("{n} ({m} before the wipe)", n=now, m=before)
    return now


def _drives_test(dev, online):
    r = dev.get("report") or {}
    name = _("Drives")
    st = r.get("storage")
    if not st or "error" in st and not st.get("disks"):
        state, text = _missing(dev, online, name)
        if st and st.get("error"):
            return _test("drives", name, WARN, _("check failed: ") + st["error"])
        return _test("drives", name, state, text)
    disks = internal_disks(r)
    if not disks:
        return _test("drives", name, FAIL, _("no internal drive found"))
    selftest = r.get("drive_selftest") if isinstance(r.get("drive_selftest"), dict) else {}
    running = bool(selftest.get("running")) and online and (dev.get("stage") or "connected") in RUNNING_STAGES
    shred = r.get("shred") if isinstance(r.get("shred"), dict) else {}
    details = []
    found = []
    for d in disks:
        s = d.get("smart") or {}
        rec = _record_for(d, selftest.get("disks"))
        wipe = _record_for(d, shred.get("disks"))
        after = (wipe or {}).get("smart_after") or {}
        known = bool(after.get("available"))
        cur = after if known else s
        n = d.get("name") or _("disk")
        problems = drive_findings(d, rec, wipe)
        found += [(state, f"{n}: {text}") for state, text in problems]
        health = s.get("passed") if s.get("available") else None
        if known:
            health = health is not False and after.get("passed") is not False
        details += [
            (n, _join(d.get("size"), d.get("type"), d.get("model"))),
            (f"{n} SMART", {True: "OK", False: _("FAILED")}.get(health, _("not available"))),
            (_("{n} self-test", n=n), _selftest_value(selftest, rec, running)),
            (_("{n} serial", n=n), d.get("serial")),
            (_("{n} power-on hours", n=n), cur.get("power_on_hours")),
            (_("{n} power cycles", n=n), cur.get("power_cycles")),
            (_("{n} temperature", n=n), _v(cur.get("temperature_c"), " °C")),
            (
                _("{n} reallocated sectors", n=n),
                _before_after(s.get("reallocated_sectors"), after.get("reallocated_sectors"), known),
            ),
            (
                _("{n} pending sectors", n=n),
                _before_after(s.get("pending_sectors"), after.get("pending_sectors"), known),
            ),
            (_("{n} uncorrectable", n=n), cur.get("offline_uncorrectable") or cur.get("reported_uncorrectable")),
            (_("{n} media errors", n=n), cur.get("media_errors")),
            (_("{n} error log", n=n), cur.get("error_log_count")),
            (_("{n} transfer errors", n=n), cur.get("crc_errors") or None),
            (_("{n} wear used", n=n), _v(wear_used(cur), " %")),
            (_("{n} spare left", n=n), _v(cur.get("available_spare"), " %")),
            (_("{n} wipe speed", n=n), _v((wipe or {}).get("mb_per_s"), " MB/s")),
            (_("{n} I/O errors during the wipe", n=n), (wipe or {}).get("io_errors") or None),
            (_("{n} problems", n=n), "; ".join(text for _s, text in problems) or None),
            (_("{n} notes", n=n), s.get("error") or "; ".join(s.get("messages") or []) or None),
        ]
    worst = FAIL if any(x == FAIL for x, _t in found) else WARN if found else PASS
    if worst != PASS:
        summary = ", ".join(text for x, text in found if x == worst)
    elif running:
        return _test("drives", name, RUNNING, _("self-test running"), details)
    else:
        summary = _("{n} drives OK", n=len(disks)) if len(disks) > 1 else _("1 drive OK")
    return _test("drives", name, worst, summary, details)


def tested_before(dev):
    """The laptop went through the tests already (a new boot then skips them)."""
    r = (dev or {}).get("report") or {}
    return bool(r.get("checks_done"))


def battery_voltages(b):
    """(design, highest measured) voltage of a battery, None where unknown."""
    return b.get("voltage_design_v"), b.get("voltage_max_v")


def labdoo_volts(report):
    """The battery voltage for the Labdoo form: the higher of design and
    highest measured voltage, or None."""
    b = primary_battery(report) or {}
    values = [v for v in battery_voltages(b) if isinstance(v, (int, float)) and v > 0]
    return max(values) if values else None


def _voltage_rows(b, prefix=""):
    """Design and highest measured voltage; the higher one is highlighted."""
    design, measured = battery_voltages(b)
    higher = max((v for v in (design, measured) if v), default=None)
    out = []
    for label, v in ((_("Design voltage"), design), (_("Highest measured voltage"), measured)):
        if v:
            out.append((prefix + label, f"{v:g} V", {"bold": v == higher and design != measured}))
    return out


def battery_reason(text):
    """Translated reason from batteryeval (texts with values via patterns)."""
    for pattern, template in (
        (r"very low capacity \((.+) Wh\)", "very low capacity ({v} Wh)"),
        (r"does not charge \(no increase in (.+) min on AC\)", "does not charge (no increase in {v} min on AC)"),
        (r"estimated runtime only (.+) min", "estimated runtime only {v} min"),
        (r"only (.+) % of its original capacity left", "only {v} % of its original capacity left"),
    ):
        m = re.fullmatch(pattern, text)
        if m:
            return _(template, v=m.group(1))
    return _(text)


def battery_verdict(b):
    return batteryeval.evaluate(b)


def _battery_test(dev, online):
    r = dev.get("report") or {}
    name = _("Battery")
    info = r.get("battery")
    if not info:
        state, text = _missing(dev, online, name)
        return _test("battery", name, state, text)
    if info.get("error"):
        return _test("battery", name, WARN, _("check failed: ") + info["error"])
    bats = present_batteries(r)
    if not bats:
        if info.get("installed") is None:
            return _test("battery", name, NA, _("not checked on this system"))
        return _test("battery", name, FAIL, _("no battery installed"))
    state, summaries, details = PASS, [], []
    for b in bats:
        verdict, reasons = battery_verdict(b)
        p = (b.get("name") or "battery") + " " if len(bats) > 1 else ""
        reasons = [battery_reason(x) for x in reasons]
        values = _join(_v(b.get("full_mah"), " mAh"), _v(b.get("health_percent"), _(" % health")), sep=", ")
        if verdict == "defect":
            state = FAIL
            summaries.append(p + _(verdict) + ": " + "; ".join(reasons))
        elif verdict == "unverified":
            if state != FAIL:
                state = UNVERIFIED
            summaries.append(p + _join(values, reasons[0], sep="; "))
            reasons = reasons[1:]
        else:
            summaries.append(p + (values or "OK"))
        trend = b.get("charge_trend") or {}
        dtrend = b.get("discharge_trend") or {}
        details += [
            (p + _("Note"), "; ".join(reasons) if verdict != "defect" and reasons else None),
            (p + _("Capacity now (full)"), _v(b.get("full_mah"), " mAh")),
            (p + _("Design capacity"), _v(b.get("design_mah"), " mAh")),
            (p + _("Health"), _v(b.get("health_percent"), " %")),
            (p + _("Energy full"), _v(b.get("full_wh"), " Wh")),
            (p + _("Est. runtime"), _v(b.get("runtime_estimate_h"), " h")),
            (p + _("Charge"), _v(b.get("charge_percent"), " %")),
            (p + _("Status"), b.get("status")),
            (p + _("Cycles"), b.get("cycle_count")),
            (
                p + _("Charge on AC"),
                _(
                    "{delta} % in {minutes} min",
                    delta=f"{trend['delta_percent']:+}",
                    minutes=f"{trend.get('minutes') or 0:g}",
                )
                if isinstance(trend.get("delta_percent"), (int, float))
                else None,
            ),
            (
                p + _("Charge on battery"),
                _(
                    "{delta} % in {minutes} min",
                    delta=f"{dtrend['delta_percent']:+}",
                    minutes=f"{dtrend.get('minutes') or 0:g}",
                )
                if isinstance(dtrend.get("delta_percent"), (int, float))
                else None,
            ),
            (p + _("Firmware health"), b.get("health")),
        ]
        details += _voltage_rows(b, p)
    details.append((_("AC connected"), _yn(info.get("ac_online"))))
    return _test("battery", name, state, "; ".join(summaries), details)


def _wifi_test(dev, online):
    r = dev.get("report") or {}
    w = r.get("wifi")
    if not w:
        state, text = _missing(dev, online, "Wi-Fi")
        return _test("wifi", "Wi-Fi", state, text)
    ifaces = w.get("interfaces") or []
    details = [
        (_("Result"), w.get("detail")),
        (_("Interface"), ", ".join(i.get("interface") or "?" for i in ifaces) or None),
        (_("Driver"), ", ".join(i.get("driver") or "?" for i in ifaces) or None),
        (_("Connected to"), w.get("connected_ssid")),
        (_("Networks seen"), w.get("networks_seen")),
        (_("Hardware without driver"), "; ".join(w.get("hardware_without_driver") or []) or None),
        (_("Error"), w.get("error")),
    ]
    if w.get("working") is None and not w.get("error"):
        return _test("wifi", "Wi-Fi", NA, _("not checked on this system"), details)
    state = PASS if w.get("working") else FAIL
    return _test(
        "wifi", "Wi-Fi", state, w.get("detail") or (_("works") if state == PASS else _("not working")), details
    )


def _bluetooth_test(dev, online):
    r = dev.get("report") or {}
    bt = r.get("bluetooth")
    if not bt:
        state, text = _missing(dev, online, "Bluetooth")
        return _test("bluetooth", "Bluetooth", state, text)
    details = [
        (_("Result"), bt.get("detail")),
        (_("Adapter"), ", ".join(bt.get("adapters") or []) or None),
        (_("Address"), bt.get("address")),
        (_("Devices seen"), bt.get("devices_seen")),
        (_("USB hardware"), "; ".join(bt.get("usb_devices") or []) or None),
        (_("Kernel log"), " / ".join(bt.get("kernel_errors") or []) or None),
        (_("Error"), bt.get("error")),
    ]
    if bt.get("working") is None and not bt.get("error"):
        return _test("bluetooth", "Bluetooth", NA, _("not checked on this system"), details)
    found = bt.get("usb_devices") or bt.get("kernel_errors") or bt.get("hard_blocked")
    if bt.get("adapter_present") is False and not found:
        return _test("bluetooth", "Bluetooth", NA, _("no Bluetooth adapter"), details)
    state = PASS if bt.get("working") else FAIL
    return _test("bluetooth", "Bluetooth", state, bt.get("detail") or "", details)


# Labdoo's Labtix guide: up to 75 °C under full load is acceptable, 80 °C is
# the limit. Up to 5 °C over it is tolerated with a warning, above that it fails.
STRESS_WARN_C = 75
STRESS_STOP_C = 80
STRESS_TOLERANCE_C = 5


def _stress_test(dev, online):
    r = dev.get("report") or {}
    name = _("Stress test")
    s = r.get("stress")
    if not s:
        if _lost_during(dev, "stress_test") and not (online and dev.get("stage") == "stress_test"):
            return _test("stress", name, FAIL, _("connection lost during the stress test (crash or overheating?)"))
        if online and dev.get("stage") == "stress_test":
            return _test("stress", name, RUNNING, (_("running") + " " + stage_detail(dev.get("stage_detail"))).strip())
        state, text = _missing(dev, online, name)
        return _test("stress", name, state, text)
    details = [
        (_("Result"), s.get("verdict") or s.get("error")),
        (_("Duration"), _v(s.get("duration_s"), " s")),
        (_("CPU temp idle"), _v(s.get("idle_temp_c"), " °C")),
        (_("CPU temp max"), _v(s.get("max_temp_c"), " °C")),
        (_("CPU temp average under load"), _v(s.get("avg_load_temp_c"), " °C")),
        (_("Average clock under load"), _v(s.get("avg_freq_mhz"), " MHz")),
        (_("Lowest clock under load"), _v(s.get("min_freq_mhz"), " MHz")),
        (_("Throttle events"), s.get("throttle_events")),
        (_("Worker processes"), s.get("workers")),
    ]
    verdict = s.get("verdict") or ""
    peak = s.get("max_temp_c")
    if s.get("error") or s.get("passed") is False:
        state = FAIL
    elif verdict.startswith("WARNING"):
        state = WARN
    else:
        state = PASS
    summary = verdict or s.get("error") or ""
    # worded here by Labdoo's limits (the client's verdict is English)
    if isinstance(peak, (int, float)):
        if peak > STRESS_STOP_C + STRESS_TOLERANCE_C and state != FAIL:
            state = FAIL
            summary = _(
                "{t} °C under load: the cooling needs cleaning or new thermal paste (limit {limit} °C)",
                t=f"{peak:g}",
                limit=f"{STRESS_STOP_C:g}",
            )
        elif peak >= STRESS_STOP_C and state != FAIL:
            state = WARN
            summary = _(
                "{t} °C under load, over the limit of {limit} °C but within the tolerance: clean the cooling if possible",
                t=f"{peak:g}",
                limit=f"{STRESS_STOP_C:g}",
            )
        elif peak > STRESS_WARN_C and state == PASS:
            state = WARN
            summary = _("{t} °C under load, more than {limit} °C", t=f"{peak:g}", limit=f"{STRESS_WARN_C:g}")
    if state == PASS and peak is not None:
        summary = _("OK, max {t} °C", t=f"{peak:g}")
    return _test("stress", name, state, summary, details)


@_safe(lambda dev, *a, **k: [])
def tests(dev, online):
    return [
        _drives_test(dev, online),
        _battery_test(dev, online),
        _wifi_test(dev, online),
        _bluetooth_test(dev, online),
        _stress_test(dev, online),
    ]


def speaker_test(dev, online=False):
    """Checked by hand: the client plays a sound, the user says whether it
    was audible. Optional, not counted in the test score."""
    m = (dev.get("manual") or {}).get("speakers") or {}
    result = m.get("result")
    if result == "ok":
        state, summary = PASS, _("Audible")
    elif result == "fail":
        state, summary = FAIL, _("Not audible")
    else:
        state, summary = MISSING, _("Optional: play a sound and say whether it was audible")
    t = _test("speakers", _("Speakers"), state, summary, [(_("Checked on"), fmt_time(m.get("time")))])
    t["optional"] = True
    return t


def optional_tests(dev, online=False):
    """Tests that are shown but do not count."""
    return [speaker_test(dev, online)]


def test_counts(results):
    """(passed, counted, failed, running)"""
    counted = [t for t in results if t["state"] != NA]
    return (
        sum(t["state"] == PASS for t in counted),
        len(counted),
        sum(t["state"] in (FAIL, WARN) for t in counted),
        sum(t["state"] == RUNNING for t in counted),
    )


def wipe_text(shred, upper=False):
    """ "wiped", "wipe paused", "wipe cancelled" or "wipe failed" for a shred record."""
    if shred.get("ok"):
        return _("wiped")
    if shred.get("paused"):
        text = _("wipe paused")
    else:
        text = _("wipe cancelled") if shred.get("stopped") else _("wipe failed")
    return text.upper() if upper else text


@_safe(lambda dev, *a, **k: [_(UNREADABLE)])
def problems(dev):
    """Short list of failed tests, for tooltips and highlighting."""
    out = [f"{t['name']}: {t['summary']}" for t in tests(dev, False) if t["state"] in (FAIL, WARN)]
    shred = (dev.get("report") or {}).get("shred")
    if shred and not shred.get("ok"):
        out.append(wipe_text(shred))
    return out


# ---------------------------------------------------------------- status


STAGE_TEXT = {
    "connected": "connected",
    "collecting": "testing",
    "stress_test": "stress test",
    "done": "tests done",
    "shredding": "wiping",
    "shred_done": "wiped",
    "shutting_down": "shutting down",
    "installing": "installing",
    "install_done": "installation",
}


def stage_detail(detail):
    """What the (English) client reports during the checks, in the
    server's language when it is a known text."""
    detail = detail or ""
    known = {
        "system information": _("system information"),
        "drives and SMART": _("drives and SMART"),
        "Wi-Fi and Bluetooth": _("Wi-Fi and Bluetooth"),
        "drive self-test": _("drive self-test"),
        "all checks finished": _("all checks finished"),
        "information read, no tests": _("information read, no tests"),
        "tests stopped": _("tests stopped"),
    }
    if detail in known:
        return known[detail]
    m = re.fullmatch(r"drive self-test (\d+) %", detail)
    if m:
        return _("drive self-test {pct} %", pct=m.group(1))
    return detail


def status_text_with_online(dev, online, progress=None, install=None):
    """Status text for the details and copied text, where no dot shows
    whether the laptop is online."""
    text = status(dev, online, progress, install=install)["text"]
    if not online and (dev.get("last_seen") or dev.get("report")):
        text = _("offline") + " - " + text
    return text


def status(dev, online, progress=None, eta=None, wipe=True, install=None, tasks=None):
    """Values for the status column: text, overall state, shred progress.
    wipe=False: leave the wipe out of the text (the list has its own column)."""
    results = tests(dev, online)
    passed, counted, failed, running = test_counts(results)
    unverified = any(t["state"] == UNVERIFIED for t in results)
    score = _("{passed}/{counted} passed", passed=passed, counted=counted)
    stage = dev.get("stage") or ""
    shred = (dev.get("report") or {}).get("shred")
    shredding = online and stage == "shredding"
    installing = online and stage == "installing"
    if not online and not dev.get("last_seen") and not dev.get("report"):
        text = _("not connected yet")
    elif installing:
        pct = progress if isinstance(progress, (int, float)) else None
        text = _("Installing {pct} %", pct=f"{min(pct, 1.0) * 100:.0f}") if pct is not None else _("Installing")
        step = install_step_text(install or {})
        if step:
            text += " - " + step
        left = fmt.fmt_duration(eta)
        if left:
            text += " - " + _("{t} left", t=left)
        text += f" - {score}"
    elif shredding:
        pct = progress if isinstance(progress, (int, float)) else None
        text = _("Wiping {pct} %", pct=f"{pct * 100:.0f}") if pct is not None and wipe else _("Wiping")
        left = fmt.fmt_duration(eta)
        if left:
            text += " - " + _("{t} left", t=left)
        text += f" - {score}"
    elif not online:
        # online or not shows as the dot in the list
        text = score
        if dev.get("lost_during"):
            lost = _("Connection lost during {stage}", stage=_(STAGE_TEXT.get(dev["lost_during"], dev["lost_during"])))
            text = f"{lost} - {score}"
    elif stage in ("collecting", "stress_test"):
        detail = stage_detail(dev.get("stage_detail"))
        text = f"{_(STAGE_TEXT[stage])}{': ' + detail if detail else ''} - {score}"
    elif stage == "shutting_down":
        text = _("shutting down")
    else:
        text = score
    if shred and not shredding and wipe:
        text += " - " + wipe_text(shred, upper=True)
    if not installing:
        inst = install_status(dev)
        if inst:
            text += " - " + inst
    tasks = tasks or {}
    if tasks.get("review"):
        text += " - " + _("task failed, check it")
    if tasks.get("paused"):
        text += " - " + _("task paused")
    if tasks.get("queued"):
        text += " - " + _("{n} task(s) planned", n=tasks["queued"])
    if failed or (shred and not shred.get("ok")) or dev.get("lost_during") or tasks.get("review"):
        state = FAIL
    elif running or (online and stage in RUNNING_STAGES + ("installing",)):
        state = RUNNING
    elif passed == counted and counted:
        state = PASS
    elif unverified and passed + 1 == counted:
        state = UNVERIFIED
    else:
        state = MISSING
    return {
        "text": text,
        "state": state,
        "shredding": shredding,
        "installing": installing,
        "progress": progress if shredding else None,
        "passed": passed,
        "counted": counted,
    }


def installed_text(dev):
    """ "Linux Mint 22.3 MATE (EN_DE_250)": what the installer put on the
    laptop, for the details and the extension's operating system field."""
    inst = dev.get("installed") or {}
    name = inst.get("os") or inst.get("image")
    if not name:
        return ""
    content = [c for c in inst.get("content") or [] if c]
    return f"{name} ({', '.join(content)})" if content else name


def install_interrupted(dev):
    """The stored checkpoint of an installation that did not finish, or None."""
    st = dev.get("install_state")
    if isinstance(st, dict) and not st.get("finished"):
        return st
    return None


def install_status(dev):
    """Short text for the status column after an installation."""
    st = dev.get("install_state")
    if install_interrupted(dev):
        return _("installation interrupted")
    if dev.get("stage") == "install_done" and isinstance(st, dict) and st.get("error"):
        return _("installation failed")
    if dev.get("installed"):
        return _("installed")
    return ""


def install_step_line(info):
    """'Step 3 of 6: Checking partition sda2 - 40 %' for the details."""
    info = info or {}
    text = install_step_text(info)
    if not text:
        return ""
    frac = info.get("step_fraction")
    if isinstance(frac, (int, float)) and info.get("step") != "done":
        text += f" - {min(frac, 1.0) * 100:.0f} %"
    if info.get("phase_no") and info.get("phases") and info.get("step") != "done":
        text = _("Step {n} of {total}: {step}", n=info["phase_no"], total=info["phases"], step=text)
    return text


def install_step_text(info):
    """What the installer does right now, from its progress message."""
    step = (info or {}).get("step") or ""
    m = re.match(r"^(writing|checking) (\S+)$", step)
    if m:
        return (
            _("Writing partition {part}", part=m.group(2))
            if m.group(1) == "writing"
            else _("Checking partition {part}", part=m.group(2))
        )
    return {
        "partition table": _("Creating the partition table"),
        "resize": _("Resizing the partitions"),
        "boot entry": _("Setting the boot entry"),
        "boot code": _("Writing the boot code"),
        "system": _("Setting the hostname"),
        "unpacking": _("Unpacking"),
        "copying": _("Copying"),
        "checking": _("Checking"),
        "permissions": _("Setting permissions"),
        "done": _("Finished"),
        "starting": _("Starting"),
    }.get(step, step)


def model(dev):
    """Model from the laptop's report, or as imported from labdoo.org."""
    return ((dev.get("report") or {}).get("system") or {}).get("model") or dev.get("labdoo_model") or ""


def labdoo_status_text(code):
    """'S1' -> '[S1] Donated, waiting to pass quality assurance'."""
    name = labdoo.status_name(code)
    return f"[{code}] {_(name)}" if name else (code or "")


def labdoo_values(dev):
    lid = dev.get("labdoo_id")
    return {
        "labdoo_id": labdoo.short_id(lid) if lid else _("untagged"),
        "tagged": bool(lid),
        # untagged sorts after the highest ID
        "labdoo_id_sort": int(lid) if lid else 10**labdoo.ID_DIGITS,
        "labdoo_status": dev.get("labdoo_status") or "",
        "connected": bool(dev.get("last_seen") or dev.get("report")),
    }


@_safe(
    lambda dev, online, progress=None, eta=None: {
        "online": online,
        "serial": dev["serial"],
        "model": "",
        **labdoo_values(dev),
        "status": _(UNREADABLE),
        "state": WARN,
        "shredding": False,
        "progress": None,
        "added": dev.get("first_seen") or 0,
    }
)
def summary(dev, online, progress=None, eta=None, install=None, tasks=None):
    """Values for the device list. tasks: {"queued": n, "review": n} of its task list."""
    shred = (dev.get("report") or {}).get("shred")
    st = status(dev, online, progress, eta, wipe=False, install=install, tasks=tasks)
    return {
        "online": online,
        "serial": dev["serial"],
        "model": model(dev),
        **labdoo_values(dev),
        "status": st["text"],
        "state": st["state"],
        "shredding": st["shredding"],
        "progress": st["progress"],
        "eta": eta if st["shredding"] else None,
        # the Wiped column: "ok", "stopped", "failed" or None
        "wiped": (("ok" if shred.get("ok") else "stopped" if shred.get("stopped") else "failed") if shred else None),
        "wiped_text": wipe_text(shred) if shred else "",
        "added": dev.get("first_seen") or 0,
    }


# ---------------------------------------------------------------- information


def _gpu_text(gpu):
    dedicated = [a.get("name") or a.get("vendor") for a in gpu.get("adapters") or [] if a.get("dedicated")]
    if dedicated:
        return ", ".join(x for x in dedicated if x) or _("dedicated")
    if gpu.get("adapters"):
        return _("integrated")
    return None


def _intel_generation(number):
    """Core i generation from the model number: 520 -> 1, 5200 -> 5, 1135 -> 11, 10510 -> 10."""
    if len(number) == 3:
        return 1
    if len(number) == 4:
        return int(number[:2]) if number[0] == "1" else int(number[0])
    if len(number) == 5:
        return int(number[:2])
    return None


def cpu_name(model):
    """Short CPU name with the generation, e.g. "Intel Core i5-5200U (5th gen)"."""
    if not model:
        return None
    name = re.sub(r"\((R|TM|tm|r)\)|\bCPU\b|@\s*[\d.]+\s*GHz|\b\d+(th|st|nd|rd) Gen\b|with Radeon.*$", " ", model)
    name = re.sub(r"\s+", " ", name).strip(" -")
    # i5-5200U, or the first generation's "i5 M 520"
    m = re.search(r"\bi[3579]-(\d{3,5})", name) or re.search(r"\bi[3579] [A-Z]{1,2} ?(\d{3})\b", name)
    if m:
        gen = _intel_generation(m.group(1))
        if gen:
            suffix = {1: "st", 2: "nd", 3: "rd"}.get(gen if gen < 20 and gen not in (11, 12, 13) else 0, "th")
            name += " " + (_("({gen}th gen)", gen=gen) if language() == "de" else f"({gen}{suffix} gen)")
    return name


def client_version_text(v):
    if not v:
        return None
    c = versions.compare(v, __version__)
    if c is None or c == 0:
        return str(v)
    if c < 0:
        n = _("client outdated, server is {v}", v=__version__)
    else:
        n = _("newer than this server ({v}), update the server", v=__version__)
    return f"{v} ({n})"


@_safe(lambda dev, *a, **k: [(_("Device"), [row(_("Serial number"), dev["serial"]), row(_("Note"), _(UNREADABLE))])])
def info_sections(dev, online, progress=None, labdoo_on=False):
    """List of (title, [row]) for the information tab. labdoo_on adds the
    Labdoo section (only when loading from labdoo.org is on)."""
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    mem = r.get("memory") or {}
    gpu = r.get("gpu") or {}
    warn = requirement_warnings(r) if r else {}

    device = [
        row(_("Serial number"), dev["serial"]),
        row(
            _("Model"),
            system.get("model"),
            [
                (_("Manufacturer"), system.get("vendor")),
                (_("Product name"), system.get("product_name")),
                (_("Product version"), system.get("product_version")),
                ("SKU", system.get("sku")),
                ("BIOS", _join(system.get("bios_version"), system.get("bios_date"))),
            ],
        ),
        year_row(r, [warn.get("year"), warn.get("windows")]),
        # IP address and client version only while the laptop is connected
        row(
            _("Status"),
            status_text_with_online(dev, online, progress),
            [(_("IP address"), dev.get("ip")), (_("Client version"), client_version_text(r.get("client_version")))]
            if online
            else None,
        ),
        row(_("Date added"), fmt_time(dev.get("first_seen"))),
    ]

    cpu_txt = _join(
        cpu_name(cpu.get("model")),
        _v(cpu.get("cores"), _(" cores")),
        _v(cpu.get("max_ghz"), " GHz"),
        sep=", ",
    )
    hardware = [
        row(
            "CPU",
            cpu_txt,
            [
                (_("Full name"), cpu.get("model")),
                (_("Threads"), cpu.get("threads")),
                ("64-bit", _yn(cpu.get("flags_64bit"))),
            ],
            warn.get("cpu"),
        ),
        row(
            "RAM",
            _v(mem.get("installed_mb"), " MB"),
            [
                (
                    _("Module {n}", n=i + 1),
                    _join(
                        _v(m.get("size_mb"), " MB"),
                        m.get("type"),
                        m.get("speed"),
                        f"({m['slot']})" if m.get("slot") else None,
                    ),
                )
                for i, m in enumerate(mem.get("modules") or [])
            ],
            warn.get("ram"),
        ),
        row("GPU", _gpu_text(gpu)),
    ]

    batinfo = r.get("battery") or {}
    bats = present_batteries(r)
    for b in bats:
        label = _("Battery") + (f" {b.get('name') or ''}" if len(bats) > 1 else "")
        hardware.append(
            row(
                label,
                _join(
                    _v(b.get("full_mah"), " mAh"),
                    _v(b.get("health_percent"), _(" % health")),
                    f"~{b['runtime_estimate_h']:g} h" if b.get("runtime_estimate_h") else None,
                    sep=", ",
                ),
                [
                    (_("Design capacity"), _v(b.get("design_mah"), " mAh")),
                    (_("Energy full"), _v(b.get("full_wh"), " Wh")),
                ]
                + _voltage_rows(b)
                + [
                    (_("Power draw"), _v(b.get("power_now_w"), " W")),
                    (_("Charge"), _v(b.get("charge_percent"), " %")),
                    (_("Status"), b.get("status")),
                    (_("Cycles"), b.get("cycle_count")),
                    (_("AC connected"), _yn(batinfo.get("ac_online"))),
                    (_("Model"), _join(b.get("manufacturer"), b.get("model"), b.get("technology"))),
                ],
            )
        )
    if "battery" in r and not bats and batinfo.get("installed") is False:
        hardware.append(row(_("Battery"), _("none")))

    st = r.get("storage") or {}
    if st:
        hardware.append(
            row(
                _("Storage"),
                st.get("internal_total") or (_("none") if st.get("disks") is not None else None),
                [
                    (
                        d.get("name") or _("disk"),
                        _join(d.get("size"), d.get("type"), f"({d['model']})" if d.get("model") else None),
                    )
                    for d in internal_disks(r)
                ],
                warn.get("storage"),
            )
        )

    out = [(_("Device"), device), (_("Hardware"), hardware)]
    if labdoo_on:
        lid = dev.get("labdoo_id")
        code = dev.get("labdoo_status")
        out.insert(
            0,
            (
                "Labdoo",
                [
                    row(_("Labdoo ID"), lid or _("untagged")),
                    row(_("Labdoo status"), labdoo_status_text(code) if code else None),
                ],
            ),
        )

    shred = r.get("shred")
    if shred:
        out.append(
            (
                _("Wipe"),
                [
                    row(
                        _("Result"),
                        _join(
                            "OK"
                            if shred.get("ok")
                            else (_("PAUSED") if shred.get("paused") else _("CANCELLED"))
                            if shred.get("stopped")
                            else _("FAILED"),
                            shred.get("finished_at"),
                            sep=", ",
                        ),
                        [(_("Method"), shred.get("method"))]
                        + [
                            (
                                d.get("disk") or _("disk"),
                                _join(
                                    "OK"
                                    if d.get("ok")
                                    else (_("paused") if shred.get("paused") else _("cancelled"))
                                    if d.get("stopped")
                                    else _("FAILED"),
                                    d.get("method"),
                                    sep=" - ",
                                ),
                            )
                            for d in shred.get("disks") or []
                        ],
                    )
                ],
            )
        )

    inst = dev.get("installed") or {}
    rows = []
    if inst:
        rows.append(
            row(
                _("Installed"),
                installed_text(dev),
                [
                    (_("Image"), inst.get("image")),
                    (_("Language packages"), ", ".join(inst.get("content") or []) or None),
                    (_("Finished"), inst.get("finished_at")),
                ],
            )
        )
    st = install_interrupted(dev)
    if st and not (online and dev.get("stage") == "installing"):
        plan = st.get("plan") or {}
        what = " + ".join(
            x for x in ((plan.get("image") or {}).get("name"), (plan.get("content") or {}).get("list")) if x
        )
        rows.append(
            row(
                _("Interrupted"),
                _("{what} - can be resumed", what=what),
                [
                    (_("Reason"), st.get("error") or _("connection lost")),
                    (_("Done"), ", ".join(st.get("done") or []) or None),
                    (_("Disk"), (st.get("disk") or {}).get("name")),
                ],
            )
        )
    if rows:
        out.append((_("Installation"), rows))

    return [(title, [x for x in rows if x["value"] is not None]) for title, rows in out]


STATE_MARK = {
    PASS: "OK",
    FAIL: "FAILED",
    WARN: "WARNING",
    RUNNING: "running",
    MISSING: "not run",
    NA: "n/a",
    UNVERIFIED: "unverified",
}


@_safe(lambda dev, *a, **k: f"{dev['serial']}: {_(UNREADABLE)}")
def as_text(dev, online, labdoo_on=False):
    lines = []
    for title, rows in info_sections(dev, online, labdoo_on=labdoo_on):
        if not rows:
            continue
        lines.append(f"[{title}]")
        for x in rows:
            lines.append(f"{x['label']}: {x['value']}")
            for k, v, *_bold in x["children"]:
                lines.append(f"  {k}: {v}")
            for w in x.get("warnings") or []:
                lines.append(f"  ! {w}")
        lines.append("")
    lines.append("[" + _("Tests") + "]")
    for t in tests(dev, online) + optional_tests(dev, online):
        lines.append(f"{t['name']}: {_(STATE_MARK[t['state']])} - {t['summary']}")
        for k, v, *_bold in t["details"]:
            lines.append(f"  {k}: {v}")
    incidents = (dev.get("report") or {}).get("incidents") or []
    if incidents:
        lines.append("")
        lines.append("[" + _("Events") + "]")
        lines += incidents
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- CSV


CSV_COLUMNS = [
    "serial",
    "model",
    "vendor",
    "year",
    "cpu",
    "cpu_ghz",
    "cores",
    "ram_mb",
    "gpu",
    "storage",
    "battery_mah",
    "battery_design_mah",
    "battery_wh",
    "battery_health",
    "battery_runtime_h",
    "tests_passed",
    "drives",
    "battery",
    "wifi",
    "bluetooth",
    "stress",
    "speakers",
    "wiped",
    "date_added",
    "labdoo_id",
    "labdoo_status",
    "notes",
    "markers",
    "installed",
]


@_safe(lambda dev, *a, **k: {"serial": dev["serial"]})
def csv_row(dev, marker_names=None):
    """marker_names: {marker id: name} for the markers column."""
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    bat = primary_battery(r) or {}
    shred = r.get("shred")
    results = {t["key"]: t for t in tests(dev, False)}
    passed, counted, _failed, _running = test_counts(list(results.values()))

    def t(key):
        x = results[key]
        return (
            f"{_(STATE_MARK[x['state']])}: {x['summary']}"
            if x["state"] in (FAIL, WARN, UNVERIFIED)
            else _(STATE_MARK[x["state"]])
        )

    return {
        "serial": dev["serial"],
        "model": model(dev),
        "vendor": system.get("vendor"),
        "year": manufacture_info(r)[0],
        "cpu": cpu.get("model"),
        "cpu_ghz": cpu.get("max_ghz"),
        "cores": cpu.get("cores"),
        "ram_mb": (r.get("memory") or {}).get("installed_mb"),
        "gpu": _gpu_text(r.get("gpu") or {}),
        "storage": "; ".join(f"{d.get('size')} {d.get('type')}" for d in internal_disks(r)),
        "battery_mah": bat.get("full_mah"),
        "battery_design_mah": bat.get("design_mah"),
        "battery_wh": bat.get("full_wh"),
        "battery_health": bat.get("health_percent"),
        "battery_runtime_h": bat.get("runtime_estimate_h"),
        "tests_passed": f"{passed}/{counted}",
        "drives": t("drives"),
        "battery": t("battery"),
        "wifi": t("wifi"),
        "bluetooth": t("bluetooth"),
        "stress": t("stress"),
        "speakers": {"ok": "OK", "fail": _("FAILED")}.get(
            ((dev.get("manual") or {}).get("speakers") or {}).get("result"), ""
        ),
        "wiped": (
            (
                "OK"
                if shred.get("ok")
                else (_("PAUSED") if shred.get("paused") else _("CANCELLED"))
                if shred.get("stopped")
                else _("FAILED")
            )
            + " "
            + (shred.get("finished_at") or "")
        )
        if shred
        else None,
        "date_added": fmt_time(dev.get("first_seen")),
        "labdoo_id": dev.get("labdoo_id") or "",
        "labdoo_status": dev.get("labdoo_status") or "",
        "notes": dev.get("notes") or "",
        "markers": "; ".join((marker_names or {})[i] for i in dev.get("markers") or [] if i in (marker_names or {})),
        "installed": installed_text(dev),
    }
