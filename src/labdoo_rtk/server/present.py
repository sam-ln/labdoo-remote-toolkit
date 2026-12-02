"""Turn a stored device report into what the GUI shows: the status line,
the information rows, the test results and the CSV export."""

import functools
import logging
import re
import time

from .. import __version__
from ..common import batteryeval, fmt
from ..common import version as versions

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
RUNNING_STAGES = ("connected", "collecting", "stress_test")


def _v(x, suffix=""):
    if x is None or x == "":
        return None
    return f"{x}{suffix}"


def _yn(x):
    if x is None:
        return None
    return "yes" if x else "no"


def _join(*parts, sep=" "):
    return sep.join(str(p) for p in parts if p not in (None, "")) or None


def fmt_time(ts):
    if not ts:
        return None
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(ts))


def row(label, value, children=None):
    """One line in the information tab. children are (label, value) pairs
    shown when the row is expanded."""
    kids = [(k, str(v)) for k, v in (children or []) if v not in (None, "")]
    return {"label": label, "value": None if value in (None, "") else str(value), "children": kids}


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
        "details": [(k, str(v)) for k, v in details if v not in (None, "")],
    }


def _lost_during(dev, stage):
    return any(f"lost during {stage}" in i for i in (dev.get("report") or {}).get("incidents") or [])


def _missing(dev, online, name, waiting="waiting"):
    if online and (dev.get("stage") or "connected") in RUNNING_STAGES:
        return RUNNING, waiting
    return MISSING, "not run"


def _drives_test(dev, online):
    r = dev.get("report") or {}
    name = "Drives"
    st = r.get("storage")
    if not st or "error" in st and not st.get("disks"):
        state, text = _missing(dev, online, name)
        if st and st.get("error"):
            return _test("drives", name, WARN, "check failed: " + st["error"])
        return _test("drives", name, state, text)
    disks = internal_disks(r)
    if not disks:
        return _test("drives", name, FAIL, "no internal drive found")
    details = []
    worst = PASS
    bad = []
    for d in disks:
        s = d.get("smart") or {}
        v = s.get("verdict") or "unavailable"
        n = d.get("name") or "disk"
        details += [
            (n, _join(d.get("size"), d.get("type"), d.get("model"))),
            (f"{n} SMART", v),
            (f"{n} serial", d.get("serial")),
            (f"{n} power-on hours", s.get("power_on_hours")),
            (f"{n} power cycles", s.get("power_cycles")),
            (f"{n} temperature", _v(s.get("temperature_c"), " °C")),
            (f"{n} reallocated sectors", s.get("reallocated_sectors")),
            (f"{n} pending sectors", s.get("pending_sectors")),
            (f"{n} uncorrectable", s.get("offline_uncorrectable") or s.get("reported_uncorrectable")),
            (f"{n} media errors", s.get("media_errors")),
            (f"{n} wear used", _v(s.get("percentage_used"), " %")),
            (f"{n} spare left", _v(s.get("available_spare"), " %")),
            (f"{n} warnings", "; ".join(s.get("warnings") or []) or None),
            (f"{n} notes", s.get("error") or "; ".join(s.get("messages") or []) or None),
        ]
        if v == "FAILED":
            worst = FAIL
            bad.append(f"{n} SMART FAILED")
        elif v != "OK":
            worst = WARN if worst != FAIL else worst
            bad.append(f"{n} SMART {v}")
    count = f"{len(disks)} drive" + ("s" if len(disks) > 1 else "")
    summary = f"{count} OK" if worst == PASS else ", ".join(bad)
    return _test("drives", name, worst, summary, details)


# Output voltage of the usual power adapter per brand, for laptops whose
# adapter does not report it (every barrel-plug charger). Most models of a
# brand use the same voltage; the label on the adapter has the exact value.
TYPICAL_ADAPTER_VOLTS = (
    ("lenovo", 20.0),
    ("hewlett", 19.5),
    ("hp", 19.5),
    ("dell", 19.5),
    ("sony", 19.5),
    ("msi", 19.5),
    ("micro-star", 19.5),
    ("acer", 19.0),
    ("asus", 19.0),
    ("toshiba", 19.0),
    ("dynabook", 19.0),
    ("fujitsu", 19.0),
    ("samsung", 19.0),
    ("medion", 19.0),
    ("gigabyte", 19.0),
    ("clevo", 19.0),
    ("panasonic", 15.6),
    ("microsoft", 15.0),
)


