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
    checkpoint      {job, kind, state}              last state of a wipe or
                                                    installation; the task resumes
                                                    from it
    job             {job}                           a job (tests, wipe, install,
                                                    info) started or ended: {id, kind,
                                                    origin, state, error, params,
                                                    checkpoint, resume_of}, see
                                                    common/jobs.py; id = the command's
    jobs            {run, jobs}                     all jobs (running and recently
                                                    ended), right after the welcome
    job_output      {id, text}                      messages of a job started on
                                                    the laptop (server jobs use
                                                    cmd_output)

server -> client
    welcome         {version, protocol, tested,     tested: only read the
                     stress_seconds}                information; stress_seconds:
                                                    length of the stress test

Both sides ignore message types and fields they do not know and use
defaults for missing ones, so different versions keep working together.
    reject          {reason}
    command         {id, action, ...}
        action = "exec"      cmd, timeout
        action = "shred"     shutdown (bool), passes (int), pattern
                             ("random" | "zeros"), zero_pass (bool),
                             secure_erase (bool, SSDs only), disks; or
                             resume (the checkpoint) and resume_of
        action = "shutdown"
        action = "reboot"
        action = "recheck"   run the hardware checks and tests (cmd_done
                             when they end)
        (recheck, shred and install start a job with the command's id; a
        laptop that runs another one answers cmd_done with busy=true)
        action = "pause"     job: pause the wipe or installation (cmd_done
                             when it has ended as "paused")
        action = "cancel"    job: cancel the running or paused wipe or
                             installation
        action = "stop_tests" stop the running tests
        action = "play_sound" chime left, then right (speaker test)
        action = "install_probe" link to the server, free RAM, disks; with
                             media=true also the drives with Labdoo content
        action = "install"   plan (image and/or language package), disk,
                             hostname, fragment (bytes), source ("server":
                             port; "drive": root), shutdown; or resume (the
                             checkpoint) instead of plan, and resume_of
        (a client answers an action it does not know with "unknown action")
"""

import json

PROTOCOL_VERSION = 1

# Stress test length the server sends; a client without a server uses it too.
STRESS_SECONDS = 60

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
