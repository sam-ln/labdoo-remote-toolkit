"""Wait until Mozilla has signed a version of the extension and download it.

Used by the Sign step in build.yml when web-ext gives up (approval timeout,
network error, or the version was already uploaded by an earlier attempt).

    python ci/amo_fetch.py VERSION OUT.xpi DEADLINE

DEADLINE is a Unix time; the script waits until then (a DEADLINE in the past
checks once). The API key and secret come from AMO_JWT_ISSUER / AMO_JWT_SECRET.
Exit codes: 0 signed file saved, 1 rejected or not on AMO, 2 still waiting for
Mozilla's approval (or AMO not reachable) at the deadline.
"""

import base64
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

ADDON = "labdoo-remote-toolkit@sam-ln"
API = "https://addons.mozilla.org/api/v5/addons/addon/"


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def token():
    now = int(time.time())
    head = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    body = _b64(json.dumps({"iss": os.environ["AMO_JWT_ISSUER"], "jti": uuid.uuid4().hex,
                            "iat": now, "exp": now + 60}).encode())
    sig = hmac.new(os.environ["AMO_JWT_SECRET"].encode(), f"{head}.{body}".encode(),
                   hashlib.sha256).digest()
    return f"{head}.{body}.{_b64(sig)}"


def get(url):
    req = urllib.request.Request(url, headers={"Authorization": "JWT " + token()})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read()


def main():
    version, out, deadline = sys.argv[1], sys.argv[2], float(sys.argv[3])
    url = f"{API}{ADDON}/versions/{version if '.' in version else 'v' + version}/"
    started = time.time()
    waiting = False  # AMO knows the version and has not decided yet
    while True:
        try:
            info = json.loads(get(url))
            file = info.get("file") or {}
            status = file.get("status")
            print(f"version {version}: file status {status}", flush=True)
            waiting = True
            if status == "public" and file.get("url"):
                data = get(file["url"])
                algo, _, digest = (file.get("hash") or "").partition(":")
                if digest and hashlib.new(algo, data).hexdigest() != digest:
                    print("downloaded file does not match its hash")
                else:
                    with open(out, "wb") as f:
                        f.write(data)
                    print(f"signed file saved: {out} ({len(data)} bytes)")
                    return 0
            elif status == "disabled":
                print("Mozilla rejected or disabled this version")
                return 1
        except urllib.error.HTTPError as e:
            print(f"AMO answered {e.code} {e.reason}", flush=True)
            # 404: the version was never uploaded; nothing to wait for
            if e.code == 404 and (time.time() - started > 900 or time.time() + 60 > deadline):
                print("this version is not on AMO")
                return 1
        except (OSError, ValueError) as e:
            print(f"AMO not reachable: {e}", flush=True)
        if time.time() + 60 > deadline:
            print("still waiting for Mozilla's approval" if waiting else "AMO did not answer")
            return 2  # maybe later: checked again by extension-sign.yml
        time.sleep(60)


if __name__ == "__main__":
    sys.exit(main())