def adapter_voltage(report):
    """(volts, basis) of the laptop's power adapter: measured on USB-C
    chargers, otherwise the typical value for the brand. (None, None) if
    unknown."""
    v = (report.get("battery") or {}).get("adapter_voltage_v")
    if isinstance(v, (int, float)) and v > 0:
        return float(v), "reported by the USB-C adapter"
    vendor = ((report.get("system") or {}).get("vendor") or "").lower()
    for name, volts in TYPICAL_ADAPTER_VOLTS:
        if vendor.startswith(name):
            return volts, "typical for this brand, check the adapter label"
    return None, None


def battery_verdict(b):
    return batteryeval.evaluate(b)


def _battery_test(dev, online):
    r = dev.get("report") or {}
    name = "Battery"
    info = r.get("battery")
    if not info:
        state, text = _missing(dev, online, name)
        return _test("battery", name, state, text)
    if info.get("error"):
        return _test("battery", name, WARN, "check failed: " + info["error"])
    bats = present_batteries(r)
    if not bats:
        if info.get("installed") is None:
            return _test("battery", name, NA, "not checked on this system")
        return _test("battery", name, FAIL, "no battery installed")
    state, summaries, details = PASS, [], []
    for b in bats:
        verdict, reasons = battery_verdict(b)
        p = (b.get("name") or "battery") + " " if len(bats) > 1 else ""
        if verdict != "ok":
            state = FAIL
            summaries.append(p + verdict + ": " + "; ".join(reasons))
        else:
            summaries.append(p + _join(_v(b.get("full_mah"), " mAh"), _v(b.get("health_percent"), " % health"), sep=", ") or "OK")
        trend = b.get("charge_trend") or {}
        details += [
            (p + "Note", "; ".join(reasons) if verdict == "ok" and reasons else None),
            (p + "Capacity now (full)", _v(b.get("full_mah"), " mAh")),
            (p + "Design capacity", _v(b.get("design_mah"), " mAh")),
            (p + "Health", _v(b.get("health_percent"), " %")),
            (p + "Energy full", _v(b.get("full_wh"), " Wh")),
            (p + "Est. runtime", _v(b.get("runtime_estimate_h"), " h")),
            (p + "Charge", _v(b.get("charge_percent"), " %")),
            (p + "Status", b.get("status")),
            (p + "Cycles", b.get("cycle_count")),
            (
                p + "Charge on AC",
                f"{trend['delta_percent']:+} % in {trend.get('minutes') or 0:g} min"
                if isinstance(trend.get("delta_percent"), (int, float))
                else None,
            ),
            (p + "Firmware health", b.get("health")),
        ]
    details.append(("AC connected", _yn(info.get("ac_online"))))
    volts, basis = adapter_voltage(r)
    details.append(("Adapter voltage", f"{volts:g} V ({basis})" if volts else None))
    return _test("battery", name, state, "; ".join(summaries), details)


def _wifi_test(dev, online):
    r = dev.get("report") or {}
    w = r.get("wifi")
    if not w:
        state, text = _missing(dev, online, "Wi-Fi")
        return _test("wifi", "Wi-Fi", state, text)
    ifaces = w.get("interfaces") or []
    details = [
        ("Result", w.get("detail")),
        ("Interface", ", ".join(i.get("interface") or "?" for i in ifaces) or None),
        ("Driver", ", ".join(i.get("driver") or "?" for i in ifaces) or None),
        ("Connected to", w.get("connected_ssid")),
        ("Networks seen", w.get("networks_seen")),
        ("Hardware without driver", "; ".join(w.get("hardware_without_driver") or []) or None),
        ("Error", w.get("error")),
    ]
    if w.get("working") is None and not w.get("error"):
        return _test("wifi", "Wi-Fi", NA, "not checked on this system", details)
    state = PASS if w.get("working") else FAIL
    return _test("wifi", "Wi-Fi", state, w.get("detail") or ("works" if state == PASS else "not working"), details)


