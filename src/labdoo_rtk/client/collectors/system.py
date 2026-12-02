"""Serial number, model, CPU, RAM, manufacturing year."""

import glob
import json
import os
import platform
import re
import socket
import uuid

from ..util import IS_LINUX, IS_WINDOWS, clean_dmi, read_file, run

DMI = "/sys/class/dmi/id"


def _dmi(field):
    return clean_dmi(read_file(os.path.join(DMI, field)))


def _dmidecode(keyword):
    rc, out, _ = run(["dmidecode", "-s", keyword])
    if rc != 0:
        return None
    for line in out.splitlines():
        if line.strip() and not line.startswith("#"):
            return clean_dmi(line)
    return None


def _win_cim(cls, prop):
    rc, out, _ = run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"(Get-CimInstance {cls} | Select-Object -First 1).{prop}",
        ]
    )
    if rc == 0:
        return clean_dmi(out.strip())
    return None


def _fallback_id():
    """Stable-ish ID when the firmware has no serial: MAC of first NIC."""
    if IS_LINUX:
        for path in sorted(glob.glob("/sys/class/net/*/address")):
            name = path.split("/")[-2]
            if name == "lo" or name.startswith(("veth", "docker", "br-", "virbr")):
                continue
            if not os.path.exists(f"/sys/class/net/{name}/device"):
                continue
            mac = read_file(path)
            if mac and mac != "00:00:00:00:00:00":
                return "MAC-" + mac.replace(":", "").upper()
    return "MAC-%012X" % uuid.getnode()


def serial_number():
    """Return (serial, source)."""
    if IS_LINUX:
        for field in ("product_serial", "chassis_serial", "board_serial"):
            v = _dmi(field)
            if v:
                return v, field
        for kw in ("system-serial-number", "chassis-serial-number", "baseboard-serial-number"):
            v = _dmidecode(kw)
            if v:
                return v, kw
    elif IS_WINDOWS:
        v = _win_cim("Win32_BIOS", "SerialNumber")
        if v:
            return v, "Win32_BIOS"
    return _fallback_id(), "mac-address"


def model_info():
    if IS_WINDOWS:
        vendor = _win_cim("Win32_ComputerSystem", "Manufacturer")
        product = _win_cim("Win32_ComputerSystem", "Model")
        version = _win_cim("Win32_ComputerSystemProduct", "Version")
        sku = _win_cim("Win32_ComputerSystem", "SystemSKUNumber")
        bios_date = None
    else:
        vendor = _dmi("sys_vendor")
        product = _dmi("product_name")
        version = _dmi("product_version")
        sku = _dmi("product_sku")
        bios_date = _dmi("bios_date")
    family = _dmi("product_family") if IS_LINUX else None
    return {
        "vendor": vendor,
        "product_name": product,
        "product_version": version,
        "product_family": family,
        "sku": sku,
        "model": compose_model(vendor, product, version),
        "board": _dmi("board_name") if IS_LINUX else None,
        "bios_version": _dmi("bios_version") if IS_LINUX else None,
        "bios_date": bios_date,
        "chassis_type": read_file(os.path.join(DMI, "chassis_type")) if IS_LINUX else None,
    }


def compose_model(vendor, product, version):
    """Build a readable model string.

    Lenovo stores the machine type (e.g. 20HRS0XX00) in product_name and the
    marketing name (ThinkPad X1 Carbon 5th) in product_version.
    """
    vendor = vendor or ""
    v_low = vendor.lower()
    if v_low.startswith("lenovo") and version and not version.lower().startswith("lenovo"):
        name = version
        if product:
            name = f"{version} ({product})"
    else:
        name = product or ""
    short_vendor = vendor
    for long, short in (
        ("hewlett-packard", "HP"),
        ("hp", "HP"),
        ("lenovo", "Lenovo"),
        ("dell inc.", "Dell"),
        ("acer", "Acer"),
        ("asustek computer inc.", "ASUS"),
        ("fujitsu", "Fujitsu"),
        ("toshiba", "Toshiba"),
        ("samsung electronics co., ltd.", "Samsung"),
        ("apple inc.", "Apple"),
        ("micro-star international co., ltd.", "MSI"),
        ("sony", "Sony"),
        ("medion", "Medion"),
        ("panasonic", "Panasonic"),
    ):
        if v_low.startswith(long):
            short_vendor = short
            break
    if short_vendor == "Sony" and re.match(r"(SV|VPC|PCG|VGN|SVE|SVF)", name or "") and "vaio" not in name.lower():
        name = "VAIO " + name
    if name and short_vendor and name.lower().startswith(short_vendor.lower()):
        return name
    return " ".join(x for x in (short_vendor, name) if x) or None


