"""PlanDraft JSON Serialization & DAG Parallel Wave Calculation.

Extracted from `polyoffice.web_server` to keep DAG draft validation/serialization
reusable and independently testable while preserving exact re-exports in `web_server.py`.
"""
from __future__ import annotations

from .auto_planner import DraftMember, DraftTask, PlanDraft
from .team import ROLE_DEPARTMENTS


def compute_dag_waves(tasks: list[dict]) -> dict[str, int]:
    """Compute 0-based parallel execution wave index for every DAG task."""
    by_id = {t["id"]: list(t.get("depends_on") or []) for t in tasks}
    memo: dict[str, int] = {}

    def wave(tid: str, seen: set[str]) -> int:
        if tid in memo:
            return memo[tid]
        if tid in seen or tid not in by_id:
            return 0
        deps = [d for d in by_id[tid] if d in by_id]
        if not deps:
            memo[tid] = 0
            return 0
        w = 1 + max(wave(d, seen | {tid}) for d in deps)
        memo[tid] = w
        return w

    for tid in by_id:
        wave(tid, set())
    return memo


def serialize_draft(draft: PlanDraft) -> dict:
    tasks = [t.to_dict() for t in draft.tasks]
    waves = compute_dag_waves(tasks)
    for t in tasks:
        t["wave"] = waves.get(t["id"], 0)
    return {
        "project": draft.project,
        "goal": draft.goal,
        "manager": draft.manager.to_dict(),
        "members": [m.to_dict() for m in draft.members],
        "tasks": tasks,
        "rationale": draft.rationale,
        "source": draft.source,
        "reference": draft.reference,
        "max_revisions": draft.max_revisions,
        "complexity": dict(draft.complexity or {}),
        "domain": dict(draft.domain or {}),
    }


def deserialize_draft(raw: dict, fallback_project: str = "") -> PlanDraft:
    if not isinstance(raw, dict):
        raise ValueError("Geçersiz plan verisi.")
    m_raw = raw.get("manager")
    if not isinstance(m_raw, dict):
        raise ValueError("Yönetici bilgisi eksik.")

    def _mk_member(item: dict) -> DraftMember:
        return DraftMember(
            temp_id=str(item.get("temp_id") or "m").strip(),
            employee_id=item.get("employee_id") or None,
            name=str(item.get("name") or "Uzman").strip(),
            role=str(item.get("role") or "Developer").strip(),
            department=str(item.get("department") or ROLE_DEPARTMENTS.get(str(item.get("role", "")), "Mühendislik")).strip(),
            account_id=str(item.get("account_id") or "mock-local").strip(),
            account_label=str(item.get("account_label") or item.get("account_id") or "Mock").strip(),
            model=str(item.get("model") or "default").strip(),
            effort=str(item.get("effort") or "default").strip() or "default",
            skills=[str(s).strip() for s in (item.get("skills") or []) if str(s).strip()],
            locked=bool(item.get("locked", False)),
            rationale=str(item.get("rationale") or ""),
            task_skill_brief=str(item.get("task_skill_brief") or "").strip()[:1200],
        )

    members = [_mk_member(x) for x in (raw.get("members") or []) if isinstance(x, dict)]
    tasks = []
    for t in raw.get("tasks") or []:
        if not isinstance(t, dict):
            continue
        tasks.append(
            DraftTask(
                id=str(t.get("id") or "").strip(),
                member_id=str(t.get("member_id") or "").strip(),
                agent_name=str(t.get("agent_name") or "").strip(),
                role=str(t.get("role") or "Developer").strip(),
                task=str(t.get("task") or "").strip(),
                depends_on=[str(d).strip() for d in (t.get("depends_on") or []) if str(d).strip()],
            )
        )

    draft = PlanDraft(
        project=str(raw.get("project") or fallback_project).strip(),
        goal=str(raw.get("goal") or "").strip(),
        manager=_mk_member(m_raw),
        members=members,
        tasks=tasks,
        rationale=str(raw.get("rationale") or ""),
        source=str(raw.get("source") or "manual"),
        reference=str(raw.get("reference") or ""),
        max_revisions=max(0, min(5, int(raw.get("max_revisions", 2)))),
        domain=dict(raw.get("domain") or {}) if isinstance(raw.get("domain"), dict) else {},
    )
    draft.validate()
    return draft
