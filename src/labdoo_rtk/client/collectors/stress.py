"""CPU/RAM load test with temperature and throttling monitoring.

One worker process per logical CPU runs a tight floating point loop over a
small buffer. While it runs we sample temperatures, clock speed and the
kernel's thermal throttle counters. If the machine freezes or reboots during
this test, the server sees the connection drop while the stage is
"stress_test" and marks the device accordingly.

Limits follow Labdoo's Labtix guide: 60 s full load, up to 75 C is
acceptable, 80 C is the limit. Up to 5 C over the limit is tolerated with
a warning; above that the test stops and fails.
"""

import glob
import logging
import multiprocessing as mp
import time

from ..util import IS_LINUX, read_int

log = logging.getLogger(__name__)

WARN_TEMP = 75.0  # above: warning (Labdoo: acceptable maximum under full load)
LIMIT_TEMP = 80.0  # Labdoo's limit (Labtix stops its stress test here)
TOLERANCE = 5.0  # over the limit by up to this: warning only
STOP_TEMP = LIMIT_TEMP + TOLERANCE  # above: stop, failed


def _burn(stop_event, mem_mb):
    buf = bytearray(mem_mb * 1024 * 1024)
    x = 1.0001
    i = 0
    n = len(buf)
    while not stop_event.is_set():
        for _ in range(200000):
            x = x * 1.0000001 + 0.0000001
            if x > 1e6:
                x = 1.0001
        # touch memory so RAM is exercised too
        step = 4096
        for j in range(i, min(i + 256 * step, n), step):
            buf[j] = (buf[j] + 1) & 0xFF
        i = (i + 256 * step) % max(n, 1)


def _throttle_count():
    total = 0
    found = False
    for p in glob.glob("/sys/devices/system/cpu/cpu*/thermal_throttle/*_throttle_count"):
        v = read_int(p)
        if v is not None:
            total += v
            found = True
    return total if found else None


def _temps():
    import psutil

    try:
        data = psutil.sensors_temperatures()
    except Exception:
        log.debug("temperatures could not be read", exc_info=True)
        return {}
    out = {}
    for chip, entries in data.items():
        for e in entries:
            if e.current is None or e.current <= 0 or e.current > 150:
                continue
            key = f"{chip}/{e.label or 'temp'}"
            out[key] = e.current
    return out


def _cpu_temp(temps):
    """Pick the most relevant CPU temperature."""
    prefer = ("coretemp", "k10temp", "zenpower", "cpu_thermal", "acpitz", "thinkpad")
    for chip in prefer:
        vals = [v for k, v in temps.items() if k.startswith(chip + "/")]
        if vals:
            return max(vals)
    return max(temps.values()) if temps else None


def _cur_freq_mhz():
    vals = []
    for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"):
        v = read_int(p)
        if v:
            vals.append(v / 1000)
    if vals:
        return sum(vals) / len(vals)
    try:
        import psutil

        f = psutil.cpu_freq()
        return f.current if f else None
    except Exception:
        log.debug("CPU frequency could not be read", exc_info=True)
        return None


def run_stress(seconds=60, critical_temp=STOP_TEMP, progress=None, mem_mb=32, stop=None):
    import psutil

    critical_temp = float(critical_temp or STOP_TEMP)

    n = psutil.cpu_count(logical=True) or 1
    # Keep RAM use modest on 1-2 GB machines
    total_mb = psutil.virtual_memory().available // (1024 * 1024)
    mem_mb = max(4, min(mem_mb, int(total_mb * 0.5 / n)))

    idle_temps = _temps()
    idle_cpu_temp = _cpu_temp(idle_temps)
    throttle_start = _throttle_count() if IS_LINUX else None

    # spawn: the parent has threads (asyncio, websockets), fork would copy them
    ctx = mp.get_context("spawn")
    halt = ctx.Event()  # ends the workers
    workers = [ctx.Process(target=_burn, args=(halt, mem_mb), daemon=True) for _ in range(n)]
    for w in workers:
        w.start()
    log.info("stress: %d workers, %d s", n, seconds)

    samples = []
    max_temp = idle_cpu_temp
    aborted = None
    start = time.monotonic()
    last_progress = 0
    try:
        while True:
            elapsed = time.monotonic() - start
            if elapsed >= seconds:
                break
            if stop is not None and stop.wait(2):
                aborted = "stopped"
                break
            if stop is None:
                time.sleep(2)
            temps = _temps()
            t = _cpu_temp(temps)
            f = _cur_freq_mhz()
            load = psutil.cpu_percent(interval=None)
            samples.append({"t": round(elapsed), "temp": t, "mhz": f, "load": load})
            if t is not None and (max_temp is None or t > max_temp):
                max_temp = t
            dead = [w for w in workers if not w.is_alive()]
            if dead:
                aborted = f"{len(dead)} worker process(es) died"
                break
            if t is not None and t > critical_temp:
                aborted = f"CPU reached {t:.0f} C (over {critical_temp:.0f} C)"
                break
            if progress and elapsed - last_progress >= 15:
                last_progress = elapsed
                progress(
                    f"{int(elapsed)}/{seconds}s, "
                    + (f"{t:.0f} C" if t is not None else "no temp sensor")
                    + (f", {f:.0f} MHz" if f else "")
                )
    finally:
        halt.set()
        for w in workers:
            w.join(timeout=5)
            if w.is_alive():
                w.terminate()

    throttle_end = _throttle_count() if IS_LINUX else None
    throttle_events = None
    if throttle_start is not None and throttle_end is not None:
        throttle_events = throttle_end - throttle_start

    loaded = [s for s in samples if s["t"] >= 10]
    freqs = [s["mhz"] for s in loaded if s["mhz"]]
    temps = [s["temp"] for s in loaded if s["temp"] is not None]
    avg_freq = round(sum(freqs) / len(freqs)) if freqs else None
    min_freq = round(min(freqs)) if freqs else None

    warnings = []
    if throttle_events:
        warnings.append(f"{throttle_events} thermal throttle events")
    if max_temp is not None and max_temp >= LIMIT_TEMP:
        warnings.append(
            f"high temperature {max_temp:.0f} C (limit {LIMIT_TEMP:.0f} C, tolerated up to {STOP_TEMP:.0f} C)"
        )
    elif max_temp is not None and max_temp > WARN_TEMP:
        warnings.append(f"high temperature {max_temp:.0f} C (over {WARN_TEMP:.0f} C)")
    if not temps:
        warnings.append("no temperature sensor readable")

    passed = aborted is None
    return {
        "passed": passed,
        "duration_s": round(time.monotonic() - start),
        "workers": n,
        "aborted": aborted,
        "idle_temp_c": idle_cpu_temp,
        "max_temp_c": max_temp,
        "avg_load_temp_c": round(sum(temps) / len(temps), 1) if temps else None,
        "avg_freq_mhz": avg_freq,
        "min_freq_mhz": min_freq,
        "throttle_events": throttle_events,
        "warnings": warnings,
        "verdict": _verdict(aborted, warnings, bool(temps)),
    }


def _verdict(aborted, warnings, have_temps):
    if aborted:
        return "FAILED: " + aborted
    if not have_temps:
        return "OK (no temperature sensor readable)"
    if warnings:
        return "WARNING: " + "; ".join(warnings)
    return "OK"
