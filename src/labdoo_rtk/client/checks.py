"""Run all hardware checks and report each section as soon as it is ready."""

import logging
import time
import traceback

from .. import __version__
from .collectors import battery, gpu, keyboard, radio, storage, stress, system

log = logging.getLogger(__name__)


def _safe(name, fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        log.error("%s failed: %s", name, exc)
        log.debug(traceback.format_exc())
        return {"error": f"{type(exc).__name__}: {exc}"}


def run_all(cfg, serial_info, wifi_iface, set_stage, send_report):
    """Collect everything. set_stage(stage, detail) and send_report(dict)
    are called from this (worker) thread."""
    set_stage("collecting", "system information")
    serial, serial_source = serial_info
    model = _safe("model", system.model_info)
    cpu = _safe("cpu", system.cpu_info)
    bat = _safe("battery", battery.collect, cfg.assumed_load_watts)
    bat_year = None
    for b in (bat.get("batteries") or []) if isinstance(bat, dict) else []:
        if b.get("manufacture_year"):
            bat_year = b["manufacture_year"]
    send_report(
        {
            "serial": serial,
            "serial_source": serial_source,
            "client_version": __version__,
            "collected_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "system": model,
            "cpu": cpu,
            "memory": _safe("memory", system.memory_info),
            "gpu": _safe("gpu", gpu.collect, cpu.get("vendor") if isinstance(cpu, dict) else None),
            "battery": bat,
            "keyboard": _safe(
                "keyboard",
                keyboard.guess,
                model.get("vendor"),
                model.get("product_name"),
                model.get("sku"),
                model.get("product_version"),
            ),
            "manufacture_year": _safe(
                "manufacture_year",
                system.manufacture_year,
                model.get("bios_date"),
                bat_year,
                cpu.get("model") if isinstance(cpu, dict) else None,
            ),
            "os": _safe("os", system.os_info),
            "network": _safe("network", system.network_identity),
        }
    )

    set_stage("collecting", "drives and SMART")
    send_report({"storage": _safe("storage", storage.collect, cfg.shred_exclude_usb)})

    set_stage("collecting", "Wi-Fi and Bluetooth")
    send_report(
        {
            "wifi": _safe("wifi", radio.check_wifi, wifi_iface),
            "bluetooth": _safe("bluetooth", radio.check_bluetooth, cfg.bluetooth_scan_seconds),
        }
    )

    if cfg.stress_seconds > 0:
        set_stage("stress_test", f"0/{cfg.stress_seconds}s")
        result = _safe(
            "stress",
            stress.run_stress,
            cfg.stress_seconds,
            cfg.critical_temp_c,
            lambda detail: set_stage("stress_test", detail),
        )
        send_report({"stress": result})
        # The battery state after load gives a better runtime figure if the
        # machine runs on battery
        send_report({"battery": _safe("battery", battery.collect, cfg.assumed_load_watts)})
    set_stage("done", "all checks finished")
