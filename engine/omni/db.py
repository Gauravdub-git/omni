"""SQLite storage: one connection, one lock, versioned migrations."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        root TEXT NOT NULL,
        root_key TEXT NOT NULL UNIQUE,
        name TEXT NOT NULL,
        mode TEXT NOT NULL DEFAULT 'local' CHECK (mode IN ('local', 'portable')),
        revision_id INTEGER,
        overrides TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL
    );
    CREATE TABLE revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        definition TEXT NOT NULL,
        tracked TEXT NOT NULL,
        note TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    CREATE INDEX revisions_project ON revisions(project_id, id);
    CREATE TABLE runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        revision_id INTEGER NOT NULL,
        trigger TEXT NOT NULL,
        result TEXT NOT NULL,
        failure TEXT,
        started_at REAL NOT NULL,
        ready_at REAL,
        ended_at REAL
    );
    CREATE INDEX runs_project ON runs(project_id, id);
    CREATE TABLE run_services (
        run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        state TEXT NOT NULL,
        exit_code INTEGER,
        failure TEXT,
        restarts INTEGER NOT NULL DEFAULT 0,
        started_at REAL,
        ready_at REAL,
        ended_at REAL,
        PRIMARY KEY (run_id, name)
    );
    CREATE TABLE workspaces (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, project_ids TEXT NOT NULL, created_at REAL NOT NULL
    );
    CREATE TABLE schedules (
        id TEXT PRIMARY KEY, target_type TEXT NOT NULL, target_id TEXT NOT NULL, action TEXT NOT NULL,
        time TEXT NOT NULL, days TEXT NOT NULL, enabled INTEGER NOT NULL, last_fired TEXT, last_result TEXT
    );
    """,
]
KEEP_RUNS = 200


