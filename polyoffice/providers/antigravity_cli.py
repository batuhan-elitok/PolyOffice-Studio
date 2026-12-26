"""Google Antigravity CLI (`agy`) adapter — live models, live quota, and NDJSON streaming.

Supports Gemini 4 Neon / Carbon / Hydrogen, Orchestrator models, and partner
Claude 5.5 Opus / Sonnet models exposed by the user's official local `agy.exe`.
Uses documented official `agy models`, `agy usage`, and `agy --print --output-format stream-json`
inside Windows Job Object (`ProcessTreeGuard`).
"""
import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from contextlib import contextmanager
import json
import os
import queue
import re
import subprocess
import tempfile
import threading
import time

from ..budget_guard import AccountProfile, ProviderKind
from .base import (
    EventCallback,
    HealthStatus,
    ModelSpec,
    ProviderAuthError,
    ProviderBlockedError,
    ProviderCancelledError,
    ProviderQuotaError,
    ProviderUncertainError,
    TurnEvent,
    TurnRequest,
    TurnResult,
    check_output_safety,
    normalize_usage,
    safe_emit,
    validate_turn_request,
)
from .process_guard import (
    INSTALL_HINTS,
    MAX_STDERR_CAPTURE,
    MAX_STDOUT_BYTES,
    ProcessTreeGuard,
    cli_sandbox_cwd,
    probe_cli_version,
    resolve_cli_command,
    run_streaming_cli,
    sanitized_cli_env,
    silent_windows_popen_kwargs,
)

# Exact fallback catalog matching `agy.exe models` v1.5.x slugs
ANTIGRAVITY_CLI_MODELS = (
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh)", ("xhigh", "high", "medium", "low"), 1_048_576, True),
    ("gemini-4-neon-high", "Gemini 4 Neon (High)", ("high", "xhigh", "medium", "low"), 1_048_576, True),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium)", ("medium", "high", "low", "xhigh"), 1_048_576, True),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low)", ("low", "medium", "high", "xhigh"), 1_048_576, True),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High)", ("high", "medium", "low"), 1_048_576, True),
    ("gemini-4-carbon-medium", "Gemini 4 Carbon (Medium)", ("medium", "high", "low"), 1_048_576, True),
    ("gemini-4-hydrogen-high", "Gemini 4 Hydrogen (High)", ("high", "xhigh", "medium", "low"), 1_048_576, True),
    ("gemini-4-hydrogen-medium", "Gemini 4 Hydrogen (Medium)", ("medium", "high", "low"), 1_048_576, False),
    ("claude-opus-5-5-high", "Claude Opus 5.5 (High)", ("high", "medium", "low"), 200_000, True),
    ("claude-opus-5-5-medium", "Claude Opus 5.5 (Medium)", ("medium", "high", "low"), 200_000, True),
    ("claude-sonnet-5-5-high", "Claude Sonnet 5.5 (High)", ("high", "medium", "low"), 200_000, True),
    ("claude-sonnet-5-5-medium", "Claude Sonnet 5.5 (Medium)", ("medium", "high", "low"), 200_000, True),
    ("default", "Antigravity CLI Varsayılan", ("default",), None, True),
)

_TIER_SUFFIXES = ("-low", "-medium", "-high", "-xhigh", "-max", "-ultra")
_TIERED_BASES = (
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
    "gemini-helium",
    "claude-opus-5-5",
    "claude-sonnet-5-5",
)


def resolve_agy_model_flag(model: str, effort: str) -> str | None:
    """Resolve model + effort into exact official `agy --model` slug (future-proof for any tiered slug)."""
    if not model or model == "default":
        return None
    low = model.strip()
    valid_tiers = ("low", "medium", "high", "xhigh", "max", "ultra")
    if low in _TIERED_BASES and effort in valid_tiers:
        if low.startswith(("claude-", "gemini-4-carbon")) and effort in ("xhigh", "max", "ultra"):
            effort = "high"
        return f"{low}-{effort}"
    for suf in _TIER_SUFFIXES:
        if low.endswith(suf) and effort in valid_tiers:
            base = low[: -len(suf)]
            if base in _TIERED_BASES or base.startswith(("gemini-", "claude-", "gpt-")):
                if (base.startswith("claude-") or "carbon" in base) and effort in ("xhigh", "max", "ultra"):
                    effort = "high"
                return f"{base}-{effort}"
    return low


def parse_agy_models_output(text: str) -> list[ModelSpec]:
    """Parse tab-separated `<slug>\\t<display_name>` lines from `agy models` (future-proof)."""
    specs: list[ModelSpec] = []
    seen = set()
    raw_rows: list[tuple[str, str]] = []
    tiers_by_base: dict[str, set[str]] = {}
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or "\t" not in line:
            continue
        slug, display = line.split("\t", 1)
        slug = slug.strip()
        display = display.strip()
        if not slug or slug in seen or " " in slug:
            continue
        seen.add(slug)
        raw_rows.append((slug, display))
        for t in ("ultra", "max", "xhigh", "high", "medium", "low"):
            if slug.endswith(f"-{t}"):
                tiers_by_base.setdefault(slug[: -(len(t) + 1)], set()).add(t)
                break

    tier_rank = ("high", "medium", "low", "xhigh", "max", "ultra")
    for slug, display in raw_rows:
        is_claude = slug.startswith("claude-")
        own_tier = next((t for t in ("ultra", "max", "xhigh", "high", "medium", "low") if slug.endswith(f"-{t}")), None)
        base = slug[: -(len(own_tier) + 1)] if own_tier else slug
        discovered = tiers_by_base.get(base)
        if discovered:
            base_efforts = tuple(t for t in tier_rank if t in discovered)
        elif is_claude or "carbon" in slug:
            base_efforts = ("high", "medium", "low")
        elif "neon" in slug or "hydrogen" in slug:
            base_efforts = ("high", "medium", "low", "xhigh")
        else:
            base_efforts = ("default",)
        # Put the slug's own explicit tier first so selecting `-high` never silently promotes to `xhigh`.
        if own_tier and own_tier in base_efforts:
            efforts = (own_tier, *(e for e in base_efforts if e != own_tier))
        else:
            efforts = base_efforts
        specs.append(
            ModelSpec(
                id=slug,
                provider=ProviderKind.ANTIGRAVITY_CLI,
                display_name=display or slug,
                efforts=efforts,
                supports_streaming=True,
                supports_thinking=True,
                supports_tools=False,
                context_window=200_000 if is_claude else 1_048_576,
                source="agy_live_models",
            )
        )
    return specs


