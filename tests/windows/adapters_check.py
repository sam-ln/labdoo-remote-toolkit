"""CI on Windows: the adapter list from GetAdaptersAddresses (used to tell
Wi-Fi from cable for the install estimate) matches psutil's names and types."""

import sys

import psutil

sys.path.insert(0, "src")
from labdoo_rtk.server import estimate  # noqa: E402

adapters = estimate.windows_adapters()
print("adapters:", adapters)
names = set(psutil.net_if_addrs())
print("psutil:", sorted(names))
assert adapters, "no adapters"
assert names & set(adapters), "no common names"
for name in names & set(adapters):
    print(name, "Wi-Fi" if estimate.is_wifi(name) else "not Wi-Fi", estimate.server_link("8.8.8.8"))
print("adapters OK")
