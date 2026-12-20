"""Google Antigravity CLI (`agy`) adapter — live models, live quota, and NDJSON streaming.

Supports Gemini 4 Neon / Carbon / Hydrogen, Orchestrator models, and partner
Claude 5.5 Opus / Sonnet models exposed by the user's official local `agy.exe`.
Uses documented official `agy models`, `agy usage`, and `agy --print --output-format stream-json`
inside Windows Job Object (`ProcessTreeGuard`).
"""
import json
import os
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


class AntigravityCliAdapter:
    """Official Google Antigravity CLI (`agy`) adapter supporting Gemini 4 Neon and Claude 5.5."""

    kind = ProviderKind.ANTIGRAVITY_CLI
    META_CACHE_TTL = 25.0

    def __init__(self, *, runner=run_streaming_cli, subcmd_runner=_run_agy_subcommand):
        self._runner = runner
        self._subcmd_runner = subcmd_runner
        self._cache_lock = threading.Lock()
        self._meta_cache: dict[tuple[tuple[str, ...], str], tuple[float, dict]] = {}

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
        cmd_prefix = self._command(profile)
        guard_prefix = (
            ""
            if request.allow_native_tools
            else "Do not invoke your own built-in CLI shell, browser, or file tools directly. Respond only with text/JSON (or the prompt's <<<TOOL_CALL>>> / <<<FILE:...>>> protocol blocks when requested).\n"
        )
        combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"
        stdin_payload = json.dumps({"event": "user", "message": {"content": combined}}, ensure_ascii=False) + "\n"
        resolved_model = resolve_agy_model_flag(request.model, request.effort) or request.model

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
