"""Persistent Phase 0 task/checkpoint store. One connection per worker."""
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4


SCHEMA = (
    """CREATE TABLE task (
        id TEXT PRIMARY KEY, project TEXT NOT NULL, pool TEXT NOT NULL,
        operation TEXT NOT NULL UNIQUE, state TEXT NOT NULL CHECK (
        state IN ('ready','running','recovering','quota_paused','completed')))""",
    """CREATE TABLE pool_pause (
        pool TEXT PRIMARY KEY, reset_at INTEGER, next_probe INTEGER NOT NULL)""",
    """CREATE TABLE event (
        seq INTEGER PRIMARY KEY, task TEXT NOT NULL REFERENCES task(id),
        state TEXT NOT NULL, at INTEGER NOT NULL)""",
)


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path, isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA journal_mode=WAL")
            with self.transaction():
                version = self.db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    for statement in SCHEMA:
                        self.db.execute(statement)
                    self.db.execute("PRAGMA user_version=1")
                elif version != 1:
                    raise ValueError("Unsupported database version")
        except BaseException:
            self.close()
            raise

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def submit(self, project: str, pool: str, now: int) -> str:
        task, operation = str(uuid4()), str(uuid4())
        with self.transaction():
            self.db.execute("INSERT INTO task VALUES (?,?,?,?, 'ready')",
                            (task, project, pool, operation))
            self.db.execute("INSERT INTO event(task,state,at) VALUES (?, 'ready', ?)", (task, now))
        return task

    def task(self, project: str, task: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM task WHERE id=? AND project=?", (task, project)).fetchone()
        if row is None:
            raise LookupError("Unknown task in project")
        return row

    def transition(self, task: str, state: str, now: int):
        if not self.db.in_transaction:
            raise RuntimeError("State and event require the same transaction")
        changed = self.db.execute("UPDATE task SET state=? WHERE id=? AND state<>?",
                                  (state, task, state)).rowcount
        if changed:
            self.db.execute("INSERT INTO event(task,state,at) VALUES (?,?,?)", (task, state, now))