def cpu_info():
    import psutil

    model = None
    vendor = None
    if IS_LINUX:
        txt = read_file("/proc/cpuinfo", "")
        m = re.search(r"^model name\s*:\s*(.+)$", txt, re.M)
        if m:
            model = m.group(1).strip()
        m = re.search(r"^vendor_id\s*:\s*(.+)$", txt, re.M)
        if m:
            vendor = m.group(1).strip()
    if not model:
        model = platform.processor() or None

    max_khz = None
    if IS_LINUX:
        vals = []
        for p in glob.glob("/sys/devices/system/cpu/cpu[0-9]*/cpufreq/cpuinfo_max_freq"):
            v = read_file(p)
            if v and v.isdigit():
                vals.append(int(v))
        if vals:
            max_khz = max(vals)
    max_ghz = None
    if max_khz:
        max_ghz = round(max_khz / 1e6, 2)
    else:
        try:
            f = psutil.cpu_freq()
            if f and f.max:
                max_ghz = round(f.max / 1000, 2)
            elif f and f.current:
                max_ghz = round(f.current / 1000, 2)
        except Exception:
            pass
    # Nominal speed from the model string ("@ 2.50GHz")
    nominal = None
    if model:
        m = re.search(r"([\d.]+)\s*GHz", model)
        if m:
            nominal = float(m.group(1))

    return {
        "model": model,
        "vendor": vendor,
        "cores": psutil.cpu_count(logical=False),
        "threads": psutil.cpu_count(logical=True),
        "max_ghz": max_ghz,
        "nominal_ghz": nominal,
        "arch": platform.machine(),
        "flags_64bit": _is_64bit_cpu(),
    }


def _is_64bit_cpu():
    if not IS_LINUX:
        return platform.machine().endswith("64")
    txt = read_file("/proc/cpuinfo", "")
    m = re.search(r"^flags\s*:\s*(.+)$", txt, re.M)
    return bool(m and " lm " in f" {m.group(1)} ")


def memory_info():
    import psutil

    visible_mb = psutil.virtual_memory().total // (1024 * 1024)
    installed_mb = None
    modules = []
    if IS_LINUX:
        rc, out, _ = run(["dmidecode", "-t", "17"])
        if rc == 0:
            for block in out.split("\n\n"):
                if "Memory Device" not in block:
                    continue
                m = re.search(r"^\s*Size:\s*(\d+)\s*(MB|GB|kB)", block, re.M)
                if not m:
                    continue
                size = int(m.group(1))
                if m.group(2) == "GB":
                    size *= 1024
                elif m.group(2) == "kB":
                    size //= 1024
                typ = re.search(r"^\s*Type:\s*(.+)$", block, re.M)
                speed = re.search(r"^\s*Speed:\s*(.+)$", block, re.M)
                loc = re.search(r"^\s*Locator:\s*(.+)$", block, re.M)
                modules.append(
                    {
                        "size_mb": size,
                        "type": typ.group(1).strip() if typ else None,
                        "speed": speed.group(1).strip() if speed else None,
                        "slot": loc.group(1).strip() if loc else None,
                    }
                )
            if modules:
                installed_mb = sum(m["size_mb"] for m in modules)
    return {
        "installed_mb": installed_mb or visible_mb,
        "visible_mb": visible_mb,
        "modules": modules,
    }


def _edid_years():
    """Manufacture year of the internal panel from its EDID."""
    years = []
    for path in glob.glob("/sys/class/drm/card*-*/edid"):
        conn = path.split("/")[-2].lower()
        if not any(k in conn for k in ("edp", "lvds", "dsi")):
            continue
        try:
            with open(path, "rb") as f:
                edid = f.read(128)
        except OSError:
            continue
        if len(edid) >= 18 and edid[:8] == b"\x00\xff\xff\xff\xff\xff\xff\x00":
            # byte 16 = week (0xFF means byte 17 is the model year, which
            # is just as useful here), byte 17 = year - 1990
            year = edid[17] + 1990
            if 1995 <= year <= 2100:
                years.append(year)
    return years


def manufacture_year(bios_date, battery_year=None):
    """Best guess of the manufacturing year.

    Sources, from most to least reliable:
      * EDID of the built-in panel (panel production year)
      * battery manufacture date (wrong if the battery was replaced)
      * BIOS release date (wrong if the BIOS was updated)
    """
    sources = {}
    edid = _edid_years() if IS_LINUX else []
    if edid:
        sources["panel_edid"] = min(edid)
    if battery_year:
        sources["battery"] = battery_year
    bios_year = None
    if bios_date:
        m = re.search(r"(19|20)\d\d", bios_date)
        if m:
            bios_year = int(m.group(0))
            sources["bios_date"] = bios_year
    estimate = None
    basis = None
    for key in ("panel_edid", "battery", "bios_date"):
        if key in sources:
            estimate, basis = sources[key], key
            break
    # A BIOS older than the panel means the panel was replaced; a BIOS
    # can only be newer than the machine, so use it as an upper bound.
    if estimate and bios_year and bios_year < estimate:
        estimate, basis = bios_year, "bios_date"
    return {"estimate": estimate, "basis": basis, "sources": sources}


def network_identity():
    import psutil

    macs = {}
    try:
        for name, addrs in psutil.net_if_addrs().items():
            if name == "lo":
                continue
            for a in addrs:
                if a.family == psutil.AF_LINK and a.address and a.address != "00:00:00:00:00:00":
                    macs[name] = a.address
    except Exception:
        pass
    return {"hostname": socket.gethostname(), "macs": macs}


def os_info():
    info = {"system": platform.system(), "release": platform.release()}
    if IS_LINUX:
        info["distro"] = (read_file("/etc/antix-version") or "").strip() or None
        rel = read_file("/etc/os-release", "")
        m = re.search(r'^PRETTY_NAME="?([^"\n]+)', rel, re.M)
        if m:
            info["os_release"] = m.group(1)
    return info


def dump_json(obj):
    return json.dumps(obj, indent=2, default=str)
