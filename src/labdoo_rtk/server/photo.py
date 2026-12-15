"""Photos from a phone: a small web server in the local network.

The Firefox helper starts it when the extension asks ("Take a photo with
my phone"). The phone opens the page through a QR code, takes or picks a
picture and uploads it; the helper hands it to the extension, which puts
it into the image field of the Labdoo form. Pictures stay in memory,
nothing is written to disk. The address holds a random token, so other
devices in the network cannot send pictures without the QR code.

Python's own http.server: no extra dependency to maintain.
"""

import html
import json
import secrets
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from ..common import discovery
from .i18n import _, language

PORT = 8770  # tried first; any free port otherwise
MAX_BYTES = 20 * 1024 * 1024
IDLE_SECONDS = 30 * 60  # stops when nothing happened for this long
IMAGE_TYPES = {
    b"\xff\xd8\xff": "image/jpeg",
    b"\x89PNG\r\n\x1a\n": "image/png",
}


def image_type(data):
    """MIME type of JPEG or PNG data, else None."""
    for magic, mime in IMAGE_TYPES.items():
        if data.startswith(magic):
            return mime
    return None


def qr_data_uri(url):
    """The address as a QR code (SVG data URI)."""
    import segno

    return segno.make(url, error="m").svg_data_uri(scale=5, border=2)


class PhotoServer:
    """on_photo(data, mime, target) is called from a server thread for every
    upload; target is the laptop dict given to start()/set_target()."""

    def __init__(self, on_photo, on_idle=None, port=PORT, idle_seconds=IDLE_SECONDS, addresses=None, check_seconds=10):
        self.on_photo = on_photo
        self.on_idle = on_idle
        self.port = port
        self.idle_seconds = idle_seconds
        self.check_seconds = check_seconds
        self.addresses = addresses
        self.token = secrets.token_urlsafe(9)
        self.target = {}
        self.target_id = 0  # counts changes of the laptop; the phone sends it with a picture
        self.result = None  # what happened to the last picture: {"ok": bool, "error": str, "time": ts}
        self.count = 0
        self.last_activity = time.monotonic()
        self.httpd = None
        self.lock = threading.Lock()
        self._stop = threading.Event()

    # ------------------------------------------------------------ control

    def start(self, target=None):
        if target is not None:
            self.set_target(target)
        handler = type("Handler", (_Handler,), {"photos": self})
        try:
            self.httpd = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        except OSError:
            self.httpd = ThreadingHTTPServer(("0.0.0.0", 0), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        threading.Thread(target=self._watch_idle, daemon=True).start()
        return self.urls()

    def stop(self):
        self._stop.set()
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def running(self):
        return self.httpd is not None

    def set_target(self, target):
        """The laptop in the form; the phone page shows it within seconds.
        state: "ready" (default), "no_form" (no form open in Firefox) or
        "no_slot" (the form has a picture already)."""
        new = {k: str(v or "") for k, v in (target or {}).items() if k in ("model", "serial", "labdoo_id", "state")}
        laptop = {k: v for k, v in new.items() if k != "state"}
        with self.lock:
            if laptop != {k: v for k, v in self.target.items() if k != "state"}:
                # another laptop: pictures for the previous one are refused
                self.target_id += 1
                self.result = None
            self.target = new
        self.touch()

    def set_result(self, ok, error=""):
        with self.lock:
            self.result = {"ok": bool(ok), "error": str(error or ""), "time": time.time()}

    def touch(self):
        self.last_activity = time.monotonic()

    def urls(self):
        """Addresses of the page, the best first (the network with the default route)."""
        addrs = self.addresses if self.addresses is not None else discovery.local_ipv4_addresses()
        return [f"http://{a}:{self.port}/{self.token}/" for a in addrs] or [
            f"http://127.0.0.1:{self.port}/{self.token}/"
        ]

    def info(self):
        with self.lock:
            return {
                "target": dict(self.target),
                "target_id": self.target_id,
                "count": self.count,
                "result": self.result,
            }

    def _watch_idle(self):
        while not self._stop.wait(self.check_seconds):
            if time.monotonic() - self.last_activity > self.idle_seconds:
                self.stop()
                if self.on_idle:
                    self.on_idle()
                return

    # ------------------------------------------------------------ requests

    def receive(self, data, target_id=None):
        """An uploaded picture. Returns (status, answer dict). target_id is
        the laptop the phone showed; a picture for a laptop that is no
        longer in the form is refused."""
        mime = image_type(data)
        if not mime:
            return 415, {"ok": False, "error": _("Only JPEG or PNG pictures")}
        with self.lock:
            state = self.target.get("state") or "ready"
            if state != "ready":
                key = (
                    "No form open on the computer."
                    if state == "no_form"
                    else "The form on the computer has a picture already."
                )
                return 409, {"ok": False, "error": _(key)}
            if target_id is not None and target_id != self.target_id:
                return 409, {
                    "ok": False,
                    "error": _("The laptop on the computer has changed. Check the name above and try again."),
                }
            self.count += 1
            self.result = None
            target = dict(self.target)
        self.touch()
        self.on_photo(data, mime, target)
        return 200, {"ok": True}


class _Handler(BaseHTTPRequestHandler):
    photos = None  # set per server
    server_version = "LabdooRTK"
    sys_version = ""

    def log_message(self, *args):
        pass  # stderr of the helper goes to the Firefox console

    def _query_int(self, name):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        try:
            return int(query[name][0])
        except (KeyError, ValueError):
            return None

    def _path(self):
        """The part after the token, or None for a wrong token."""
        parts = self.path.split("?", 1)[0].strip("/").split("/")
        if not parts or not secrets.compare_digest(parts[0], self.photos.token):
            return None
        return "/".join(parts[1:])

    def _send(self, status, body, ctype):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status, obj):
        self._send(status, json.dumps(obj), "application/json")

    def do_GET(self):
        sub = self._path()
        if sub is None:
            return self._send(404, "Not found", "text/plain")
        if sub == "":
            self.photos.touch()
            info = self.photos.info()
            return self._send(200, page(info["target"], info["target_id"]), "text/html; charset=utf-8")
        if sub == "info":  # polled by an open page; does not keep the server running
            return self._json(200, self.photos.info())
        return self._send(404, "Not found", "text/plain")

    def do_POST(self):
        if self._path() != "upload":
            return self._send(404, "Not found", "text/plain")
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return self._json(400, {"ok": False, "error": _("No picture received")})
        if n > MAX_BYTES:
            return self._json(413, {"ok": False, "error": _("The picture is too large")})
        status, answer = self.photos.receive(self.rfile.read(n), self._query_int("t"))
        return self._json(status, answer)