def parse_agy_usage_output(text: str) -> list[dict]:
    """Parse tab-separated quota rows from `agy usage`."""
    rows = []
    for raw_line in (text or "").splitlines():
        parts = [p.strip() for p in raw_line.split("\t")]
        if len(parts) >= 3 and parts[2].endswith("%"):
            rows.append(
                {
                    "bucket": parts[0],
                    "window": parts[1],
                    "remaining": parts[2],
                    "reset_at": parts[3] if len(parts) > 3 else "",
                }
            )
    return rows


_EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")


def parse_agy_login_status_email(text: str) -> str:
    """Extract the currently signed-in email from `agy login --status` output."""
    if not text:
        return ""
    m = _EMAIL_RE.search(text)
    return m.group(1).strip() if m else ""


def _run_agy_subcommand(cmd_prefix: list[str], *subargs: str, timeout: float = 12.0) -> tuple[int, str]:
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": timeout,
        "check": False,
        "env": sanitized_cli_env(strip_api_keys=True),
        **silent_windows_popen_kwargs(),
    }
    try:
        proc = subprocess.run([*cmd_prefix, *subargs], **kwargs)
        combined = (proc.stdout or b"") + (b"\n" + proc.stderr if proc.stderr else b"")
        return proc.returncode, combined.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def _classify_agy_stderr(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("not authenticated", "login required", "authenticate", "unauthorized", "401", "sign in")):
        return "agy_auth_error"
    if any(k in low for k in ("quota", "rate limit", "resource_exhausted", "429", "capacity", "limit exceeded")):
        return "agy_quota_limit"
    if any(k in low for k in ("network", "econnrefused", "timed out", "enotfound")):
        return "agy_network_error"
    return "agy_cli_error"


