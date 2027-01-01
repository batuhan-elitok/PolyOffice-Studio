"""Real-Time SSE Broadcasting, LAN Route Allowlist, Token Profiles & Desktop HITL Approval Broker.

Extracted cleanly from `polyoffice.web_server` to reduce monolith coupling while preserving
exact runtime contracts and re-exports.
"""
from __future__ import annotations

import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
import queue
import re
import secrets
import threading
import time

TOKEN_MODES = ("limit", "saver", "default", "ultra")
_SMALL_TALK_PROMPT_RE = re.compile(
    r"^(?:naber|nbr|selam\w*|merhaba|slm|sa|mrb|hey|hi|hello|g[üu]nayd[ıi]n|iyi\s+(?:geceler|ak[şs]amlar|g[üu]nler)|nas[ıi]ls[ıi]n\w*|ne\s+haber|tamam|ok|okay|te[şs]ekk[üu]r\w*|sa[ğg]\s*ol\w*|eyv\w*|harika|s[üu]per|thanks|thank\s+you)[\s!?.,]*$",
    re.IGNORECASE,
)
_NABER_QUOTA_CMD_RE = re.compile(r"^(?:naber|hi)[\s!?.,]*$", re.IGNORECASE)


def is_naber_quota_command(prompt: str) -> bool:
    """Return True when the user sent standalone 'naber' or 'hi' to start/check the 5-hour quota timer."""
    return bool(_NABER_QUOTA_CMD_RE.match((prompt or "").strip()))


def format_naber_quota_reply(
    quota_snap: dict,
    *,
    account_id: str = "",
    now_ts: float | None = None,
) -> tuple[bool, bool, str]:
    """Build an exact TSİ (UTC+3) quota timer reply directly from live quota rows.

    Returns `(has_live_rows, timer_active, reply_markdown)`.
    """
    from datetime import datetime, timedelta, timezone

    tsi = timezone(timedelta(hours=3))
    now_dt = datetime.fromtimestamp(float(now_ts if now_ts is not None else time.time()), tz=tsi)
    accs = [a for a in (quota_snap.get("accounts") or []) if isinstance(a, dict)]
    target = next((a for a in accs if account_id and a.get("account_id") == account_id), None)
    if target is None and accs:
        target = next((a for a in accs if a.get("usage")), accs[0])
    usage_rows = list((target or {}).get("usage") or [])
    if not usage_rows:
        return False, False, ""

    active_lines: list[str] = []
    unstarted_pools: list[str] = []
    for row in usage_rows:
        if not isinstance(row, dict):
            continue
        win = str(row.get("window") or "")
        win_l = win.lower()
        is_5h = ("five hour" in win_l) or ("5 saat" in win_l) or ("5h" in win_l)
        if not is_5h:
            continue
        bucket = str(row.get("bucket") or "Model").strip()
        rem_raw = str(row.get("remaining") or "").strip()
        rem_m = re.search(r"(\d+)", rem_raw)
        rem_pct = int(rem_m.group(1)) if rem_m else None
        reset_raw = str(row.get("reset_at") or "").strip()
        reset_dt = None
        if reset_raw:
            try:
                iso = reset_raw[:-1] + "+00:00" if reset_raw.endswith("Z") else reset_raw
                reset_dt = datetime.fromisoformat(iso).astimezone(tsi)
            except ValueError:
                reset_dt = None
        if reset_dt is not None and reset_dt > now_dt:
            diff_min = max(1, int(round((reset_dt - now_dt).total_seconds() / 60.0)))
            hrs, mins = divmod(diff_min, 60)
            left_s = f"{hrs} sa {mins} dk" if hrs else f"{mins} dk"
            pct_s = f"%{rem_pct}" if rem_pct is not None else rem_raw
            active_lines.append(f"- **{bucket}:** {pct_s} kalan · **{reset_dt.strftime('%H:%M')} TSİ** ({left_s})")
        elif rem_pct is not None and rem_pct < 100:
            active_lines.append(f"- **{bucket}:** %{rem_pct} kalan")
        else:
            unstarted_pools.append(bucket)

    if active_lines:
        body = "Sayaçlar aktif:\n" + "\n".join(active_lines)
        if unstarted_pools:
            body += f"\n- **Henüz başlamayan:** {', '.join(unstarted_pools)} (%100)"
        return True, True, body

    if unstarted_pools:
        est_dt = now_dt + timedelta(hours=5)
        return True, False, f"Sayaç başladı — 5 saat sonra (~**{est_dt.strftime('%H:%M')} TSİ**) yenilenecek."
    return False, False, ""


