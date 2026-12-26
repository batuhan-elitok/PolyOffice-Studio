"""Unified Global, Per-Project & Time-Range Analytics Engine for PolyOffice Studio.

Aggregates telemetry across ALL four work modes without double-counting:
- Sohbet (`chat_message` where mode='chat')
- Evrensel Agent (`chat_message` where mode='agent')
- Çoklu Ajan Ekibi (`dag_job` + `dag_node` — skips synthetic team mirror bubbles)
- Bağımsız Danışman (`observer_message`)

Supports `project="__all__"` (Global) or any single project, plus `range` (`24h`,
`7d`, `30d`, `all`) and `mode` (`all`, `chat`, `agent`, `team`, `observer`) filters.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from datetime import datetime, timedelta
import json
import time

_RANGE_SECONDS = {
    "24h": 86_400,
    "7d": 7 * 86_400,
    "30d": 30 * 86_400,
    "all": 0,
}

_MODE_LABELS = {
    "chat": "Sohbet",
    "agent": "Agent",
    "team": "Ekip (DAG)",
    "observer": "Danışman",
}


def _safe_json(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else {}
    except Exception:
        return {}


def _usage_parts(u: dict) -> tuple[int, int, int, int]:
    inp = int(u.get("input_tokens") or u.get("prompt_tokens") or 0)
    out = int(u.get("output_tokens") or u.get("completion_tokens") or 0)
    cached = int(u.get("cached_tokens") or u.get("cache_read_tokens") or 0)
    tot = int(u.get("total_tokens") or (inp + out))
    if tot < inp + out:
        tot = inp + out
    return max(0, tot), max(0, inp), max(0, out), max(0, cached)


def _bucket_add(buckets: dict[str, dict], key: str, label: str, *, tokens: int, inp: int = 0, out: int = 0, cached: int = 0, calls: int = 1, usd: float = 0.0, jobs: int = 0) -> None:
    k = str(key or "bilinmiyor").strip() or "bilinmiyor"
    lbl = str(label or k).strip() or k
    rec = buckets.get(k)
    if rec is None:
        rec = {
            "key": k,
            "label": lbl,
            "total_tokens": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "cached_tokens": 0,
            "calls": 0,
            "jobs": 0,
            "estimated_usd": 0.0,
        }
        buckets[k] = rec
    rec["total_tokens"] += max(0, int(tokens))
    rec["input_tokens"] += max(0, int(inp))
    rec["output_tokens"] += max(0, int(out))
    rec["cached_tokens"] += max(0, int(cached))
    rec["calls"] += max(0, int(calls))
    rec["jobs"] += max(0, int(jobs))
    rec["estimated_usd"] = round(rec["estimated_usd"] + float(usd or 0.0), 6)


def build_analytics(
    backend,
    project: str = "",
    *,
    range_key: str = "all",
    mode_filter: str = "all",
) -> dict:
    """Compute unified KPI, daily series, breakdowns, resumable jobs & top chats."""
    raw_proj = str(project or "").strip()
    is_global = raw_proj in ("", "__all__", "all")
    proj_filter = None if is_global else raw_proj

    rng = str(range_key or "all").strip().lower()
    if rng not in _RANGE_SECONDS:
        rng = "all"
    now_ts = int(time.time())
    since_ts = (now_ts - _RANGE_SECONDS[rng]) if _RANGE_SECONDS[rng] > 0 else 0

    mf = str(mode_filter or "all").strip().lower()
    if mf not in ("all", "chat", "agent", "team", "observer"):
        mf = "all"

    # Discover all projects across workspace, jobs, and memory
    all_projects: set[str] = set()
    try:
        for p in backend.workspace.projects():
            if p:
                all_projects.add(str(p))
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    # Accounts lookup for pretty labels
    acc_labels: dict[str, str] = {}
    for a in backend.all_accounts():
        ser = backend.serialize_account(a)
        email = str(ser.get("bound_email") or "").strip()
        kshort = str(ser.get("kind_short") or a.kind.value)
        acc_labels[a.id] = f"{email} ({kshort})" if email else (ser.get("label") or a.label)

    # 1. Team (DAG) jobs & nodes
    raw_jobs = backend.orchestrator.list_all_jobs() if is_global else backend.orchestrator.list_jobs(proj_filter)
    for rj in raw_jobs:
        if rj.get("project"):
            all_projects.add(str(rj["project"]))

    with backend._lock:
        running_ids = set(backend.job_cancels.keys())

    by_model: dict[str, dict] = {}
    by_agent: dict[str, dict] = {}
    by_account: dict[str, dict] = {}
    by_project: dict[str, dict] = {}
    by_mode: dict[str, dict] = {}
    daily_map: dict[str, dict] = {}
    active_days: set[str] = set()

    total_tokens = 0
    total_input = 0
    total_output = 0
    total_cached = 0
    total_calls = 0
    total_usd = 0.0
    total_duration_ms = 0
    duration_samples = 0
    team_node_calls = 0
    chat_turns = 0
    agent_turns = 0
    observer_turns = 0

    def _add_daily(ts: int, *, tokens: int = 0, calls: int = 0, jobs: int = 0) -> None:
        if ts <= 0:
            return
        d_key = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        active_days.add(d_key)
        slot = daily_map.get(d_key)
        if slot is None:
            slot = {"date": d_key, "label": datetime.fromtimestamp(ts).strftime("%d/%m"), "tokens": 0, "calls": 0, "jobs": 0}
            daily_map[d_key] = slot
        slot["tokens"] += max(0, int(tokens))
        slot["calls"] += max(0, int(calls))
        slot["jobs"] += max(0, int(jobs))

    jobs_out: list[dict] = []
    total_artifacts = 0

    if mf in ("all", "team"):
        for rj in raw_jobs:
            created_at = int(rj.get("created_at") or 0)
            if since_ts > 0 and created_at < since_ts:
                continue
            jid = rj["id"]
            jproj = str(rj.get("project") or "Global")
            nodes = backend.orchestrator.nodes(jid)
            arts = backend.orchestrator.artifacts(jid)
            agents_list = _safe_json(rj.get("agents")) if isinstance(rj.get("agents"), dict) else None
            try:
                agents_raw = json.loads(rj.get("agents") or "[]")
            except Exception:
                agents_raw = []
            agent_name_by_id = {
                str(a.get("id") or ""): str(a.get("name") or a.get("role") or a.get("id") or "Uzman")
                for a in agents_raw
                if isinstance(a, dict)
            }

            job_tok = 0
            completed_n = 0
            for n in nodes:
                if n.get("state") == "completed":
                    completed_n += 1
                u = _safe_json(n.get("usage"))
                ntok, ninp, nout, ncached = _usage_parts(u)
                nusd = float(n.get("estimated_usd") or 0.0)
                n_ts = int(n.get("finished_at") or n.get("started_at") or created_at)
                if n.get("started_at") and n.get("finished_at") and int(n["finished_at"]) >= int(n["started_at"]):
                    dur_ms = (int(n["finished_at"]) - int(n["started_at"])) * 1000
                    total_duration_ms += dur_ms
                    duration_samples += 1

                if ntok > 0 or n.get("state") in ("completed", "failed", "needs_review"):
                    job_tok += ntok
                    total_tokens += ntok
                    total_input += ninp
                    total_output += nout
                    total_cached += ncached
                    total_calls += 1
                    team_node_calls += 1
                    total_usd += nusd

                    mod_lbl = str(n.get("reported_model") or n.get("model") or "bilinmiyor")
                    ag_lbl = agent_name_by_id.get(str(n.get("agent_id") or "")) or str(n.get("agent_id") or "Uzman")
                    acc_id = str(n.get("executed_account_id") or n.get("account_id") or "mock-local")
                    acc_lbl = acc_labels.get(acc_id, acc_id)

                    _bucket_add(by_model, mod_lbl, mod_lbl, tokens=ntok, inp=ninp, out=nout, cached=ncached, calls=1, usd=nusd)
                    _bucket_add(by_agent, ag_lbl, ag_lbl, tokens=ntok, inp=ninp, out=nout, cached=ncached, calls=1, usd=nusd)
                    _bucket_add(by_account, acc_id, acc_lbl, tokens=ntok, inp=ninp, out=nout, cached=ncached, calls=1, usd=nusd)
                    _bucket_add(by_project, jproj, jproj, tokens=ntok, inp=ninp, out=nout, cached=ncached, calls=1, usd=nusd)
                    _bucket_add(by_mode, "team", _MODE_LABELS["team"], tokens=ntok, inp=ninp, out=nout, cached=ncached, calls=1, usd=nusd)
                    _add_daily(n_ts, tokens=ntok, calls=1)

            _bucket_add(by_project, jproj, jproj, tokens=0, calls=0, jobs=1)
            _add_daily(created_at, jobs=1)
            total_artifacts += len(arts)
            is_active = jid in running_ids
            has_incomplete = any(n.get("state") != "completed" for n in nodes) if nodes else False
            can_resume = (not is_active) and (rj.get("state") in ("paused", "quota_paused", "uncertain", "cancelled", "failed")) and has_incomplete
            jobs_out.append({
                "id": jid,
                "project": jproj,
                "goal": rj.get("goal") or "",
                "state": rj.get("state") or "ready",
                "detail": rj.get("detail") or "",
                "round": int(rj.get("round") or 0),
                "max_revisions": int(rj.get("max_revisions") or 0),
                "created_at": created_at,
                "updated_at": int(rj.get("updated_at") or created_at),
                "node_count": len(nodes),
                "completed_nodes": completed_n,
                "artifact_count": len(arts),
                "total_tokens": job_tok,
                "is_active": is_active,
                "can_resume": can_resume,
            })

    # 2. Chat, Agent & Observer messages from SQLite MemoryStore
    mem_data = backend.memory.analytics_rows(project=proj_filter, since_ts=since_ts)
    for mp in mem_data.get("projects") or []:
        all_projects.add(mp)

    top_chats_map: dict[str, dict] = {}
    for cm in mem_data.get("chat_messages") or []:
        cm_mode = str(cm.get("mode") or "chat").lower()
        # Skip synthetic team reply rows linked to a DAG job to prevent double-counting
        if cm_mode == "team" or str(cm.get("job_id") or "").strip():
            continue
        if cm_mode not in ("chat", "agent"):
            cm_mode = "chat"
        if mf not in ("all", cm_mode):
            continue

        u = _safe_json(cm.get("usage_json"))
        meta = _safe_json(cm.get("meta_json"))
        ctok, cinp, cout, ccached = _usage_parts(u)
        cusd = float(u.get("estimated_usd") or 0.0)
        ts = int(cm.get("created_at") or 0)
        cproj = str(cm.get("project") or "Global")
        dur_ms = int(meta.get("duration_ms") or 0)
        if dur_ms > 0:
            total_duration_ms += dur_ms
            duration_samples += 1

        total_tokens += ctok
        total_input += cinp
        total_output += cout
        total_cached += ccached
        total_calls += 1
        total_usd += cusd
        if cm_mode == "agent":
            agent_turns += 1
        else:
            chat_turns += 1

        mod_lbl = str(cm.get("model") or "bilinmiyor")
        acc_id = str(cm.get("account_id") or cm.get("account_label") or "bilinmiyor")
        acc_lbl = acc_labels.get(acc_id) or str(cm.get("account_label") or acc_id)

        _bucket_add(by_model, mod_lbl, mod_lbl, tokens=ctok, inp=cinp, out=cout, cached=ccached, calls=1, usd=cusd)
        _bucket_add(by_account, acc_id, acc_lbl, tokens=ctok, inp=cinp, out=cout, cached=ccached, calls=1, usd=cusd)
        _bucket_add(by_project, cproj, cproj, tokens=ctok, inp=cinp, out=cout, cached=ccached, calls=1, usd=cusd)
        _bucket_add(by_mode, cm_mode, _MODE_LABELS[cm_mode], tokens=ctok, inp=cinp, out=cout, cached=ccached, calls=1, usd=cusd)
        _add_daily(ts, tokens=ctok, calls=1)

        cid = str(cm.get("chat_id") or "")
        if cid:
            tc = top_chats_map.get(cid)
            if tc is None:
                tc = {
                    "chat_id": cid,
                    "project": cproj,
                    "title": str(cm.get("chat_title") or "Sohbet"),
                    "mode": cm_mode,
                    "calls": 0,
                    "total_tokens": 0,
                    "last_at": ts,
                }
                top_chats_map[cid] = tc
            tc["calls"] += 1
            tc["total_tokens"] += ctok
            if ts > tc["last_at"]:
                tc["last_at"] = ts

    if mf in ("all", "observer"):
        for om in mem_data.get("observer_messages") or []:
            u = _safe_json(om.get("usage_json"))
            otok, oinp, oout, ocached = _usage_parts(u)
            ousd = float(u.get("estimated_usd") or 0.0)
            ts = int(om.get("created_at") or 0)
            oproj = str(om.get("project") or "Global")
            dur_ms = int(om.get("duration_ms") or 0)
            if dur_ms > 0:
                total_duration_ms += dur_ms
                duration_samples += 1

            total_tokens += otok
            total_input += oinp
            total_output += oout
            total_cached += ocached
            total_calls += 1
            observer_turns += 1
            total_usd += ousd

            mod_lbl = str(om.get("model") or "danisman")
            _bucket_add(by_model, mod_lbl, mod_lbl, tokens=otok, inp=oinp, out=oout, cached=ocached, calls=1, usd=ousd)
            _bucket_add(by_project, oproj, oproj, tokens=otok, inp=oinp, out=oout, cached=ocached, calls=1, usd=ousd)
            _bucket_add(by_mode, "observer", _MODE_LABELS["observer"], tokens=otok, inp=oinp, out=oout, cached=ocached, calls=1, usd=ousd)
            _add_daily(ts, tokens=otok, calls=1)

    # Fill continuous daily timeline for 7d / 30d / 24h (or last 14 days for 'all')
    days_span = 1 if rng == "24h" else 7 if rng == "7d" else 30 if rng == "30d" else 14
    today_dt = datetime.fromtimestamp(now_ts).date()
    daily_series: list[dict] = []
    for offset in range(days_span - 1, -1, -1):
        d = today_dt - timedelta(days=offset)
        dk = d.strftime("%Y-%m-%d")
        daily_series.append(
            daily_map.get(dk) or {"date": dk, "label": d.strftime("%d/%m"), "tokens": 0, "calls": 0, "jobs": 0}
        )

    completed_jobs = sum(1 for j in jobs_out if j["state"] == "completed")
    success_rate = round((completed_jobs / len(jobs_out)) * 100) if jobs_out else (100 if total_calls > 0 else 0)
    cache_hit_pct = round((total_cached / max(1, total_input + total_cached)) * 100) if (total_input + total_cached) > 0 else 0
    avg_dur_ms = int(round(total_duration_ms / duration_samples)) if duration_samples > 0 else 0
    # Conservative blended API value estimate ($3 / 1M input, $12 / 1M output) minus actual paid USD
    est_market_usd = (total_input * 3.0 + total_output * 12.0) / 1_000_000.0
    est_saved_usd = round(max(0.0, est_market_usd - total_usd), 4)

    sort_desc = lambda d: sorted(d.values(), key=lambda x: (x["total_tokens"], x["calls"]), reverse=True)
    top_chats = sorted(top_chats_map.values(), key=lambda x: (x["total_tokens"], x["calls"]), reverse=True)[:12]

    return {
        "scope": "__all__" if is_global else raw_proj,
        "range": rng,
        "mode": mf,
        "projects": sorted(all_projects),
        "kpi": {
            "total_jobs": len(jobs_out),
            "completed_jobs": completed_jobs,
            "success_rate_pct": success_rate,
            "total_calls": total_calls,
            "chat_turns": chat_turns,
            "agent_turns": agent_turns,
            "observer_turns": observer_turns,
            "team_node_calls": team_node_calls,
            "total_tokens": total_tokens,
            "input_tokens": total_input,
            "output_tokens": total_output,
            "cached_tokens": total_cached,
            "cache_hit_pct": cache_hit_pct,
            "total_duration_ms": total_duration_ms,
            "avg_duration_ms": avg_dur_ms,
            "total_usd": round(total_usd, 6),
            "estimated_saved_usd": est_saved_usd,
            "total_artifacts": total_artifacts,
            "active_days": len(active_days),
        },
        "daily_series": daily_series,
        "by_project": sort_desc(by_project),
        "by_mode": sort_desc(by_mode),
        "by_model": sort_desc(by_model),
        "by_agent": sort_desc(by_agent),
        "by_account": sort_desc(by_account),
        "jobs": jobs_out,
        "top_chats": top_chats,
    }
