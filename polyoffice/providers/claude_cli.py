"""Anthropic Claude Code CLI adapter using the user's official local `claude` binary.

Strictly invokes the unmodified local official Claude Code CLI in headless print
mode (`-p --output-format stream-json --verbose --include-partial-messages`).
Never reads, scrapes, or proxies consumer Claude.ai OAuth tokens or cookies.
"""
import json
from pathlib import Path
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
    cli_sandbox_cwd,
    probe_cli_version,
    profile_env_for_account,
    resolve_cli_command,
    run_streaming_cli,
    sanitized_cli_env,
)

CLAUDE_CLI_MODELS = (
    ("sonnet", "Claude Sonnet (CLI Güncel)", 200_000, True),
    ("opus", "Claude Opus (CLI Güncel)", 200_000, True),
    ("haiku", "Claude Haiku (CLI Hızlı)", 200_000, False),
    ("default", "Claude CLI Varsayılan", 200_000, True),
)


def _classify_claude_stderr(text: str) -> str:
    low = text.lower()
    if any(k in low for k in ("not logged in", "please run `claude login`", "authentication", "unauthorized", "401")):
        return "claude_auth_error"
    if any(k in low for k in ("rate limit", "usage limit", "quota", "429", "overloaded")):
        return "claude_quota_limit"
    if any(k in low for k in ("network", "econnrefused", "timed out", "enotfound")):
        return "claude_network_error"
    return "claude_cli_error"


