"""Guess the physical keyboard layout from firmware data.

There is no hardware register for the key caps, so this works from vendor
specific region codes:

  * HP: product SKU / product name ends with "#XXX" option code,
    e.g. "2EP74EA#ABD" -> ABD = Germany.
  * Lenovo: machine type model, the last two characters of the MTM often
    encode the country, e.g. "20L5000UGE" -> GE = Germany.
  * Some vendors put a country code into the SKU after a dash or
    underscore ("..._DE", "-GER").

Anything else returns "unknown".
"""

import re

LAYOUTS = {
    "QWERTZ": "QWERTZ",
    "QWERTY": "QWERTY",
    "AZERTY": "AZERTY",
}

# HP localisation option codes
HP_CODES = {
    "ABD": ("QWERTZ", "Germany"),
    "ABZ": ("QWERTY", "Italy"),
    "ABE": ("QWERTY", "Spain"),
    "ABF": ("AZERTY", "France"),
    "ABH": ("QWERTY", "Netherlands"),
    "ABU": ("QWERTY", "United Kingdom"),
    "ABA": ("QWERTY", "United States"),
    "ABB": ("QWERTY", "Europe"),
    "ABN": ("QWERTY", "Norway"),
    "ABS": ("QWERTY", "Sweden/Finland"),
    "ABY": ("QWERTY", "Denmark"),
    "AB9": ("QWERTY", "Portugal"),
    "AKD": ("QWERTZ", "Czech Republic"),
    "AKC": ("QWERTZ", "Hungary"),
    "AKB": ("QWERTY", "Poland"),
    "AKR": ("QWERTZ", "Slovakia"),
    "BCM": ("QWERTZ", "Croatia/Slovenia"),
    "UUZ": ("QWERTZ", "Switzerland"),
    "UUG": ("AZERTY", "Belgium"),
    "UUW": ("QWERTY", "Netherlands"),
    "ACB": ("QWERTY", "Russia"),
    "AB7": ("QWERTY", "Greece"),
    "AB8": ("QWERTY", "Turkey"),
}

# Two letter country suffixes (Lenovo MTM and generic SKU suffixes)
COUNTRY_CODES = {
    "GE": ("QWERTZ", "Germany"),
    "DE": ("QWERTZ", "Germany"),
    "GER": ("QWERTZ", "Germany"),
    "AT": ("QWERTZ", "Austria"),
    "SW": ("QWERTZ", "Switzerland"),
    "CH": ("QWERTZ", "Switzerland"),
    "CZ": ("QWERTZ", "Czech Republic"),
    "CS": ("QWERTZ", "Czech Republic"),
    "SK": ("QWERTZ", "Slovakia"),
    "HV": ("QWERTZ", "Hungary"),
    "HU": ("QWERTZ", "Hungary"),
    "FR": ("AZERTY", "France"),
    "BE": ("AZERTY", "Belgium"),
    "UK": ("QWERTY", "United Kingdom"),
    "US": ("QWERTY", "United States"),
    "IX": ("QWERTY", "Italy"),
    "IT": ("QWERTY", "Italy"),
    "SP": ("QWERTY", "Spain"),
    "ES": ("QWERTY", "Spain"),
    "MH": ("QWERTY", "Netherlands"),
    "NL": ("QWERTY", "Netherlands"),
    "MX": ("QWERTY", "Nordic"),
    "PB": ("QWERTY", "Poland"),
    "PG": ("QWERTY", "Portugal"),
    "RT": ("QWERTY", "Russia"),
}


def _from_hp(text):
    m = re.search(r"#([A-Z0-9]{3})\b", text.upper())
    if m and m.group(1) in HP_CODES:
        layout, country = HP_CODES[m.group(1)]
        return layout, country, f"HP option code #{m.group(1)}"
    return None


def _from_lenovo_mtm(mtm):
    # MTM format: 4 char type + 6 char model, e.g. 20L5000UGE
    m = re.fullmatch(r"[0-9A-Z]{4}[0-9A-Z]{4}([A-Z]{2})", mtm.upper().strip())
    if m and m.group(1) in COUNTRY_CODES:
        layout, country = COUNTRY_CODES[m.group(1)]
        return layout, country, f"Lenovo MTM suffix {m.group(1)}"
    return None


def _from_generic_suffix(text):
    m = re.search(r"[-_/]([A-Z]{2,3})$", text.upper().strip())
    if m and m.group(1) in COUNTRY_CODES:
        layout, country = COUNTRY_CODES[m.group(1)]
        return layout, country, f"SKU suffix {m.group(1)}"
    return None


def guess(vendor, product_name, product_sku, product_version=None):
    vendor = (vendor or "").lower()
    candidates = [x for x in (product_sku, product_name, product_version) if x]
    result = None
    for text in candidates:
        if "hp" in vendor or "hewlett" in vendor or "#" in text:
            result = _from_hp(text)
        if not result and "lenovo" in vendor:
            result = _from_lenovo_mtm(text)
        if not result:
            result = _from_generic_suffix(text)
        if result:
            break
    if not result:
        return {"layout": "unknown", "country": None, "basis": "no region code in firmware data"}
    layout, country, basis = result
    return {"layout": layout, "country": country, "basis": basis}
