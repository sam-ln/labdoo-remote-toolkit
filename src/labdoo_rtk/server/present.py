"""Turn a stored device report into display rows, table columns and CSV."""

import time


def _v(x, suffix=""):
    if x is None or x == "":
        return None
    return f"{x}{suffix}"


def _yn(x):
    if x is None:
        return None
    return "yes" if x else "no"


def fmt_time(ts):
    if not ts:
        return None
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))


def primary_battery(report):
    bats = (report.get("battery") or {}).get("batteries") or []
    for b in bats:
        if b.get("present"):
            return b
    return None


def summary(dev, online):
    """Values for the device list columns."""
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    mem = r.get("memory") or {}
    storage = r.get("storage") or {}
    disks = [d for d in storage.get("disks") or [] if not d.get("is_boot_device")]
    bat = primary_battery(r)
    bat_txt = "none"
    if bat:
        bat_txt = f"{bat.get('full_mah') or '?'} mAh"
        if bat.get("reported_defect"):
            bat_txt += " DEFECT"
    elif not (r.get("battery") or {}).get("batteries") and "battery" not in r:
        bat_txt = ""
    cpu_txt = ""
    if cpu.get("max_ghz") or cpu.get("cores"):
        cpu_txt = f"{cpu.get('max_ghz') or '?'} GHz / {cpu.get('cores') or '?'}C"
    return {
        "online": online,
        "serial": dev["serial"],
        "model": system.get("model") or "",
        "cpu": cpu_txt,
        "ram": f"{mem['installed_mb']} MB" if mem.get("installed_mb") else "",
        "storage": ", ".join(f"{d.get('size')} {d.get('type')}" for d in disks),
        "battery": bat_txt,
        "year": str((r.get("manufacture_year") or {}).get("estimate") or ""),
        "status": status_text(dev, online),
        "last_seen": fmt_time(dev.get("last_seen")) or "",
    }


def status_text(dev, online):
    stage = dev.get("stage") or ""
    detail = dev.get("stage_detail") or ""
    if not online:
        if dev.get("lost_during"):
            return f"OFFLINE - lost during {dev['lost_during']}"
        return "offline" + (f" ({stage})" if stage else "")
    txt = {
        "connected": "connected",
        "collecting": "collecting",
        "stress_test": "stress test",
        "done": "checks done",
        "shredding": "SHREDDING",
        "shred_done": "shred done",
        "shutting_down": "shutting down",
    }.get(stage, stage)
    return f"{txt}: {detail}" if detail and stage in ("collecting", "stress_test", "shredding", "shred_done") else txt


def problems(dev):
    """Short list of issues found, for highlighting."""
    r = dev.get("report") or {}
    out = []
    for d in (r.get("storage") or {}).get("disks") or []:
        v = (d.get("smart") or {}).get("verdict")
        if v in ("FAILED", "WARNING"):
            out.append(f"SMART {v} on {d['name']}")
    if (r.get("stress") or {}).get("passed") is False:
        out.append("stress test failed")
    bat = primary_battery(r)
    if bat and bat.get("reported_defect"):
        out.append("battery defect")
    if (r.get("wifi") or {}).get("working") is False:
        out.append("Wi-Fi not working")
    if (r.get("bluetooth") or {}).get("working") is False and (r.get("bluetooth") or {}).get("adapter_present"):
        out.append("Bluetooth not working")
    out += r.get("incidents") or []
    return out