class AntigravityStreamSession:
    """Persistent multi-turn `agy --input-format stream-json --output-format stream-json` worker.

    Keeps a SINGLE console-free `agy.exe` process alive inside `ProcessTreeGuard` across all
    ReAct turns of an Agent run, cutting Turn 2+ cold-start latency from ~3.5-5s down to ~0.2s
    while tearing down the entire process tree deterministically on completion, cancel, or error.
    """

    def __init__(
        self,
        argv: list[str],
        *,
        resolved_model: str,
        workdir: str | None = None,
    ) -> None:
        self._argv = list(argv)
        self._resolved_model = resolved_model
        self._workdir = workdir
        self._lock = threading.Lock()
        self._closed = False
        self._started = False
        self._cwd_cm = None
        self._guard: ProcessTreeGuard | None = None
        self._proc: subprocess.Popen | None = None
        self._job_protected = False
        self._stdout_q: queue.Queue[bytes | None] = queue.Queue()
        self._stderr_chunks: list[bytes] = []
        self._stderr_bytes = 0
        self._stderr_cursor = 0
        self._last_activity = time.monotonic()
        self._t_out: threading.Thread | None = None
        self._t_err: threading.Thread | None = None
        self.session_id: str = ""
        self.model: str = resolved_model
        self.model_reported: bool = False
        self.turn_count: int = 0

    def is_usable(self) -> bool:
        if self._closed:
            return False
        if not self._started:
            return True
        return self._proc is not None and self._proc.poll() is None

    def _ensure_started(self) -> None:
        if self._started:
            if self._proc is None or self._proc.poll() is not None:
                raise ProviderUncertainError("Kalıcı Antigravity CLI oturumu kapandı.", reason="persistent_session_closed")
            return
        if self._closed:
            raise ProviderUncertainError("Kalıcı Antigravity CLI oturumu kapatıldı.", reason="persistent_session_closed")

        self._cwd_cm = cli_sandbox_cwd(ProviderKind.ANTIGRAVITY_CLI, self._workdir)
        cwd = self._cwd_cm.__enter__()
        env = sanitized_cli_env(strip_api_keys=True)
        kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": cwd,
            "env": env,
            "bufsize": 0,
        }
        if os.name == "nt":
            kwargs.update(silent_windows_popen_kwargs())
        else:
            kwargs["start_new_session"] = True

        self._guard = ProcessTreeGuard()
        try:
            self._proc = subprocess.Popen(self._argv, **kwargs)
        except OSError as exc:
            self.close()
            raise ProviderUncertainError(
                f"Antigravity CLI kalıcı oturumu başlatılamadı ({type(exc).__name__}).",
                reason="cli_spawn_failed",
            ) from None

        job_assigned = self._guard.assign(self._proc)
        self._job_protected = bool(self._guard.active_job_object and job_assigned)
        self._started = True
        self._last_activity = time.monotonic()

        def _read_stdout():
            try:
                assert self._proc is not None and self._proc.stdout is not None
                while True:
                    line = self._proc.stdout.readline(256 * 1024)
                    if not line:
                        break
                    self._last_activity = time.monotonic()
                    self._stdout_q.put(line)
            except OSError:
                pass
            finally:
                self._stdout_q.put(None)

        def _read_stderr():
            try:
                assert self._proc is not None and self._proc.stderr is not None
                while True:
                    chunk = self._proc.stderr.read(4096)
                    if not chunk:
                        break
                    self._last_activity = time.monotonic()
                    if self._stderr_bytes < MAX_STDERR_CAPTURE:
                        take = chunk[: MAX_STDERR_CAPTURE - self._stderr_bytes]
                        self._stderr_chunks.append(take)
                        self._stderr_bytes += len(take)
            except OSError:
                pass

        self._t_out = threading.Thread(target=_read_stdout, daemon=True, name="po-agy-stream-out")
        self._t_err = threading.Thread(target=_read_stderr, daemon=True, name="po-agy-stream-err")
        self._t_out.start()
        self._t_err.start()

    def send_turn(
        self,
        request: TurnRequest,
        *,
        on_event: EventCallback | None = None,
        cancel_event=None,
    ) -> TurnResult:
        validate_turn_request(request)
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError("İşlem başlatılmadan iptal edildi.", reason="cancelled_before_start")

        with self._lock:
            self._ensure_started()
            assert self._proc is not None and self._proc.stdin is not None
            guard_prefix = (
                ""
                if (request.allow_native_tools or self.turn_count > 0)
                else "Do not invoke your own built-in CLI shell, browser, or file tools directly. Respond only with text/JSON (or the prompt's <<<TOOL_CALL>>> / <<<FILE:...>>> protocol blocks when requested).\n"
            )
            combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"
            stdin_payload = json.dumps({"event": "user", "message": {"content": combined}}, ensure_ascii=False) + "\n"
            self._stderr_cursor = len(self._stderr_chunks)
            self._last_activity = time.monotonic()

            try:
                self._proc.stdin.write(stdin_payload.encode("utf-8"))
                self._proc.stdin.flush()
            except OSError as exc:
                self.close()
                raise ProviderUncertainError(
                    f"Antigravity CLI kalıcı akışına yazılamadı ({type(exc).__name__}).",
                    reason="persistent_write_failed",
                ) from None

            state = {
                "session_id": self.session_id or request.session_id or "",
                "model": self.model or self._resolved_model or request.model,
                "model_reported": self.model_reported,
                "chunks": [],
                "thinking": [],
                "result_text": "",
                "usage": {},
                "done": False,
                "failed": False,
                "error_msg": "",
            }

            def _capture_usage(u: dict):
                if not isinstance(u, dict) or not u:
                    return
                usage = normalize_usage(
                    {
                        "input_tokens": u.get("input_tokens") or u.get("prompt_tokens"),
                        "output_tokens": u.get("output_tokens") or u.get("completion_tokens") or u.get("candidates_tokens"),
                        "cached_tokens": u.get("cached_tokens") or u.get("cache_read_tokens") or u.get("cache_read_input_tokens"),
                        "reasoning_tokens": u.get("reasoning_tokens") or u.get("thinking_tokens") or u.get("thoughts_tokens"),
                        "total_tokens": u.get("total_tokens"),
                    },
                    cached_is_subset=False,
                )
                if usage:
                    state["usage"] = usage
                    safe_emit(on_event, TurnEvent("usage", usage=usage))

            def _capture_session(sid):
                if isinstance(sid, str) and sid and sid != state["session_id"]:
                    state["session_id"] = sid
                    self.session_id = sid
                    safe_emit(on_event, TurnEvent("session", session_id=sid))

            def _handle_line(raw_line: bytes):
                line = raw_line.strip()
                if not line:
                    return
                try:
                    ev = json.loads(line.decode("utf-8", "strict"))
                except (ValueError, UnicodeError):
                    return
                if not isinstance(ev, dict):
                    return
                _capture_session(ev.get("session_id") or ev.get("conversation_id"))
                if isinstance(ev.get("model"), str) and ev["model"]:
                    state["model"] = ev["model"]
                    state["model_reported"] = True
                    self.model = ev["model"]
                    self.model_reported = True

                etype = str(ev.get("event") or ev.get("type") or "").lower()
                if etype == "init":
                    init_obj = ev.get("init") if isinstance(ev.get("init"), dict) else {}
                    _capture_session(init_obj.get("conversation_id"))
                    if isinstance(init_obj.get("model"), str) and init_obj["model"]:
                        state["model"] = init_obj["model"]
                        state["model_reported"] = True
                        self.model = init_obj["model"]
                        self.model_reported = True
                    safe_emit(on_event, TurnEvent("progress", detail="agy_init", model=state["model"]))
                elif etype == "step_update":
                    su = ev.get("step_update") if isinstance(ev.get("step_update"), dict) else ev
                    _capture_session(su.get("conversation_id"))
                    td = su.get("text_delta")
                    if isinstance(td, str) and td:
                        state["chunks"].append(td)
                        safe_emit(on_event, TurnEvent("text_delta", text=td))
                    th = su.get("thinking_delta") or su.get("thinking") or su.get("thought")
                    if isinstance(th, str) and th:
                        state["thinking"].append(th)
                        safe_emit(on_event, TurnEvent("thinking_delta", text=th))
                    if isinstance(su.get("usage"), dict):
                        _capture_usage(su["usage"])
                    if su.get("step_type") == "tool" and su.get("tool_name"):
                        safe_emit(on_event, TurnEvent("progress", detail=f"tool:{su['tool_name']}"))
                elif etype in ("delta", "text_delta", "message", "assistant", "content"):
                    text = ev.get("delta") or ev.get("text") or ev.get("content")
                    if isinstance(text, str) and text:
                        state["chunks"].append(text)
                        safe_emit(on_event, TurnEvent("text_delta", text=text))
                    thought = ev.get("thinking") or ev.get("thought")
                    if isinstance(thought, str) and thought:
                        state["thinking"].append(thought)
                        safe_emit(on_event, TurnEvent("thinking_delta", text=thought))
                elif etype in ("thinking", "thinking_delta", "thought"):
                    thought = ev.get("delta") or ev.get("text") or ev.get("thinking") or ev.get("content")
                    if isinstance(thought, str) and thought:
                        state["thinking"].append(thought)
                        safe_emit(on_event, TurnEvent("thinking_delta", text=thought))
                elif etype in ("error", "failed"):
                    state["failed"] = True
                    msg = ev.get("message") or ev.get("error") or ""
                    state["error_msg"] = str(msg)[:240]
                elif etype in ("result", "completed", "done") or ("response" in ev and not etype):
                    state["done"] = True
                    res_obj = ev.get("result") if isinstance(ev.get("result"), dict) else ev
                    _capture_session(res_obj.get("conversation_id") or res_obj.get("session_id"))
                    status_val = str(res_obj.get("status", "ok")).lower()
                    if res_obj.get("is_error") is True or status_val in ("error", "failed", "canceled", "interrupted", "invalid"):
                        state["failed"] = True
                        state["error_msg"] = str(res_obj.get("error") or res_obj.get("message") or status_val)[:240]
                    text = (
                        res_obj.get("response")
                        or (res_obj.get("result") if isinstance(res_obj.get("result"), str) else None)
                        or res_obj.get("text")
                    )
                    if isinstance(text, str) and text:
                        state["result_text"] = text
                    _capture_usage(res_obj.get("usage") or res_obj.get("stats") or {})

            deadline = time.monotonic() + request.timeout_seconds
            eff_low = str(request.effort or "default").lower()
            idle_cap = float(min(request.timeout_seconds, 150 if eff_low in ("high", "xhigh", "max", "ultra") else 105))
            turn_bytes = 0
            eof_hit = False

            while not state["done"]:
                if cancel_event is not None and cancel_event.is_set():
                    self.close()
                    raise ProviderCancelledError("CLI turu kullanıcı tarafından durduruldu.", reason="user_cancelled")
                now_m = time.monotonic()
                if now_m >= deadline:
                    self.close()
                    raise ProviderUncertainError("CLI turu zaman aşımına uğradı; otomatik tekrar yok.", reason="cli_timeout")
                if idle_cap > 0.0 and (now_m - self._last_activity) >= idle_cap:
                    self.close()
                    raise ProviderUncertainError(
                        f"CLI süreci {int(idle_cap)} sn boyunca hiç çıktı vermediği için durduruldu (sessiz takılma koruması).",
                        reason="cli_idle_timeout",
                    )
                try:
                    raw_line = self._stdout_q.get(timeout=0.05)
                except queue.Empty:
                    continue
                if raw_line is None:
                    eof_hit = True
                    break
                turn_bytes += len(raw_line)
                if turn_bytes > MAX_STDOUT_BYTES:
                    self.close()
                    raise ProviderUncertainError("CLI çıktı sınırı aşıldı.", reason="cli_output_limit")
                _handle_line(raw_line)

            turn_stderr = b"".join(self._stderr_chunks[self._stderr_cursor :]).decode("utf-8", "replace")
            diag = _classify_agy_stderr(turn_stderr + " " + state["error_msg"])
            if diag == "agy_auth_error":
                self.close()
                raise ProviderAuthError("Antigravity CLI oturumu açık değil. Terminalde `agy` çalıştırıp giriş yapın.", reason=diag)
            if diag == "agy_quota_limit":
                self.close()
                raise ProviderQuotaError("Antigravity CLI kota/kapasite sınırına ulaştı.", reason=diag, retryable=True)

            final_text = "".join(state["chunks"]).strip() or state["result_text"].strip()
            if state["failed"] or (not state["done"] and not final_text):
                rc_val = self._proc.poll() if self._proc is not None else -1
                self.close()
                raw_hint = state["error_msg"] or (turn_stderr.strip().splitlines()[0] if turn_stderr.strip() else "")
                err_hint = f" — {raw_hint[:200]}" if raw_hint else ""
                raise ProviderUncertainError(
                    f"Antigravity CLI kalıcı turu tamamlanmadı (kod={rc_val}, tanı={diag}){err_hint}.",
                    reason=diag,
                    diagnostics={"exit_code": rc_val, "diagnostic": diag, "error": raw_hint[:200]},
                )
            if eof_hit:
                self.close()

            final_text = check_output_safety(final_text)
            self.turn_count += 1
            safe_emit(
                on_event,
                TurnEvent("completed", text=final_text, session_id=state["session_id"], usage=state["usage"], model=state["model"]),
            )
            return TurnResult(
                text=final_text,
                usage=state["usage"],
                session_id=state["session_id"],
                model=state["model"],
                provider_kind=ProviderKind.ANTIGRAVITY_CLI,
                thinking="".join(state["thinking"]),
                stop_reason="completed",
                diagnostics={
                    "engine": "antigravity_cli_stream",
                    "persistent_session": True,
                    "turn_index": self.turn_count,
                    "job_object_active": bool(self._job_protected),
                    "reported_model": state["model"] if state["model_reported"] else "",
                },
            )

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        guard = self._guard
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                try:
                    proc.wait(timeout=0.35)
                except (OSError, subprocess.TimeoutExpired):
                    if guard is not None:
                        guard.terminate(proc)
                    else:
                        try:
                            proc.kill()
                        except OSError:
                            pass
            for strm in (proc.stdout, proc.stderr):
                try:
                    if strm:
                        strm.close()
                except OSError:
                    pass
        if guard is not None:
            try:
                guard.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        if self._cwd_cm is not None:
            try:
                self._cwd_cm.__exit__(None, None, None)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            self._cwd_cm = None
        for th in (self._t_out, self._t_err):
            if th is not None and th.is_alive():
                th.join(timeout=0.5)
        self._proc = None
        self._guard = None


