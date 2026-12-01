"""Graphics adapters from PCI sysfs, names from lspci when available."""

import glob
import os

from ..util import IS_LINUX, read_file, run

VENDORS = {
    "0x8086": "Intel",
    "0x10de": "NVIDIA",
    "0x1002": "AMD",
    "0x1022": "AMD",
    "0x5333": "S3",
    "0x1039": "SiS",
    "0x1106": "VIA",
    "0x15ad": "VMware",
    "0x1234": "QEMU",
    "0x80ee": "VirtualBox",
}


def _lspci_names():
    rc, out, _ = run(["lspci", "-D", "-mm"])
    names = {}
    if rc != 0:
        return names
    import shlex

    for line in out.splitlines():
        try:
            parts = shlex.split(line)
        except ValueError:
            continue
        if len(parts) >= 4:
            names[parts[0]] = f"{parts[2]} {parts[3]}"
    return names


def collect(cpu_vendor=None):
    if not IS_LINUX:
        return {"adapters": [], "dedicated": None}
    names = _lspci_names()
    adapters = []
    for dev in sorted(glob.glob("/sys/bus/pci/devices/*")):
        cls = read_file(os.path.join(dev, "class"), "")
        if not cls.startswith("0x03"):
            continue
        addr = os.path.basename(dev)
        vendor_id = read_file(os.path.join(dev, "vendor"))
        driver = None
        if os.path.exists(os.path.join(dev, "driver")):
            driver = os.path.basename(os.path.realpath(os.path.join(dev, "driver")))
        adapters.append(
            {
                "pci": addr,
                "vendor": VENDORS.get(vendor_id, vendor_id),
                "name": names.get(addr),
                "class": cls,
                "driver": driver,
                "boot_vga": read_file(os.path.join(dev, "boot_vga")) == "1",
            }
        )
    for a in adapters:
        a["dedicated"] = _is_dedicated(a, adapters, cpu_vendor)
    return {
        "adapters": adapters,
        "dedicated": any(a["dedicated"] for a in adapters),
    }


def _is_dedicated(a, all_adapters, cpu_vendor):
    cpu_vendor = (cpu_vendor or "").lower()
    if a["vendor"] == "NVIDIA":
        return True
    if a["class"].startswith("0x0302"):  # 3D controller = render-only dGPU
        return True
    if a["vendor"] == "AMD":
        if "intel" in cpu_vendor:
            return True
        # AMD CPU: an AMD adapter that is not the boot VGA next to another
        # adapter is the discrete one
        if len(all_adapters) > 1 and not a["boot_vga"]:
            return True
    return False
