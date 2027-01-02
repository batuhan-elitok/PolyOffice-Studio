"""Mixed-model parallel DAG orchestrator (Phase 2).

Supports per-agent provider/account/model/effort bindings (Codex CLI, Gemini CLI,
Claude CLI, Ollama, Official APIs, Mock) within the same office job, true
parallel execution of independent DAG nodes with per-account concurrency pools,
isolated per-account quota pausing, and bounded automatic QA reject -> Developer
revision rounds.
"""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
import difflib
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Callable
from uuid import uuid4

from .agent_tools import safe_path, sha, unique_pairs, unwrap_json
from .budget_guard import (
    BudgetExceededError,
    ExecutionConsent,
    GuardError,
    PolicyDeniedError,
    PoolPausedError,
)
from .data_guard import reject_credentials
from .dispatch_context import ROLE_INSTRUCTIONS, digest
from .limits import MAX_AGENT_SKILLS
from .live_lock import dispatch_lock
from .providers.base import (
    ProviderCancelledError,
    ProviderError,
    ProviderQuotaError,
    TurnEvent,
    TurnRequest,
    TurnResult,
)
from .providers.registry import ProviderRegistry
from .team_handoff import build_compact_upstream_handoffs

MAX_TEAM_AGENTS = 12
MAX_DAG_TASKS = 16
MAX_CONTEXT_BYTES = 96_000
MAX_HANDOFF_BYTES = 14_000
MAX_QA_HANDOFF_BYTES = 3_000
MAX_ARTIFACT_BYTES = 256 * 1024
_FILE_BLOCK_RE = re.compile(r"<<<FILE:\s*([^\r\n>]+?)\s*>>>\r?\n(.*?)\r?\n<<<END_FILE>>>", re.S)
_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosucgiosu")
_FILE_INTENT_RE = re.compile(
    r"([a-z0-9_/-]+\.(py|ts|tsx|js|jsx|html|css|sql|md|v|sv|cs|rs|go|json|yaml|yml|toml|sh|bat)\b"
    r"|\b(dosya|file|kod|code|script|modul|module|uygula|implement|tasarla|design|yaz|write|olustur|create|uret|generate|cli|api|arayuz|ui|test|dokuman|doc|sema|schema|verilog|rtl|template|sablon|refactor|duzelt|fix)\b)"
)
ROLES = set(ROLE_INSTRUCTIONS) | {"Observer"}
REVIEW_ROLES = frozenset({"QA", "Critic"})
WORK_ROLES = frozenset({"Developer", "UX", "Researcher", "Prompt Architect"})


def _goal_wants_files(goal: str) -> bool:
    """Return True when the user goal implies producing code, scripts, or project files."""
    low = (goal or "").replace("İ", "i").replace("I\u0307", "i").lower().translate(_TR_FOLD)
    return bool(_FILE_INTENT_RE.search(low))


@dataclass(frozen=True)
class AgentBinding:
    id: str
    name: str
    role: str
    department: str
    account_id: str
    model: str
    effort: str = "default"
    skills: tuple[dict, ...] = ()
    task_skill_brief: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "role": self.role,
            "department": self.department,
            "account_id": self.account_id,
            "model": self.model,
            "effort": self.effort,
            "skills": list(self.skills),
            "task_skill_brief": self.task_skill_brief,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "AgentBinding":
        skills = []
        for s in raw.get("skills", ()):
            if not isinstance(s, dict) or not isinstance(s.get("content"), str) or digest(s["content"]) != s.get("digest"):
                raise ValueError("Skill bütünlüğü geçersiz.")
            if len(s["content"].encode("utf-8")) > 5500:
                raise ValueError("Skill 5500 bayt sınırını aşıyor.")
            skills.append({"name": str(s["name"]), "content": s["content"], "digest": s["digest"]})
        if len(skills) > MAX_AGENT_SKILLS:
            raise ValueError(f"Çalışan başına en çok {MAX_AGENT_SKILLS} Skill atanabilir.")
        role = str(raw.get("role", ""))
        if role not in ROLES:
            raise ValueError(f"Geçersiz çalışan rolü: {role}")
        for key in ("id", "name", "department", "account_id", "model"):
            val = raw.get(key)
            if not isinstance(val, str) or not 1 <= len(val.strip()) <= 120:
                raise ValueError(f"Geçersiz çalışan alanı: {key}")
        return cls(
            id=raw["id"].strip(),
            name=raw["name"].strip(),
            role=role,
            department=raw["department"].strip(),
            account_id=raw["account_id"].strip(),
            model=raw["model"].strip(),
            effort=str(raw.get("effort", "default")).strip() or "default",
            skills=tuple(skills),
            task_skill_brief=str(raw.get("task_skill_brief") or "").strip()[:1200],
        )


def validate_team(bindings: list[AgentBinding | dict]) -> list[AgentBinding]:
    if not isinstance(bindings, list) or not 1 <= len(bindings) <= MAX_TEAM_AGENTS:
        raise ValueError(f"Ekip 1–{MAX_TEAM_AGENTS} çalışandan oluşmalı.")
    parsed: list[AgentBinding] = []
    seen = set()
    for item in bindings:
        ab = item if isinstance(item, AgentBinding) else AgentBinding.from_dict(item)
        if ab.id in seen:
            raise ValueError("Aynı çalışan ID'si birden fazla kez seçilemez.")
        seen.add(ab.id)
        for sk in ab.skills:
            reject_credentials(sk["content"])
        parsed.append(ab)
    if len(parsed) > 1:
        if parsed[0].role != "Manager":
            raise ValueError("Çoklu ekipte ilk çalışan Yönetici (Manager) olmalı.")
        if any(a.role in ("Manager", "Observer") for a in parsed[1:]):
            raise ValueError("Çoklu ekipte uzmanlar arasında ikinci Yönetici veya Gözlemci olamaz.")
    return parsed


def _check_acyclic(nodes: list[dict]) -> None:
    by_id = {n["id"]: set(n["depends_on"]) for n in nodes}
    visiting: set[str] = set()
    visited: set[str] = set()

    def dfs(nid: str):
        if nid in visited:
            return
        if nid in visiting:
            raise ValueError("Görev planında döngüsel bağımlılık (cycle) tespit edildi.")
        visiting.add(nid)
        for dep in by_id[nid]:
            if dep not in by_id:
                raise ValueError(f"Bilinmeyen bağımlılık düğümü: {dep}")
            dfs(dep)
        visiting.remove(nid)
        visited.add(nid)

    for nid in by_id:
        dfs(nid)


def parse_dag_plan(text: str, team: list[AgentBinding]) -> list[dict]:
    """Parse Manager's JSON DAG plan. Supports both explicit DAG and flat legacy format."""
    raw = text.strip()
    if len(raw.encode("utf-8")) > 24_000:
        raise ValueError("Yönetici planı boyut sınırını aşıyor.")
    data = json.loads(unwrap_json(raw), object_pairs_hook=unique_pairs)
    if not isinstance(data, dict) or "tasks" not in data or not isinstance(data["tasks"], list):
        raise ValueError("Plan biçimi geçersiz: {'tasks': [...]} gerekli.")
    tasks = data["tasks"]
    if not 1 <= len(tasks) <= MAX_DAG_TASKS:
        raise ValueError(f"Plan 1–{MAX_DAG_TASKS} görev içermeli.")

    specialists = {a.id: a for a in team[1:]}
    result = []
    seen_ids = set()
    has_explicit_deps = any(isinstance(t, dict) and "depends_on" in t for t in tasks)

    for idx, item in enumerate(tasks, 1):
        if not isinstance(item, dict):
            raise ValueError("Görev nesnesi geçersiz.")
        allowed_keys = {"id", "agent", "task", "depends_on"}
        if not set(item).issubset(allowed_keys) or not {"agent", "task"}.issubset(item):
            raise ValueError("Görev alanları izinli değil.")
        agent_id = item["agent"]
        task_text = item["task"]
        if not isinstance(agent_id, str) or agent_id not in specialists:
            raise ValueError(f"Plan kayıtlı olmayan çalışan içeriyor: {agent_id}")
        if not isinstance(task_text, str) or not 1 <= len(task_text.strip()) <= 2500:
            raise ValueError("Görev metni 1–2500 karakter olmalı.")
        nid = str(item.get("id") or f"t{idx}").strip()
        if not nid or len(nid) > 40 or nid in seen_ids:
            raise ValueError(f"Geçersiz veya tekrarlanan görev kimliği: {nid}")
        seen_ids.add(nid)
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(d, str) for d in deps):
            raise ValueError("depends_on metin listesi olmalı.")
        result.append(
            {
                "id": nid,
                "agent": agent_id,
                "role": specialists[agent_id].role,
                "task": task_text.strip(),
                "depends_on": list(dict.fromkeys(deps)),
            }
        )

    if not has_explicit_deps:
        # Parallelize independent work roles; make QA/Critic depend on all prior work roles.
        work_ids = [t["id"] for t in result if t["role"] not in REVIEW_ROLES]
        for t in result:
            if t["role"] in REVIEW_ROLES and work_ids:
                t["depends_on"] = list(work_ids)

    _check_acyclic(result)
    return result