# ------------------------------------------------------------ the page


def page(target, target_id=0):
    texts = {
        "photo_of": _("Photo of"),
        "unknown": _("the laptop in the form on the computer"),
        "take": _("Take photo"),
        "choose": _("Choose picture"),
        "upload": _("Use this picture"),
        "sending": _("Sending…"),
        "sent": _("Sent. Waiting for the form on the computer…"),
        "placed": _("Done: the picture is in the form. Save the form on the computer."),
        "failed": _("Could not put the picture into the form: {error}"),
        "error": _("Upload failed: {error}"),
        "gone": _("The web server on the computer has stopped."),
        "serial": _("Serial number"),
        "empty": _("Take or choose a picture of the laptop"),
        "changed": _("The laptop on the computer has changed. Check the name above before you use the picture."),
        "no_form_title": _("Waiting for the computer"),
        "no_form": _("Open “Create Dootronic” or the edit page of a dootronic in Firefox on the computer."),
        "no_slot_title": _("The form has a picture already"),
        "no_slot": _("To add another one, remove the picture in the form on the computer."),
    }
    model = target.get("model") or ""
    serial = target.get("serial") or ""
    return PAGE.format(
        lang=language(),
        title=html.escape(_("Laptop photo")),
        photo_of=html.escape(texts["photo_of"]),
        model=html.escape(model or texts["unknown"]),
        serial=html.escape(f"{texts['serial']}: {serial}" if serial else ""),
        take=html.escape(texts["take"]),
        choose=html.escape(texts["choose"]),
        upload=html.escape(texts["upload"]),
        empty=html.escape(texts["empty"]),
        # JSON inside <script>: "<" escaped so no text can end the script
        texts=json.dumps(texts).replace("<", "\\u003c"),
        target=json.dumps(target).replace("<", "\\u003c"),
        target_id=int(target_id),
    )