def _bluetooth_test(dev, online):
    r = dev.get("report") or {}
    bt = r.get("bluetooth")
    if not bt:
        state, text = _missing(dev, online, "Bluetooth")
        return _test("bluetooth", "Bluetooth", state, text)
    details = [
        ("Result", bt.get("detail")),
        ("Adapter", ", ".join(bt.get("adapters") or []) or None),
        ("Address", bt.get("address")),
        ("Devices seen", bt.get("devices_seen")),
        ("USB hardware", "; ".join(bt.get("usb_devices") or []) or None),
        ("Kernel log", " / ".join(bt.get("kernel_errors") or []) or None),
        ("Error", bt.get("error")),
    ]
    if bt.get("working") is None and not bt.get("error"):
        return _test("bluetooth", "Bluetooth", NA, "not checked on this system", details)
    found = bt.get("usb_devices") or bt.get("kernel_errors") or bt.get("hard_blocked")
    if bt.get("adapter_present") is False and not found:
        return _test("bluetooth", "Bluetooth", NA, "no Bluetooth adapter", details)
    state = PASS if bt.get("working") else FAIL
    return _test("bluetooth", "Bluetooth", state, bt.get("detail") or "", details)


def _stress_test(dev, online):
    r = dev.get("report") or {}
    name = "Stress test"
    s = r.get("stress")
    if not s:
        if _lost_during(dev, "stress_test") and not (online and dev.get("stage") == "stress_test"):
            return _test("stress", name, FAIL, "connection lost during the stress test (crash or overheating?)")
        if online and dev.get("stage") == "stress_test":
            return _test("stress", name, RUNNING, f"running {dev.get('stage_detail') or ''}".strip())
        state, text = _missing(dev, online, name)
        return _test("stress", name, state, text)
    details = [
        ("Result", s.get("verdict") or s.get("error")),
        ("Duration", _v(s.get("duration_s"), " s")),
        ("CPU temp idle", _v(s.get("idle_temp_c"), " °C")),
        ("CPU temp max", _v(s.get("max_temp_c"), " °C")),
        ("CPU temp average under load", _v(s.get("avg_load_temp_c"), " °C")),
        ("Average clock under load", _v(s.get("avg_freq_mhz"), " MHz")),
        ("Lowest clock under load", _v(s.get("min_freq_mhz"), " MHz")),
        ("Throttle events", s.get("throttle_events")),
        ("Worker processes", s.get("workers")),
    ]
    verdict = s.get("verdict") or ""
    if s.get("error") or s.get("passed") is False:
        state = FAIL
    elif verdict.startswith("WARNING"):
        state = WARN
    else:
        state = PASS
    summary = verdict or s.get("error") or ""
    if state == PASS and s.get("max_temp_c") is not None:
        summary = f"OK, max {s['max_temp_c']:g} °C"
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
    """"wiped", "wipe stopped" or "wipe failed" for a shred record."""
    if shred.get("ok"):
        return "wiped"
    text = "wipe stopped" if shred.get("stopped") else "wipe failed"
    return text.upper() if upper else text


@_safe(lambda dev, *a, **k: [UNREADABLE])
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
}


def status(dev, online, progress=None, eta=None):
    """Values for the status column: text, overall state, shred progress."""
    results = tests(dev, online)
    passed, counted, failed, running = test_counts(results)
    score = f"{passed}/{counted} passed"
    stage = dev.get("stage") or ""
    shred = (dev.get("report") or {}).get("shred")
    shredding = online and stage == "shredding"
    if shredding:
        pct = progress if isinstance(progress, (int, float)) else None
        text = "Wiping" + (f" {pct * 100:.0f} %" if pct is not None else "")
        left = fmt.fmt_duration(eta)
        if left:
            text += f" · {left} left"
        text += f" · {score}"
    elif not online:
        text = "offline"
        if dev.get("lost_during"):
            text = f"OFFLINE, lost during {STAGE_TEXT.get(dev['lost_during'], dev['lost_during'])}"
        text += f" · {score}"
    elif stage in ("collecting", "stress_test"):
        detail = dev.get("stage_detail") or ""
        text = f"{STAGE_TEXT[stage]}{': ' + detail if detail else ''} · {score}"
    elif stage == "shutting_down":
        text = "shutting down"
    else:
        text = score
    if shred and not shredding:
        text += " · " + wipe_text(shred, upper=True)
    if failed or (shred and not shred.get("ok")) or dev.get("lost_during"):
        state = FAIL
    elif running or (online and stage in RUNNING_STAGES):
        state = RUNNING
    elif passed == counted and counted:
        state = PASS
    else:
        state = MISSING
    return {
        "text": text,
        "state": state,
        "shredding": shredding,
        "progress": progress if shredding else None,
        "passed": passed,
        "counted": counted,
    }


