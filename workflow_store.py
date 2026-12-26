"""Short control transactions in the same WAL database as SqliteSaver."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import secrets
import sqlite3
import time

from workflow_protocol import binding, digest, reject

TTL, RETENTION, MAX_RECEIPTS = 1800, 86400, 500
START_SECONDS, RESUME_SECONDS = 42, 8
TERMINAL = {"completed", "failed", "expired", "cancelled"}
TRANSITIONS = {
    "preparing": {"awaiting_confirmation", "cancelled", "expired", "failed"},
    "awaiting_confirmation": {"finalizing", "cancelled", "expired", "failed"},
    "finalizing": {"completed", "expired", "failed"},
}
DDL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS wf_runs (
 id TEXT PRIMARY KEY, tid TEXT UNIQUE NOT NULL, owner TEXT NOT NULL, salt TEXT NOT NULL,
 start_key TEXT UNIQUE NOT NULL, start_hash TEXT NOT NULL, input_hash TEXT NOT NULL,
 phase TEXT NOT NULL, version INTEGER NOT NULL, revision TEXT, checkpoint TEXT,
 expires REAL NOT NULL, lease REAL, finished REAL, needs_cleanup INTEGER NOT NULL DEFAULT 0,
 reason TEXT, summary TEXT, outcome TEXT, claim TEXT
);
CREATE TABLE IF NOT EXISTS wf_commands (
 run TEXT REFERENCES wf_runs(id) ON DELETE CASCADE,
 action TEXT, token TEXT, fingerprint TEXT, PRIMARY KEY(run,action)
);
CREATE TABLE IF NOT EXISTS wf_effects (
 run TEXT REFERENCES wf_runs(id) ON DELETE CASCADE,
 step TEXT, PRIMARY KEY(run,step)
);
CREATE INDEX IF NOT EXISTS wf_expiry ON wf_runs(expires);
"""


def receipt(row):
    phase = row["phase"]
    status = "running" if phase in ("preparing", "finalizing") else phase
    return {"run_id": row["id"], "workflow_status": status, "version": row["version"],
            "phase": phase, "expires_at": row["expires"], "revision": row["revision"],
            "reason": row["reason"], "review": json.loads(row["summary"]) if row["summary"] else None,
            "checks": json.loads(row["outcome"]) if row["outcome"] else None}


