"""Google Antigravity CLI (`agy`) adapter — live models, live quota, and NDJSON streaming.

Supports Gemini 4 Neon / Carbon / Hydrogen, Orchestrator models, and partner
Claude 5.5 Opus / Sonnet models exposed by the user's official local `agy.exe`.
Uses documented official `agy models`, `agy usage`, and `agy --print --output-format stream-json`
inside Windows Job Object (`ProcessTreeGuard`).
"""
import json
import os
import subprocess
import tempfile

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
    probe_cli_version,
    resolve_cli_command,
    run_streaming_cli,
    sanitized_cli_env,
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

_TIER_SUFFIXES = ("-low", "-medium", "-high", "-xhigh")
_TIERED_BASES = (
    "gemini-4-neon",
    "gemini-4-carbon",
    "gemini-4-hydrogen",
    "claude-opus-5-5",
    "claude-sonnet-5-5",
)


def resolve_agy_model_flag(model: str, effort: str) -> str | None:
    """Resolve model + effort into exact official `agy --model` slug (e.g. gemini-4-neon-high)."""
    if not model or model == "default":
        return None
    low = model.strip()
    if low in _TIERED_BASES and effort in ("low", "medium", "high", "xhigh"):
        if low.startswith(("claude-", "gemini-4-carbon")) and effort == "xhigh":
            effort = "high"
        return f"{low}-{effort}"
    for suf in _TIER_SUFFIXES:
        if low.endswith(suf) and effort in ("low", "medium", "high", "xhigh"):
            base = low[: -len(suf)]
            if base in _TIERED_BASES:
                if base.startswith(("claude-", "gemini-4-carbon")) and effort == "xhigh":
                    effort = "high"
                return f"{base}-{effort}"
    return low


def parse_agy_models_output(text: str) -> list[ModelSpec]:
    """Parse tab-separated `<slug>\\t<display_name>` lines from `agy models`."""
    specs: list[ModelSpec] = []
    seen = set()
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
        is_claude = slug.startswith("claude-")
        efforts = ("high", "medium", "low") if (is_claude or "carbon" in slug) else ("xhigh", "high", "medium", "low") if "neon" in slug or "hydrogen" in slug else ("default",)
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