class Database:
    def __init__(self, path: Path, backups: Path):
        self.path, self.backups = path, backups
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._migrate()

    @property
    def version(self) -> int:
        with self._lock:
            return self._conn.execute("PRAGMA user_version").fetchone()[0]

    def _migrate(self) -> None:
        current = self.version
        if current > len(MIGRATIONS):
            raise RuntimeError(f"omni.db was written by a newer Omni (schema {current}).")
        if 0 < current < len(MIGRATIONS):
            self.backup(f"before-v{len(MIGRATIONS)}")
        for number in range(current, len(MIGRATIONS)):
            try:
                self._conn.executescript(
                    f"BEGIN IMMEDIATE;{MIGRATIONS[number]};PRAGMA user_version={number + 1};COMMIT;")
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.execute("ROLLBACK")
                raise

    def backup(self, label: str) -> Path:
        self.backups.mkdir(parents=True, exist_ok=True)
        target = self.backups / f"omni-{datetime.now():%Y%m%d-%H%M%S}-{label}.db"
        with self._lock:
            copy = sqlite3.connect(target)
            try:
                self._conn.backup(copy)
            finally:
                copy.close()
        return target

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @contextmanager
    def tx(self):
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                yield self._conn
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            self._conn.execute("COMMIT")

    def all(self, sql: str, *args) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, args).fetchone()
            return dict(row) if row else None

    def run(self, sql: str, *args) -> int:
        with self._lock:
            return self._conn.execute(sql, args).lastrowid

    # -- settings ------------------------------------------------------------

    def setting(self, key: str, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return json.loads(row["value"]) if row else default

    def set_setting(self, key: str, value) -> None:
        self.run("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 key, json.dumps(value))

    # -- projects ------------------------------------------------------------

    def projects(self) -> list[dict]:
        return [self._project(r) for r in self.all("SELECT * FROM projects ORDER BY created_at")]

    def project(self, project_id: str) -> dict | None:
        row = self.one("SELECT * FROM projects WHERE id=?", project_id)
        return self._project(row) if row else None

    @staticmethod
    def _project(row: dict) -> dict:
        row["overrides"] = json.loads(row["overrides"])
        return row

    def add_project(self, project_id: str, root: str, mode: str, definition: dict, tracked: dict,
                    overrides: dict, note: str) -> int:
        with self.tx() as c:
            c.execute("INSERT INTO projects (id,root,root_key,name,mode,overrides,created_at) VALUES (?,?,?,?,?,?,?)",
                      (project_id, root, root.lower(), definition["name"], mode, json.dumps(overrides), time.time()))
            return self._revision(c, project_id, definition, tracked, note)

    def save_revision(self, project_id: str, definition: dict, tracked: dict, note: str,
                      mode: str, overrides: dict) -> int:
        with self.tx() as c:
            c.execute("UPDATE projects SET mode=?, overrides=? WHERE id=?", (mode, json.dumps(overrides), project_id))
            return self._revision(c, project_id, definition, tracked, note)

    @staticmethod
    def _revision(c, project_id: str, definition: dict, tracked: dict, note: str) -> int:
        rid = c.execute(
            "INSERT INTO revisions (project_id,definition,tracked,note,created_at) VALUES (?,?,?,?,?)",
            (project_id, json.dumps(definition), json.dumps(tracked), note, time.time())).lastrowid
        c.execute("UPDATE projects SET revision_id=?, name=? WHERE id=?", (rid, definition["name"], project_id))
        return rid

    def revision(self, revision_id: int) -> dict | None:
        row = self.one("SELECT * FROM revisions WHERE id=?", revision_id)
        if row:
            row["definition"], row["tracked"] = json.loads(row["definition"]), json.loads(row["tracked"])
        return row

    def revisions(self, project_id: str) -> list[dict]:
        return self.all("SELECT id, note, created_at FROM revisions WHERE project_id=? ORDER BY id DESC LIMIT 100",
                        project_id)

    # -- runs ----------------------------------------------------------------

    def mark_interrupted(self) -> int:
        # The last moment Omni was known to be open is the closest there is to when they ended.
        now = self.setting("open_until") or time.time()
        with self.tx() as c:
            c.execute("UPDATE run_services SET state='interrupted', ended_at=MAX(?, COALESCE(started_at, 0)) WHERE ended_at IS NULL "
                      "AND run_id IN (SELECT id FROM runs WHERE ended_at IS NULL)", (now,))
            return c.execute("UPDATE runs SET result='interrupted', ended_at=MAX(?, started_at), "
                             "failure='Omni was closed while this was running, usually because the PC shut down or restarted.' "
                             "WHERE ended_at IS NULL", (now,)).rowcount

    def still_open(self) -> None:
        """Noted every half minute, so a run cut off by a shutdown gets a believable end."""
        now = time.time()
        if self.setting("open_since") is None:
            self.set_setting("open_since", now)
        self.set_setting("open_until", now)

    def activity(self, since: float) -> list[dict]:
        """Every run that touches the time since then, across projects."""
        rows = self.all("SELECT id, project_id, result, failure, started_at, ready_at, ended_at FROM runs "
                        "WHERE ended_at IS NULL OR ended_at >= ? ORDER BY started_at", since)
        noted = self.setting("open_since") or time.time()
        for row in rows:
            # Before Omni kept that note, a cut-off run was given the time of the next start, which says nothing.
            row["end_known"] = not (row["result"] == "interrupted" and row["ended_at"] and row["started_at"] < noted)
        return rows

    def add_run(self, project_id: str, revision_id: int, trigger: str) -> int:
        with self.tx() as c:
            rid = c.execute(
                "INSERT INTO runs (project_id,revision_id,trigger,result,started_at) VALUES (?,?,?,'starting',?)",
                (project_id, revision_id, trigger, time.time())).lastrowid
            c.execute("DELETE FROM runs WHERE project_id=? AND ended_at IS NOT NULL AND id NOT IN "
                      "(SELECT id FROM runs WHERE project_id=? ORDER BY id DESC LIMIT ?)",
                      (project_id, project_id, KEEP_RUNS))
            return rid

    def update_run(self, run_id: int, **fields) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        self.run(f"UPDATE runs SET {cols} WHERE id=?", *fields.values(), run_id)

    def save_run_service(self, run_id: int, s: dict) -> None:
        self.run("INSERT INTO run_services (run_id,name,state,exit_code,failure,restarts,started_at,ready_at,ended_at) "
                 "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(run_id,name) DO UPDATE SET state=excluded.state, "
                 "exit_code=excluded.exit_code, failure=excluded.failure, restarts=excluded.restarts, "
                 "started_at=excluded.started_at, ready_at=excluded.ready_at, ended_at=excluded.ended_at",
                 run_id, s["name"], s["state"], s["exit_code"], s["failure"], s["restarts"],
                 s["started_at"], s["ready_at"], s["ended_at"])

    def last_run(self, project_id: str) -> dict | None:
        return self.one("SELECT started_at, ready_at, ended_at, result FROM runs WHERE project_id=? ORDER BY id DESC LIMIT 1",
                        project_id)

    def runs(self, project_id: str, limit: int = 50) -> list[dict]:
        with self._lock:
            runs = self.all("SELECT * FROM runs WHERE project_id=? ORDER BY id DESC LIMIT ?", project_id, limit)
            for r in runs:
                r["services"] = self.all("SELECT * FROM run_services WHERE run_id=? ORDER BY started_at", r["id"])
            return runs

    # -- workspaces and schedules --------------------------------------------

    def workspaces(self) -> list[dict]:
        rows = self.all("SELECT * FROM workspaces ORDER BY created_at")
        for r in rows:
            r["project_ids"] = json.loads(r["project_ids"])
        return rows

    def schedules(self) -> list[dict]:
        rows = self.all("SELECT * FROM schedules ORDER BY time, id")
        for r in rows:
            r["days"], r["enabled"] = json.loads(r["days"]), bool(r["enabled"])
        return rows