class Store:
    def __init__(self, directory, clock=time.time):
        self.clock = clock
        directory = Path(directory).resolve()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / "workflows.sqlite3"
        with closing(self.connect(create=True)) as db:
            db.executescript(DDL)

    def connect(self, *, create=False):
        uri = self.path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
        conn = sqlite3.connect(uri, uri=True, timeout=1, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=1000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def transaction(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def _get(self, db, run, owner=None):
        row = db.execute("SELECT * FROM wf_runs WHERE id=?", (run,)).fetchone()
        if not row or (owner is not None and row["owner"] != owner):
            reject(404)
        return row

    def read(self, run, owner=None):
        with closing(self.connect()) as db:
            return self._get(db, run, owner)

    def create(self, owner, data, hashed, salt, deadline, capacity):
        key = digest("start", data.idempotency_key)
        with self.transaction() as db:
            row = db.execute("SELECT * FROM wf_runs WHERE start_key=?", (key,)).fetchone()
            if row:
                supplied = binding(row["salt"], data.input)
                if row["owner"] != owner or row["start_hash"] != digest(supplied, data.confirm_evidence_cloud):
                    reject(409)
                return row, False
            if not capacity:
                reject(429)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                reject(503)
            now = self.clock()
            run = secrets.token_hex(20)
            db.execute("""INSERT INTO wf_runs
                (id,tid,owner,salt,start_key,start_hash,input_hash,phase,version,expires,lease)
                VALUES(?,?,?,?,?,?,?,'preparing',1,?,?)""",
                       (run, secrets.token_hex(24), owner, salt, key, digest(hashed, data.confirm_evidence_cloud),
                        hashed, now + TTL, now + remaining))
            return self._get(db, run), True

    def _move(self, db, row, phase, **fields):
        current = row["phase"]
        if phase not in TRANSITIONS.get(current, ()):
            reject(409)
        if phase in TERMINAL:
            fields.update(finished=self.clock(), needs_cleanup=1, summary=None, checkpoint=None, claim=None)
        fields.update(phase=phase)
        # All column names and states are internal constants. Version and phase fence late workers.
        assignments = ",".join(f"{k}=?" for k in fields)
        result = db.execute(f"UPDATE wf_runs SET {assignments},version=version+1 "
                            "WHERE id=? AND version=? AND phase=?",
                            (*fields.values(), row["id"], row["version"], current))
        if result.rowcount != 1:
            reject(409)
        return self._get(db, row["id"])

    def check(self, row, active):
        if (row["phase"] != active["phase"] or row["version"] != active["version"]
                or row["claim"] != active["claim"] or row["expires"] <= self.clock()
                or row["lease"] <= self.clock()):
            raise TimeoutError

    def reserve(self, active, step):
        with self.transaction() as db:
            row = self._get(db, active["id"])
            self.check(row, active)
            db.execute("INSERT INTO wf_effects VALUES (?,?)", (row["id"], step))

    def publish(self, active, phase, **fields):
        with self.transaction() as db:
            row = self._get(db, active["id"])
            if row["phase"] != active["phase"] or row["version"] != active["version"]:
                return row
            if row["expires"] <= self.clock():
                return self._move(db, row, "expired")
            if row["lease"] <= self.clock():
                return self._move(db, row, "failed", reason="timeout")
            return self._move(db, row, phase, **fields)

    def check_action(self, db, run, owner, action, version, key, fingerprint):
        row = self._get(db, run, owner)
        if row["phase"] == "expired" or (row["phase"] not in TERMINAL and row["expires"] <= self.clock()):
            reject(410)
        previous = db.execute("SELECT * FROM wf_commands WHERE run=? AND action=?", (run, action)).fetchone()
        if previous:
            if previous["token"] != key or previous["fingerprint"] != fingerprint:
                reject(409)
            return row, True
        if row["version"] != version or action not in TRANSITIONS.get(row["phase"], ()):
            reject(409)
        return row, False

    def preflight(self, *args):
        with closing(self.connect()) as db:
            db.execute("BEGIN")
            return self.check_action(db, *args)

    def claim(self, run, owner, action, version, key, fingerprint, deadline=None):
        with self.transaction() as db:
            row, replay = self.check_action(db, run, owner, action, version, key, fingerprint)
            if replay:
                return row, True
            db.execute("INSERT INTO wf_commands VALUES(?,?,?,?)", (run, action, key, fingerprint))
            if action == "finalizing":
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    reject(503)
                row = self._move(db, row, action, claim=secrets.token_hex(20), lease=self.clock()+remaining)
            else:
                row = self._move(db, row, action)
            return row, False

    def corrupt_pause(self, row):
        with self.transaction() as db:
            current = self._get(db, row["id"])
            if current["phase"] == "awaiting_confirmation" and current["version"] == row["version"]:
                self._move(db, current, "failed", reason="checkpoint")

    def sweep(self, *, startup=False):
        with self.transaction() as db:
            now = self.clock()
            for row in db.execute("SELECT * FROM wf_runs WHERE finished IS NULL").fetchall():
                if row["expires"] <= now:
                    self._move(db, row, "expired")
                elif row["phase"] in ("preparing", "finalizing") and (startup or row["lease"] <= now):
                    self._move(db, row, "failed", reason="interrupted" if startup else "timeout")
            db.execute("""DELETE FROM wf_runs WHERE needs_cleanup=0 AND finished IS NOT NULL AND
                       (finished<=? OR id IN (SELECT id FROM wf_runs WHERE finished IS NOT NULL
                        ORDER BY finished DESC,rowid DESC LIMIT -1 OFFSET ?))""",
                       (now-RETENTION, MAX_RECEIPTS))
            return db.execute("SELECT * FROM wf_runs WHERE needs_cleanup=1 OR "
                              "(? AND phase='awaiting_confirmation')", (startup,)).fetchall()

    def cleaned(self, run):
        with self.transaction() as db:
            db.execute("DELETE FROM wf_effects WHERE run=?", (run,))
            db.execute("UPDATE wf_runs SET needs_cleanup=0 WHERE id=? AND finished IS NOT NULL", (run,))
            db.execute("""DELETE FROM wf_runs WHERE needs_cleanup=0 AND id IN
                       (SELECT id FROM wf_runs WHERE finished IS NOT NULL
                        ORDER BY finished DESC,rowid DESC LIMIT -1 OFFSET ?)""", (MAX_RECEIPTS,))
