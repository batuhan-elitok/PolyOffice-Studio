"""Real-Time SSE Broadcasting, LAN Route Allowlist, Token Profiles & Desktop HITL Approval Broker.

Extracted cleanly from `polyoffice.web_server` to reduce monolith coupling while preserving
exact runtime contracts and re-exports.
"""
from __future__ import annotations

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
            "chat_max_output": 8192,
            "agent_max_output": 8192,
            "mem_bytes": 12_000,
            "hist_turns": 14,
            "hist_bytes": 14_000,
            "brain_notes": 8,
            "brain_bytes": 4_800,
            "ref_files_cap": 36_000,
            "team_complexity": "deep",
            "team_max_revisions": None,
        }
    # default (balanced)
    return {
        "mode": "default",
        "small_talk": False,
        "effort": eff,
        "chat_max_output": 4096,
        "agent_max_output": 8192,
        "mem_bytes": 4_000,
        "hist_turns": 6,
        "hist_bytes": 5_000,
        "brain_notes": 5,
        "brain_bytes": 2_400,
        "ref_files_cap": 16_000,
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
        "job_updated",
        "job_error",
        "remote_updated",
    }
)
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
                if allowed_projs is not None and ev_project and ev_project not in allowed_projs:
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
            if len(parts) == 2 and parts[0] and parts[1] in ("send", "pause", "stop", "update", "fork", "adopt-compare"):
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
            return False
        return False
    return False
