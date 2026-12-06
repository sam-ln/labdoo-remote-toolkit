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


class Stopped(Exception):
    """The tests were stopped from the server."""


def run_all(cfg, serial_info, wifi_iface, set_stage, send_report, tests=True, stop=None):
    """Collect everything. set_stage(stage, detail) and send_report(dict)
    are called from this (worker) thread. With tests=False only the
    information is read: no drive self-test, Wi-Fi/Bluetooth or stress
    test (the laptop was tested before). stop: threading.Event; when set,
    the running test ends, the rest is skipped and "checks_done" is not sent,
    so the laptop counts as untested. Returns False when stopped, else True."""
    selftests = []
    try:
        _run_all(cfg, serial_info, wifi_iface, set_stage, send_report, tests, stop, selftests)
    except Stopped:
        if selftests:
            _safe("drive self-test", storage.abort_selftests, selftests)
        log.info("tests stopped")
        set_stage("done", "tests stopped")
        return False
    return True


def _run_all(cfg, serial_info, wifi_iface, set_stage, send_report, tests, stop, selftests):
    def check():
        if stop is not None and stop.is_set():
            raise Stopped()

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

    check()
    set_stage("collecting", "drives and SMART")
    st = _safe("storage", storage.collect, cfg.shred_exclude_usb)
    send_report({"storage": st})

    if not tests:
        log.info("tested before: tests skipped (\"Re-run checks\" on the server runs them)")
        set_stage("done", "information read, no tests")
        return

    check()
    # the drives test themselves while the other checks run
    started = _safe("drive self-test", storage.start_selftests, storage.selftest_targets(st), log.info)
    if isinstance(started, list) and started:
        selftests.extend(started)
        send_report({"drive_selftest": {"running": True}})

    check()
    set_stage("collecting", "Wi-Fi and Bluetooth")
    send_report(
        {
            "wifi": _safe("wifi", radio.check_wifi, wifi_iface),
            "bluetooth": _safe("bluetooth", radio.check_bluetooth, cfg.bluetooth_scan_seconds),
        }
    )

    check()
    if cfg.stress_seconds > 0:
        set_stage("stress_test", f"0/{cfg.stress_seconds}s")
        result = _safe(
            "stress",
            stress.run_stress,
            cfg.stress_seconds,
            cfg.critical_temp_c,
            lambda detail: set_stage("stress_test", detail),
            stop=stop,
        )
        check()  # a stopped stress test is no result
        send_report({"stress": result})
        # The battery state after load gives a better runtime figure if the
        # machine runs on battery
        send_report({"battery": _safe("battery", battery.collect, cfg.assumed_load_watts)})

    check()
    if selftests:
        set_stage("collecting", "drive self-test")
        results = _safe(
            "drive self-test",
            storage.wait_selftests,
            selftests,
            lambda pct: set_stage("collecting", f"drive self-test {pct} %" if pct is not None else "drive self-test"),
            stop=stop,
        )
        check()
        if isinstance(results, list):
            send_report({"drive_selftest": {"finished_at": time.strftime("%Y-%m-%d %H:%M:%S"), "disks": results}})
        else:
            send_report({"drive_selftest": results})
    send_report({"checks_done": time.strftime("%Y-%m-%d %H:%M:%S")})
    set_stage("done", "all checks finished")