class ClaudeCliAdapter:
    kind = ProviderKind.CLAUDE_CLI

    def __init__(self, *, runner=run_streaming_cli):
        self._runner = runner

    def _command(self, profile: AccountProfile) -> list[str]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            raise ProviderBlockedError(
                "Claude Code CLI bulunamadı. Kurmak için: npm install -g @anthropic-ai/claude-code ardından `claude login` çalıştırın.",
                reason="claude_cli_missing",
            )
        return cmd

    @staticmethod
    def _has_oauth_creds(base_dir: Path) -> bool:
        for rel in (
            (".credentials.json",),
            ("credentials.json",),
            (".claude.json",),
            ("auth.json",),
        ):
            cand = base_dir.joinpath(*rel)
            try:
                if cand.is_file() and cand.stat().st_size > 2:
                    return True
            except OSError:
                continue
        return False

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return HealthStatus(
                False,
                self.kind,
                "Claude Code CLI kurulu değil (kurulum: npm install -g @anthropic-ai/claude-code).",
            )
        ver = probe_cli_version(cmd)
        pdir = str(getattr(profile, "profile_dir", "") or "").strip()
        if pdir:
            has_auth = self._has_oauth_creds(Path(pdir).expanduser())
            detail = (
                f"Claude Code CLI hazır ({ver or 'kurulu'}) · Anthropic OAuth aktif (izole profil)."
                if has_auth
                else f"Claude Code CLI kurulu ({ver or 'kurulu'}) · Tarayıcıdan Claude girişi bekleniyor (🔑 butonuna tıklayın)."
            )
            return HealthStatus(
                True,
                self.kind,
                detail,
                version=ver,
                authenticated=has_auth,
                binary_path=cmd[-1],
                models_count=len(CLAUDE_CLI_MODELS),
            )
        return HealthStatus(
            True,
            self.kind,
            f"Claude Code CLI hazır ({ver or 'kurulu'}) · yerel resmî CLI oturumu kullanılır.",
            version=ver,
            authenticated=None,
            binary_path=cmd[-1],
            models_count=len(CLAUDE_CLI_MODELS),
        )

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        models = [
            ModelSpec(
                id=mid,
                provider=self.kind,
                display_name=title,
                efforts=("default", "low", "medium", "high", "max") if thinking else ("default",),
                supports_streaming=True,
                supports_thinking=thinking,
                supports_tools=False,
                context_window=ctx,
                source="claude_cli_catalog",
            )
            for mid, title, ctx, thinking in CLAUDE_CLI_MODELS
        ]
        if profile.default_model and all(m.id != profile.default_model for m in models):
            models.insert(
                0,
                ModelSpec(
                    id=profile.default_model,
                    provider=self.kind,
                    display_name=f"{profile.default_model} (Özel Claude CLI)",
                    efforts=("default", "low", "medium", "high", "max"),
                    supports_streaming=True,
                    supports_thinking=True,
                    source="user_configured",
                ),
            )
        return models

    def build_argv(self, cmd_prefix: list[str], request: TurnRequest) -> list[str]:
        argv = [
            *cmd_prefix,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
        ]
        if not request.allow_native_tools:
            argv += ["--tools", "", "--max-turns", "1"]
        if request.model and request.model != "default":
            argv += ["--model", request.model]
        if request.effort and request.effort != "default":
            eff_cl = "max" if request.effort in ("xhigh", "ultra", "persistent") else request.effort
            if eff_cl in ("low", "medium", "high", "max"):
                argv += ["--effort", eff_cl]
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
        combined = f"{request.instruction}\n--- TASK DATA ---\n{request.prompt}"

        state = {
            "session_id": request.session_id or "",
            "model": request.model,
            "model_reported": False,
            "delta_parts": [],
            "thinking_parts": [],
            "assistant_text": "",
            "result_text": "",
            "usage": {},
            "done": False,
            "is_error": False,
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
            etype = ev.get("type")
            sid = ev.get("session_id")
            if isinstance(sid, str) and sid and sid != state["session_id"]:
                state["session_id"] = sid
                safe_emit(on_event, TurnEvent("session", session_id=sid))

            if etype == "system" and isinstance(ev.get("model"), str) and ev["model"]:
                state["model"] = ev["model"]
                state["model_reported"] = True
            elif etype == "stream_event":
                inner = ev.get("event") if isinstance(ev.get("event"), dict) else {}
                if inner.get("type") == "content_block_delta":
                    delta = inner.get("delta") if isinstance(inner.get("delta"), dict) else {}
                    if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                        state["delta_parts"].append(delta["text"])
                        safe_emit(on_event, TurnEvent("text_delta", text=delta["text"]))
                    elif delta.get("type") == "thinking_delta" and isinstance(delta.get("thinking"), str):
                        state["thinking_parts"].append(delta["thinking"])
                        safe_emit(on_event, TurnEvent("thinking_delta", text=delta["thinking"]))
            elif etype == "assistant":
                msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                if isinstance(msg.get("model"), str) and msg["model"]:
                    state["model"] = msg["model"]
                    state["model_reported"] = True
                blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
                texts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)]
                if texts:
                    joined = "\n".join(texts)
                    if not state["delta_parts"]:
                        safe_emit(on_event, TurnEvent("text_delta", text=joined))
                    state["assistant_text"] = joined
            elif etype == "result":
                state["done"] = True
                if ev.get("is_error") is True or ev.get("subtype") == "error":
                    state["is_error"] = True
                    state["error_msg"] = str(ev.get("result") or ev.get("error") or "")[:240]
                elif isinstance(ev.get("result"), str):
                    state["result_text"] = ev["result"]
                u = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
                cached = u.get("cache_read_input_tokens")
                inp = u.get("input_tokens")
                out = u.get("output_tokens")
                usage = normalize_usage(
                    {
                        "input_tokens": inp,
                        "output_tokens": out,
                        "cached_tokens": cached,
                    }
                )
                state["usage"] = usage
                if usage:
                    safe_emit(on_event, TurnEvent("usage", usage=usage))

        with cli_sandbox_cwd(self.kind, request.workdir) as cwd:
            argv = self.build_argv(cmd_prefix, request)
            env = sanitized_cli_env(extra=profile_env_for_account(profile), strip_api_keys=True)
            returncode, stderr_text, job_protected = self._runner(
                argv,
                combined,
                cwd=cwd,
                env=env,
                timeout=request.timeout_seconds,
                cancel_event=cancel_event,
                on_line=handle_line,
            )

        diag = _classify_claude_stderr(stderr_text + " " + state["error_msg"])
        if diag == "claude_auth_error":
            raise ProviderAuthError("Claude Code CLI oturumu açık değil. Terminalde `claude login` çalıştırın.", reason=diag)
        if diag == "claude_quota_limit":
            raise ProviderQuotaError("Claude Code CLI kullanım/kota sınırına ulaştı.", reason=diag, retryable=True)
        if returncode != 0 or state["is_error"] or not state["done"]:
            raise ProviderUncertainError(
                f"Claude Code CLI turu tamamlanmadı (kod={returncode}, tanı={diag}).",
                reason=diag,
                diagnostics={"exit_code": returncode, "diagnostic": diag},
            )
        final_text = state["result_text"] or "".join(state["delta_parts"]) or state["assistant_text"]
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
            thinking="".join(state["thinking_parts"]),
            stop_reason="completed",
            diagnostics={
                "engine": "claude_cli",
                "job_object_active": bool(job_protected),
                "reported_model": state["model"] if state["model_reported"] else "",
            },
        )
