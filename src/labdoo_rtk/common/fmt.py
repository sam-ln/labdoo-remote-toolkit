"""Small text helpers shared by client and server."""


def fmt_duration(seconds):
    """~5 min, ~1 h 20 min."""
    if seconds is None:
        return None
    m = int(round(seconds / 60))
    if m < 1:
        return "<1 min"
    if m < 60:
        return f"~{m} min"
    h, m = divmod(m, 60)
    return f"~{h} h {m} min" if m else f"~{h} h"


def fmt_bytes(n):
    """1.2 GB, 340 MB (powers of 1000, as disks are sold)."""
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1000
    return ""