def resolve_token_profile(raw_mode: str, *, prompt: str = "", effort: str = "default") -> dict:
    """Translate user-chosen token budget mode (`limit` | `saver` | `default` | `ultra`)
    into concrete context caps, output token limits, and effective reasoning effort."""
    mode = str(raw_mode or "default").strip().lower()
    if mode not in TOKEN_MODES:
        mode = "default"
    eff = str(effort or "default").strip().lower() or "default"
    is_small_talk = bool(_SMALL_TALK_PROMPT_RE.match((prompt or "").strip()))

    if is_small_talk and mode != "ultra":
        # Zero-bloat fast path for casual greetings ("naber", "selam", "hi"): skip memory, brain, history & files!
        return {
            "mode": mode,
            "small_talk": True,
            "effort": "low" if eff in ("medium", "high", "xhigh", "max") else eff,
            "chat_max_output": 384 if mode == "limit" else 512,
            "agent_max_output": 1024,
            "mem_bytes": 0,
            "hist_turns": 0,
            "hist_bytes": 0,
            "brain_notes": 0,
            "brain_bytes": 0,
            "ref_files_cap": 0,
            "team_complexity": "economy",
            "team_max_revisions": 0,
        }

    if mode == "limit":
        eff_out = "low" if eff in ("medium", "high", "xhigh", "max") else eff
        return {
            "mode": "limit",
            "small_talk": False,
            "effort": eff_out,
            "chat_max_output": 768,
            "agent_max_output": 1536,
            "mem_bytes": 0,
            "hist_turns": 2,
            "hist_bytes": 1_200,
            "brain_notes": 2,
            "brain_bytes": 900,
            "ref_files_cap": 2_000,
            "team_complexity": "economy",
            "team_max_revisions": 0,
        }
    if mode == "saver":
        eff_out = "medium" if eff in ("high", "xhigh", "max") else eff
        return {
            "mode": "saver",
            "small_talk": False,
            "effort": eff_out,
            "chat_max_output": 1536,
            "agent_max_output": 2560,
            "mem_bytes": 1_200,
            "hist_turns": 4,
            "hist_bytes": 2_600,
            "brain_notes": 2,
            "brain_bytes": 1_000,
            "ref_files_cap": 6_000,
            "team_complexity": "economy",
            "team_max_revisions": 1,
        }
    if mode == "ultra":
        eff_out = "high" if eff in ("default", "low", "medium") else eff
        return {
            "mode": "ultra",
            "small_talk": False,
            "effort": eff_out,
            "chat_max_output": 16384,
            "agent_max_output": 32768,
            "mem_bytes": 16_000,
            "hist_turns": 16,
            "hist_bytes": 24_000,
            "brain_notes": 10,
            "brain_bytes": 6_000,
            "ref_files_cap": 48_000,
            "team_complexity": "deep",
            "team_max_revisions": None,
        }
    # default (full frontier model fidelity — balanced context, high output ceiling)
    return {
        "mode": "default",
        "small_talk": False,
        "effort": eff,
        "chat_max_output": 8192,
        "agent_max_output": 16384,
        "mem_bytes": 6_000,
        "hist_turns": 8,
        "hist_bytes": 8_000,
        "brain_notes": 6,
        "brain_bytes": 3_600,
        "ref_files_cap": 24_000,
        "team_complexity": None,
        "team_max_revisions": None,
    }


_LAN_ALLOWED_SSE_EVENTS = frozenset(
    {
        "hello",
        "chat_delta",
        "chat_done",
        "chat_error",
        "chat_paused",
        "chat_stopped",
        "observer_delta",
        "observer_done",
        "observer_error",
        "account_failover",
        "job_pausing",
        "job_stopping",
        "job_started",
        "job_step",
        "job_done",
        "job_update",
        "job_updated",
        "job_error",
        "remote_updated",
    }
)
_LAN_PROJECT_SCOPED_PREFIXES = ("chat_", "observer_", "job_", "plan_", "agent_")
_LAN_STRIPPED_EVENT_KEYS = frozenset(
    {"path", "paths", "backups", "diff", "args_summary", "workspace_files", "root_id", "roots", "steps"}
)


