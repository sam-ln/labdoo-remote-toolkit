"""The laptop's jobs: tests, wipe, installation (see common/jobs.py).

Jobs.start() reserves the slot (a wipe and an installation never run
together, tests only once) and reports the start; Jobs.end() frees the slot
first and then reports the end, so the server can send the next task at
once. Finished jobs are kept for a while: after a lost connection the server
learns how they ended.
"""

import threading
import time

from ..common import jobs as J

KEEP_FINISHED = 50


class Busy(Exception):
    """Another job holds the slot."""

    def __init__(self, text, job=None):
        super().__init__(text)
        self.job = job


class Jobs:
    def __init__(self, report=None):
        self.report = report or (lambda job: None)  # called with a copy of the job
        self.lock = threading.Lock()
        self.running = {}  # id -> job
        self.finished = []  # oldest first
        self._n = 0

    def new_id(self, prefix):
        with self.lock:
            self._n += 1
            return f"{prefix}:{self._n}"

    def start(self, job_id, kind, origin="server", detail=None, params=None, resume_of=None):
        """Reserve the slot; raises Busy when another job holds it.
        params: the command's settings (a job started on the laptop
        becomes a task with them); resume_of: the paused job it goes on
        from."""
        if kind not in J.ALL_KINDS:
            raise ValueError(f"unknown job {kind}")
        with self.lock:
            blocking = self._blocking(kind)
            if blocking is not None:
                raise Busy(_busy_text(blocking), dict(blocking))
            job = {
                "id": str(job_id),
                "kind": kind,
                "origin": origin,
                "state": J.RUNNING,
                "error": None,
                "detail": detail,
                "started": time.time(),
                "finished": None,
                "params": params,
                "checkpoint": None,
                "resume_of": resume_of,
            }
            self.running[job["id"]] = job
            copy = dict(job)
        self.report(copy)
        return copy

    def _blocking(self, kind):
        for job in self.running.values():
            if kind in J.EXCLUSIVE and job["kind"] in J.EXCLUSIVE:
                return job
            if kind in (J.TESTS, J.INFO) and job["kind"] in (J.TESTS, J.INFO):
                return job
        return None

    def checkpoint(self, job_id, state):
        """The job's last state to go on from (wipe, installation)."""
        with self.lock:
            job = self.running.get(str(job_id))
            if job is not None:
                job["checkpoint"] = state

    def paused(self):
        """The last paused job that has not been resumed or cancelled, or None."""
        with self.lock:
            gone = {j.get("resume_of") for j in list(self.running.values()) + self.finished}
            for job in reversed(self.finished):
                if job["state"] == J.PAUSED and job["id"] not in gone:
                    return dict(job)
        return None

    def cancel_paused(self, job_id):
        """A paused job will not go on: it becomes cancelled (reported)."""
        with self.lock:
            job = next((j for j in self.finished if j["id"] == str(job_id) and j["state"] == J.PAUSED), None)
            if job is None:
                return None
            job["state"] = J.CANCELLED
            copy = dict(job)
        self.report(copy)
        return copy

    def end(self, job_id, state, error=None, detail=None):
        """Free the slot, then report how the job ended."""
        if state not in J.ENDED:
            raise ValueError(f"not an end state: {state}")
        with self.lock:
            job = self.running.pop(str(job_id), None)
            if job is None:
                return None
            job.update(state=state, error=error, finished=time.time())
            if detail is not None:
                job["detail"] = detail
            self.finished.append(job)
            del self.finished[:-KEEP_FINISHED]
            copy = dict(job)
        self.report(copy)
        return copy

    def get(self, job_id):
        with self.lock:
            job = self.running.get(str(job_id))
            return dict(job) if job else None

    def of_kind(self, kind):
        """The running job of this kind, or None."""
        with self.lock:
            return next((dict(j) for j in self.running.values() if j["kind"] == kind), None)

    def kinds(self):
        """Kinds of the running jobs, in start order."""
        with self.lock:
            return [j["kind"] for j in sorted(self.running.values(), key=lambda j: j["started"])]

    def snapshot(self):
        """All jobs for the server after (re)connecting."""
        with self.lock:
            return [dict(j) for j in self.finished] + [dict(j) for j in self.running.values()]


BUSY_TEXT = {
    J.WIPE: "a wipe is already running",
    J.INSTALL: "an installation is already running",
    J.TESTS: "the tests are already running",
    J.INFO: "the information is being read",
}


def _busy_text(job):
    return BUSY_TEXT.get(job["kind"], f"{job['kind']} is already running")
