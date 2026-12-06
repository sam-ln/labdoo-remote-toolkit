"""Local control socket of the client service.

The console in the log window (``labdoo-rtk-client --console``) connects
here to run commands on this laptop, also without a server. One JSON request
per connection, answered with JSON lines:

    {"op": "status"}                          -> {"type": "result", ...}
    {"op": "drives"}                          -> {"type": "result", "disks": [...], "refused": ...}
    {"op": "connect", "host": h, "port": p}   -> {"type": "result", ...}
    {"op": "disconnect"} / {"op": "reconnect"} -> {"type": "result", "text": ...}
    {"op": "media"}                           -> {"type": "result", "media": [...]} (install.scan_media)
    {"op": "scan_paths", "image": p, "package": p} -> {"type": "result", "media": root, "plan": {...}}
    {"op": "run", "action": a, "params": {}}  -> {"type": "cmd_output", ...}* {"type": "cmd_done", ...}

The socket is open to all local users: whoever sits at the laptop can do
all of this with the live system's root access anyway.
"""

import asyncio
import json
import logging
import os

log = logging.getLogger(__name__)

SOCKETS = ("/run/labdoo-rtk-client.sock", "/tmp/labdoo-rtk-client.sock")
# what the console may run (the server can do more, e.g. exec and install)
LOCAL_ACTIONS = {"recheck", "stop_tests", "shred", "install", "pause", "cancel", "resume", "shutdown", "reboot"}


async def serve(client, paths=None):
    """Listen on the first usable path. Returns (server, path) or (None, None)."""
    for path in paths or SOCKETS:
        try:
            if os.path.exists(path) or os.path.islink(path):
                os.unlink(path)
            srv = await asyncio.start_unix_server(lambda r, w: _connection(client, r, w), path=path)
            os.chmod(path, 0o666)  # the console runs as the desktop user
            log.debug("control socket %s", path)
            return srv, path
        except OSError as exc:
            log.debug("no control socket at %s: %s", path, exc)
    log.warning("no control socket: the console in the log window cannot send commands")
    return None, None


async def _connection(client, reader, writer):
    try:
        line = await reader.readline()
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise ValueError("not an object")
        except ValueError as exc:
            await _write(writer, {"type": "result", "error": f"bad request: {exc}"})
            return
        op = req.get("op")
        if op == "status":
            await _write(writer, dict(client.status(), type="result"))
        elif op == "drives":
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, client.drives)
            await _write(writer, dict(result, type="result"))
        elif op == "media":
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, client.media)
            await _write(writer, dict(result, type="result"))
        elif op == "scan_paths":
            loop = asyncio.get_running_loop()
            try:
                result = await loop.run_in_executor(None, client.scan_paths, req.get("image"), req.get("package"))
                await _write(writer, dict(result, type="result"))
            except ValueError as exc:
                await _write(writer, {"type": "result", "error": str(exc)})
        elif op == "connect":
            try:
                text = client.connect_to(req.get("host"), req.get("port"))
                await _write(writer, {"type": "result", "text": text})
            except ValueError as exc:
                await _write(writer, {"type": "result", "error": str(exc)})
        elif op in ("disconnect", "reconnect"):
            try:
                await _write(writer, {"type": "result", "text": getattr(client, op)()})
            except ValueError as exc:
                await _write(writer, {"type": "result", "error": str(exc)})
        elif op == "run":
            await _run(client, req, writer)
        else:
            await _write(writer, {"type": "result", "error": f"unknown request {op!r}"})
    except (ConnectionError, OSError):
        pass  # the console went away; a started command keeps running
    except Exception:
        log.exception("control request failed")
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def _run(client, req, writer):
    action = req.get("action")
    if action not in LOCAL_ACTIONS:
        await _write(writer, {"type": "cmd_done", "rc": None, "error": f"unknown command {action!r}"})
        return
    params = req.get("params") if isinstance(req.get("params"), dict) else {}
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    client.run_local(action, params, lambda ev: loop.call_soon_threadsafe(queue.put_nowait, ev))
    while True:
        ev = await queue.get()
        await _write(writer, ev)
        if ev.get("type") == "cmd_done":
            return


async def _write(writer, obj):
    writer.write(json.dumps(obj, default=str).encode() + b"\n")
    await writer.drain()