def _sanitize_lan_sse_payload(payload: dict) -> dict:
    """Strip desktop-only filesystem paths, diffs, and backup internals before emitting to LAN."""
    clean: dict = {}
    for k, v in payload.items():
        if k in _LAN_STRIPPED_EVENT_KEYS:
            continue
        clean[k] = v
    return clean


class SSEHub:
    """Thread-safe Server-Sent Events pub/sub broadcaster with per-role/project filtering & LAN revocation."""

    def __init__(self):
        self._lock = threading.Lock()
        # queue -> (is_lan, session_token, allowed_projects: frozenset[str] | None, allow_agent_events: bool)
        self._clients: dict[queue.Queue, tuple[bool, str, frozenset[str] | None, bool]] = {}

    def subscribe(
        self,
        *,
        is_lan: bool = False,
        session_token: str = "",
        allowed_projects: list[str] | tuple[str, ...] | set[str] | frozenset[str] | None = None,
        allow_agent_events: bool = False,
    ) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=500)
        proj_set = frozenset(str(p).strip() for p in allowed_projects if str(p).strip()) if allowed_projects is not None else None
        with self._lock:
            self._clients[q] = (bool(is_lan), str(session_token or ""), proj_set, bool(allow_agent_events))
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._clients.pop(q, None)

    def revoke_lan(self, *, session_token: str | None = None) -> int:
        """Immediately evict open LAN SSE streams (all LAN streams or one specific device session)."""
        evicted: list[queue.Queue] = []
        with self._lock:
            for q, (is_lan, tok, _projs, _allow_ag) in list(self._clients.items()):
                if not is_lan:
                    continue
                if session_token is not None and tok != session_token:
                    continue
                self._clients.pop(q, None)
                evicted.append(q)
        sentinel = {"_close": True}
        for q in evicted:
            # Drain queued events so revoked client NEVER receives buffered post-revocation events!
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break
            try:
                q.put_nowait(sentinel)
            except queue.Full:
                pass
        return len(evicted)

    def publish(self, event_type: str, data: dict) -> None:
        etype = str(event_type or "message")
        payload = {"type": etype, "at": time.time(), **data}
        ev_project = str(data.get("project") or "").strip() if isinstance(data, dict) else ""
        if not ev_project and isinstance(data, dict):
            job_obj = data.get("job")
            if isinstance(job_obj, dict):
                ev_project = str(job_obj.get("project") or "").strip()
        is_proj_scoped = etype.startswith(_LAN_PROJECT_SCOPED_PREFIXES) or etype in ("chats_updated", "memory_updated", "files_updated")
        lan_payload: dict | None = None
        with self._lock:
            subs = list(self._clients.items())
        for q, (is_lan, _tok, allowed_projs, allow_ag) in subs:
            if is_lan:
                # Default-deny: desktop-only events (agent_step, agent_done, agent_approval_needed,
                # agent_fs_updated, files_updated, brain_updated, mcp_updated, providers_updated, etc.)
                # NEVER leak to LAN!
                if etype not in _LAN_ALLOWED_SSE_EVENTS:
                    if not (allow_ag and etype in ("agent_step", "agent_done", "agent_error")):
                        continue
                if allowed_projs is not None:
                    if ev_project:
                        if ev_project not in allowed_projs:
                            continue
                    elif is_proj_scoped:
                        # Fail-closed: project-restricted remote sessions NEVER receive unscoped project events
                        continue
                if lan_payload is None:
                    lan_payload = _sanitize_lan_sse_payload(payload)
                item = lan_payload
            else:
                item = payload
            try:
                q.put_nowait(item)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(item)
                except (queue.Empty, queue.Full):
                    pass


