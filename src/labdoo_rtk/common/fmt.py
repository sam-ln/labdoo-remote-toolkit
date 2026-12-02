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
