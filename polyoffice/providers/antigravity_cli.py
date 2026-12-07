"""Google Antigravity CLI (`agy`) adapter — Gemini 4 Neon, Carbon, Hydrogen & partner Claude models.

Uses the documented official Antigravity CLI headless mode (`agy -p --output-format stream-json`)
with prompt piped over stdin inside Windows Job Object (`ProcessTreeGuard`).
Never accesses undocumented internal daemons or extracts session tokens.
"""
import json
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

# Official Antigravity CLI model catalog (Gemini 4 family + partner models)
ANTIGRAVITY_CLI_MODELS = (
    ("gemini-4-neon-xhigh", "Gemini 4 Neon (XHigh · Antigravity)", ("xhigh", "high", "medium", "low"), 1_048_576, True),
    ("gemini-4-neon-high", "Gemini 4 Neon (High · Antigravity)", ("high", "xhigh", "medium", "low"), 1_048_576, True),
    ("gemini-4-neon-medium", "Gemini 4 Neon (Medium · Antigravity)", ("medium", "high", "low", "xhigh"), 1_048_576, True),
    ("gemini-4-neon-low", "Gemini 4 Neon (Low · Antigravity)", ("low", "medium", "high", "xhigh"), 1_048_576, True),
    ("gemini-4-carbon-high", "Gemini 4 Carbon (High · Uzun Planlama)", ("high", "medium", "low"), 1_048_576, True),
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen (Hızlı Kodlama)", ("default", "low", "medium"), 1_048_576, False),
    ("gemini-3.8-flash", "Gemini 3.8 Flash (Ultra Hızlı)", ("default",), 1_048_576, False),
    ("claude-opus-5.5", "Claude Opus 5.5 (Antigravity Partner)", ("default", "high"), 200_000, True),
    ("claude-sonnet-5.5", "Claude Sonnet 5.5 (Antigravity Partner)", ("default", "high"), 200_000, True),
    ("default", "Antigravity CLI Varsayılan", ("default",), None, True),
)

_TIER_SUFFIXES = ("-low", "-medium", "-high", "-xhigh")


def resolve_agy_model_flag(model: str, effort: str) -> str | None:
    """Resolve model + effort into exact official `agy --model` slug (e.g. gemini-4-neon-high)."""
    if not model or model == "default":
        return None
    low = model.strip()
    # If user picked base name like 'gemini-4-neon' with explicit effort, attach suffix
    if low in ("gemini-4-neon", "gemini-4-carbon") and effort in ("low", "medium", "high", "xhigh"):
        return f"{low}-{effort}"
    # If model already has a tier suffix (e.g. gemini-4-neon-medium) and user explicitly chose another tier
    for suf in _TIER_SUFFIXES:
        if low.endswith(suf) and effort in ("low", "medium", "high", "xhigh"):
            base = low[: -len(suf)]
            if base in ("gemini-4-neon", "gemini-4-carbon"):
                return f"{base}-{effort}"
    return low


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
    """Official Google Antigravity CLI (`agy`) adapter supporting Gemini 4 Neon and partner models."""

    kind = ProviderKind.ANTIGRAVITY_CLI

    def __init__(self, *, runner=run_streaming_cli):
        self._runner = runner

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
        return HealthStatus(
            True,
            self.kind,
            f"Antigravity CLI hazır ({ver or 'kurulu'}) · Gemini 4 Neon / Carbon / Hydrogen & partner modeller.",
            version=ver,
            authenticated=None,
            binary_path=cmd[-1],
            models_count=len(ANTIGRAVITY_CLI_MODELS),
        )

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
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
                source="antigravity_cli_catalog",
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
        argv = [*cmd_prefix, "-p", "", "--output-format", "stream-json"]
        model_flag = resolve_agy_model_flag(request.model, request.effort)
        if model_flag:
            argv += ["--model", model_flag]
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
