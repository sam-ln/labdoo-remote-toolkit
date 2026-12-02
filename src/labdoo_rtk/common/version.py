"""Compare versions of server, client and Firefox extension."""

import re


def parse(v):
    """'0.6.0', 'v0.6', '0.6.0.dev1' -> (0, 6, 0); None if unreadable."""
    nums = re.findall(r"\d+", str(v or "").split("+")[0])[:3]
    if not nums:
        return None
    return tuple(int(n) for n in nums) + (0,) * (3 - len(nums))


def compare(a, b):
    """-1, 0 or 1 like a <=> b; None if one of them is unknown."""
    pa, pb = parse(a), parse(b)
    if pa is None or pb is None:
        return None
    return (pa > pb) - (pa < pb)


def note(client, server):
    """Short warning for a client version, or None when it matches."""
    c = compare(client, server)
    if c is None or c == 0:
        return None
    if c < 0:
        return f"client outdated, server is {server}"
    return f"newer than this server ({server}), update the server"