@_safe(lambda dev, online, progress=None, eta=None: {
        "online": online,
        "serial": dev["serial"],
        "model": "",
        "status": UNREADABLE,
        "state": WARN,
        "shredding": False,
        "progress": None,
        "added": dev.get("first_seen") or 0,
    })
def summary(dev, online, progress=None, eta=None):
    """Values for the device list."""
    r = dev.get("report") or {}
    st = status(dev, online, progress, eta)
    return {
        "online": online,
        "serial": dev["serial"],
        "model": (r.get("system") or {}).get("model") or "",
        "status": st["text"],
        "state": st["state"],
        "shredding": st["shredding"],
        "progress": st["progress"],
        "eta": eta if st["shredding"] else None,
        "added": dev.get("first_seen") or 0,
    }


# ---------------------------------------------------------------- information


def _gpu_text(gpu):
    dedicated = [a.get("name") or a.get("vendor") for a in gpu.get("adapters") or [] if a.get("dedicated")]
    if dedicated:
        return ", ".join(x for x in dedicated if x) or "dedicated"
    if gpu.get("adapters"):
        return "integrated"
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
            name += f" ({gen}{suffix} gen)"
    return name


def client_version_text(v):
    if not v:
        return None
    n = versions.note(v, __version__)
    return f"{v} ({n})" if n else str(v)


@_safe(lambda dev, *a, **k: [("Device", [row("Serial number", dev["serial"]), row("Note", UNREADABLE)])])
def info_sections(dev, online, progress=None):
    """List of (title, [row]) for the information tab."""
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    mem = r.get("memory") or {}
    gpu = r.get("gpu") or {}
    year = r.get("manufacture_year") or {}

    device = [
        row("Serial number", dev["serial"]),
        row(
            "Model",
            system.get("model"),
            [
                ("Manufacturer", system.get("vendor")),
                ("Product name", system.get("product_name")),
                ("Product version", system.get("product_version")),
                ("SKU", system.get("sku")),
                ("BIOS", _join(system.get("bios_version"), system.get("bios_date"))),
            ],
        ),
        row("Manufacturing year", year.get("estimate")),
        row("Status", status(dev, online, progress)["text"]),
    ]
    more = [
        ("IP address", dev.get("ip")),
        ("Date added", fmt_time(dev.get("first_seen"))),
        ("Client version", client_version_text(r.get("client_version"))),
    ]
    if any(v for _, v in more):
        names = [k for k, v in more if v]
        device.append(row("Details", ", ".join([names[0]] + [n[0].lower() + n[1:] if n != "IP address" else n for n in names[1:]]), more))

    cpu_txt = _join(
        cpu_name(cpu.get("model")),
        _v(cpu.get("cores"), " cores"),
        _v(cpu.get("max_ghz"), " GHz"),
        sep=", ",
    )
    hardware = [
        row(
            "CPU",
            cpu_txt,
            [("Full name", cpu.get("model")), ("Threads", cpu.get("threads")), ("64-bit", _yn(cpu.get("flags_64bit")))],
        ),
        row(
            "RAM",
            _v(mem.get("installed_mb"), " MB"),
            [
                (
                    f"Module {i + 1}",
                    _join(_v(m.get("size_mb"), " MB"), m.get("type"), m.get("speed"), f"({m['slot']})" if m.get("slot") else None),
                )
                for i, m in enumerate(mem.get("modules") or [])
            ],
        ),
        row("GPU", _gpu_text(gpu)),
    ]

    batinfo = r.get("battery") or {}
    bats = present_batteries(r)
    for b in bats:
        label = "Battery" + (f" {b.get('name') or ''}" if len(bats) > 1 else "")
        hardware.append(
            row(
                label,
                _join(
                    _v(b.get("full_mah"), " mAh"),
                    _v(b.get("health_percent"), " % health"),
                    f"~{b['runtime_estimate_h']:g} h" if b.get("runtime_estimate_h") else None,
                    sep=", ",
                ),
                [
                    ("Design capacity", _v(b.get("design_mah"), " mAh")),
                    ("Energy full", _v(b.get("full_wh"), " Wh")),
                    ("Voltage now", _v(b.get("voltage_now_v"), " V")),
                    ("Design voltage", _v(b.get("voltage_design_v"), " V")),
                    ("Power draw", _v(b.get("power_now_w"), " W")),
                    ("Charge", _v(b.get("charge_percent"), " %")),
                    ("Status", b.get("status")),
                    ("Cycles", b.get("cycle_count")),
                    ("AC connected", _yn(batinfo.get("ac_online"))),
                    ("Model", _join(b.get("manufacturer"), b.get("model"), b.get("technology"))),
                ],
            )
        )
    if "battery" in r and not bats and batinfo.get("installed") is False:
        hardware.append(row("Battery", "none"))
    volts, basis = adapter_voltage(r)
    if volts:
        hardware.append(row("Power adapter", f"{volts:g} V", [("Source", basis)]))

    st = r.get("storage") or {}
    if st:
        hardware.append(
            row(
                "Storage",
                st.get("internal_total") or ("none" if st.get("disks") is not None else None),
                [(d.get("name") or "disk", _join(d.get("size"), d.get("type"), f"({d['model']})" if d.get("model") else None)) for d in internal_disks(r)],
            )
        )

    out = [("Device", device), ("Hardware", hardware)]

    shred = r.get("shred")
    if shred:
        out.append(
            (
                "Wipe",
                [
                    row(
                        "Result",
                        _join("OK" if shred.get("ok") else "STOPPED" if shred.get("stopped") else "FAILED", shred.get("finished_at"), sep=", "),
                        [("Method", shred.get("method"))]
                        + [
                            (d.get("disk") or "disk", _join("OK" if d.get("ok") else "stopped" if d.get("stopped") else "FAILED", d.get("method"), sep=" - "))
                            for d in shred.get("disks") or []
                        ],
                    )
                ],
            )
        )

    return [(title, [x for x in rows if x["value"] is not None]) for title, rows in out]