def _run_agy_subcommand(cmd_prefix: list[str], subcmd: str, *, timeout: float = 12.0) -> tuple[int, str]:
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": timeout,
        "check": False,
        "env": sanitized_cli_env(strip_api_keys=True),
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run([*cmd_prefix, subcmd], **kwargs)
        return proc.returncode, (proc.stdout or b"").decode("utf-8", "replace")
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

    def __init__(self, *, runner=run_streaming_cli, subcmd_runner=_run_agy_subcommand):
        self._runner = runner
        self._subcmd_runner = subcmd_runner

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
        ver = probe_cli_version(cmd)
        rc_m, out_m = self._subcmd_runner(cmd, "models")
        live_models = parse_agy_models_output(out_m) if rc_m == 0 else []
        rc_u, out_u = self._subcmd_runner(cmd, "usage")
        usage_rows = parse_agy_usage_output(out_u) if rc_u == 0 else []
        quota_summary = " · ".join(f"{r['bucket']} ({r['window']}): {r['remaining']}" for r in usage_rows[:2])
        if live_models:
            detail = f"Antigravity CLI {ver} hazır · {len(live_models)} canlı model"
            if quota_summary:
                detail += f" · {quota_summary}"
            return HealthStatus(
                True,
                self.kind,
                detail,
                version=ver,
                authenticated=True,
                binary_path=cmd[-1],
                models_count=len(live_models),
                diagnostics={"usage": usage_rows},
            )
        return HealthStatus(
            bool(ver),
            self.kind,
            f"Antigravity CLI ({ver or 'kurulu'}) bulundu; oturum için terminalde `agy` ile giriş yapın.",
            version=ver,
            authenticated=False if rc_m != 0 else None,
            binary_path=cmd[-1],
            models_count=len(ANTIGRAVITY_CLI_MODELS),
            diagnostics={"usage": usage_rows},
        )

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if cmd:
            rc, out = self._subcmd_runner(cmd, "models")
            if rc == 0:
                live = parse_agy_models_output(out)
                if live:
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
        argv = [*cmd_prefix, "--print", "--output-format", "stream-json", "--disable-slash-commands"]
        if not request.allow_native_tools:
            argv += ["--mode", "plan"]
        model_flag = resolve_agy_model_flag(request.model, request.effort)
        if model_flag:
            argv += ["--model", model_flag]
        if request.effort in ("low", "medium", "high", "xhigh", "max"):
            argv += ["--effort", request.effort]
        if request.session_id:
            argv += ["--resume", request.session_id]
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
            else "Do not run shell commands, browser actions or modify local files directly. Reply only with the requested text/JSON.\n"
        )
        combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"
        resolved_model = resolve_agy_model_flag(request.model, request.effort) or request.model

        state = {
            "session_id": request.session_id or "",
            "model": resolved_model,
            "chunks": [],
            "thinking": [],
            "result_text": "",
            "usage": {},
            "done": False,
            "failed": False,
            "error_msg": "",
        }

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
            sid = ev.get("session_id") or ev.get("conversation_id")
            if isinstance(sid, str) and sid and sid != state["session_id"]:
                state["session_id"] = sid
                safe_emit(on_event, TurnEvent("session", session_id=sid))
            if isinstance(ev.get("model"), str) and ev["model"]:
                state["model"] = ev["model"]

            etype = str(ev.get("type", "")).lower()
            if etype in ("delta", "text_delta", "message", "assistant", "content"):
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
            elif etype in ("result", "completed", "done") or ("response" in ev and "type" not in ev):
                state["done"] = True
                if ev.get("is_error") is True or str(ev.get("status", "ok")).lower() in ("error", "failed"):
                    state["failed"] = True
                    state["error_msg"] = str(ev.get("error") or ev.get("message") or "")[:240]
                text = ev.get("result") or ev.get("response") or ev.get("text")
                if isinstance(text, str) and text:
                    state["result_text"] = text
                u = ev.get("usage") or ev.get("stats") or {}
                if isinstance(u, dict):
                    usage = normalize_usage(
                        {
                            "input_tokens": u.get("input_tokens") or u.get("prompt_tokens"),
                            "output_tokens": u.get("output_tokens") or u.get("completion_tokens") or u.get("candidates_tokens"),
                            "cached_tokens": u.get("cached_tokens") or u.get("cache_read_input_tokens"),
                            "reasoning_tokens": u.get("reasoning_tokens") or u.get("thoughts_tokens"),
                            "total_tokens": u.get("total_tokens"),
                        }
                    )
                    if usage:
                        state["usage"] = usage
                        safe_emit(on_event, TurnEvent("usage", usage=usage))

        with tempfile.TemporaryDirectory(prefix="polyoffice-agy-") as tmpdir:
            cwd = request.workdir or tmpdir
            argv = self.build_argv(cmd_prefix, request)
            env = sanitized_cli_env(strip_api_keys=True)
            returncode, stderr_text, _ = self._runner(
                argv,
                combined,
                cwd=cwd,
                env=env,
                timeout=request.timeout_seconds,
                cancel_event=cancel_event,
                on_line=handle_line,
            )

        diag = _classify_agy_stderr(stderr_text + " " + state["error_msg"])
        if diag == "agy_auth_error":
            raise ProviderAuthError("Antigravity CLI oturumu açık değil. Terminalde `agy` çalıştırıp giriş yapın.", reason=diag)
        if diag == "agy_quota_limit":
            raise ProviderQuotaError("Antigravity CLI kota/kapasite sınırına ulaştı.", reason=diag, retryable=True)
        final_text = "".join(state["chunks"]).strip() or state["result_text"]
        if returncode != 0 or state["failed"] or (not state["done"] and not final_text):
            raise ProviderUncertainError(
                f"Antigravity CLI turu tamamlanmadı (kod={returncode}, tanı={diag}).",
                reason=diag,
                diagnostics={"exit_code": returncode, "diagnostic": diag},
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
            diagnostics={"engine": "antigravity_cli"},
        )