PAGE = """<!doctype html>
<html lang="{lang}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>{title}</title>
<style>
  :root {{ --accent: #f14e00; --fg: #222; --bg: #fff; --muted: #666; --line: #ccc; --stage: #f4f4f4; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --fg: #eee; --bg: #181818; --muted: #aaa; --line: #555; --stage: #222; }} }}
  * {{ box-sizing: border-box; }}
  html, body {{ height: 100%; }}
  body {{ margin: 0; font: 16px/1.4 system-ui, sans-serif; color: var(--fg); background: var(--bg); }}
  /* the whole screen: laptop and buttons on top, the picture in the middle, "Use this picture" at the bottom */
  main {{ display: flex; flex-direction: column; gap: 10px; height: 100vh; height: 100dvh; max-width: 720px; margin: 0 auto;
    padding: max(12px, env(safe-area-inset-top)) max(16px, env(safe-area-inset-right))
             max(12px, env(safe-area-inset-bottom)) max(16px, env(safe-area-inset-left)); }}
  .top {{ display: flex; align-items: baseline; justify-content: space-between; gap: 8px; }}
  header {{ font-weight: 600; color: var(--accent); font-size: 14px; }}
  .muted {{ color: var(--muted); font-size: 14px; }}
  h1 {{ font-size: 20px; line-height: 1.25; margin: 0; overflow-wrap: anywhere; border-radius: 4px; }}
  .buttons {{ display: flex; gap: 10px; }}
  .buttons label, button {{ flex: 1; display: flex; align-items: center; justify-content: center; min-height: 64px; padding: 12px 8px;
    border-radius: 12px; font: inherit; font-size: clamp(16px, 4.8vw, 20px); font-weight: 600; white-space: nowrap;
    border: 2px solid var(--accent); background: var(--bg); color: var(--accent); cursor: pointer; }}
  button {{ flex: none; width: 100%; background: var(--accent); color: #fff; }}
  button:disabled {{ opacity: .4; }}
  input[type=file] {{ display: none; }}
  #stage {{ flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center; overflow: hidden;
    border-radius: 12px; background: var(--stage); border: 2px dashed var(--line); cursor: pointer; }}
  #stage.has {{ border-style: solid; border-color: transparent; }}
  #preview {{ display: none; width: 100%; height: 100%; object-fit: contain; }}
  #stage.has #preview {{ display: block; }}
  #stage.has #placeholder {{ display: none; }}
  #wait {{ display: none; flex-direction: column; align-items: center; gap: 12px; padding: 20px; text-align: center; }}
  #wait svg {{ width: min(50vw, 200px); height: auto; color: var(--muted); }}
  #wait strong {{ font-size: 20px; }}
  #wait span {{ color: var(--muted); }}
  body.waiting #stage {{ border-style: solid; border-color: var(--line); cursor: default; pointer-events: none; }}
  body.waiting #stage > :not(#wait) {{ display: none !important; }}
  body.waiting #wait {{ display: flex; }}
  body.no-form .laptop {{ visibility: hidden; }}
  body.no-form #serial {{ display: none; }}
  .buttons label.off {{ opacity: .4; pointer-events: none; }}
  #placeholder {{ display: flex; flex-direction: column; align-items: center; gap: 12px; padding: 16px; color: var(--muted); text-align: center; }}
  #placeholder svg {{ width: min(60vw, 240px); height: auto; }}
  #status {{ min-height: 1.4em; font-size: 15px; }}
  #status:empty {{ display: none; }}
  h1.changed {{ animation: changed 1.5s; }}
  @keyframes changed {{ from {{ background: var(--accent); color: #fff; }} to {{ background: transparent; }} }}
  .ok {{ color: #2e7d32; }} .bad {{ color: #c62828; }}
  @media (prefers-color-scheme: dark) {{ .ok {{ color: #66bb6a; }} .bad {{ color: #ef5350; }} }}
</style>
</head>
<body>
<main>
  <div>
    <div class="top"><span class="muted laptop">{photo_of}</span><header>Labdoo RTK</header></div>
    <h1 id="model" class="laptop">{model}</h1>
    <div class="muted laptop" id="serial">{serial}</div>
  </div>
  <div class="buttons">
    <label id="take">{take}<input id="camera" type="file" accept="image/*" capture="environment"></label>
    <label id="choose">{choose}<input id="file" type="file" accept="image/*"></label>
  </div>
  <label id="stage" for="camera">
    <span id="placeholder">
      <svg viewBox="0 0 240 160" fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
        <rect x="44" y="14" width="152" height="100" rx="8"/>
        <path d="M20 128h200l-12 18H32z"/>
        <!-- camera centred in the screen (44..196 x 14..114, centre 120/64) -->
        <path d="M95 50h10l6-8h18l6 8h10a5 5 0 0 1 5 5v26a5 5 0 0 1-5 5h-50a5 5 0 0 1-5-5V55a5 5 0 0 1 5-5z"/>
        <circle cx="120" cy="68" r="10"/>
      </svg>
      <span>{empty}</span>
    </span>
    <img id="preview" alt="">
    <span id="wait">
      <svg viewBox="0 0 240 160" fill="none" stroke="currentColor" stroke-width="4" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
        <rect x="44" y="14" width="152" height="100" rx="8"/>
        <path d="M20 128h200l-12 18H32z"/>
        <circle cx="96" cy="64" r="5" fill="currentColor"/><circle cx="120" cy="64" r="5" fill="currentColor"/><circle cx="144" cy="64" r="5" fill="currentColor"/>
      </svg>
      <strong id="wait-title"></strong>
      <span id="wait-text"></span>
    </span>
  </label>
  <div id="status"></div>
  <button id="upload" type="button" disabled>{upload}</button>
</main>
<script>
const T = {texts};
const MAX_SIDE = 1600;
const $ = (id) => document.getElementById(id);
let blob = null, waiting = false, shownResult = null, failures = 0, targetId = {target_id}, ready = true;

function status(text, cls) {{ $("status").textContent = text; $("status").className = cls || ""; }}

// smaller JPEG for the upload: the phone's original can be 10 MB
async function shrink(file) {{
  const url = URL.createObjectURL(file);
  try {{
    const img = await new Promise((ok, fail) => {{ const i = new Image(); i.onload = () => ok(i); i.onerror = fail; i.src = url; }});
    const f = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const c = document.createElement("canvas");
    c.width = Math.round(img.naturalWidth * f);
    c.height = Math.round(img.naturalHeight * f);
    c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
    return await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.85));
  }} finally {{ URL.revokeObjectURL(url); }}
}}

async function picked(input) {{
  const file = input.files && input.files[0];
  input.value = "";
  if (!file) return;
  status("");
  try {{ blob = await shrink(file); }} catch (e) {{ blob = null; }}
  if (!blob) {{ status(T.error.replace("{{error}}", "?"), "bad"); return; }}
  const old = $("preview").src;
  $("preview").src = URL.createObjectURL(blob);
  if (old) URL.revokeObjectURL(old);
  $("stage").classList.add("has");
  $("upload").disabled = !ready;
}}

function clearPicture() {{
  blob = null;
  if ($("preview").src) URL.revokeObjectURL($("preview").src);
  $("preview").removeAttribute("src");
  $("stage").classList.remove("has");
  $("upload").disabled = true;
}}

// The laptop and the state of the form on the computer. Without a form
// (or with a picture in it already) the page waits instead.
function show(t) {{
  const state = t.state || "ready";
  ready = state === "ready";
  document.body.classList.toggle("waiting", !ready);
  for (const id of ["take", "choose"]) $(id).classList.toggle("off", !ready);
  for (const id of ["camera", "file"]) $(id).disabled = !ready;
  // without a form there is no laptop to name; the panel says what to do
  document.body.classList.toggle("no-form", state === "no_form");
  if (state !== "no_form") {{
    $("model").textContent = t.model || T.unknown;
    $("serial").textContent = t.serial ? T.serial + ": " + t.serial : "";
  }}
  if (!ready) {{
    $("wait-title").textContent = state === "no_form" ? T.no_form_title : T.no_slot_title;
    $("wait-text").textContent = state === "no_form" ? T.no_form : T.no_slot;
  }}
  if (!waiting) $("upload").disabled = !(ready && blob);
}}

async function upload() {{
  if (!blob) return;
  $("upload").disabled = true;
  status(T.sending);
  try {{
    const r = await fetch("upload?t=" + targetId, {{ method: "POST", headers: {{ "Content-Type": "image/jpeg" }}, body: blob }});
    const a = await r.json().catch(() => ({{}}));
    if (!r.ok || !a.ok) throw new Error(a.error || r.status);
    status(T.sent);
    waiting = true;
  }} catch (e) {{
    status(T.error.replace("{{error}}", e.message || e), "bad");
    $("upload").disabled = !ready;
  }}
}}

async function poll() {{
  try {{
    const r = await fetch("info", {{ cache: "no-store" }});
    const a = await r.json();
    const t = a.target || {{}};
    if (a.target_id !== undefined && a.target_id !== targetId) {{
      // another laptop in the form on the computer
      targetId = a.target_id;
      $("model").classList.remove("changed");
      void $("model").offsetWidth;
      $("model").classList.add("changed");
      if (blob && !waiting && (t.state || "ready") === "ready") status(T.changed, "bad");
    }}
    failures = 0;
    const res = a.result;
    if (waiting && res && res.time !== shownResult) {{
      shownResult = res.time;
      waiting = false;
      if (res.ok) {{ status(T.placed, "ok"); clearPicture(); }}
      else status(T.failed.replace("{{error}}", res.error), "bad");
    }}
    show(t);
  }} catch (e) {{
    if (++failures >= 3) {{
      status(T.gone, "bad");
      $("upload").disabled = true;
      return;
    }}
  }}
  setTimeout(poll, 2000);
}}

$("camera").onchange = (e) => picked(e.target);
$("file").onchange = (e) => picked(e.target);
$("upload").onclick = upload;
show({target});
poll();
</script>
</body>
</html>
"""