class WarmAntigravitySessionPool:
    """Bounded, idle-reaped pool of warm `AntigravityStreamSession` workers for fast Chat & Advisor turns.

    Holds at most `max_sessions` (default 2) warm processes and automatically closes any idle worker
    after `idle_ttl_sec` (default 180s) via a single lazy timer (0.00% CPU when pool is empty).
    """

    def __init__(self, *, max_sessions: int = 2, idle_ttl_sec: float = 180.0) -> None:
        self.max_sessions = max(1, int(max_sessions))
        self.idle_ttl_sec = max(10.0, float(idle_ttl_sec))
        self._lock = threading.Lock()
        self._entries: dict[str, dict] = {}
        self._reaper: threading.Timer | None = None

    def _schedule_reaper_locked(self) -> None:
        if self._reaper is not None and self._reaper.is_alive():
            return
        if not self._entries:
            return
        t = threading.Timer(min(30.0, max(2.0, self.idle_ttl_sec / 3.0)), self._reap_idle)
        t.daemon = True
        t.name = "po-agy-pool-reaper"
        self._reaper = t
        t.start()

    def _reap_idle(self) -> None:
        now = time.monotonic()
        to_close: list[AntigravityStreamSession] = []
        with self._lock:
            self._reaper = None
            for k in list(self._entries.keys()):
                ent = self._entries[k]
                if ent["in_use"]:
                    continue
                if not ent["session"].is_usable() or (now - ent["last_used"]) >= self.idle_ttl_sec:
                    to_close.append(ent["session"])
                    self._entries.pop(k, None)
            if self._entries:
                self._schedule_reaper_locked()
        for s in to_close:
            try:
                s.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def acquire(
        self,
        pool_key: str,
        sig: tuple[str, str],
        factory,
    ) -> tuple[AntigravityStreamSession | None, bool]:
        """Acquire a warm session for `pool_key` & `(account_id, resolved_model)`, or create one."""
        evict: list[AntigravityStreamSession] = []
        sess: AntigravityStreamSession | None = None
        reused = False
        now = time.monotonic()
        with self._lock:
            # First evict expired idle entries
            for k in list(self._entries.keys()):
                e = self._entries[k]
                if not e["in_use"] and (not e["session"].is_usable() or (now - e["last_used"]) >= self.idle_ttl_sec):
                    evict.append(e["session"])
                    self._entries.pop(k, None)

            existing = self._entries.get(pool_key)
            if existing is not None:
                if existing["in_use"]:
                    # Another turn is currently using this key -> fall back safely to stateless
                    return None, False
                if existing["sig"] == sig and existing["session"].is_usable():
                    existing["in_use"] = True
                    existing["last_used"] = now
                    sess = existing["session"]
                    reused = True
                else:
                    evict.append(existing["session"])
                    self._entries.pop(pool_key, None)

            if sess is None:
                # Enforce LRU max_sessions cap before spawning a new warm process
                while len(self._entries) >= self.max_sessions:
                    idle_keys = sorted(
                        (k for k, e in self._entries.items() if not e["in_use"]),
                        key=lambda k: self._entries[k]["last_used"],
                    )
                    if not idle_keys:
                        break
                    drop_k = idle_keys[0]
                    evict.append(self._entries.pop(drop_k)["session"])
                sess = factory()
                self._entries[pool_key] = {
                    "sig": sig,
                    "session": sess,
                    "in_use": True,
                    "last_used": now,
                }
            self._schedule_reaper_locked()

        for old in evict:
            try:
                old.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        return sess, reused

    def release(self, pool_key: str, sess: AntigravityStreamSession) -> None:
        drop = False
        with self._lock:
            ent = self._entries.get(pool_key)
            if ent is not None and ent["session"] is sess:
                if sess.is_usable():
                    ent["in_use"] = False
                    ent["last_used"] = time.monotonic()
                    self._schedule_reaper_locked()
                else:
                    self._entries.pop(pool_key, None)
                    drop = True
        if drop:
            try:
                sess.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def close_key(self, pool_key: str) -> None:
        ent = None
        with self._lock:
            ent = self._entries.pop(pool_key, None)
        if ent is not None:
            try:
                ent["session"].close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def close_all(self, *, only_idle: bool = False) -> None:
        with self._lock:
            if only_idle:
                sessions = []
                for k in list(self._entries.keys()):
                    if not self._entries[k]["in_use"]:
                        sessions.append(self._entries.pop(k)["session"])
                if not self._entries and self._reaper is not None:
                    self._reaper.cancel()
                    self._reaper = None
            else:
                if self._reaper is not None:
                    self._reaper.cancel()
                    self._reaper = None
                sessions = [e["session"] for e in self._entries.values()]
                self._entries.clear()
        for s in sessions:
            try:
                s.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)


