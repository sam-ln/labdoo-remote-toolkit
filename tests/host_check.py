"""Start a built Firefox helper and talk to it like Firefox does.

Usage: python tests/host_check.py <host executable>
"""

import json
import os
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request


def main(exe):
    d = tempfile.mkdtemp()
    settings = os.path.join(d, "native-host.json")
    with open(settings, "w") as f:
        json.dump({"database": os.path.join(d, "missing.sqlite3")}, f)
    msgs = [
        {"cmd": "ping"},
        {"cmd": "list"},
        {"cmd": "photo_start", "re": 1, "target": {"model": "Test"}, "lang": "en"},
        {"cmd": "photo_stop", "re": 2},
    ]
    data = b"".join(struct.pack("=I", len(m)) + m for m in (json.dumps(x).encode() for x in msgs))
    env = dict(os.environ, LABDOO_RTK_HOST_SETTINGS=settings)
    p = subprocess.run(
        [exe, "manifest.json", "labdoo-remote-toolkit@sam-ln"], input=data, capture_output=True, env=env, timeout=120
    )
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
    # photo web server and QR code (segno bundled)
    assert answers[2]["ok"] and answers[2]["re"] == 1, answers[2]
    qr = answers[2]["qr"]
    assert len(qr) == len(answers[2]["urls"]) and all(q.startswith("data:image/svg+xml") for q in qr), qr[:1]
    assert answers[3]["ok"] and answers[3]["re"] == 2

    # Firefox closes: the connection ends, and the helper stops with its web server
    start = json.dumps({"cmd": "photo_start", "re": 1, "target": {"model": "Test"}}).encode()
    p = subprocess.Popen(
        [exe, "manifest.json", "labdoo-remote-toolkit@sam-ln"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    p.stdin.write(struct.pack("=I", len(start)) + start)
    p.stdin.flush()
    (n,) = struct.unpack("=I", p.stdout.read(4))
    url = json.loads(p.stdout.read(n))["urls"][0]
    url = "http://127.0.0.1:" + url.split(":")[2]  # the page itself, locally
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    with urllib.request.urlopen(url, timeout=10) as r:
        assert r.status == 200
    p.stdin.close()
    assert p.wait(timeout=30) == 0, p.stderr.read()
    try:
        urllib.request.urlopen(url, timeout=5)
        raise AssertionError("web server still running after the helper ended")
    except (urllib.error.URLError, ConnectionError):
        pass
    print("helper and web server stopped with the connection")


if __name__ == "__main__":
    main(sys.argv[1])