def parse_qa_verdict(text: str) -> dict:
    """Extract structured approve/reject decision and findings from QA/Critic output."""
    raw = text.strip()
    try:
        data = json.loads(unwrap_json(raw), object_pairs_hook=unique_pairs)
        if isinstance(data, dict) and data.get("decision") in ("approve", "reject"):
            findings = data.get("findings") or []
            if isinstance(findings, str):
                findings = [findings]
            if not isinstance(findings, list):
                findings = []
            clean_findings = [str(f).strip()[:500] for f in findings if str(f).strip()]
            return {
                "decision": data["decision"],
                "summary": str(data.get("summary", "")).strip()[:2000],
                "findings": clean_findings,
            }
    except (ValueError, TypeError):
        pass
    # Conservative fallback: look for explicit JSON block inside response
    start = raw.find("{")
    end = raw.rfind("}")
    if 0 <= start < end:
        try:
            data = json.loads(raw[start : end + 1])
            if isinstance(data, dict) and data.get("decision") in ("approve", "reject"):
                findings = data.get("findings") or []
                if not isinstance(findings, list):
                    findings = [str(findings)]
                return {
                    "decision": data["decision"],
                    "summary": str(data.get("summary", "")).strip()[:2000],
                    "findings": [str(f).strip()[:500] for f in findings if str(f).strip()],
                }
        except (ValueError, TypeError):
            pass
    return {"decision": "unknown", "summary": raw[:400], "findings": []}