class ToolApprovalBroker:
    """Thread-safe, desktop-only Human-in-the-Loop (HITL) approval gate for high-risk Agent tools.

    Security invariants:
    - Fail-closed: timeout, cancel, pause, or backend shutdown ALWAYS denies execution.
    - Desktop-only: approval SSE events are excluded from `_LAN_ALLOWED_SSE_EVENTS` and HTTP endpoints
      deny LAN clients with HTTP 403 so remote phones can never approve host code execution.
    """

    def __init__(self, sse: SSEHub):
        self._sse = sse
        self._lock = threading.RLock()
        self._pending: dict[str, dict] = {}
        self._closed = False

    def list_pending(self) -> list[dict]:
        now = int(time.time())
        with self._lock:
            out = []
            for rec in self._pending.values():
                if rec["expires_at"] > now and not rec["ev"].is_set():
                    out.append(self._public(rec))
            out.sort(key=lambda x: x["created_at"])
            return out

    @staticmethod
    def _public(rec: dict) -> dict:
        return {
            "id": rec["id"],
            "run_id": rec["run_id"],
            "chat_id": rec["chat_id"],
            "project": rec["project"],
            "tool": rec["tool"],
            "risk": rec["risk"],
            "risk_reason": rec["risk_reason"],
            "focus": rec["focus"],
            "args_summary": rec["args_summary"],
            "created_at": rec["created_at"],
            "expires_at": rec["expires_at"],
        }

    def request(
        self,
        *,
        run_id: str,
        chat_id: str,
        project: str,
        tool: str,
        args: dict | None = None,
        args_summary: str = "",
        risk: str = "high",
        risk_reason: str = "",
        focus: str = "",
        timeout_sec: int = 180,
        cancel_event: threading.Event | None = None,
        pause_event: threading.Event | None = None,
    ) -> tuple[bool, bool, str]:
        with self._lock:
            if self._closed:
                return False, False, "Sunucu kapatıldığı için onay reddedildi."
            aid = "appr-" + secrets.token_hex(6)
            now = int(time.time())
            eff_to = max(5, min(600, int(timeout_sec or 180)))
            rec = {
                "id": aid,
                "run_id": str(run_id or "")[:64],
                "chat_id": str(chat_id or "")[:64],
                "project": str(project or "")[:120],
                "tool": str(tool or "")[:64],
                "risk": str(risk or "high"),
                "risk_reason": str(risk_reason or "")[:240],
                "focus": str(focus or "")[:240],
                "args_summary": str(args_summary or "")[:360],
                "created_at": now,
                "expires_at": now + eff_to,
                "ev": threading.Event(),
                "approved": False,
                "remember_for_run": False,
                "reason": "",
            }
            self._pending[aid] = rec
            pub = self._public(rec)

        self._sse.publish("agent_approval_needed", pub)
        deadline = time.monotonic() + eff_to
        try:
            while not rec["ev"].wait(0.12):
                if self._closed:
                    return False, False, "Sunucu kapatıldığı için onay reddedildi."
                if cancel_event is not None and cancel_event.is_set():
                    return False, False, "Görev iptal edildiği için araç onayı iptal edildi."
                if pause_event is not None and pause_event.is_set():
                    return False, False, "Görev duraklatıldığı için araç onayı iptal edildi."
                if time.monotonic() >= deadline:
                    return False, False, f"Araç onayı {eff_to} sn içinde verilmediği için güvenlik gereği reddedildi."
            return bool(rec["approved"]), bool(rec["remember_for_run"]), str(rec["reason"] or "")
        finally:
            with self._lock:
                self._pending.pop(aid, None)
            self._sse.publish(
                "agent_approval_resolved",
                {"id": aid, "run_id": rec["run_id"], "chat_id": rec["chat_id"], "approved": bool(rec["approved"])},
            )

    def decide(
        self,
        approval_id: str,
        *,
        approved: bool,
        remember_for_run: bool = False,
        reason: str = "",
    ) -> dict:
        aid = str(approval_id or "").strip()
        with self._lock:
            rec = self._pending.get(aid)
            if not rec:
                raise LookupError("Bekleyen araç onay isteği bulunamadı veya süresi doldu.")
            rec["approved"] = bool(approved)
            rec["remember_for_run"] = bool(approved and remember_for_run)
            rec["reason"] = str(reason or "").strip()[:240]
            rec["ev"].set()
            return {
                "id": aid,
                "approved": rec["approved"],
                "remember_for_run": rec["remember_for_run"],
                "pending": self.list_pending(),
            }

    def close(self) -> None:
        with self._lock:
            self._closed = True
            for rec in self._pending.values():
                rec["approved"] = False
                rec["reason"] = "Sunucu kapatıldı."
                rec["ev"].set()
            self._pending.clear()