def sections(dev, online):
    """List of (title, [(label, value)]) for the detail panel."""
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    mem = r.get("memory") or {}
    gpu = r.get("gpu") or {}
    year = r.get("manufacture_year") or {}
    kb = r.get("keyboard") or {}
    out = []

    out.append(
        (
            "Device",
            [
                ("Serial number", dev["serial"]),
                ("Serial source", r.get("serial_source")),
                ("Model", system.get("model")),
                ("Manufacturer", system.get("vendor")),
                ("Product name", system.get("product_name")),
                ("Product version", system.get("product_version")),
                ("SKU", system.get("sku")),
                ("Manufacturing year", _v(year.get("estimate"))),
                ("Year based on", year.get("basis")),
                ("Keyboard layout", kb.get("layout")),
                ("Keyboard basis", " / ".join(x for x in (kb.get("country"), kb.get("basis")) if x) or None),
                ("BIOS", " ".join(x for x in (system.get("bios_version"), system.get("bios_date")) if x) or None),
                ("Status", status_text(dev, online)),
                ("IP address", dev.get("ip")),
                ("Hostname", dev.get("hostname")),
                ("First seen", fmt_time(dev.get("first_seen"))),
                ("Last seen", fmt_time(dev.get("last_seen"))),
            ],
        )
    )

    out.append(
        (
            "Processor / Memory / Graphics",
            [
                ("CPU", cpu.get("model")),
                ("Max speed", _v(cpu.get("max_ghz"), " GHz")),
                ("Cores", _v(cpu.get("cores"))),
                ("Threads", _v(cpu.get("threads"))),
                ("64-bit", _yn(cpu.get("flags_64bit"))),
                ("RAM", _v(mem.get("installed_mb"), " MB")),
                ("RAM modules", ", ".join(
                    f"{m.get('size_mb')} MB {m.get('type') or ''}".strip() for m in mem.get("modules") or []
                ) or None),
                ("Dedicated GPU", _yn(gpu.get("dedicated"))),
            ]
            + [
                (f"GPU {i + 1}", " ".join(x for x in (a.get("name") or a.get("vendor"), "(dedicated)" if a.get("dedicated") else "") if x))
                for i, a in enumerate(gpu.get("adapters") or [])
            ],
        )
    )

    bat_rows = []
    batinfo = r.get("battery") or {}
    if "battery" in r:
        bat_rows.append(("Battery installed", _yn(batinfo.get("installed"))))
        bat_rows.append(("AC connected", _yn(batinfo.get("ac_online"))))
    for b in batinfo.get("batteries") or []:
        if not b.get("present"):
            continue
        p = b["name"] + " " if len(batinfo.get("batteries")) > 1 else ""
        bat_rows += [
            (p + "Reported defect", _yn(b.get("reported_defect"))),
            (p + "Defect reasons", "; ".join(b.get("defect_reasons") or []) or None),
            (p + "Capacity now (full)", _v(b.get("full_mah"), " mAh")),
            (p + "Design capacity", _v(b.get("design_mah"), " mAh")),
            (p + "Health", _v(b.get("health_percent"), " %")),
            (p + "Energy full", _v(b.get("full_wh"), " Wh")),
            (p + "Est. runtime", _v(b.get("runtime_estimate_h"), " h")),
            (p + "Runtime basis", b.get("runtime_basis")),
            (p + "Voltage now", _v(b.get("voltage_now_v"), " V")),
            (p + "Design voltage", _v(b.get("voltage_design_v"), " V")),
            (p + "Power draw", _v(b.get("power_now_w"), " W")),
            (p + "Charge", _v(b.get("charge_percent"), " %")),
            (p + "Status", b.get("status")),
            (p + "Cycles", _v(b.get("cycle_count"))),
            (p + "Model", " ".join(x for x in (b.get("manufacturer"), b.get("model"), b.get("technology")) if x) or None),
        ]
    out.append(("Battery", bat_rows))

    st = r.get("storage") or {}
    drive_rows = []
    if st:
        drive_rows.append(("Internal storage total", st.get("internal_total")))
        drive_rows.append(("Boot device (excluded)", st.get("boot_device")))
    for d in st.get("disks") or []:
        if d.get("is_boot_device"):
            continue
        s = d.get("smart") or {}
        n = d["name"]
        drive_rows += [
            (f"{n}", f"{d.get('size')} {d.get('type')} {d.get('model') or ''}".strip()),
            (f"{n} serial", d.get("serial")),
            (f"{n} SMART", s.get("verdict")),
            (f"{n} power-on hours", _v(s.get("power_on_hours"))),
            (f"{n} SMART notes", "; ".join(s.get("warnings") or []) or s.get("error")),
            (f"{n} wear used", _v(s.get("percentage_used"), " %")),
        ]
    out.append(("Drives", drive_rows))

    wifi = r.get("wifi") or {}
    bt = r.get("bluetooth") or {}
    stress = r.get("stress") or {}
    out.append(
        (
            "Function checks",
            [
                ("Wi-Fi works", _yn(wifi.get("working"))),
                ("Wi-Fi detail", wifi.get("detail")),
                ("Wi-Fi driver", ", ".join(i.get("driver") or "?" for i in wifi.get("interfaces") or []) or None),
                ("Bluetooth works", _yn(bt.get("working"))),
                ("Bluetooth detail", bt.get("detail")),
                ("Stress test", stress.get("verdict")),
                ("Stress duration", _v(stress.get("duration_s"), " s")),
                ("CPU temp idle", _v(stress.get("idle_temp_c"), " °C")),
                ("CPU temp max", _v(stress.get("max_temp_c"), " °C")),
                ("Avg clock under load", _v(stress.get("avg_freq_mhz"), " MHz")),
                ("Throttle events", _v(stress.get("throttle_events"))),
            ],
        )
    )

    shred = r.get("shred")
    if shred:
        rows = [("Shred finished", shred.get("finished_at")), ("Shred result", "OK" if shred.get("ok") else "FAILED")]
        for d in shred.get("disks") or []:
            rows.append((f"{d['disk']} wiped", f"{'OK' if d.get('ok') else 'FAILED'} - {d.get('method') or ''}"))
        out.append(("Shred", rows))

    issues = problems(dev)
    if issues:
        out.append(("Problems", [(f"#{i + 1}", t) for i, t in enumerate(issues)]))

    # drop empty values
    return [(title, [(k, str(v)) for k, v in rows if v not in (None, "")]) for title, rows in out]


