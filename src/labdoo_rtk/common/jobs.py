"""Jobs: the work a laptop does, shared by client and server.

A job is one run of the tests, a wipe or an installation on a laptop. The
client keeps its jobs (client/jobs.py) and reports each start and end with
a `job` message; after (re)connecting it sends all of them (`jobs`). The
server's task list (server/tasks.py) follows these reports: a task started
by the server has the id of the command that started the job, a job started
on the laptop (console) becomes a task when the server hears of it.

Job ids: the id of the server's command, "local:N" from the console,
"auto:N" for the checks after start. Only wipes and installations are
tasks; the tests and the information read are jobs that run next to them.

A wipe or installation can be paused or cancelled (`pause` / `cancel` with
the job id). A paused job has ended on the laptop; its last checkpoint (the
wipe's or the installation's state) goes along, and a new job with
`resume` (that state) and `resume_of` (the paused job's id) goes on from
there.
"""

TESTS = "tests"
WIPE = "wipe"
INSTALL = "install"
INFO = "info"
KINDS = (WIPE, INSTALL)  # kinds that are tasks
ALL_KINDS = (TESTS, WIPE, INSTALL, INFO)

# the command that starts a job of this kind, and back
ACTION = {TESTS: "recheck", WIPE: "shred", INSTALL: "install"}
KIND_OF_ACTION = {v: k for k, v in ACTION.items()}

# wipe and installation write to the drives: never two of them at once.
# Tests (and the information read) may run next to them.
EXCLUSIVE = (WIPE, INSTALL)

RUNNING = "running"
DONE = "done"
FAILED = "failed"
STOPPED = "stopped"  # tests stopped
PAUSED = "paused"  # wipe or installation, can go on from its checkpoint
CANCELLED = "cancelled"
ENDED = (DONE, FAILED, STOPPED, PAUSED, CANCELLED)

ORIGINS = ("server", "laptop", "auto")


def valid(job):
    """A job dict from the other side, cleaned; None if unusable."""
    if not isinstance(job, dict):
        return None
    jid, kind, state = job.get("id"), job.get("kind"), job.get("state")
    if not isinstance(jid, str) or not jid or kind not in ALL_KINDS or state not in (RUNNING,) + ENDED:
        return None
    origin = job.get("origin") if job.get("origin") in ORIGINS else "laptop"

    def text(key):
        return job.get(key) if isinstance(job.get(key), str) else None

    def obj(key):
        return job.get(key) if isinstance(job.get(key), dict) else None

    return {
        "id": jid,
        "kind": kind,
        "state": state,
        "origin": origin,
        "error": text("error"),
        "detail": text("detail"),
        "params": obj("params"),
        "checkpoint": obj("checkpoint"),
        "resume_of": text("resume_of"),
    }
