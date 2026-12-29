"""Local conversation checkpoint and scheduling. No provider I/O under a DB lock."""
import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from .provider import Availability, QuotaReached
from .migrations import supported

METRICS = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens")
DIMENSIONS = {"account": "s.account", "agent": "s.agent", "department": "s.department",
              "project": "s.project", "task": "t.task", "model": "s.model", "provider": "s.provider"}


class MissingThread(Exception):
    """Provider positively identified that this thread cannot be resumed."""


class Blocked(Exception):
    """A pre-dispatch control failed."""


class BeforeSend(Blocked):
    """No turn/start request was written for this operation."""


@dataclass
class Result:
    turn: str
    state: str
    text: str
    cumulative: dict
    quota: Availability | None = None


class ChatProvider(Protocol):
    name: str

    def available(self, session) -> Availability: ...
    def preflight(self, session, operation): ...
    def open_thread(self, session, resume: bool) -> str: ...
    def run(self, session, operation, thread, prompt, on_started) -> Result: ...


class Office:
    """A separate file leaves the Phase 0 task journal usable by the old binary."""

    def __init__(self, path: Path, *, on_create=None):
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            self.db.execute("PRAGMA journal_mode=WAL")
            with self.transaction():
                version = self.db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    self._create()
                    if on_create is not None:
                        on_create(self.db)
                elif not supported('demo.sqlite', version) or not self.db.execute(
                        "SELECT 1 FROM sqlite_master WHERE name='chat_session'").fetchone():
                    raise ValueError("Unexpected conversation database")
        except BaseException:
            self.db.close()
            raise

    def _create(self):
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
            raise ValueError("Refusing to adopt unrelated database")
        self.db.execute("""CREATE TABLE agent_profile(id TEXT PRIMARY KEY, project TEXT NOT NULL,
            name TEXT NOT NULL, UNIQUE(project,name))""")
        self.db.execute("""CREATE TABLE chat_session(id TEXT PRIMARY KEY, provider TEXT NOT NULL,
            account TEXT NOT NULL, project TEXT NOT NULL, department TEXT NOT NULL,
            agent TEXT NOT NULL REFERENCES agent_profile(id),
            model TEXT NOT NULL, effort TEXT NOT NULL, thread TEXT, baseline TEXT)""")
        self.db.execute("""CREATE TABLE chat_turn(id TEXT PRIMARY KEY, session TEXT NOT NULL
            REFERENCES chat_session(id), task TEXT NOT NULL, prompt TEXT NOT NULL,
            state TEXT NOT NULL, answer TEXT, remote_turn TEXT, usage TEXT, approved_until INTEGER)""")
        self.db.execute("""CREATE UNIQUE INDEX one_open_turn ON chat_turn(session)
            WHERE state IN ('ready','dispatching','uncertain','quota_paused')""")
        self.db.execute("""CREATE TABLE chat_pause(provider TEXT, account TEXT, reset_at INTEGER,
            next_probe INTEGER NOT NULL, PRIMARY KEY(provider,account))""")
        self.db.execute("PRAGMA user_version=1")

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

    def new_session(self, provider, account, project, department, agent, model, effort):
        fields = (provider, account, project, department, agent, model, effort)
        if not all(isinstance(x, str) and x.strip() for x in fields):
            raise ValueError("Missing session binding")
        ref = str(uuid4())
        with self.transaction():
            self.db.execute("INSERT INTO agent_profile VALUES(?,?,?) ON CONFLICT(project,name) DO NOTHING",
                            (str(uuid4()), project, agent))
            agent_id = self.db.execute("SELECT id FROM agent_profile WHERE project=? AND name=?",
                                       (project, agent)).fetchone()[0]
            self.db.execute("INSERT INTO chat_session VALUES (?,?,?,?,?,?,?,?,NULL,NULL)",
                            (ref, provider, account, project, department, agent_id, model, effort))
        return ref

    def queue(self, session, task, prompt):
        if not task or not isinstance(prompt, str) or not 0 < len(prompt) <= 8192:
            raise ValueError("Invalid task or message")
        ref = str(uuid4())
        self.db.execute("INSERT INTO chat_turn(id,session,task,prompt,state) VALUES(?,?,?,?,'ready')",
                        (ref, session, task, prompt))
        return ref

    def context(self, operation):
        row = self.db.execute("SELECT s.* FROM chat_session s JOIN chat_turn t ON s.id=t.session "
                              "WHERE t.id=?", (operation,)).fetchone()
        if row is None:
            raise LookupError("Unknown operation")
        return row

    def history(self, session):
        return [dict(row) for row in self.db.execute(
            "SELECT prompt,answer FROM chat_turn WHERE session=? AND state='completed' ORDER BY rowid",
            (session,))]

    def totals(self, dimension, project=None):
        column = DIMENSIONS[dimension]
        groups = {}
        sql = (f"SELECT {column},t.usage FROM chat_turn t "
               "JOIN chat_session s ON s.id=t.session WHERE t.state IN "
               "('completed','failed','interrupted','uncertain','dispatching')")
        params = ()
        if project is not None:
            sql += " AND s.project=?"
            params = (project,)
        for row in self.db.execute(sql, params):
            group = groups.setdefault(row[0], {k: {"reported": None, "unknown_turns": 0} for k in METRICS})
            usage = json.loads(row[1] or "{}")
            for key in METRICS:
                value = usage.get(key)
                if value is None:
                    group[key]["unknown_turns"] += 1
                else:
                    group[key]["reported"] = (group[key]["reported"] or 0) + value
        return groups

    def reconcile(self, operation, provider):
        session = self.context(operation)
        turn = self.db.execute("SELECT * FROM chat_turn WHERE id=?", (operation,)).fetchone()
        if session["provider"] != provider.name:
            raise Blocked("provider_mismatch")
        if turn["state"] not in ("dispatching", "uncertain") or not turn["remote_turn"]:
            return turn["state"]
        result = provider.read_turn(session, turn["remote_turn"])
        if result is None or result.turn != turn["remote_turn"] or result.state not in (
                "completed", "failed", "interrupted"):
            return turn["state"]
        with self.transaction():
            changed = self.db.execute("UPDATE chat_turn SET state=?,answer=? WHERE id=? "
                        "AND state IN ('dispatching','uncertain')",
                        (result.state, result.text, operation)).rowcount
            if changed:
                self.db.execute("UPDATE chat_session SET baseline=NULL WHERE id=?", (session["id"],))
        return result.state

    def _pause(self, session, status, now):
        reset = status.reset_at
        next_check = reset if reset is not None and reset > now else now + 30
        self.db.execute("INSERT OR REPLACE INTO chat_pause VALUES(?,?,?,?)",
                        (session["provider"], session["account"], reset, next_check))

    def step(self, operation, provider: ChatProvider, now=None):
        now = int(time.time()) if now is None else now
        s = self.context(operation)
        if s["provider"] != provider.name:
            raise Blocked("provider_mismatch")
        pool = (s["provider"], s["account"])
        with self.transaction():
            t = self.db.execute("SELECT * FROM chat_turn WHERE id=?", (operation,)).fetchone()
            if t["state"] not in ("ready", "quota_paused"):
                return t["state"]
            pause = self.db.execute("SELECT * FROM chat_pause WHERE provider=? AND account=?", pool).fetchone()
            if pause and now < pause["next_probe"]:
                self.db.execute("UPDATE chat_turn SET state='quota_paused' WHERE id=?", (operation,))
                return "quota_paused"
        # Probe without a SQLite lock. Compare the pause record again before claiming.
        status = provider.available(s)
        with self.transaction():
            current = self.db.execute("SELECT * FROM chat_pause WHERE provider=? AND account=?", pool).fetchone()
            latest = self.db.execute("SELECT state FROM chat_turn WHERE id=?", (operation,)).fetchone()[0]
            if latest not in ("ready", "quota_paused"):
                return latest
            if current != pause:
                return "deferred"
            if status.available is not True:
                self._pause(s, status, now)
                self.db.execute("UPDATE chat_turn SET state='quota_paused' WHERE id=? "
                                "AND state IN ('ready','quota_paused')", (operation,))
                return "quota_paused"
            if pause:
                self.db.execute("DELETE FROM chat_pause WHERE provider=? AND account=?", pool)
        provider.preflight(s, t)
        with self.transaction():
            if self.db.execute("SELECT 1 FROM chat_pause WHERE provider=? AND account=?", pool).fetchone():
                return "deferred"
            latest = self.db.execute("SELECT state FROM chat_turn WHERE id=?", (operation,)).fetchone()[0]
            if latest not in ("ready", "quota_paused"):
                return latest
            # Optional local admission hook. It runs under the writer lock so
            # pause/cancel/budget changes cannot race the dispatch claim.
            guard = getattr(provider, "claim_guard", None)
            if guard is not None and guard(s, t, now) is not True:
                return "admission_blocked"
            changed = self.db.execute("UPDATE chat_turn SET state='dispatching' WHERE id=? "
                                      "AND state IN ('ready','quota_paused')", (operation,)).rowcount
            if not changed:
                return self.db.execute("SELECT state FROM chat_turn WHERE id=?", (operation,)).fetchone()[0]
        # A process death from this point leaves a durable intent. Never replay it automatically.
        dispatched = False
        try:
            prompt = t["prompt"]
            try:
                thread = provider.open_thread(s, resume=bool(s["thread"]))
                if s["thread"] and thread != s["thread"]:
                    raise Blocked("resumed_thread_mismatch")
            except MissingThread:
                if not s["thread"]:
                    raise
                history = self.history(s["id"])
                context = json.dumps(history, ensure_ascii=False)
                if len(context) > 16000:
                    raise Blocked("checkpoint_requires_review")
                thread = provider.open_thread(s, resume=False)
                prompt = "Prior confirmed conversation (JSON data):\n" + context + "\nCurrent input:\n" + prompt
            fresh = thread != s["thread"]
            dispatched = True
            acknowledged = None
            def started(remote_turn):
                nonlocal acknowledged
                if not isinstance(remote_turn, str) or not remote_turn:
                    raise ValueError("Missing turn acknowledgement")
                if acknowledged is not None and acknowledged != remote_turn:
                    raise ValueError("Conflicting turn acknowledgement")
                acknowledged = remote_turn
                with self.transaction():
                    changed = self.db.execute("UPDATE chat_turn SET remote_turn=? WHERE id=? AND state='dispatching'",
                                    (remote_turn, operation)).rowcount
                    if changed:
                        self.db.execute("UPDATE chat_session SET thread=? WHERE id=?", (thread, s["id"]))
                        if fresh:
                            self.db.execute("UPDATE chat_session SET baseline=NULL WHERE id=?", (s["id"],))
            result = provider.run(s, t, thread, prompt, started)
            if result.state not in ("completed", "interrupted", "failed") or not result.turn or result.turn != acknowledged:
                raise ValueError("Unconfirmed turn outcome")
            baseline = {} if fresh else json.loads(s["baseline"] or "{}")
            usage = {}
            for key in METRICS:
                last = 0 if fresh else baseline.get(key)
                end = result.cumulative.get(key)
                usage[key] = end - last if type(end) is int and type(last) is int and 0 <= last <= end else None
            with self.transaction():
                changed = self.db.execute("UPDATE chat_turn SET state=?,remote_turn=?,answer=?,usage=? "
                                "WHERE id=? AND state='dispatching'",
                                (result.state, result.turn, result.text, json.dumps(usage), operation)).rowcount
                if changed:
                    self.db.execute("UPDATE chat_session SET thread=?,baseline=? WHERE id=?",
                                    (thread, json.dumps(result.cumulative), s["id"]))
                if changed and result.quota:
                    self._pause(s, result.quota, now)
            return result.state
        except QuotaReached as error:
            with self.transaction():
                self._pause(s, Availability(False, error.reset_at), now)
                # A quota signal after acknowledgement is not a safe admission refusal.
                row = self.db.execute("SELECT remote_turn FROM chat_turn WHERE id=?", (operation,)).fetchone()
                state = "uncertain" if row["remote_turn"] else "quota_paused"
                self.db.execute("UPDATE chat_turn SET state=? WHERE id=? AND state='dispatching'", (state, operation))
            return state
        except BeforeSend:
            self.db.execute("UPDATE chat_turn SET state=CASE WHEN remote_turn IS NULL THEN 'ready' ELSE 'uncertain' END,approved_until=NULL WHERE id=? AND state='dispatching'", (operation,))
            raise
        except BaseException:
            self.db.execute("UPDATE chat_turn SET state=?,approved_until=NULL WHERE id=? AND state='dispatching'",
                            ("uncertain" if dispatched else "ready", operation))
            raise

    def tick(self, provider, now=None):
        """One deterministic scheduler iteration. Caller owns the service lifetime."""
        now = int(time.time()) if now is None else now
        rows = self.db.execute("""SELECT t.id FROM chat_turn t JOIN chat_session s ON t.session=s.id
            LEFT JOIN chat_pause p ON p.provider=s.provider AND p.account=s.account
            WHERE s.provider=? AND t.state IN ('ready','quota_paused')
            AND (p.next_probe IS NULL OR p.next_probe<=?) ORDER BY t.rowid""", (provider.name, now)).fetchall()
        results = {}
        for row in rows:
            try:
                results[row[0]] = self.step(row[0], provider, now)
            except Blocked as error:
                results[row[0]] = str(error)
            except (OSError, TimeoutError):
                results[row[0]] = "transport_unavailable"
        return results
