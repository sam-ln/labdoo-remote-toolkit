"""Readable laptop model names from the DMI vendor and product strings."""

import re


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