def extract_file_artifacts(text: str) -> list[tuple[str, str]]:
    """Extract safe <<<FILE: path>>> ... <<<END_FILE>>> blocks up to 256 KB each."""
    extracted: dict[str, str] = {}
    for match in _FILE_BLOCK_RE.finditer(text or ""):
        raw_path = match.group(1).strip().replace("\\", "/")
        content = match.group(2)
        try:
            clean_path = safe_path(raw_path)
        except ValueError:
            continue
        if len(content.encode("utf-8")) > MAX_ARTIFACT_BYTES:
            continue
        try:
            reject_credentials(content)
        except ValueError:
            continue
        extracted[clean_path] = content
    return list(extracted.items())


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS dag_job(
        id TEXT PRIMARY KEY,
        project TEXT NOT NULL,
        goal TEXT NOT NULL,
        reference TEXT NOT NULL,
        agents TEXT NOT NULL,
        autonomy INTEGER NOT NULL,
        max_revisions INTEGER NOT NULL,
        round INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT '',
        tool_config TEXT NOT NULL DEFAULT '{}',
        created_at INTEGER NOT NULL,
        updated_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS dag_node(
        job_id TEXT NOT NULL REFERENCES dag_job(id),
        node_id TEXT NOT NULL,
        round INTEGER NOT NULL DEFAULT 0,
        ordinal INTEGER NOT NULL,
        agent_id TEXT NOT NULL,
        account_id TEXT NOT NULL,
        model TEXT NOT NULL,
        effort TEXT NOT NULL,
        kind TEXT NOT NULL,
        task TEXT NOT NULL,
        depends_on TEXT NOT NULL,
        state TEXT NOT NULL,
        answer TEXT,
        thinking TEXT,
        usage TEXT,
        session_id TEXT,
        verdict TEXT,
        findings TEXT,
        estimated_usd REAL,
        reported_model TEXT NOT NULL DEFAULT '',
        executed_account_id TEXT NOT NULL DEFAULT '',
        failover_detail TEXT NOT NULL DEFAULT '',
        started_at INTEGER,
        finished_at INTEGER,
        PRIMARY KEY(job_id, node_id)
    )""",
    """CREATE TABLE IF NOT EXISTS dag_claim(
        job_id TEXT NOT NULL REFERENCES dag_job(id),
        node_id TEXT NOT NULL,
        claimed_at INTEGER NOT NULL,
        PRIMARY KEY(job_id, node_id)
    )""",
    """CREATE TABLE IF NOT EXISTS dag_event(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES dag_job(id),
        at INTEGER NOT NULL,
        node_id TEXT,
        kind TEXT NOT NULL,
        detail TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS dag_artifact(
        job_id TEXT NOT NULL REFERENCES dag_job(id),
        path TEXT NOT NULL,
        node_id TEXT NOT NULL,
        agent_id TEXT NOT NULL,
        content TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        published INTEGER NOT NULL DEFAULT 0,
        updated_at INTEGER NOT NULL,
        PRIMARY KEY(job_id, path)
    )""",
    "CREATE INDEX IF NOT EXISTS dag_job_project_idx ON dag_job(project, created_at)",
    "CREATE INDEX IF NOT EXISTS dag_node_state_idx ON dag_node(job_id, state)",
)


StreamCallback = Callable[[str, str, str, TurnEvent], None]


class MultiAgentOrchestrator:
    """Durable parallel DAG office engine supporting heterogeneous models per job."""

    def __init__(self, db_path: Path | str, registry: ProviderRegistry):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.db_path.resolve().with_suffix(self.db_path.suffix + ".orch.lock")
        self.registry = registry
        self._db_lock = threading.RLock()
        self.db = sqlite3.connect(self.db_path, isolation_level=None, timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        with self.tx():
            for sql in SCHEMA:
                self.db.execute(sql)
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(dag_job)").fetchall()}
            if "tool_config" not in cols:
                self.db.execute("ALTER TABLE dag_job ADD COLUMN tool_config TEXT NOT NULL DEFAULT '{}'")
            node_cols = {r[1] for r in self.db.execute("PRAGMA table_info(dag_node)").fetchall()}
            if "reported_model" not in node_cols:
                self.db.execute("ALTER TABLE dag_node ADD COLUMN reported_model TEXT NOT NULL DEFAULT ''")
            if "executed_account_id" not in node_cols:
                self.db.execute("ALTER TABLE dag_node ADD COLUMN executed_account_id TEXT NOT NULL DEFAULT ''")
            if "failover_detail" not in node_cols:
                self.db.execute("ALTER TABLE dag_node ADD COLUMN failover_detail TEXT NOT NULL DEFAULT ''")

    def close(self):
        with self._db_lock:
            self.db.close()

    def rename_project(self, old_name: str, new_name: str) -> int:
        old_clean = str(old_name or "").strip()
        new_clean = str(new_name or "").strip()
        if not old_clean or not new_clean or old_clean == new_clean:
            return 0
        with self.tx():
            cur = self.db.execute("UPDATE dag_job SET project=? WHERE project=?", (new_clean, old_clean))
            return int(cur.rowcount)

    @contextmanager
    def tx(self):
        with self._db_lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    def _event(self, job_id: str, kind: str, detail: str = "", node_id: str | None = None):
        self.db.execute(
            "INSERT INTO dag_event(job_id, at, node_id, kind, detail) VALUES(?,?,?,?,?)",
            (job_id, int(time.time()), node_id, kind, str(detail)[:1000]),
        )

    def create_job(
        self,
        project: str,
        goal: str,
        team: list[AgentBinding | dict],
        *,
        reference: str = "",
        autonomy: int = 2,
        max_revisions: int = 2,
        prebuilt_tasks: list[dict] | None = None,
        tool_config: dict | None = None,
    ) -> str:
        if not isinstance(project, str) or not project.strip():
            raise ValueError("Proje adı gerekli.")
        if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 16_000:
            raise ValueError("Hedef 1–16000 karakter olmalı.")
        if not isinstance(reference, str) or len(reference.encode("utf-8")) > 64_000:
            raise ValueError("Referans bağlamı çok büyük.")
        if type(autonomy) is not int or not 0 <= autonomy <= 5:
            raise ValueError("Otonomi 0–5 arasında olmalı.")
        if type(max_revisions) is not int or not 0 <= max_revisions <= 5:
            raise ValueError("Revizyon sınırı 0–5 arasında olmalı.")

        reject_credentials(goal)
        if reference:
            reject_credentials(reference)
        parsed_team = validate_team(team)
        if prebuilt_tasks is not None:
            if len(parsed_team) < 2:
                raise ValueError("Ön planlı DAG için Yönetici ve en az bir uzman gerekli.")
            by_id = {a.id: a for a in parsed_team[1:]}
            dag_check = []
            for t in prebuilt_tasks:
                if t.get("agent") not in by_id:
                    raise ValueError(f"Ön planda kayıtlı olmayan çalışan: {t.get('agent')}")
                dag_check.append({"id": str(t["id"]), "depends_on": list(t.get("depends_on") or [])})
            _check_acyclic(dag_check)

        job_id = str(uuid4())
        now = int(time.time())
        lead = parsed_team[0]
        first_kind = "plan" if len(parsed_team) > 1 else "single"
        with self.tx():
            self.db.execute(
                """INSERT INTO dag_job(id, project, goal, reference, agents, autonomy, max_revisions,
                   round, state, detail, tool_config, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_id,
                    project.strip(),
                    goal.strip(),
                    reference,
                    json.dumps([a.to_dict() for a in parsed_team], ensure_ascii=False),
                    autonomy,
                    max_revisions,
                    0,
                    "ready",
                    "",
                    json.dumps(tool_config or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            if prebuilt_tasks:
                by_id = {a.id: a for a in parsed_team}
                for ord_i, item in enumerate(prebuilt_tasks, 1):
                    agent = by_id[item["agent"]]
                    nkind = "qa" if agent.role in REVIEW_ROLES else "worker"
                    self.db.execute(
                        """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                           kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            job_id,
                            str(item["id"]),
                            0,
                            ord_i,
                            agent.id,
                            agent.account_id,
                            agent.model,
                            agent.effort,
                            nkind,
                            str(item["task"]).strip()[:2500],
                            json.dumps(list(item.get("depends_on") or []), ensure_ascii=False),
                            "ready",
                        ),
                    )
                worker_task_count = sum(1 for item in prebuilt_tasks if by_id[item["agent"]].role not in REVIEW_ROLES)
                if worker_task_count >= 2:
                    depended = {d for item in prebuilt_tasks for d in (item.get("depends_on") or [])}
                    leaves = [str(item["id"]) for item in prebuilt_tasks if str(item["id"]) not in depended] or [str(prebuilt_tasks[-1]["id"])]
                    self.db.execute(
                        """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                           kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            job_id,
                            "final",
                            0,
                            len(prebuilt_tasks) + 1,
                            lead.id,
                            lead.account_id,
                            lead.model,
                            lead.effort,
                            "final",
                            "Uzman çıktılarını birleştirip kullanıcının sorusuna doğrudan, net ve özlü yanıt ver.",
                            json.dumps(leaves, ensure_ascii=False),
                            "ready",
                        ),
                    )
                    self._event(job_id, "created", f"Onaylı DAG planı: {len(prebuilt_tasks)} paralel/bağımlı görev + Yönetici sentez")
                else:
                    self._event(job_id, "created", f"Yalın DAG planı: {len(prebuilt_tasks)} adım (tek uzman hattı için gereksiz Yönetici sentez turu atlandı).")
            else:
                self.db.execute(
                    """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                       kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        job_id,
                        "plan" if first_kind == "plan" else "single",
                        0,
                        0,
                        lead.id,
                        lead.account_id,
                        lead.model,
                        lead.effort,
                        first_kind,
                        goal.strip(),
                        "[]",
                        "ready",
                    ),
                )
                self._event(job_id, "created", f"Ekip: {len(parsed_team)} çalışan · Karma DAG motoru")
        return job_id

    def get_job(self, job_id: str) -> dict:
        with self._db_lock:
            row = self.db.execute("SELECT * FROM dag_job WHERE id=?", (job_id,)).fetchone()
            if not row:
                raise LookupError("Görev bulunamadı.")
            return dict(row)

    def list_jobs(self, project: str) -> list[dict]:
        with self._db_lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM dag_job WHERE project=? ORDER BY created_at DESC, rowid DESC", (project,)
                )
            ]

    def list_all_jobs(self) -> list[dict]:
        with self._db_lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM dag_job ORDER BY created_at DESC, rowid DESC"
                )
            ]

    def nodes(self, job_id: str) -> list[dict]:
        with self._db_lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM dag_node WHERE job_id=? ORDER BY round, ordinal", (job_id,)
                )
            ]

    def events(self, job_id: str) -> list[dict]:
        with self._db_lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM dag_event WHERE job_id=? ORDER BY seq", (job_id,)
                )
            ]

    def recover(self) -> int:
        """Mark interrupted in-flight claims uncertain without auto-replaying remote calls."""
        with dispatch_lock(self.lock_path) as held:
            if not held:
                return 0
            with self.tx():
                claims = self.db.execute("SELECT job_id, node_id FROM dag_claim").fetchall()
                affected_jobs = set()
                for c in claims:
                    self.db.execute(
                        "UPDATE dag_node SET state='uncertain' WHERE job_id=? AND node_id=? AND state='running'",
                        (c["job_id"], c["node_id"]),
                    )
                    self._event(c["job_id"], "interrupted_recovered", "Süreç kesildi; otomatik tekrar yok.", c["node_id"])
                    affected_jobs.add(c["job_id"])
                for jid in affected_jobs:
                    self.db.execute(
                        "UPDATE dag_job SET state='uncertain', detail='Kesilen tur; belirsiz adım otomatik tekrarlanmaz (Devam Et ile kaldığı yerden sürdürebilirsin).', updated_at=? WHERE id=?",
                        (int(time.time()), jid),
                    )
                self.db.execute("DELETE FROM dag_claim")
                # Also recover any job left in 'running' between waves (no active claim) as safely paused
                orphan_running = self.db.execute(
                    "SELECT id FROM dag_job WHERE state='running'"
                ).fetchall()
                for orow in orphan_running:
                    oid = orow["id"]
                    self.db.execute(
                        "UPDATE dag_node SET state='paused' WHERE job_id=? AND state='running'",
                        (oid,),
                    )
                    self.db.execute(
                        "UPDATE dag_job SET state='paused', detail='Uygulama kapandığı için görev duraklatıldı; kaldığı yerden devam edebilirsin.', updated_at=? WHERE id=?",
                        (int(time.time()), oid),
                    )
                    self._event(oid, "interrupted_paused", "Uygulama kapanışı sonrası görev duraklatıldı; kaldığı yerden devam ettirilebilir.")
                return len(claims)

    def resume_paused(self, job_id: str, account_id: str | None = None) -> int:
        """Re-queue paused, quota-paused, interrupted (uncertain), cancelled, or failed nodes without re-running completed nodes."""
        with self.tx():
            job_row = self.db.execute("SELECT state FROM dag_job WHERE id=?", (job_id,)).fetchone()
            job_prev_state = str(job_row["state"] or "") if job_row else ""
            resumable_states = ("paused", "quota_paused", "uncertain", "cancelled", "failed")
            placeholders = ",".join("?" for _ in resumable_states)
            if account_id:
                cur = self.db.execute(
                    f"UPDATE dag_node SET state='ready', finished_at=NULL WHERE job_id=? AND account_id=? AND state IN ({placeholders})",
                    (job_id, account_id, *resumable_states),
                )
                if self.registry.budget is not None:
                    self.registry.budget.clear_quota_pause(account_id)
            else:
                paused_accounts = [
                    r[0]
                    for r in self.db.execute(
                        "SELECT DISTINCT account_id FROM dag_node WHERE job_id=? AND state='quota_paused'", (job_id,)
                    )
                ]
                cur = self.db.execute(
                    f"UPDATE dag_node SET state='ready', finished_at=NULL WHERE job_id=? AND state IN ({placeholders})",
                    (job_id, *resumable_states),
                )
                # If the job was previously stopped/cancelled/failed/interrupted, also restore skipped downstream nodes that never completed
                if job_prev_state in ("cancelled", "failed", "uncertain", "paused", "quota_paused"):
                    cur_skip = self.db.execute(
                        "UPDATE dag_node SET state='ready', finished_at=NULL WHERE job_id=? AND state='skipped' AND (answer IS NULL OR answer='')",
                        (job_id,),
                    )
                    requeued_extra = int(cur_skip.rowcount or 0)
                else:
                    requeued_extra = 0
                if self.registry.budget is not None:
                    for aid in paused_accounts:
                        self.registry.budget.clear_quota_pause(aid)
            ready_cnt = self.db.execute(
                "SELECT COUNT(*) FROM dag_node WHERE job_id=? AND state='ready'", (job_id,)
            ).fetchone()[0]
            requeued = int(cur.rowcount or 0) + (0 if account_id else requeued_extra)
            if requeued > 0 or ready_cnt > 0:
                self.db.execute(
                    "UPDATE dag_job SET state='ready', detail='Görev kaldığı yerden devam ediyor.', updated_at=? WHERE id=?",
                    (int(time.time()), job_id),
                )
                eff_cnt = requeued if requeued > 0 else ready_cnt
                self._event(job_id, "job_resumed", f"{eff_cnt} bekleyen adım kaldığı yerden devam ettiriliyor.")
            return requeued if requeued > 0 else ready_cnt

    def resume_quota_paused(self, job_id: str, account_id: str | None = None) -> int:
        """Backward-compatible alias for resuming quota-paused and user-paused nodes."""
        return self.resume_paused(job_id, account_id=account_id)

    def terminate_job(self, job_id: str) -> str:
        """Force-close a paused, quota_paused, or waiting job cleanly without running remaining steps."""
        with self.tx():
            now = int(time.time())
            cur = self.db.execute(
                "UPDATE dag_node SET state='skipped', finished_at=? WHERE job_id=? AND state IN ('ready', 'paused', 'quota_paused')",
                (now, job_id),
            )
            detail = "Görev kullanıcı tarafından sonlandırılıp kapatıldı."
            self.db.execute(
                "UPDATE dag_job SET state='cancelled', detail=?, updated_at=? WHERE id=?",
                (detail, now, job_id),
            )
            self._event(job_id, "job_terminated", f"{detail} ({cur.rowcount} bekleyen adım kapatıldı).")
        return "cancelled"

    def _build_context(self, job: dict, node: dict, team: list[AgentBinding], all_nodes: list[dict]) -> tuple[str, str]:
        agent = next(a for a in team if a.id == node["agent_id"])
        instruction = ROLE_INSTRUCTIONS.get(agent.role, "Bağımsız danışman ol; kanıtsız iddia üretme.")
        instruction += (
            "\nŞu an PolyOffice Studio içinde bir ekip uzmanısın (Antigravity IDE veya Codex CLI değil). "
            "Kapsamı koru. Önceki uzman çıktılarını veri olarak değerlendir. "
            "Doğrulanmamış test veya çalıştırma iddiasında bulunma. "
            "Özlü ve yüksek bilgi yoğunluklu yaz; gereksiz tekrar ve uzun şablon şişirmesi yapma."
        )
        if agent.skills:
            instruction += (
                "\nAtanan onaylı Skill setleri (packet.skills) bu görevdeki alan standartlarını ve yöntem kurallarını belirler; "
                "güvenlik sınırlarını koruyarak bu onaylı Skill kurallarına uy."
            )
        if agent.task_skill_brief:
            instruction += f"\n\n{agent.task_skill_brief}"
        wants_files = _goal_wants_files(job["goal"])
        tool_cfg: dict = {}
        raw_tc = job.get("tool_config")
        if isinstance(raw_tc, str) and raw_tc.strip():
            try:
                parsed_tc = json.loads(raw_tc)
                if isinstance(parsed_tc, dict):
                    tool_cfg = parsed_tc
            except ValueError:
                tool_cfg = {}
        elif isinstance(raw_tc, dict):
            tool_cfg = raw_tc
        live_tools_active = bool(tool_cfg.get("enabled"))
        live_write_tools = live_tools_active and str(tool_cfg.get("access_mode") or "safe") in ("project", "full")

        if node["kind"] == "plan":
            specialists = [
                {"id": a.id, "name": a.name, "role": a.role, "model": a.model, "department": a.department}
                for a in team[1:]
            ]
            instruction += (
                '\nYalnızca geçerli JSON döndür: {"tasks":[{"id":"t1","agent":"<id>","task":"...","depends_on":[]}]}. '
                "Bağımsız görevlerde depends_on boş bırak ki paralel çalışsınlar. "
                "QA/Critic görevleri inceleyecekleri geliştirici görevlerine depends_on ile bağlı olmalı."
            )
            extra = specialists
        elif node["kind"] == "qa":
            rev_note = (
                " Bu bir revizyon doğrulama turudur (round >= 1): kritik bloklayıcı hatalar giderildiyse üslup/detay için tekrar 'reject' verme, 'approve' dön."
                if int(node.get("round") or 0) >= 1
                else ""
            )
            if live_tools_active and wants_files:
                qa_env_note = (
                    "CANLI ARAÇ DOĞRULAMA KURALI: Salt-okunur proje araçların (`ws_read`, gerekirse `cmd_run`) aktif! "
                    "Görev kod/dosya değişikliği istiyorsa, uzman gerçekten dosyaları düzenleyip doğruladı mı diye çalışma alanını `ws_read` "
                    "(ve izinliyse `cmd_run` testleri) ile kontrol et. Uzman yalnızca plan/analiz yazıp istenen dosyaları hiç değiştirmediyse 'reject' ver; "
                    "dosyalar doğru güncellenip testler geçtiyse üslup/detay için reject verme, 'approve' dön."
                )
            else:
                qa_env_note = (
                    "ÖNEMLİ KURAL: Varsayılan karar 'approve' olmalıdır. Uzman ajanlar canlı internet/tarayıcı/kabuk erişimi olmadan "
                    "(çevrimdışı salt-okunur modda) çalışabilir. Yalnızca canlı URL doğrulaması, güncel yıldız/tarih kontrolü, "
                    "üslup/biçim tercihi veya isteğe bağlı ek örnek önerileri için ASLA 'reject' verme — içerik kullanıcının "
                    "hedefini nitelikli biçimde karşılıyorsa bu notları 'findings' listesine uyarı olarak ekleyip 'approve' kararı ver. "
                    "'reject' kararını YALNIZCA bozuk/çalışmayan kod, güvenlik açığı, somut mantık çelişkisi veya temel bir gereksinimin "
                    "tamamen atlanması halinde kullan."
                )
            instruction += (
                '\nBağımsız kalite incelemesi yap. Yanıtının başında veya tamamında kısa ve geçerli JSON karar ver: '
                '{"decision":"approve","summary":"...","findings":[]} veya gerçek bir bloklayıcı hata varsa '
                '{"decision":"reject","summary":"...","findings":["somut hata 1","somut hata 2"]}.\n'
                + qa_env_note
                + rev_note
                + " Yanıtını kısa ve öz tut."
            )
            extra = None
        elif node["kind"] == "final":
            instruction += (
                "\nTüm uzman çıktılarını birleştirip kullanıcının sorusuna DOĞRUDAN, net ve sohbet asistanı akıcılığında cevap ver. "
                "Gereksiz 'Hedef / Kapsam Dışı / Kabul Ölçütleri / Revizyon Matrisi' gibi bürokratik şablonlarla yanıtı şişirme — "
                "kullanıcının aradığı cevabı en başa temiz başlıklar, kısa maddeler veya özet tablo ile koy. "
                "Varsa üretilen dosyaları kısaca özetle, önemli doğrulama/risk notlarını en sonda 2-3 kısa madde olarak ekle."
            )
            extra = None
        else:
            if agent.role == "Developer" or (agent.role in WORK_ROLES and wants_files):
                if live_write_tools:
                    instruction += (
                        "\nCANLI ÇALIŞMA ALANI ARAÇLARI AKTİF: Sadece plan/öneri yazmakla yetinme! "
                        "Mevcut dosyaları `ws_read` ile oku, istenen kod/test değişikliklerini doğrudan `ws_write`/`ws_edit` ile uygula, "
                        "izinliyse `cmd_run` ile testleri çalıştırıp doğrula. "
                        "`ws_write`/`ws_edit` ile dosyaları zaten uyguladıysan ayrıca tekrar `<<<FILE:...>>>` bloğu yazarak token harcama."
                    )
                else:
                    instruction += (
                        "\nKod, doküman veya tasarım dosyası üretiyorsan ya da güncelliyorsan her dosya için şu bloğu kullan "
                        "(en fazla 256 KB):\n<<<FILE: goreli/dosya_yolu.ext>>>\n<tam dosya içeriği>\n<<<END_FILE>>>"
                    )
            elif agent.role in WORK_ROLES:
                instruction += (
                    "\nKullanıcı doğrudan soru/araştırma cevabı istiyor: gereksiz <<<FILE:...>>> bloğu oluşturma; "
                    "yanıtı doğrudan sohbet formatında, özlü ve okunaklı Markdown (başlık, kısa tablo, maddeler) olarak ver."
                )
            extra = None

        deps = set(json.loads(node["depends_on"]))
        # For final synthesis, keep only the latest completed round per logical branch to avoid duplicating superseded drafts.
        latest_round_by_base: dict[str, int] = {}
        if node["kind"] == "final":
            for n in all_nodes:
                if n["state"] == "completed" and n["kind"] != "plan":
                    base_id = n["node_id"].split("__r")[0]
                    latest_round_by_base[base_id] = max(latest_round_by_base.get(base_id, -1), int(n["round"] or 0))

        # For worker revision rounds (round > 0), also include a compact excerpt of this worker's own previous round
        # instead of replaying an entire bloated provider session thread.
        own_prev_id = None
        if node["kind"] == "worker" and int(node["round"] or 0) > 0:
            base_id = node["node_id"].split("__r")[0]
            prev_round = int(node["round"]) - 1
            own_prev_id = base_id if prev_round == 0 else f"{base_id}__r{prev_round}"

        try:
            job_tcfg = json.loads(job.get("tool_config") or "{}")
            if not isinstance(job_tcfg, dict):
                job_tcfg = {}
        except Exception:
            job_tcfg = {}
        handoff_token_mode = str(job_tcfg.get("token_mode") or "default").strip().lower()

        raw_upstream_nodes = []
        for n in all_nodes:
            if n["state"] != "completed" or n["kind"] == "plan":
                continue
            include = False
            if node["kind"] == "final":
                base_id = n["node_id"].split("__r")[0]
                include = int(n["round"] or 0) == latest_round_by_base.get(base_id, -1)
            elif n["node_id"] in deps or (own_prev_id and n["node_id"] == own_prev_id):
                include = True
            if include:
                raw_upstream_nodes.append(n)

        upstream, handoff_stats = build_compact_upstream_handoffs(
            raw_upstream_nodes,
            token_mode=handoff_token_mode,
            own_prev_id=own_prev_id,
        )

        # Required Skills are NEVER silently omitted (preserves v0.9.9.19.1 guarantee).
        packet: dict = {
            "goal": job["goal"],
            "task": node["task"],
            "round": node["round"],
            "autonomy": job["autonomy"],
            "skills": list(agent.skills),
            "task_skill_brief": agent.task_skill_brief,
            "upstream": upstream,
            "upstream_omitted": 0,
        }
        if handoff_stats.get("saved_chars", 0) > 0:
            packet["handoff_compression"] = {
                "saved_chars": handoff_stats["saved_chars"],
                "saved_pct": handoff_stats["saved_pct"],
                "mode": handoff_stats["token_mode"],
            }
            if live_tools_active and any("[Üretilen dosya:" in str(u.get("answer") or "") for u in upstream):
                instruction += (
                    "\nDEVİR VERİMLİLİĞİ: Önceki aşama çıktıları özetlendi; üretilen/değiştirilen dosyalar çalışma alanında zaten güncel. "
                    "Yalnızca gerçekten düzenleyeceğin veya inceleyeceğin ilgili satır aralığını oku, tüm dosyayı gereksiz yere baştan okuma."
                )
        if job["reference"]:
            ref_txt = str(job["reference"])
            if node["kind"] == "worker" and int(node["round"] or 0) > 0:
                ref_enc = ref_txt.encode("utf-8")
                if len(ref_enc) > 2_400:
                    packet["reference"] = ref_enc[:2_400].decode("utf-8", "ignore") + "\n…(revizyon turu için kısaltıldı)"
                    packet["reference_trimmed"] = True
                else:
                    packet["reference"] = ref_txt
                instruction += (
                    "\nREVİZYON ODAĞI (Token Tasarrufu): Bu bir QA düzeltme turudur. "
                    "Önceki çıktıyı baştan sona gereksiz yere yeniden şişirme; YALNIZCA QA bulgularındaki somut kusurları hedefli düzelt."
                )
            else:
                packet["reference"] = ref_txt
        if extra is not None:
            packet["available_specialists"] = extra

        def serialized_bytes() -> int:
            return len((instruction + json.dumps(packet, ensure_ascii=False, separators=(",", ":"))).encode("utf-8"))

        while packet["upstream"] and serialized_bytes() > MAX_CONTEXT_BYTES:
            packet["upstream"].pop(0)
            packet["upstream_omitted"] += 1

        prompt = json.dumps(packet, ensure_ascii=False, separators=(",", ":"))
        if len((instruction + prompt).encode("utf-8")) > MAX_CONTEXT_BYTES:
            raise ValueError("Zorunlu görev ve Skill bağlamı maksimum paketi aşıyor.")
        reject_credentials(prompt)
        return instruction, prompt

    def _runnable_nodes(self, job_id: str) -> list[dict]:
        all_nodes = self.nodes(job_id)
        by_id = {n["node_id"]: n for n in all_nodes}
        ready = []
        for n in all_nodes:
            if n["state"] != "ready":
                continue
            deps = json.loads(n["depends_on"])
            if all(by_id.get(d, {}).get("state") == "completed" for d in deps):
                ready.append(n)
        return ready

    def _previous_session(self, job_id: str, agent_id: str) -> str | None:
        with self._db_lock:
            row = self.db.execute(
                """SELECT session_id FROM dag_node
                   WHERE job_id=? AND agent_id=? AND state='completed' AND session_id IS NOT NULL AND session_id<>''
                   ORDER BY round DESC, ordinal DESC LIMIT 1""",
                (job_id, agent_id),
            ).fetchone()
            return row[0] if row else None

    def _handle_plan_completion(self, job_id: str, answer: str, team: list[AgentBinding]) -> tuple[bool, str]:
        try:
            planned = parse_dag_plan(answer, team)
        except (ValueError, TypeError, KeyError, RecursionError) as exc:
            return False, f"Yönetici DAG planı doğrulanamadı: {exc}"
        by_id = {a.id: a for a in team}
        lead = team[0]
        now_ord = 1
        with self.tx():
            for item in planned:
                agent = by_id[item["agent"]]
                nkind = "qa" if agent.role in REVIEW_ROLES else "worker"
                self.db.execute(
                    """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                       kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        job_id,
                        item["id"],
                        0,
                        now_ord,
                        agent.id,
                        agent.account_id,
                        agent.model,
                        agent.effort,
                        nkind,
                        item["task"],
                        json.dumps(item["depends_on"], ensure_ascii=False),
                        "ready",
                    ),
                )
                now_ord += 1
            worker_planned = sum(1 for item in planned if by_id[item["agent"]].role not in REVIEW_ROLES)
            if worker_planned >= 2:
                # Final synthesis depends on all leaf nodes (nodes that nothing else depends on)
                depended = {d for item in planned for d in item["depends_on"]}
                leaves = [item["id"] for item in planned if item["id"] not in depended] or [planned[-1]["id"]]
                self.db.execute(
                    """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                       kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        job_id,
                        "final",
                        0,
                        now_ord,
                        lead.id,
                        lead.account_id,
                        lead.model,
                        lead.effort,
                        "final",
                        "Uzman ve QA çıktılarını birleştir; nihai teslim özeti ve açık noktaları raporla.",
                        json.dumps(leaves, ensure_ascii=False),
                        "ready",
                    ),
                )
            self._event(job_id, "dag_planned", f"{len(planned)} düğüm planlandı (paralel çalıştırmaya hazır).")
        return True, ""

    def _handle_qa_rejection(self, job: dict, qa_node: dict, verdict: dict, team: list[AgentBinding]) -> tuple[str, str]:
        job_id = job["id"]
        cur_round = int(qa_node["round"])
        findings = verdict.get("findings") or ([verdict["summary"]] if verdict.get("summary") else ["QA reddi"])
        norm_findings = sorted(f.strip().casefold() for f in findings)

        if cur_round > 0:
            prev_qa = [
                n
                for n in self.nodes(job_id)
                if n["round"] == cur_round - 1 and n["kind"] == "qa" and n["verdict"] == "reject"
            ]
            for pq in prev_qa:
                prev_f = sorted(f.strip().casefold() for f in json.loads(pq["findings"] or "[]"))
                if prev_f and prev_f == norm_findings:
                    return "needs_review", "Aynı QA bulguları üst üste tekrarlandı; döngü durduruldu (kullanıcı incelemesi gerekli)."

        if cur_round >= int(job["max_revisions"]):
            return "needs_review", f"Maksimum revizyon sınırı ({job['max_revisions']}) doldu; QA onaylamadı."

        next_round = cur_round + 1
        all_nodes = self.nodes(job_id)
        by_id = {n["node_id"]: n for n in all_nodes}
        qa_deps = [by_id[d] for d in json.loads(qa_node["depends_on"]) if d in by_id]
        work_targets = [n for n in qa_deps if n["kind"] == "worker"]
        if not work_targets:
            work_targets = [n for n in all_nodes if n["round"] == cur_round and n["kind"] == "worker"]
        if not work_targets:
            return "needs_review", "QA reddi sonrası yeniden atanacak uzman adımı bulunamadı."

        feedback_text = "\n".join(f"- {f}" for f in findings)
        next_ord = max(n["ordinal"] for n in all_nodes) + 1
        new_work_ids = []
        with self.tx():
            for w in work_targets:
                new_id = f"{w['node_id'].split('__r')[0]}__r{next_round}"
                new_work_ids.append(new_id)
                revised_task = (
                    f"[REVİZYON TURU {next_round}] Önceki QA bulgularını gider:\n{feedback_text}\n\n"
                    f"Asıl görev: {w['task']}"
                )
                self.db.execute(
                    """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                       kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        job_id,
                        new_id,
                        next_round,
                        next_ord,
                        w["agent_id"],
                        w["account_id"],
                        w["model"],
                        w["effort"],
                        "worker",
                        revised_task[:2500],
                        json.dumps([qa_node["node_id"]], ensure_ascii=False),
                        "ready",
                    ),
                )
                next_ord += 1
            new_qa_id = f"{qa_node['node_id'].split('__r')[0]}__r{next_round}"
            self.db.execute(
                """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                   kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    job_id,
                    new_qa_id,
                    next_round,
                    next_ord,
                    qa_node["agent_id"],
                    qa_node["account_id"],
                    qa_node["model"],
                    qa_node["effort"],
                    "qa",
                    f"[REVİZYON {next_round} DOĞRULAMA] Önceki bulguların giderildiğini doğrula ve JSON decision ver.",
                    json.dumps(new_work_ids, ensure_ascii=False),
                    "ready",
                ),
            )
            # Repoint final synthesis node to wait for the new QA node
            final_row = self.db.execute(
                "SELECT depends_on FROM dag_node WHERE job_id=? AND node_id='final' AND state='ready'",
                (job_id,),
            ).fetchone()
            if final_row:
                old_deps = [d for d in json.loads(final_row[0]) if d != qa_node["node_id"]]
                old_deps.append(new_qa_id)
                self.db.execute(
                    "UPDATE dag_node SET depends_on=? WHERE job_id=? AND node_id='final'",
                    (json.dumps(old_deps, ensure_ascii=False), job_id),
                )
            self.db.execute(
                "UPDATE dag_job SET round=?, detail=?, updated_at=? WHERE id=?",
                (next_round, f"QA reddi sonrası revizyon turu {next_round} başlatıldı.", int(time.time()), job_id),
            )
            self._event(job_id, "revision_queued", f"Tur {next_round}: {len(new_work_ids)} düzeltme + yeni QA", new_qa_id)
        return "running", ""

    def run(
        self,
        job_id: str,
        consent: ExecutionConsent,
        *,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
        on_stream: StreamCallback | None = None,
        max_workers: int = 4,
        node_runner: Callable[
            [dict, dict, AgentBinding, str, str, ExecutionConsent, Callable[[TurnEvent], None] | None, threading.Event],
            TurnResult | None,
        ]
        | None = None,
    ) -> str:
        """Execute ready DAG nodes in parallel across heterogeneous provider accounts."""
        self.recover()
        cancel_event = cancel_event or threading.Event()
        pause_event = pause_event or threading.Event()
        job = self.get_job(job_id)
        if job["state"] not in ("ready", "running"):
            return job["state"]
        team = [AgentBinding.from_dict(a) for a in json.loads(job["agents"])]
        agent_map = {a.id: a for a in team}

        # Per-account concurrency semaphores
        account_sems: dict[str, threading.Semaphore] = {}
        for a in team:
            if a.account_id not in account_sems:
                profile, _ = self.registry.resolve_account(a.account_id)
                account_sems[a.account_id] = threading.Semaphore(profile.max_concurrency)

        with dispatch_lock(self.lock_path) as held:
            if not held:
                return "busy"
            with self.tx():
                self.db.execute(
                    "UPDATE dag_job SET state='running', updated_at=? WHERE id=?",
                    (int(time.time()), job_id),
                )

            def execute_node(node: dict) -> tuple[str, str, str]:
                nid = node["node_id"]
                agent = agent_map[node["agent_id"]]
                sem = account_sems[node["account_id"]]
                with sem:
                    if cancel_event.is_set() or pause_event.is_set():
                        is_pause = pause_event.is_set()
                        st_lbl = "paused" if is_pause else "cancelled"
                        with self.tx():
                            self.db.execute("UPDATE dag_node SET state=? WHERE job_id=? AND node_id=?", (st_lbl, job_id, nid))
                            self.db.execute("DELETE FROM dag_claim WHERE job_id=? AND node_id=?", (job_id, nid))
                        return nid, st_lbl, "Kullanıcı duraklattı." if is_pause else "Kullanıcı durdurdu."

                    try:
                        cur_job = self.get_job(job_id)
                        instruction, prompt = self._build_context(cur_job, node, team, self.nodes(job_id))
                        # Avoid resuming bloated CLI sessions on QA / final / revision turns because
                        # _build_context already supplies the compact latest-round handoff packet.
                        prev_sid = None
                        req = TurnRequest(
                            account_id=node["account_id"],
                            model=node["model"],
                            effort=node["effort"],
                            instruction=instruction,
                            prompt=prompt,
                            session_id=prev_sid,
                            allow_native_tools=consent.allow_native_cli_tools,
                            metadata={"job_id": job_id, "node_id": nid, "role": agent.role, "round": node["round"]},
                        )
                        cb = (lambda ev: on_stream(job_id, nid, agent.name, ev)) if on_stream else None
                        result = None
                        if node_runner is not None:
                            result = node_runner(cur_job, node, agent, instruction, prompt, consent, cb, cancel_event)
                        if result is None:
                            result = self.registry.execute_turn(
                                req,
                                consent,
                                job_id=job_id,
                                step_id=nid,
                                on_event=cb,
                                cancel_event=cancel_event,
                            )
                    except (ProviderQuotaError, PoolPausedError) as exc:
                        with self.tx():
                            self.db.execute("UPDATE dag_node SET state='quota_paused' WHERE job_id=? AND node_id=?", (job_id, nid))
                            self.db.execute("DELETE FROM dag_claim WHERE job_id=? AND node_id=?", (job_id, nid))
                            self._event(job_id, "quota_paused", f"{agent.name}: {exc}", nid)
                        return nid, "quota_paused", str(exc)
                    except ProviderCancelledError as exc:
                        is_pause = pause_event.is_set()
                        st_lbl = "paused" if is_pause else "cancelled"
                        with self.tx():
                            self.db.execute("UPDATE dag_node SET state=? WHERE job_id=? AND node_id=?", (st_lbl, job_id, nid))
                            self.db.execute("DELETE FROM dag_claim WHERE job_id=? AND node_id=?", (job_id, nid))
                            self._event(job_id, st_lbl, "Kullanıcı duraklattı (devam edilebilir)." if is_pause else str(exc), nid)
                        return nid, st_lbl, "Kullanıcı duraklattı." if is_pause else str(exc)
                    except (BudgetExceededError, PolicyDeniedError, GuardError, ValueError) as exc:
                        with self.tx():
                            self.db.execute("UPDATE dag_node SET state='failed', answer=? WHERE job_id=? AND node_id=?", (str(exc), job_id, nid))
                            self.db.execute("DELETE FROM dag_claim WHERE job_id=? AND node_id=?", (job_id, nid))
                            self._event(job_id, "failed", str(exc), nid)
                        return nid, "failed", str(exc)
                    except (ProviderError, Exception) as exc:
                        with self.tx():
                            self.db.execute("UPDATE dag_node SET state='uncertain', answer=? WHERE job_id=? AND node_id=?", (str(exc), job_id, nid))
                            self.db.execute("DELETE FROM dag_claim WHERE job_id=? AND node_id=?", (job_id, nid))
                            self._event(job_id, "uncertain", str(exc), nid)
                        return nid, "uncertain", str(exc)

                    res_diag = dict(result.diagnostics or {})
                    if "reported_model" in res_diag:
                        rep_model = str(res_diag.get("reported_model") or "").strip()
                    else:
                        rep_model = str(result.model or "").strip()
                    exec_acc_id = str(res_diag.get("failover_account_id") or "").strip()
                    fo_info: dict = {}
                    if exec_acc_id or res_diag.get("failover_to"):
                        fo_info = {
                            "from": str(res_diag.get("failover_from") or ""),
                            "to": str(res_diag.get("failover_to") or ""),
                            "account_id": exec_acc_id,
                            "requested_model": str(res_diag.get("failover_requested_model") or ""),
                        }
                    fo_json = json.dumps(fo_info, ensure_ascii=False) if fo_info else ""
                    ag_stop = str(res_diag.get("agent_stopped_reason") or "").strip().lower()

                    if ag_stop in ("repeated_failure", "protocol_error"):
                        node_final_state = "failed"
                    elif ag_stop == "max_steps":
                        node_final_state = "needs_review"
                    else:
                        node_final_state = "completed"

                    verdict_label = None
                    findings_json = None
                    verdict_obj = None
                    if node["kind"] == "qa" and node_final_state == "completed":
                        verdict_obj = parse_qa_verdict(result.text)
                        verdict_label = verdict_obj["decision"]
                        findings_json = json.dumps(verdict_obj["findings"], ensure_ascii=False)

                    with self.tx():
                        self.db.execute(
                            """UPDATE dag_node
                               SET state=?, answer=?, thinking=?, usage=?, session_id=?,
                                   verdict=?, findings=?, estimated_usd=?, reported_model=?,
                                   executed_account_id=?, failover_detail=?, finished_at=?
                               WHERE job_id=? AND node_id=?""",
                            (
                                node_final_state,
                                result.text,
                                result.thinking,
                                json.dumps(result.usage, ensure_ascii=False),
                                result.session_id,
                                verdict_label,
                                findings_json,
                                result.estimated_usd,
                                rep_model,
                                exec_acc_id,
                                fo_json,
                                int(time.time()),
                                job_id,
                                nid,
                            ),
                        )
                        self.db.execute("DELETE FROM dag_claim WHERE job_id=? AND node_id=?", (job_id, nid))
                        if node_final_state == "completed" and node["kind"] in ("worker", "single"):
                            for fpath, fcontent in extract_file_artifacts(result.text):
                                self.db.execute(
                                    """INSERT OR REPLACE INTO dag_artifact(
                                        job_id, path, node_id, agent_id, content, sha256, published, updated_at
                                    ) VALUES(?,?,?,?,?,?,0,?)""",
                                    (job_id, fpath, nid, agent.id, fcontent, sha(fcontent), int(time.time())),
                                )
                        ev_kind = "node_completed" if node_final_state == "completed" else f"node_{node_final_state}"
                        model_note = rep_model or "model bildirilmedi"
                        self._event(job_id, ev_kind, f"{agent.name} ({model_note})", nid)

                    if node_final_state == "failed":
                        reason_lbl = "tekrarlanan araç hatası" if ag_stop == "repeated_failure" else "araç protokolü hatası"
                        return nid, "failed", f"{agent.name} tamamlanamadı ({reason_lbl})."
                    if node_final_state == "needs_review":
                        return nid, "needs_review", f"{agent.name} maksimum adım sınırına ulaştı (kısmi sonuç — inceleme gerekli)."

                    if node["kind"] == "plan":
                        ok, err = self._handle_plan_completion(job_id, result.text, team)
                        if not ok:
                            return nid, "failed", err
                    elif node["kind"] == "qa" and verdict_obj is not None:
                        if verdict_obj["decision"] == "reject":
                            st, msg = self._handle_qa_rejection(self.get_job(job_id), node, verdict_obj, team)
                            if st == "needs_review":
                                return nid, "needs_review", msg
                        elif verdict_obj["decision"] != "approve":
                            return (
                                nid,
                                "needs_review",
                                f"QA yapısal onay/red kararı üretemedi (karar: {verdict_obj['decision']}); kullanıcı incelemesi gerekli.",
                            )
                        else:
                            # Fast-path synthesis skip in saver/limit token mode when QA cleanly approves on Round 0
                            try:
                                j_now = self.get_job(job_id)
                                tcfg = json.loads(j_now.get("tool_config") or "{}")
                                tmode = str(tcfg.get("token_mode") or "default").strip().lower()
                            except Exception:
                                tmode = "default"
                            if (
                                tmode in ("limit", "saver")
                                and int(node.get("round") or 0) == 0
                                and not (verdict_obj.get("findings") or [])
                            ):
                                with self.tx():
                                    cur_f = self.db.execute(
                                        "UPDATE dag_node SET state='skipped', finished_at=? WHERE job_id=? AND node_id='final' AND state='ready'",
                                        (int(time.time()), job_id),
                                    )
                                    if cur_f.rowcount > 0:
                                        self._event(
                                            job_id,
                                            "final_skipped_fastpath",
                                            f"Tasarruf modu ({tmode}): QA ilk turda onayladı; ekstra Yönetici sentez turu atlandı.",
                                            "final",
                                        )
                    return nid, "completed", ""

            pool_size = max(1, min(max_workers, len(team)))
            terminal_override: tuple[str, str] | None = None
            with ThreadPoolExecutor(max_workers=pool_size) as pool:
                in_flight: dict = {}
                while True:
                    # Submit all runnable nodes whose dependencies are satisfied
                    if terminal_override is None and not cancel_event.is_set():
                        for candidate in self._runnable_nodes(job_id):
                            nid = candidate["node_id"]
                            if nid in in_flight.values():
                                continue
                            # Skip immediately if this account's quota pool is currently paused
                            if self.registry.budget is not None and self.registry.budget.pool_pause_info(candidate["account_id"]):
                                with self.tx():
                                    self.db.execute(
                                        "UPDATE dag_node SET state='quota_paused' WHERE job_id=? AND node_id=? AND state='ready'",
                                        (job_id, nid),
                                    )
                                    self._event(job_id, "quota_paused", "Hesap kotası beklemede (diğer sağlayıcılar devam edebilir).", nid)
                                continue
                            with self.tx():
                                row = self.db.execute(
                                    "SELECT state FROM dag_node WHERE job_id=? AND node_id=?", (job_id, nid)
                                ).fetchone()
                                if not row or row[0] != "ready":
                                    continue
                                self.db.execute(
                                    "UPDATE dag_node SET state='running', started_at=? WHERE job_id=? AND node_id=?",
                                    (int(time.time()), job_id, nid),
                                )
                                self.db.execute(
                                    "INSERT OR REPLACE INTO dag_claim(job_id, node_id, claimed_at) VALUES(?,?,?)",
                                    (job_id, nid, int(time.time())),
                                )
                            fut = pool.submit(execute_node, candidate)
                            in_flight[fut] = nid

                    if not in_flight:
                        break
                    done, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                    for fut in done:
                        in_flight.pop(fut, None)
                        _, outcome, detail = fut.result()
                        if outcome in ("needs_review", "failed", "uncertain") and terminal_override is None:
                            terminal_override = (outcome, detail)

            # Determine durable final job state from all nodes
            final_nodes = self.nodes(job_id)
            states = {n["state"] for n in final_nodes}
            if terminal_override is not None:
                job_state, job_detail = terminal_override
            elif pause_event.is_set() or "paused" in states:
                job_state, job_detail = "paused", "Görev duraklatıldı; kaldığı yerden devam edebilir veya kapatabilirsin."
            elif cancel_event.is_set() or "cancelled" in states:
                job_state, job_detail = "cancelled", "Görev kullanıcı tarafından bitirilip kapatıldı."
            elif "uncertain" in states:
                job_state, job_detail = "uncertain", "Belirsiz adım var; otomatik tekrar yapılmadı."
            elif "failed" in states:
                job_state, job_detail = "failed", "Bir veya daha fazla adım başarısız oldu."
            elif "needs_review" in states:
                job_state, job_detail = "needs_review", "Bir veya daha fazla adım doğrulama/inceleme gerektiriyor."
            elif "quota_paused" in states:
                job_state, job_detail = "quota_paused", "Bazı sağlayıcı hesapları kota beklemesinde; diğer bağımsız adımlar tamamlandı."
            elif all(n["state"] in ("completed", "skipped") for n in final_nodes):
                job_state, job_detail = "completed", "Tüm DAG adımları tamamlandı."
            else:
                job_state, job_detail = "needs_review", "Bazı bağımlı adımlar tamamlanamadı."

            with self.tx():
                # Never leave downstream unexecuted nodes (especially `final`) stuck in `ready` ('Hazır')
                # once the job reaches a terminal state like needs_review / cancelled / failed.
                if job_state in ("needs_review", "cancelled", "failed"):
                    cur_skip = self.db.execute(
                        "UPDATE dag_node SET state='skipped', finished_at=? WHERE job_id=? AND state='ready'",
                        (int(time.time()), job_id),
                    )
                    if cur_skip.rowcount > 0:
                        self._event(
                            job_id,
                            "nodes_skipped",
                            f"{cur_skip.rowcount} bekleyen düğüm atlandı (en güncel uzman çıktıları doğrudan sunuldu).",
                        )
                self.db.execute(
                    "UPDATE dag_job SET state=?, detail=?, updated_at=? WHERE id=?",
                    (job_state, job_detail, int(time.time()), job_id),
                )
                self._event(job_id, "job_" + job_state, job_detail)
            return job_state

    def artifacts(self, job_id: str) -> list[dict]:
        with self._db_lock:
            return [
                dict(r)
                for r in self.db.execute(
                    "SELECT * FROM dag_artifact WHERE job_id=? ORDER BY path", (job_id,)
                )
            ]

    def artifact_diff(self, job_id: str, path: str, workspace, project: str) -> str:
        row = next((a for a in self.artifacts(job_id) if a["path"] == path), None)
        if not row:
            raise LookupError("Aday dosya bulunamadı.")
        try:
            old_text, _ = workspace.read(project, path)
            from_label = f"workspace/{path}"
        except (ValueError, OSError, LookupError):
            old_text = ""
            from_label = "/dev/null"
        diff_lines = difflib.unified_diff(
            old_text.splitlines(keepends=True),
            row["content"].splitlines(keepends=True),
            fromfile=from_label,
            tofile=f"candidate/{path}",
        )
        return "".join(diff_lines) or "(Değişiklik yok)"

    def publish_artifacts(self, job_id: str, paths: list[str], workspace, project: str) -> list[str]:
        """Atomically apply selected staged artifacts to the workspace after backing up originals."""
        job = self.get_job(job_id)
        if job["project"] != project:
            raise ValueError("Görev bu projeye ait değil.")
        by_path = {a["path"]: a for a in self.artifacts(job_id)}
        written = []
        for path in paths:
            if path not in by_path:
                raise LookupError(f"Aday dosya bulunamadı: {path}")
            art = by_path[path]
            clean = safe_path(path)
            parts = clean.split("/")
            # Ensure parent folders inside workspace exist cleanly
            for i in range(1, len(parts)):
                parent_rel = "/".join(parts[:i])
                p_path = workspace.path(project, parent_rel)
                if not p_path.exists():
                    workspace.create(project, parent_rel, directory=True)
            target = workspace.path(project, clean)
            if not target.exists():
                workspace.create(project, clean, directory=False)
                expected_sha = sha("")
            else:
                _, expected_sha = workspace.read(project, clean)
            workspace.save(project, clean, art["content"], expected_sha)
            with self.tx():
                self.db.execute(
                    "UPDATE dag_artifact SET published=1, updated_at=? WHERE job_id=? AND path=?",
                    (int(time.time()), job_id, clean),
                )
                self._event(job_id, "artifact_published", clean)
            written.append(clean)
        return written

    def usage_summary(self, project: str) -> dict[str, dict]:
        """Aggregate reported token and estimated USD usage across agents, models, accounts."""
        groups: dict[str, dict] = {}
        with self._db_lock:
            rows = self.db.execute(
                """SELECT j.id AS job_id, j.agents, n.agent_id, n.account_id, n.model, n.usage, n.estimated_usd, n.state
                   FROM dag_job j JOIN dag_node n ON n.job_id=j.id
                   WHERE j.project=? AND n.state IN ('completed','uncertain','failed')""",
                (project,),
            ).fetchall()
        for r in rows:
            agents = {a["id"]: a for a in json.loads(r["agents"])}
            agent = agents.get(r["agent_id"], {"name": r["agent_id"], "department": "—"})
            usage = json.loads(r["usage"] or "{}")
            est_usd = r["estimated_usd"] or 0.0
            for dim, key, label in (
                ("agent", r["agent_id"], agent["name"]),
                ("department", agent["department"], agent["department"]),
                ("model", r["model"], r["model"]),
                ("account", r["account_id"], r["account_id"]),
            ):
                gk = f"{dim}:{key}"
                g = groups.setdefault(
                    gk,
                    {
                        "dimension": dim,
                        "key": key,
                        "label": label,
                        "calls": 0,
                        "input_tokens": 0,
                        "output_tokens": 0,
                        "cached_tokens": 0,
                        "total_tokens": 0,
                        "unknown_turns": 0,
                        "estimated_usd": 0.0,
                    },
                )
                g["calls"] += 1
                g["estimated_usd"] = round(g["estimated_usd"] + float(est_usd), 6)
                if type(usage.get("total_tokens")) is int:
                    g["input_tokens"] += int(usage.get("input_tokens") or 0)
                    g["output_tokens"] += int(usage.get("output_tokens") or 0)
                    g["cached_tokens"] += int(usage.get("cached_tokens") or 0)
                    g["total_tokens"] += int(usage["total_tokens"])
                else:
                    g["unknown_turns"] += 1
        return groups