class AntigravityCliAdapter:
    """Official Google Antigravity CLI (`agy`) adapter supporting Gemini 4 Neon and Claude 5.5."""

    kind = ProviderKind.ANTIGRAVITY_CLI
    META_CACHE_TTL = 25.0

    def __init__(self, *, runner=run_streaming_cli, subcmd_runner=_run_agy_subcommand, session_factory=None):
        self._runner = runner
        self._subcmd_runner = subcmd_runner
        self._session_factory = session_factory
        self._cache_lock = threading.Lock()
        self._meta_cache: dict[tuple[tuple[str, ...], str], tuple[float, dict]] = {}
        self._tls = threading.local()
        self.warm_pool = WarmAntigravitySessionPool()

    def close_warm_sessions(self, pool_key: str | None = None, *, only_idle: bool = False) -> None:
        if pool_key is not None:
            self.warm_pool.close_key(pool_key)
        else:
            self.warm_pool.close_all(only_idle=only_idle)

    @contextmanager
    def warm_session(
        self,
        pool_key: str,
        profile: AccountProfile,
        *,
        model: str,
        effort: str,
        workdir: str | None = None,
    ):
        """Borrow a warm idle-reaped `agy` stream-json process for Chat or Advisor turns."""
        if (self._runner is not run_streaming_cli and self._session_factory is None) or not pool_key:
            yield None
            return
        try:
            cmd_prefix = self._command(profile)
        except Exception:
            yield None
            return
        resolved_model = resolve_agy_model_flag(model, effort) or model
        dummy_req = TurnRequest(account_id=profile.id, model=model, effort=effort, prompt="x", workdir=workdir)
        argv = self.build_argv(cmd_prefix, dummy_req)
        factory = self._session_factory or (lambda a, m, w: AntigravityStreamSession(a, resolved_model=m, workdir=w))
        sess, _reused = self.warm_pool.acquire(
            pool_key,
            (profile.id, resolved_model),
            lambda: factory(argv, resolved_model, workdir),
        )
        if sess is None:
            yield None
            return
        prev = getattr(self._tls, "active_session", None)
        self._tls.active_session = (profile.id, resolved_model, sess)
        try:
            yield sess
        finally:
            self._tls.active_session = prev
            self.warm_pool.release(pool_key, sess)

    @contextmanager
    def persistent_session(
        self,
        profile: AccountProfile,
        *,
        model: str,
        effort: str,
        workdir: str | None = None,
    ):
        """Hold one warm `agy --input-format stream-json` process for the calling thread's ReAct run."""
        if self._runner is not run_streaming_cli and self._session_factory is None:
            yield None
            return
        try:
            cmd_prefix = self._command(profile)
        except Exception:
            yield None
            return
        resolved_model = resolve_agy_model_flag(model, effort) or model
        dummy_req = TurnRequest(account_id=profile.id, model=model, effort=effort, prompt="x", workdir=workdir)
        argv = self.build_argv(cmd_prefix, dummy_req)
        factory = self._session_factory or (lambda a, m, w: AntigravityStreamSession(a, resolved_model=m, workdir=w))
        sess = factory(argv, resolved_model, workdir)
        prev = getattr(self._tls, "active_session", None)
        self._tls.active_session = (profile.id, resolved_model, sess)
        try:
            yield sess
        finally:
            self._tls.active_session = prev
            try:
                sess.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def _cache_key(self, cmd: list[str], profile: AccountProfile) -> tuple[tuple[str, ...], str]:
        pdir = str(getattr(profile, "profile_dir", "") or "").strip()
        return (tuple(cmd), pdir)

    def invalidate_cache(self, profile: AccountProfile | None = None) -> None:
        with self._cache_lock:
            if profile is None:
                self._meta_cache.clear()
                return
            pdir = str(getattr(profile, "profile_dir", "") or "").strip()
            for key in [k for k in self._meta_cache if k[1] == pdir]:
                self._meta_cache.pop(key, None)

    def get_cached_email(self, profile: AccountProfile, *, max_age: float = 300.0) -> str:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return ""
        key = self._cache_key(cmd, profile)
        with self._cache_lock:
            entry = self._meta_cache.get(key)
        if entry and (time.monotonic() - entry[0]) < max_age:
            return str(entry[1].get("active_email") or "").strip()
        return ""

    def _command(self, profile: AccountProfile) -> list[str]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            raise ProviderBlockedError(
                f"Antigravity CLI (agy) bulunamadı. PowerShell'de kurulum: {INSTALL_HINTS[self.kind]} ardından `agy` ile giriş yapın.",
                reason="agy_cli_missing",
            )
        return cmd

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return HealthStatus(
                False,
                self.kind,
                f"Antigravity CLI (agy) kurulu değil. Kurulum: {INSTALL_HINTS[self.kind]}",
            )
        key = self._cache_key(cmd, profile)
        cached_ver = ""
        with self._cache_lock:
            prev = self._meta_cache.get(key)
            if prev and (time.monotonic() - prev[0]) < 120.0:
                cached_ver = str(prev[1].get("version") or "")
        ver = cached_ver or probe_cli_version(cmd)
        rc_m, out_m = self._subcmd_runner(cmd, "models")
        live_models = parse_agy_models_output(out_m) if rc_m == 0 else []
        rc_u, out_u = self._subcmd_runner(cmd, "usage")
        usage_rows = parse_agy_usage_output(out_u) if rc_u == 0 else []
        active_email = ""
        try:
            rc_s, out_s = self._subcmd_runner(cmd, "login", "--status")
            if rc_s == 0:
                active_email = parse_agy_login_status_email(out_s)
        except TypeError:
            # Backward compatibility for 2-arg test stubs `(cmd, subcmd)`
            active_email = ""
        with self._cache_lock:
            self._meta_cache[key] = (
                time.monotonic(),
                {
                    "version": ver,
                    "models": list(live_models),
                    "usage": list(usage_rows),
                    "active_email": active_email,
                },
            )
        quota_summary = " · ".join(f"{r['bucket']} ({r['window']}): {r['remaining']}" for r in usage_rows[:2])
        if live_models:
            detail = f"Antigravity CLI {ver} hazır · {len(live_models)} canlı model"
            if quota_summary:
                detail += f" · {quota_summary}"
            diag = {"usage": usage_rows}
            if active_email:
                diag["active_email"] = active_email
            return HealthStatus(
                True,
                self.kind,
                detail,
                version=ver,
                authenticated=True,
                binary_path=cmd[-1],
                models_count=len(live_models),
                diagnostics=diag,
            )
        diag_fail = {"usage": usage_rows}
        if active_email:
            diag_fail["active_email"] = active_email
        return HealthStatus(
            bool(ver),
            self.kind,
            f"Antigravity CLI ({ver or 'kurulu'}) bulundu; oturum için terminalde `agy` ile giriş yapın.",
            version=ver,
            authenticated=False if rc_m != 0 else None,
            binary_path=cmd[-1],
            models_count=len(ANTIGRAVITY_CLI_MODELS),
            diagnostics=diag_fail,
        )

    def refresh_usage_only(self, profile: AccountProfile) -> list[dict] | None:
        """Fast quota-only probe (`agy usage`) without re-running version/models/login checks."""
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return None
        key = self._cache_key(cmd, profile)
        rc_u, out_u = self._subcmd_runner(cmd, "usage")
        if rc_u != 0:
            return None
        usage_rows = parse_agy_usage_output(out_u)
        with self._cache_lock:
            prev = self._meta_cache.get(key)
            prev_meta = dict(prev[1]) if prev and isinstance(prev[1], dict) else {}
            prev_meta["usage"] = list(usage_rows)
            self._meta_cache[key] = (time.monotonic(), prev_meta)
        return usage_rows

    def list_models(self, profile: AccountProfile, secret: str | None = None, *, force: bool = False) -> list[ModelSpec]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if cmd:
            key = self._cache_key(cmd, profile)
            if not force:
                with self._cache_lock:
                    cached = self._meta_cache.get(key)
                if cached and (time.monotonic() - cached[0]) < self.META_CACHE_TTL:
                    cached_models = cached[1].get("models")
                    if cached_models:
                        return list(cached_models)
            rc, out = self._subcmd_runner(cmd, "models")
            if rc == 0:
                live = parse_agy_models_output(out)
                if live:
                    with self._cache_lock:
                        prev_data = dict(self._meta_cache.get(key, (0.0, {}))[1])
                        prev_data["models"] = list(live)
                        self._meta_cache[key] = (time.monotonic(), prev_data)
                    return live
        models = [
            ModelSpec(
                id=mid,
                provider=self.kind,
                display_name=title,
                efforts=efforts,
                supports_streaming=True,
                supports_thinking=thinking,
                supports_tools=False,
                context_window=ctx,
                source="antigravity_cli_fallback",
            )
            for mid, title, efforts, ctx, thinking in ANTIGRAVITY_CLI_MODELS
        ]
        if profile.default_model and all(m.id != profile.default_model for m in models):
            models.insert(
                0,
                ModelSpec(
                    id=profile.default_model,
                    provider=self.kind,
                    display_name=f"{profile.default_model} (Özel Antigravity)",
                    efforts=("default", "low", "medium", "high", "xhigh"),
                    supports_streaming=True,
                    supports_thinking=True,
                    source="user_configured",
                ),
            )
        return models

    def build_argv(self, cmd_prefix: list[str], request: TurnRequest) -> list[str]:
        argv = [
            *cmd_prefix,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--disable-slash-commands",
        ]
        model_flag = resolve_agy_model_flag(request.model, request.effort)
        if model_flag:
            argv += ["--model", model_flag]
        # Avoid redundant --effort when slug already carries a tier suffix (e.g. gemini-4-neon-high)
        if request.effort in ("low", "medium", "high", "xhigh", "max") and not (
            model_flag and any(model_flag.endswith(suf) for suf in _TIER_SUFFIXES)
        ):
            argv += ["--effort", request.effort]
        if request.session_id:
            argv += ["--conversation", request.session_id]
        return argv

    def run_turn(
        self,
        profile: AccountProfile,
        request: TurnRequest,
        *,
        secret: str | None = None,
        on_event: EventCallback | None = None,
        cancel_event=None,
    ) -> TurnResult:
        validate_turn_request(request)
        resolved_model = resolve_agy_model_flag(request.model, request.effort) or request.model
        active = getattr(self._tls, "active_session", None)
        if active is not None:
            act_acc_id, act_model, act_sess = active
            if (
                act_acc_id == profile.id
                and act_model == resolved_model
                and act_sess is not None
                and act_sess.is_usable()
                and (not request.session_id or not act_sess.session_id or request.session_id == act_sess.session_id)
            ):
                return act_sess.send_turn(request, on_event=on_event, cancel_event=cancel_event)

        cmd_prefix = self._command(profile)
        guard_prefix = (
            ""
            if request.allow_native_tools
            else "Do not invoke your own built-in CLI shell, browser, or file tools directly. Respond only with text/JSON (or the prompt's <<<TOOL_CALL>>> / <<<FILE:...>>> protocol blocks when requested).\n"
        )
        combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"
        stdin_payload = json.dumps({"event": "user", "message": {"content": combined}}, ensure_ascii=False) + "\n"

        state = {
            "session_id": request.session_id or "",
            "model": resolved_model,
            "model_reported": False,
            "chunks": [],
            "thinking": [],
            "result_text": "",
            "usage": {},
            "done": False,
            "failed": False,
            "error_msg": "",
        }

        result_done_ev = threading.Event()

        def _capture_usage(u: dict):
            if not isinstance(u, dict) or not u:
                return
            usage = normalize_usage(
                {
                    "input_tokens": u.get("input_tokens") or u.get("prompt_tokens"),
                    "output_tokens": u.get("output_tokens") or u.get("completion_tokens") or u.get("candidates_tokens"),
                    "cached_tokens": u.get("cached_tokens") or u.get("cache_read_tokens") or u.get("cache_read_input_tokens"),
                    "reasoning_tokens": u.get("reasoning_tokens") or u.get("thinking_tokens") or u.get("thoughts_tokens"),
                    "total_tokens": u.get("total_tokens"),
                },
                cached_is_subset=False,
            )
            if usage:
                state["usage"] = usage
                safe_emit(on_event, TurnEvent("usage", usage=usage))

        def _capture_session(sid):
            if isinstance(sid, str) and sid and sid != state["session_id"]:
                state["session_id"] = sid
                safe_emit(on_event, TurnEvent("session", session_id=sid))

        def handle_line(raw_line: bytes):
            line = raw_line.strip()
            if not line:
                return
            try:
                ev = json.loads(line.decode("utf-8", "strict"))
            except (ValueError, UnicodeError):
                return
            if not isinstance(ev, dict):
                return
            _capture_session(ev.get("session_id") or ev.get("conversation_id"))
            if isinstance(ev.get("model"), str) and ev["model"]:
                state["model"] = ev["model"]
                state["model_reported"] = True

            etype = str(ev.get("event") or ev.get("type") or "").lower()

            if etype == "init":
                init_obj = ev.get("init") if isinstance(ev.get("init"), dict) else {}
                _capture_session(init_obj.get("conversation_id"))
                if isinstance(init_obj.get("model"), str) and init_obj["model"]:
                    state["model"] = init_obj["model"]
                    state["model_reported"] = True
                safe_emit(on_event, TurnEvent("progress", detail="agy_init", model=state["model"]))
            elif etype == "step_update":
                su = ev.get("step_update") if isinstance(ev.get("step_update"), dict) else ev
                _capture_session(su.get("conversation_id"))
                td = su.get("text_delta")
                if isinstance(td, str) and td:
                    state["chunks"].append(td)
                    safe_emit(on_event, TurnEvent("text_delta", text=td))
                th = su.get("thinking_delta") or su.get("thinking") or su.get("thought")
                if isinstance(th, str) and th:
                    state["thinking"].append(th)
                    safe_emit(on_event, TurnEvent("thinking_delta", text=th))
                if isinstance(su.get("usage"), dict):
                    _capture_usage(su["usage"])
                if su.get("step_type") == "tool" and su.get("tool_name"):
                    safe_emit(on_event, TurnEvent("progress", detail=f"tool:{su['tool_name']}"))
            elif etype in ("delta", "text_delta", "message", "assistant", "content"):
                text = ev.get("delta") or ev.get("text") or ev.get("content")
                if isinstance(text, str) and text:
                    state["chunks"].append(text)
                    safe_emit(on_event, TurnEvent("text_delta", text=text))
                thought = ev.get("thinking") or ev.get("thought")
                if isinstance(thought, str) and thought:
                    state["thinking"].append(thought)
                    safe_emit(on_event, TurnEvent("thinking_delta", text=thought))
            elif etype in ("thinking", "thinking_delta", "thought"):
                thought = ev.get("delta") or ev.get("text") or ev.get("thinking") or ev.get("content")
                if isinstance(thought, str) and thought:
                    state["thinking"].append(thought)
                    safe_emit(on_event, TurnEvent("thinking_delta", text=thought))
            elif etype in ("error", "failed"):
                state["failed"] = True
                msg = ev.get("message") or ev.get("error") or ""
                state["error_msg"] = str(msg)[:240]
            elif etype in ("result", "completed", "done") or ("response" in ev and not etype):
                state["done"] = True
                result_done_ev.set()
                res_obj = ev.get("result") if isinstance(ev.get("result"), dict) else ev
                _capture_session(res_obj.get("conversation_id") or res_obj.get("session_id"))
                status_val = str(res_obj.get("status", "ok")).lower()
                if res_obj.get("is_error") is True or status_val in ("error", "failed", "canceled", "interrupted", "invalid"):
                    state["failed"] = True
                    state["error_msg"] = str(res_obj.get("error") or res_obj.get("message") or status_val)[:240]
                text = res_obj.get("response") or (res_obj.get("result") if isinstance(res_obj.get("result"), str) else None) or res_obj.get("text")
                if isinstance(text, str) and text:
                    state["result_text"] = text
                _capture_usage(res_obj.get("usage") or res_obj.get("stats") or {})

        with cli_sandbox_cwd(self.kind, request.workdir) as cwd:
            argv = self.build_argv(cmd_prefix, request)
            env = sanitized_cli_env(strip_api_keys=True)
            runner_extra: dict = {}
            if self._runner is run_streaming_cli:
                runner_extra["done_signal"] = result_done_ev
                runner_extra["done_grace_seconds"] = 3.0
                eff_low = str(request.effort or "default").lower()
                runner_extra["idle_timeout"] = min(
                    request.timeout_seconds,
                    150 if eff_low in ("high", "xhigh", "max", "ultra") else 105,
                )
            returncode, stderr_text, job_protected = self._runner(
                argv,
                stdin_payload,
                cwd=cwd,
                env=env,
                timeout=request.timeout_seconds,
                cancel_event=cancel_event,
                on_line=handle_line,
                **runner_extra,
            )

        diag = _classify_agy_stderr(stderr_text + " " + state["error_msg"])
        if diag == "agy_auth_error":
            raise ProviderAuthError("Antigravity CLI oturumu açık değil. Terminalde `agy` çalıştırıp giriş yapın.", reason=diag)
        if diag == "agy_quota_limit":
            raise ProviderQuotaError("Antigravity CLI kota/kapasite sınırına ulaştı.", reason=diag, retryable=True)
        final_text = "".join(state["chunks"]).strip() or state["result_text"].strip()
        if returncode != 0 or state["failed"] or (not state["done"] and not final_text):
            raw_hint = state["error_msg"] or (stderr_text.strip().splitlines()[0] if stderr_text.strip() else "")
            err_hint = f" — {raw_hint[:200]}" if raw_hint else ""
            raise ProviderUncertainError(
                f"Antigravity CLI turu tamamlanmadı (kod={returncode}, tanı={diag}){err_hint}.",
                reason=diag,
                diagnostics={"exit_code": returncode, "diagnostic": diag, "error": raw_hint[:200]},
            )
        final_text = check_output_safety(final_text)
        safe_emit(
            on_event,
            TurnEvent("completed", text=final_text, session_id=state["session_id"], usage=state["usage"], model=state["model"]),
        )
        return TurnResult(
            text=final_text,
            usage=state["usage"],
            session_id=state["session_id"],
            model=state["model"],
            provider_kind=self.kind,
            thinking="".join(state["thinking"]),
            stop_reason="completed",
            diagnostics={
                "engine": "antigravity_cli",
                "job_object_active": bool(job_protected),
                "reported_model": state["model"] if state["model_reported"] else "",
            },
        )
