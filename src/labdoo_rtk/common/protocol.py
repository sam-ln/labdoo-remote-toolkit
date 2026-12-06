"""Message format shared by client and server.

All messages are JSON objects sent over a WebSocket. Every message has a
"type" field.

client -> server
    hello           {serial, hostname, version, token, run}  run: random id of
                                                    this start of the client
    stage           {stage, detail, progress, eta}  progress of the checks;
                                                    progress 0..1 and eta (seconds
                                                    left, or null) while shredding
                                                    and installing; install: {step,
                                                    item, fragment, fragments, ...}
    report          {data}                          full or partial hardware report
    cmd_output      {id, text}                      streamed command output
    cmd_done        {id, rc, error, result}         command finished (result: data
                                                    of install_probe)
    install_state   {state}                         checkpoint of the installation;
                                                    the server keeps it for "Resume"
    job             {job}                           a job (tests, wipe, install,
                                                    info) started or ended: {id, kind,
                                                    origin, state, error}, see
                                                    common/jobs.py; id = the command's
    jobs            {run, jobs}                     all jobs (running and recently
                                                    ended), right after the welcome
    job_output      {id, text}                      messages of a job started on
                                                    the laptop (server jobs use
                                                    cmd_output)

server -> client
    welcome         {version, protocol, tested, tasks}  tested: only read the
                                                    information; tasks: the server
                                                    sends the tests as a task

Both sides ignore message types and fields they do not know and use
defaults for missing ones, so different versions keep working together.
    reject          {reason}
    command         {id, action, ...}
        action = "exec"      cmd, timeout
        action = "shred"     shutdown (bool), passes (int), pattern
                             ("random" | "zeros"), zero_pass (bool),
                             secure_erase (bool, SSDs only)
        action = "shutdown"
        action = "reboot"
        action = "recheck"   run the hardware checks and tests (cmd_done
                             when they end)
        (recheck, shred and install start a job with the command's id; a
        laptop that runs another one answers cmd_done with busy=true)
        action = "stop_shred" stop a running shred
        action = "play_sound" chime left, then right (speaker test)
        action = "install_probe" link to the server, free RAM, disks; with
                             media=true also the drives with Labdoo content
        action = "install"   plan (image and/or language package), disk,
                             hostname, fragment (bytes), source ("server":
                             port; "drive": root), shutdown; or resume (the
                             stored state) instead of plan
        action = "stop_install" stop the installation (it can be resumed)
        (a client answers an action it does not know with "unknown action")
"""

import json

PROTOCOL_VERSION = 1

# Default TCP port of the WebSocket server.
DEFAULT_PORT = 47810
# UDP port the server sends discovery beacons to (broadcast).
BEACON_PORT = 47811
# mDNS / DNS-SD service type.
SERVICE_TYPE = "_labdoo-rtk._tcp.local."
BEACON_MAGIC = "LABDOO-RTK"

STAGES = [
    "connected",
    "collecting",
    "stress_test",
    "done",
    "shredding",
    "shred_done",
    "installing",
    "install_done",
    "shutting_down",
]


def encode(msg_type, **fields):
    fields["type"] = msg_type
    return json.dumps(fields, default=str)


def decode(raw):
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    msg = json.loads(raw)
    if not isinstance(msg, dict) or "type" not in msg:
        raise ValueError("invalid message")
    return msg
