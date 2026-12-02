"""Start a built Firefox helper and talk to it like Firefox does.

Usage: python tests/host_check.py <host executable>
"""

import json
import os
import struct
import subprocess
import sys
import tempfile


def main(exe):
    d = tempfile.mkdtemp()
    settings = os.path.join(d, "native-host.json")
    with open(settings, "w") as f:
        json.dump({"database": os.path.join(d, "missing.sqlite3")}, f)
    data = b"".join(
        struct.pack("=I", len(m)) + m for m in (json.dumps({"cmd": c}).encode() for c in ("ping", "list"))
    )
    env = dict(os.environ, LABDOO_RTK_HOST_SETTINGS=settings)
    p = subprocess.run([exe, "manifest.json", "labdoo-rtk@labdoo-remote-toolkit"], input=data, capture_output=True, env=env, timeout=120)
    assert p.returncode == 0, p.stderr
    out = p.stdout
    answers = []
    while out:
        (n,) = struct.unpack("=I", out[:4])
        answers.append(json.loads(out[4 : 4 + n]))
        out = out[4 + n :]
    print(answers)
    assert answers[0]["ok"] and answers[0]["version"]
    assert answers[1]["ok"] is False and "missing.sqlite3" in answers[1]["error"]


if __name__ == "__main__":
    main(sys.argv[1])