STATE_MARK = {PASS: "OK", FAIL: "FAILED", WARN: "WARNING", RUNNING: "running", MISSING: "not run", NA: "n/a"}


@_safe(lambda dev, *a, **k: f"{dev['serial']}: {UNREADABLE}")
def as_text(dev, online):
    lines = []
    for title, rows in info_sections(dev, online):
        if not rows:
            continue
        lines.append(f"[{title}]")
        for x in rows:
            lines.append(f"{x['label']}: {x['value']}")
            for k, v in x["children"]:
                lines.append(f"  {k}: {v}")
        lines.append("")
    lines.append("[Tests]")
    for t in tests(dev, online):
        lines.append(f"{t['name']}: {STATE_MARK[t['state']]} - {t['summary']}")
        for k, v in t["details"]:
            lines.append(f"  {k}: {v}")
    incidents = (dev.get("report") or {}).get("incidents") or []
    if incidents:
        lines.append("")
        lines.append("[Events]")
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
    "wiped",
    "date_added",
]


@_safe(lambda dev, *a, **k: {"serial": dev["serial"]})
def csv_row(dev):
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    bat = primary_battery(r) or {}
    shred = r.get("shred")
    results = {t["key"]: t for t in tests(dev, False)}
    passed, counted, _, _ = test_counts(list(results.values()))

    def t(key):
        x = results[key]
        return f"{STATE_MARK[x['state']]}: {x['summary']}" if x["state"] in (FAIL, WARN) else STATE_MARK[x["state"]]

    return {
        "serial": dev["serial"],
        "model": system.get("model"),
        "vendor": system.get("vendor"),
        "year": (r.get("manufacture_year") or {}).get("estimate"),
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
        "wiped": (("OK " if shred.get("ok") else "STOPPED " if shred.get("stopped") else "FAILED ") + (shred.get("finished_at") or "")) if shred else None,
        "date_added": fmt_time(dev.get("first_seen")),
    }
