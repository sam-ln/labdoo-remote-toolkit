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
"""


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
            self.conn.executescript(SCHEMA)
            self.conn.commit()

    def _row(self, row):
        if row is None:
            return None
        d = dict(row)
        try:
            d["report"] = json.loads(d["report"] or "{}")
        except ValueError:
            d["report"] = {}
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
                self.conn.execute("INSERT INTO devices(serial, first_seen, last_seen) VALUES(?,?,?)", (serial, now, now))
            current = json.loads(row["report"]) if row and row["report"] else {}
            new = dict(part) if replace else merge(current, part)
            # server-side records survive a full resend from the client
            if replace:
                for key in ("shred", "incidents"):
                    if key in current and key not in new:
                        new[key] = current[key]
            self.conn.execute(
                "UPDATE devices SET report=?, last_seen=? WHERE serial=?",
                (json.dumps(new, default=str), time.time(), serial),
            )
            self.conn.commit()
        return new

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
            self.conn.commit()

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
            self.conn.execute(
                "UPDATE commands SET status=?, rc=?, error=? WHERE id=?", (status, rc, error, cid)
            )
            self.conn.commit()

    def commands(self, serial, limit=50):
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM commands WHERE serial=? ORDER BY ts DESC LIMIT ?", (serial, limit)
            ).fetchall()
        return [dict(r) for r in reversed(rows)]