def as_text(dev, online):
    lines = []
    for title, rows in sections(dev, online):
        if not rows:
            continue
        lines.append(f"[{title}]")
        for k, v in rows:
            lines.append(f"{k}: {v}")
        lines.append("")
    return "\n".join(lines)


CSV_COLUMNS = [
    "serial",
    "model",
    "vendor",
    "year",
    "cpu",
    "cpu_ghz",
    "cores",
    "ram_mb",
    "dedicated_gpu",
    "storage",
    "battery_installed",
    "battery_mah",
    "battery_design_mah",
    "battery_defect",
    "battery_runtime_h",
    "battery_voltage_v",
    "wifi_ok",
    "bluetooth_ok",
    "stress",
    "smart",
    "keyboard",
    "shred",
    "last_seen",
]


def csv_row(dev):
    r = dev.get("report") or {}
    system = r.get("system") or {}
    cpu = r.get("cpu") or {}
    disks = [d for d in (r.get("storage") or {}).get("disks") or [] if not d.get("is_boot_device")]
    bat = primary_battery(r) or {}
    shred = r.get("shred")
    return {
        "serial": dev["serial"],
        "model": system.get("model"),
        "vendor": system.get("vendor"),
        "year": (r.get("manufacture_year") or {}).get("estimate"),
        "cpu": cpu.get("model"),
        "cpu_ghz": cpu.get("max_ghz"),
        "cores": cpu.get("cores"),
        "ram_mb": (r.get("memory") or {}).get("installed_mb"),
        "dedicated_gpu": _yn((r.get("gpu") or {}).get("dedicated")),
        "storage": "; ".join(f"{d.get('size')} {d.get('type')}" for d in disks),
        "battery_installed": _yn((r.get("battery") or {}).get("installed")),
        "battery_mah": bat.get("full_mah"),
        "battery_design_mah": bat.get("design_mah"),
        "battery_defect": _yn(bat.get("reported_defect")) if bat else None,
        "battery_runtime_h": bat.get("runtime_estimate_h"),
        "battery_voltage_v": bat.get("voltage_now_v"),
        "wifi_ok": _yn((r.get("wifi") or {}).get("working")),
        "bluetooth_ok": _yn((r.get("bluetooth") or {}).get("working")),
        "stress": (r.get("stress") or {}).get("verdict"),
        "smart": "; ".join(f"{d['name']}: {(d.get('smart') or {}).get('verdict')}" for d in disks),
        "keyboard": (r.get("keyboard") or {}).get("layout"),
        "shred": (("OK " if shred.get("ok") else "FAILED ") + (shred.get("finished_at") or "")) if shred else None,
        "last_seen": fmt_time(dev.get("last_seen")),
    }