_LAN_GET_EXACT = frozenset(
    {
        "/",
        "/index.html",
        "/favicon.ico",
        "/api/events",
        "/api/bootstrap",
        "/api/remote/status",
        "/api/policy",
        "/api/skills",
        "/api/jobs",
        "/api/files",
        "/api/files/read",
        "/api/observer",
        "/api/analytics",
        "/api/chats",
        "/api/memory",
        "/api/brain/notes",
        "/api/brain/graph",
        "/api/search",
        "/api/quota/live",
    }
)
_LAN_GET_PREFIXES = (
    "/assets/",
    "/api/jobs/",
    "/api/chats/",
    "/api/brain/note/",
    "/api/attachments/",
    "/api/observer/",
)
_LAN_POST_EXACT = frozenset(
    {
        "/api/chats",
        "/api/compare",
        "/api/observer/ask",
        "/api/observer/clear",
        "/api/observer/advisors",
        "/api/observer/threads",
        "/api/attachments/upload",
    }
)


def _is_lan_route_allowed(method: str, path: str) -> bool:
    """Default-deny explicit allowlist for Phone / LAN companion sessions.

    Any administrative, mutation, Agent, approval, diagnostic, file-write, account,
    policy, DELETE, or newly added endpoint stays denied (HTTP 403) on LAN unless
    explicitly allowed here.
    """
    m = str(method or "").upper()
    p = str(path or "")
    if m == "GET":
        if p in _LAN_GET_EXACT:
            return True
        return any(p.startswith(pref) for pref in _LAN_GET_PREFIXES)
    if m == "POST":
        if p in _LAN_POST_EXACT:
            return True
        if p.startswith("/api/chats/"):
            rest = p[len("/api/chats/") :]
            parts = rest.split("/")
            if len(parts) == 2 and parts[0] and parts[1] in ("send", "pause", "stop", "update", "fork", "adopt-compare", "suggest-next"):
                return True
            return False
        if p.startswith("/api/jobs/"):
            rest = p[len("/api/jobs/") :]
            parts = rest.split("/")
            if len(parts) == 2 and parts[0] and parts[1] in ("pause", "terminate", "stop"):
                return True
            return False
        if p.startswith("/api/observer/"):
            rest = p[len("/api/observer/") :]
            parts = rest.split("/")
            if len(parts) == 2 and parts[0] and parts[1] == "cancel":
                return True
            if len(parts) == 3 and parts[0] in ("threads", "advisors") and parts[1] and parts[2] in ("update", "delete"):
                return True
            return False
        return False
    return False


def collect_live_quotas(backend, kind_short_map: dict) -> dict:
    """Return immediate structured per-account quota, daily usage, and reset metadata.

    Deduplicates CLI profiles that resolve to the exact same `(kind, bound_email)` session
    (e.g. multiple Antigravity profiles sharing one OS-level `agy` login) so identical
    quota cards never appear twice.
    """
    from .budget_guard import ProviderKind

    accounts = [a for a in backend.all_accounts() if a.kind is not ProviderKind.MOCK]
    rows: list[dict] = []
    seen_session_idx: dict[tuple[str, str], int] = {}
    latest_ts = 0
    for acc in accounts:
        ser = backend.serialize_account(acc)
        h = ser.get("health") or {}
        checked_at = int(h.get("quota_checked_at") or h.get("checked_at") or 0)
        if checked_at > latest_ts:
            latest_ts = checked_at
        bound_email = str(ser.get("bound_email") or "").strip()
        row = {
            "account_id": acc.id,
            "label": ser.get("label") or acc.label,
            "bound_email": bound_email,
            "kind": acc.kind.value,
            "kind_short": ser.get("kind_short") or kind_short_map.get(acc.kind, acc.kind.value),
            "is_paid_api": bool(acc.is_paid_api),
            "healthy": h.get("ok"),
            "usage": list(h.get("usage") or []),
            "limits": dict(h.get("limits") or {}),
            "daily_calls": int((ser.get("today") or {}).get("calls") or 0),
            "max_daily_calls": int(acc.max_daily_calls or 0),
            "daily_tokens": int((ser.get("today") or {}).get("tokens") or 0),
            "daily_usd": float((ser.get("today") or {}).get("usd") or 0.0),
            "max_daily_usd": float(acc.max_daily_usd or 0.0),
            "checked_at": checked_at,
            "merged_profiles": 1,
        }
        dedup_key = (acc.kind.value, bound_email.lower()) if bound_email else None
        if dedup_key and dedup_key in seen_session_idx:
            prev = rows[seen_session_idx[dedup_key]]
            prev["daily_calls"] += row["daily_calls"]
            prev["daily_tokens"] += row["daily_tokens"]
            prev["daily_usd"] = round(prev["daily_usd"] + row["daily_usd"], 6)
            prev["merged_profiles"] = int(prev.get("merged_profiles") or 1) + 1
            if (row["usage"] and not prev["usage"]) or (row["checked_at"] > prev["checked_at"] and row["usage"]):
                prev["usage"] = row["usage"]
                prev["checked_at"] = row["checked_at"]
            continue
        if dedup_key:
            seen_session_idx[dedup_key] = len(rows)
        rows.append(row)
    return {
        "accounts": rows,
        "checked_at": latest_ts,
        "server_ts": int(time.time()),
        "refreshing": bool(backend._quota_refresh_inflight),
    }


