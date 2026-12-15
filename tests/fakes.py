"""Pieces of fake backends for the GUI tests."""

from labdoo_rtk.common import jobs as J


class LaptopJobs:
    """The jobs the laptops report, as Backend keeps them."""

    def _jobs(self):
        if not hasattr(self, "jobs"):
            self.jobs = {}
        return self.jobs

    def start_job(self, serial, kind, job_id=None):
        jid = job_id or f"{serial}-{kind}"
        self._jobs().setdefault(serial, {})[jid] = {
            "id": jid,
            "kind": kind,
            "state": J.RUNNING,
            "origin": "server",
            "error": None,
            "detail": None,
        }
        return jid

    def end_job(self, serial, kind):
        for jid, j in list(self._jobs().get(serial, {}).items()):
            if j["kind"] == kind:
                del self.jobs[serial][jid]

    def running_jobs(self, serial):
        return list(self._jobs().get(serial, {}).values())

    def doing(self, serial, kind):
        return any(j["kind"] == kind for j in self.running_jobs(serial))


def connect(window):
    """The laptops the fake backend has online connect to the task list
    (as a client without a run id: no list of jobs to wait for)."""
    for s in window.backend.online():
        window.tasks.event("online", s, {})
