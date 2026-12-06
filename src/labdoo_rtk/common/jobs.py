"""Jobs: the work a laptop does, shared by client and server.

A job is one run of the tests, a wipe or an installation on a laptop. The
client keeps its jobs (client/jobs.py) and reports each start and end with
a `job` message; after (re)connecting it sends all of them (`jobs`). The
server's task list (server/tasks.py) follows these reports: a task started
by the server has the id of the command that started the job, a job started
on the laptop (console) becomes a task when the server hears of it.

Job ids: the id of the server's command, "local:N" from the console,
"auto:N" for the information read after start. "info" jobs (reading the
hardware information without tests) are no tasks.
"""

TESTS = "tests"
WIPE = "wipe"
INSTALL = "install"
INFO = "info"
KINDS = (TESTS, WIPE, INSTALL)  # kinds that are tasks
ALL_KINDS = KINDS + (INFO,)

# the command that starts a job of this kind, and back
ACTION = {TESTS: "recheck", WIPE: "shred", INSTALL: "install"}
KIND_OF_ACTION = {v: k for k, v in ACTION.items()}
STOP_ACTION = {TESTS: "stop_tests", WIPE: "stop_shred", INSTALL: "stop_install"}

# wipe and installation write to the drives: never two of them at once.
# Tests (and the information read) may run next to them.
EXCLUSIVE = (WIPE, INSTALL)

RUNNING = "running"
DONE = "done"
FAILED = "failed"
STOPPED = "stopped"
ENDED = (DONE, FAILED, STOPPED)

ORIGINS = ("server", "laptop", "auto")


def valid(job):
    """A job dict from the other side, cleaned; None if unusable."""
    if not isinstance(job, dict):
        return None
    jid, kind, state = job.get("id"), job.get("kind"), job.get("state")
    if not isinstance(jid, str) or not jid or kind not in ALL_KINDS or state not in (RUNNING,) + ENDED:
        return None
    origin = job.get("origin") if job.get("origin") in ORIGINS else "laptop"
    error = job.get("error") if isinstance(job.get("error"), str) else None
    detail = job.get("detail") if isinstance(job.get("detail"), str) else None
    return {"id": jid, "kind": kind, "state": state, "origin": origin, "error": error, "detail": detail}