def run_live_quota_refresh(
    backend,
    kind_short_map: dict,
    *,
    account_ids: list[str] | None = None,
    force: bool = False,
    publish: bool = True,
) -> dict:
    """Fast parallel quota refresh for active subscription CLI providers (zero CMD popups)."""
    from concurrent.futures import ThreadPoolExecutor
    from .budget_guard import ProviderKind

    net_mode = backend._network_mode()
    if not backend.enabled or net_mode == "offline" or (net_mode == "limit" and not force):
        return collect_live_quotas(backend, kind_short_map)
    now_m = time.monotonic()
    with backend._lock:
        if not force and (backend._quota_refresh_inflight or (now_m - backend._last_quota_refresh_ts) < 3.0):
            return collect_live_quotas(backend, kind_short_map)
        backend._quota_refresh_inflight = True
        backend._last_quota_refresh_ts = now_m

    target_set = set(account_ids) if account_ids else None
    cli_kinds = (ProviderKind.ANTIGRAVITY_CLI, ProviderKind.CODEX_CLI, ProviderKind.GEMINI_CLI, ProviderKind.CLAUDE_CLI)
    candidates = [
        a for a in backend.all_accounts()
        if a.enabled and a.kind in cli_kinds and (target_set is None or a.id in target_set)
    ]

    # Deduplicate identical CLI profiles (e.g. 2 Antigravity accounts sharing the same active `agy` CLI)
    grouped: dict[tuple[str, str], list] = {}
    for acc in candidates:
        gkey = (acc.kind.value, str(getattr(acc, "profile_dir", "") or "").strip().lower())
        grouped.setdefault(gkey, []).append(acc)

    def _probe_group(accs: list) -> None:
        lead = accs[0]
        try:
            adapter = backend.registry._adapters.get(lead.kind)
            if adapter is not None and hasattr(adapter, "refresh_usage_only"):
                usage_rows = adapter.refresh_usage_only(lead)
                if usage_rows is not None:
                    if not usage_rows and not force:
                        return
                    now_ts = int(time.time())
                    with backend._lock:
                        for a in accs:
                            prev_h = dict(backend.health_cache.get(a.id) or {})
                            if usage_rows:
                                prev_h["usage"] = list(usage_rows)
                            prev_h["quota_checked_at"] = now_ts
                            prev_h["checked_at"] = now_ts
                            if "ok" not in prev_h:
                                prev_h["ok"] = True
                            backend.health_cache[a.id] = prev_h
                    return
            backend.check_account_health(lead.id, publish=False, force_models=False)
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    try:
        groups = list(grouped.values())
        if groups:
            with ThreadPoolExecutor(max_workers=min(4, len(groups))) as pool:
                list(pool.map(_probe_group, groups))
    finally:
        with backend._lock:
            backend._quota_refresh_inflight = False
            backend._last_quota_refresh_ts = time.monotonic()

    snap = collect_live_quotas(backend, kind_short_map)
    if publish:
        backend.sse.publish("quota_updated", snap)
    return snap
