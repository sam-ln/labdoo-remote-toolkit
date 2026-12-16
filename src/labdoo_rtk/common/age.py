"""Manufacturing year of a laptop.

Sources, from most to least reliable:

  panel_edid  production year (and week) of the built-in display panel,
              from its EDID. Panels are made weeks to a few months before
              the laptop, so this is the best single date.
  battery     production year of the battery, if the battery reports it.
              Newer than the laptop if the battery was replaced.
  cpu         launch year of the CPU model: the laptop cannot be older.
  bios_date   release date of the installed BIOS. Usually newer than the
              laptop (BIOS updates), so only used when nothing else is known.

A panel or battery date before the CPU's launch is impossible (a wrong
EDID or a part from stock) and is skipped.
"""

import re

# Intel Core i generation -> year the first mobile CPUs of it came out
INTEL_CORE_YEARS = {
    1: 2010,
    2: 2011,
    3: 2012,
    4: 2013,
    5: 2015,
    6: 2015,
    7: 2016,
    8: 2017,
    9: 2019,
    10: 2019,
    11: 2020,
    12: 2022,
    13: 2023,
    14: 2023,
}
# AMD Ryzen mobile: first digit of the model number -> year
RYZEN_YEARS = {2: 2017, 3: 2019, 4: 2020, 5: 2021, 6: 2022, 7: 2023, 8: 2024}


def intel_generation(number):
    """Core i generation from the model number: 520 -> 1, 5200 -> 5, 1135 -> 11, 10510 -> 10."""
    if len(number) == 3:
        return 1
    if len(number) == 4:
        return int(number[:2]) if number[0] == "1" else int(number[0])
    if len(number) == 5:
        return int(number[:2])
    return None


def cpu_launch_year(model):
    """Year the CPU model came out, or None if not known."""
    if not model:
        return None
    m = re.sub(r"\((R|TM|tm|r)\)|\bCPU\b|@.*$", " ", model)
    m = re.sub(r"\s+", " ", m).strip()
    hit = re.search(r"\bi[3579]-(\d{3,5})", m) or re.search(r"\bi[3579] [A-Z]{1,2} ?(\d{3})\b", m)
    if hit:
        return INTEL_CORE_YEARS.get(intel_generation(hit.group(1)))
    hit = re.search(r"\bUltra [3579] (\d)\d{2}", m)
    if hit:
        return {1: 2023, 2: 2024}.get(int(hit.group(1)))
    hit = re.search(r"\bCore\s+M-?5Y\d", m, re.IGNORECASE)
    if hit:
        return 2014
    hit = re.search(r"\bCore\s+m[357]-(\d{1,2})Y\d", m)
    if hit:
        return INTEL_CORE_YEARS.get(int(hit.group(1)))
    if re.search(r"\bCore\s*2\b|\bCore Duo\b|\bCore Solo\b", m):
        return 2006
    hit = re.search(r"\bRyzen [3579] (?:PRO )?(\d)\d{3}", m)
    if hit:
        return RYZEN_YEARS.get(int(hit.group(1)))
    hit = re.search(r"\bAtom\b.*\b[NZ](\d{3,4})\b", m)
    if hit:
        n = int(hit.group(1))
        return 2008 if n < 400 else 2010 if n < 1000 else 2011
    hit = re.search(r"\b(?:Celeron|Pentium)\b.*?\bN(\d{4})\b", m)
    if hit:
        n = int(hit.group(1))
        if n < 3000 or 3500 <= n < 3600:  # Bay Trail
            return 2013
        if n < 4000:  # Braswell, Apollo Lake
            return 2015
        if n < 6000:  # Gemini Lake and later
            return 2017
        return 2021  # Jasper Lake
    if re.search(r"\bIntel\b.*\bN\d{2,3}\b", m):  # N100, N200, N95 ...
        return 2023
    return None


def estimate(sources, cpu_model=None):
    """(year, basis, lower_bound) from the sources dict ("panel_edid",
    "battery", "bios_date": years). basis is the source used; for "cpu"
    the year is the earliest possible one."""
    cpu = cpu_launch_year(cpu_model)
    for key in ("panel_edid", "battery"):
        year = sources.get(key)
        if year and (cpu is None or year >= cpu):
            return year, key, cpu
    if cpu:
        return cpu, "cpu", cpu
    if sources.get("bios_date"):
        return sources["bios_date"], "bios_date", None
    return None, None, None
