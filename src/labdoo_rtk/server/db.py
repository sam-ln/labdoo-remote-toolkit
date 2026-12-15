"""SQLite storage for devices and command history."""

import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
    serial       TEXT PRIMARY KEY,
    hostname     TEXT,
    ip           TEXT,
    first_seen   REAL,
    last_seen    REAL,
    stage        TEXT,
    stage_detail TEXT,
    lost_during  TEXT,
    report       TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS commands (
    id       TEXT PRIMARY KEY,
    serial   TEXT NOT NULL,
    ts       REAL NOT NULL,
    action   TEXT NOT NULL,
    params   TEXT,
    status   TEXT NOT NULL,
    rc       INTEGER,
    error    TEXT,
    output   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS commands_serial ON commands(serial, ts);
CREATE TABLE IF NOT EXISTS markers (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    name     TEXT NOT NULL,
    color    TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS tasks (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    serial   TEXT NOT NULL,
    seq      REAL NOT NULL,
    kind     TEXT NOT NULL,
    params   TEXT NOT NULL DEFAULT '{}',
    state    TEXT NOT NULL,
    origin   TEXT NOT NULL DEFAULT 'server',
    created  REAL NOT NULL,
    started  REAL,
    finished REAL,
    job      TEXT,
    run      TEXT,
    error    TEXT,
    reviewed INTEGER NOT NULL DEFAULT 0,
    tries    INTEGER NOT NULL DEFAULT 0,
    checkpoint TEXT,
    request  TEXT,
    log      TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS tasks_serial ON tasks(serial, seq);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

# Added later; older databases get them on start.
# labdoo_model: model of a laptop imported from labdoo.org (no report yet)
# notes: the user's personal notes, only stored here (never sent anywhere)
# manual: results of checks done by hand, JSON ({"speakers": {"result": "ok", "time": ...}})
# markers: the user's own markers on this laptop, JSON list of marker ids (only local)
# installed: what the installer put on the laptop, JSON ({"os", "image", "content": [...], "finished_at"})
# install_state: checkpoint of the running or interrupted installation, JSON (kept here to resume)
# tasks_shutdown: 1 = shut the laptop down when all its tasks are done
# tasks_go: 1 = "Run tasks" was clicked (setting "Start tasks immediately" off)
# jobs_seen: JSON {"run", "n"}: the laptop's own jobs up to number n of that run are listed already
EXTRA_COLUMNS = (
    "labdoo_id TEXT",
    "labdoo_status TEXT",
    "labdoo_model TEXT",
    "notes TEXT",
    "manual TEXT",
    "markers TEXT",
    "installed TEXT",
    "install_state TEXT",
    "tasks_shutdown INTEGER",
    "tasks_go INTEGER",
    "jobs_seen TEXT",
)
# tasks (server/tasks.py): seq = order in the list, job = id of the laptop's
# job (the command id, or "local:N" from the console), run = the client run,
# checkpoint = the job's last state to resume from (JSON), request = "pause"
# or "cancel" sent and not done yet
TASK_FIELDS = (
    "state",
    "started",
    "finished",
    "job",
    "run",
    "error",
    "reviewed",
    "tries",
    "params",
    "seq",
    "checkpoint",
    "request",
)


def merge(dst, src):
    """Shallow merge of report sections."""
    out = dict(dst)
    out.update(src)
    return out


class Database:
    def __init__(self, path):
        d = os.path.dirname(path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        with self.lock:
            # WAL lets other programs read the database while the server writes
            try:
                self.conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
            task_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(tasks)")}
            if task_cols and "checkpoint" not in task_cols:
                self.conn.execute("DROP TABLE tasks")  # a test build's list, before the task list was released
            self.conn.executescript(SCHEMA)
            have = {r["name"] for r in self.conn.execute("PRAGMA table_info(devices)")}
            for col in EXTRA_COLUMNS:
                if col.split()[0] not in have:
                    self.conn.execute(f"ALTER TABLE devices ADD COLUMN {col}")
            self.conn.commit()

    def _row(self, row):
        if row is None:
            return None
        d = dict(row)
        try:
            d["report"] = json.loads(d["report"] or "{}")
        except ValueError:
            d["report"] = {}
        try:
            d["manual"] = json.loads(d.get("manual") or "{}")
        except ValueError:
            d["manual"] = {}
        for key in ("installed", "install_state"):
            try:
                v = json.loads(d.get(key) or "null")
                d[key] = v if isinstance(v, dict) else None
            except ValueError:
                d[key] = None
        try:
            ids = json.loads(d.get("markers") or "[]")
            d["markers"] = [i for i in ids if isinstance(i, int)] if isinstance(ids, list) else []
        except ValueError:
            d["markers"] = []
        return d

    # devices

    def touch(self, serial, hostname=None, ip=None):
        now = time.time()
        with self.lock:
            self.conn.execute(
                """INSERT INTO devices(serial, hostname, ip, first_seen, last_seen)
                   VALUES(?,?,?,?,?)
                   ON CONFLICT(serial) DO UPDATE SET
                     hostname=COALESCE(excluded.hostname, hostname),
                     ip=COALESCE(excluded.ip, ip),
                     last_seen=excluded.last_seen,
                     lost_during=NULL""",
                (serial, hostname, ip, now, now),
            )
            self.conn.commit()

    def set_stage(self, serial, stage, detail):
        with self.lock:
            self.conn.execute(
                "UPDATE devices SET stage=?, stage_detail=?, last_seen=? WHERE serial=?",
                (stage, detail, time.time(), serial),
            )
            self.conn.commit()

    def mark_lost(self, serial, stage):
        with self.lock:
            self.conn.execute("UPDATE devices SET lost_during=? WHERE serial=?", (stage, serial))
            self.conn.commit()

    def update_report(self, serial, part, replace=False):
        with self.lock:
            row = self.conn.execute("SELECT report FROM devices WHERE serial=?", (serial,)).fetchone()
            if row is None:  # deleted while connected
                now = time.time()
                self.conn.execute(
                    "INSERT INTO devices(serial, first_seen, last_seen) VALUES(?,?,?)", (serial, now, now)
                )
            current = json.loads(row["report"]) if row and row["report"] else {}
            new = dict(part) if replace else merge(current, part)
            # server-side records survive a full resend from the client
            if replace:
                # (and test results from an earlier boot when this one skipped the tests)
                for key in ("shred", "incidents", "checks_done", "drive_selftest", "wifi", "bluetooth", "stress"):
                    if key in current and key not in new:
                        new[key] = current[key]
            self.conn.execute(
                "UPDATE devices SET report=?, last_seen=? WHERE serial=?",
                (json.dumps(new, default=str), time.time(), serial),
            )
            self.conn.commit()
        return new

    def set_labdoo(self, serial, labdoo_id=None, status=None, clear=False):
        """Store the Labdoo ID and/or status; clear removes both."""
        with self.lock:
            if clear:
                self.conn.execute("UPDATE devices SET labdoo_id=NULL, labdoo_status=NULL WHERE serial=?", (serial,))
            else:
                self.conn.execute(
                    "UPDATE devices SET labdoo_id=COALESCE(?, labdoo_id), labdoo_status=COALESCE(?, labdoo_status) WHERE serial=?",
                    (labdoo_id, status, serial),
                )
            self.conn.commit()

    def set_manual(self, serial, key, value):
        """Store (or with value None remove) the result of a check done by hand."""
        with self.lock:
            row = self.conn.execute("SELECT manual FROM devices WHERE serial=?", (serial,)).fetchone()
            if row is None:
                return
            try:
                manual = json.loads(row["manual"] or "{}")
            except ValueError:
                manual = {}
            if value is None:
                manual.pop(key, None)
            else:
                manual[key] = value
            self.conn.execute(
                "UPDATE devices SET manual=? WHERE serial=?", (json.dumps(manual) if manual else None, serial)
            )
            self.conn.commit()

    def set_install_state(self, serial, state):
        with self.lock:
            self.conn.execute(
                "UPDATE devices SET install_state=? WHERE serial=?", (json.dumps(state) if state else None, serial)
            )
            self.conn.commit()

    def set_installed(self, serial, installed):
        with self.lock:
            self.conn.execute(
                "UPDATE devices SET installed=? WHERE serial=?", (json.dumps(installed) if installed else None, serial)
            )
            self.conn.commit()

    def set_notes(self, serial, text):
        with self.lock:
            self.conn.execute("UPDATE devices SET notes=? WHERE serial=?", (text or None, serial))
            self.conn.commit()

    def import_device(self, serial, model, labdoo_id, status=None):
        """A laptop known from labdoo.org that has not connected yet
        (last_seen stays empty). Returns False if the serial exists."""
        with self.lock:
            cur = self.conn.execute(
                """INSERT INTO devices(serial, first_seen, labdoo_id, labdoo_status, labdoo_model)
                   VALUES(?,?,?,?,?) ON CONFLICT(serial) DO NOTHING""",
                (serial, time.time(), labdoo_id, status, model),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def adopt_import(self, serial, same):
        """A laptop connects for the first time: if exactly one imported
        laptop (not connected yet) has the same serial in another spelling,
        it becomes this laptop. same(a, b) compares serials."""
        with self.lock:
            if self.conn.execute("SELECT 1 FROM devices WHERE serial=?", (serial,)).fetchone():
                return False
            rows = self.conn.execute("SELECT serial FROM devices WHERE last_seen IS NULL AND report='{}'").fetchall()
            match = [r["serial"] for r in rows if same(r["serial"], serial)]
            if len(match) != 1:
                return False
            self.conn.execute("UPDATE devices SET serial=? WHERE serial=?", (serial, match[0]))
            self.conn.execute("UPDATE commands SET serial=? WHERE serial=?", (serial, match[0]))
            self.conn.commit()
            return True

    def put_device(self, serial, fields, marker_ids=()):
        """Insert or replace a laptop's stored values (import of an export).
        fields: hostname, ip, first_seen, last_seen, report, labdoo_*,
        notes, manual, installed; missing ones are left empty."""

        def js(v):
            return json.dumps(v) if v else None

        values = (
            fields.get("hostname"),
            fields.get("ip"),
            fields.get("first_seen") or time.time(),
            fields.get("last_seen"),
            json.dumps(fields.get("report") or {}),
            fields.get("labdoo_id"),
            fields.get("labdoo_status"),
            fields.get("labdoo_model"),
            fields.get("notes"),
            js(fields.get("manual")),
            js(sorted(set(int(i) for i in marker_ids))),
            js(fields.get("installed")),
        )
        with self.lock:
            self.conn.execute(
                """INSERT INTO devices(serial, hostname, ip, first_seen, last_seen, report,
                       labdoo_id, labdoo_status, labdoo_model, notes, manual, markers, installed)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(serial) DO UPDATE SET
                     hostname=excluded.hostname, ip=excluded.ip, first_seen=excluded.first_seen,
                     last_seen=excluded.last_seen, report=excluded.report,
                     labdoo_id=excluded.labdoo_id, labdoo_status=excluded.labdoo_status,
                     labdoo_model=excluded.labdoo_model, notes=excluded.notes,
                     manual=excluded.manual, markers=excluded.markers, installed=excluded.installed,
                     install_state=NULL, stage=NULL, stage_detail=NULL, lost_during=NULL""",
                (serial,) + values,
            )
            self.conn.commit()

    def data_version(self):
        """Changes when another program (the Firefox helper) wrote."""
        with self.lock:
            return self.conn.execute("PRAGMA data_version").fetchone()[0]

    def get(self, serial):
        with self.lock:
            return self._row(self.conn.execute("SELECT * FROM devices WHERE serial=?", (serial,)).fetchone())

    def all(self):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM devices ORDER BY first_seen DESC").fetchall()
        return [self._row(r) for r in rows]

    def delete(self, serial):
        with self.lock:
            self.conn.execute("DELETE FROM devices WHERE serial=?", (serial,))
            self.conn.execute("DELETE FROM commands WHERE serial=?", (serial,))
            self.conn.execute("DELETE FROM tasks WHERE serial=?", (serial,))
            self.conn.commit()

    # markers: the user's own labels for laptops ("Waiting for pickup", ...),
    # only in this database

    def markers(self):
        """All markers, in their order: [{"id", "name", "color"}]."""
        with self.lock:
            rows = self.conn.execute("SELECT id, name, color FROM markers ORDER BY position, id").fetchall()
        return [dict(r) for r in rows]

    def add_marker(self, name, color):
        with self.lock:
            pos = self.conn.execute("SELECT COALESCE(MAX(position), 0) + 1 FROM markers").fetchone()[0]
            cur = self.conn.execute("INSERT INTO markers(name, color, position) VALUES(?,?,?)", (name, color, pos))
            self.conn.commit()
            return cur.lastrowid

    def update_marker(self, marker_id, name, color):
        with self.lock:
            self.conn.execute("UPDATE markers SET name=?, color=? WHERE id=?", (name, color, marker_id))
            self.conn.commit()

    def delete_marker(self, marker_id):
        """Deletes the marker and takes it off every laptop."""
        with self.lock:
            self.conn.execute("DELETE FROM markers WHERE id=?", (marker_id,))
            for row in self.conn.execute("SELECT serial, markers FROM devices WHERE markers IS NOT NULL").fetchall():
                try:
                    ids = json.loads(row["markers"])
                except ValueError:
                    ids = []
                if marker_id in ids:
                    self._store_markers(row["serial"], [i for i in ids if i != marker_id])
            self.conn.commit()

    def marker_count(self, marker_id):
        """How many laptops have this marker."""
        return sum(1 for d in self.all() if marker_id in d["markers"])

    def _store_markers(self, serial, ids):
        self.conn.execute("UPDATE devices SET markers=? WHERE serial=?", (json.dumps(ids) if ids else None, serial))

    def set_device_markers(self, serial, ids):
        with self.lock:
            self._store_markers(serial, sorted(set(int(i) for i in ids)))
            self.conn.commit()

    def seed_markers(self, examples):
        """The example markers, once per database (in the language of that
        moment; they are the user's own afterwards). examples: [(name, color)]."""
        with self.lock:
            if self.conn.execute("SELECT 1 FROM meta WHERE key='markers_seeded'").fetchone():
                return False
            if not self.conn.execute("SELECT 1 FROM markers").fetchone():
                for i, (name, color) in enumerate(examples, 1):
                    self.conn.execute("INSERT INTO markers(name, color, position) VALUES(?,?,?)", (name, color, i))
            self.conn.execute("INSERT INTO meta(key, value) VALUES('markers_seeded', '1')")
            self.conn.commit()
            return True

    # commands

    def add_command(self, cid, serial, action, params):
        with self.lock:
            self.conn.execute(
                "INSERT INTO commands(id, serial, ts, action, params, status) VALUES(?,?,?,?,?,?)",
                (cid, serial, time.time(), action, json.dumps(params), "sent"),
            )
            self.conn.commit()

    def append_output(self, cid, text):
        with self.lock:
            self.conn.execute("UPDATE commands SET output = output || ? WHERE id=?", (text, cid))
            self.conn.commit()

    def finish_command(self, cid, rc, error):
        status = "ok" if (rc == 0 and not error) else "failed"
        with self.lock:
            self.conn.execute("UPDATE commands SET status=?, rc=?, error=? WHERE id=?", (status, rc, error, cid))
            self.conn.commit()

    def commands(self, serial, limit=50):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM commands WHERE serial=? ORDER BY ts DESC LIMIT ?", (serial, limit)
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # tasks: what the laptop does next (wipe, installation, tests), in order

    def _task(self, row):
        if row is None:
            return None
        d = dict(row)
        try:
            p = json.loads(d.get("params") or "{}")
            d["params"] = p if isinstance(p, dict) else {}
        except ValueError:
            d["params"] = {}
        d["reviewed"] = bool(d.get("reviewed"))
        try:
            c = json.loads(d.get("checkpoint") or "null")
            d["checkpoint"] = c if isinstance(c, dict) else None
        except ValueError:
            d["checkpoint"] = None
        return d

    def add_task(
        self,
        serial,
        kind,
        params,
        state="queued",
        origin="server",
        log="",
        job=None,
        run=None,
        first=False,
        checkpoint=None,
    ):
        """A new task at the end of the list, or before the planned ones (first)."""
        now = time.time()
        with self.lock:
            last = self.conn.execute("SELECT MAX(seq) FROM tasks WHERE serial=?", (serial,)).fetchone()[0]
            seq = (last or 0) + 1
            if first:
                low = self.conn.execute(
                    "SELECT MIN(seq) FROM tasks WHERE serial=? AND state='queued'", (serial,)
                ).fetchone()[0]
                if low is not None:  # between the planned ones and those before them
                    high = self.conn.execute(
                        "SELECT MAX(seq) FROM tasks WHERE serial=? AND seq<?", (serial, low)
                    ).fetchone()[0]
                    seq = (high + low) / 2 if high is not None else low - 1
            cur = self.conn.execute(
                "INSERT INTO tasks(serial, seq, kind, params, state, origin, created, started, job, run, log, checkpoint)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    serial,
                    seq,
                    kind,
                    json.dumps(params or {}),
                    state,
                    origin,
                    now,
                    now if state == "running" else None,
                    job,
                    run,
                    log,
                    json.dumps(checkpoint) if checkpoint else None,
                ),
            )
            self.conn.commit()
            return cur.lastrowid

    def update_task(self, task_id, **fields):
        bad = set(fields) - set(TASK_FIELDS)
        if bad:
            raise ValueError(f"not a task field: {bad}")
        if "params" in fields:
            fields["params"] = json.dumps(fields["params"] or {})
        if "reviewed" in fields:
            fields["reviewed"] = 1 if fields["reviewed"] else 0
        if "checkpoint" in fields:
            fields["checkpoint"] = json.dumps(fields["checkpoint"]) if fields["checkpoint"] else None
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.lock:
            self.conn.execute(f"UPDATE tasks SET {cols} WHERE id=?", (*fields.values(), task_id))
            self.conn.commit()

    def append_task_log(self, task_id, text):
        with self.lock:
            self.conn.execute("UPDATE tasks SET log = log || ? WHERE id=?", (text, task_id))
            self.conn.commit()

    def task(self, task_id):
        with self.lock:
            return self._task(self.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    def tasks(self, serial):
        """The laptop's tasks, oldest first (the planned ones in the order they run)."""
        with self.lock:
            rows = self.conn.execute("SELECT * FROM tasks WHERE serial=? ORDER BY seq, id", (serial,)).fetchall()
        return [self._task(r) for r in rows]

    def tasks_by_job(self, serial, job):
        """Tasks of the laptop with this job id, oldest first."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM tasks WHERE serial=? AND job=? ORDER BY id", (serial, job)
            ).fetchall()
        return [self._task(r) for r in rows]

    def tasks_in_state(self, state):
        with self.lock:
            rows = self.conn.execute("SELECT * FROM tasks WHERE state=? ORDER BY id", (state,)).fetchall()
        return [self._task(r) for r in rows]

    def delete_task(self, task_id):
        with self.lock:
            self.conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            self.conn.commit()

    def task_overview(self):
        """serial -> {"running": [kinds], "paused": [kinds], "queued": n, "review": n, "total": n}."""
        out = {}
        with self.lock:
            rows = self.conn.execute("SELECT serial, kind, state, reviewed FROM tasks").fetchall()
        for r in rows:
            o = out.setdefault(r["serial"], {"running": [], "paused": [], "queued": 0, "review": 0, "total": 0})
            o["total"] += 1
            if r["state"] in ("running", "lost"):
                o["running"].append(r["kind"])
            elif r["state"] == "paused":
                o["paused"].append(r["kind"])
            elif r["state"] == "queued":
                o["queued"] += 1
            elif r["state"] == "failed" and not r["reviewed"]:
                o["review"] += 1
        return out

    def set_tasks_shutdown(self, serial, on):
        with self.lock:
            self.conn.execute("UPDATE devices SET tasks_shutdown=? WHERE serial=?", (1 if on else 0, serial))
            self.conn.commit()

    def set_tasks_go(self, serial, on):
        with self.lock:
            self.conn.execute("UPDATE devices SET tasks_go=? WHERE serial=?", (1 if on else 0, serial))
            self.conn.commit()

    def jobs_seen(self, serial):
        """(run, n): the laptop's own jobs listed so far."""
        with self.lock:
            row = self.conn.execute("SELECT jobs_seen FROM devices WHERE serial=?", (serial,)).fetchone()
        try:
            v = json.loads(row["jobs_seen"]) if row and row["jobs_seen"] else {}
            return v.get("run"), int(v.get("n") or 0)
        except (ValueError, TypeError, AttributeError):
            return None, 0

    def set_jobs_seen(self, serial, run, n):
        with self.lock:
            self.conn.execute(
                "UPDATE devices SET jobs_seen=? WHERE serial=?", (json.dumps({"run": run, "n": n}), serial)
            )
            self.conn.commit()
