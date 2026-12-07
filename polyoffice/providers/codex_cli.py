"""OpenAI Codex CLI (ChatGPT subscription) adapter with live JSONL streaming."""
import json
import tempfile
from uuid import UUID

from ..budget_guard import AccountProfile, ProviderKind
from ..cli_runtime import CONFIG as CODEX_SAFE_CONFIG, metadata as codex_metadata, process_diagnostic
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
    probe_cli_version,
    resolve_cli_command,
    run_streaming_cli,
    sanitized_cli_env,
)

FALLBACK_MODELS = (
    ("gpt-5.4", ("low", "medium", "high", "xhigh")),
    ("gpt-5.3-codex", ("low", "medium", "high", "xhigh")),
    ("gpt-5.2-codex", ("low", "medium", "high")),
    ("gpt-5.1-codex-mini", ("low", "medium", "high")),
    ("default", ("default",)),
)


class CodexCliAdapter:
    kind = ProviderKind.CODEX_CLI

    def __init__(self, *, runner=run_streaming_cli, metadata_fn=codex_metadata):
        self._runner = runner
        self._metadata_fn = metadata_fn

    def _command(self, profile: AccountProfile) -> list[str]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            raise ProviderBlockedError(
                "Codex CLI (codex.exe) bulunamadı. Kurulu olduğundan emin olun.",
                reason="codex_cli_missing",
            )
        return cmd

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return HealthStatus(False, self.kind, "Codex CLI kurulu değil (codex bulunamadı).")
        ver = probe_cli_version(cmd)
        diag: dict = {}
        try:
            meta = self._metadata_fn(cmd[0], diagnostic=diag)
            return HealthStatus(
                True,
                self.kind,
                f"Codex CLI hazır · {len(meta.get('catalog', {}))} model",
                version=ver,
                authenticated=True,
                binary_path=cmd[0],
                models_count=len(meta.get("catalog", {})),
                diagnostics={"stages": diag, "limits": meta.get("limits", {})},
            )
        except Exception as exc:
            return HealthStatus(
                bool(ver),
                self.kind,
                f"Codex CLI bulundu ({ver or 'sürüm bilinmiyor'}), hesap/metaveri doğrulaması bekliyor.",
                version=ver,
                authenticated=None,
                binary_path=cmd[0],
                models_count=0,
                diagnostics={"stages": diag, "meta_error": type(exc).__name__},
            )

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if cmd:
            try:
                meta = self._metadata_fn(cmd[0])
                catalog = meta.get("catalog") or {}
                if catalog:
                    models = [
                        ModelSpec(
                            id=mid,
                            provider=self.kind,
                            display_name=f"{mid} (Codex CLI)",
                            efforts=tuple(efforts) if efforts else ("default",),
                            supports_streaming=True,
                            supports_thinking=bool(efforts),
                            supports_tools=False,
                            source="codex_app_server",
                        )
                        for mid, efforts in sorted(catalog.items())
                    ]
                    return models
            except Exception:
                pass
        return [
            ModelSpec(
                id=mid,
                provider=self.kind,
                display_name=f"{mid} (Codex CLI)",
                efforts=efforts,
                supports_streaming=True,
                supports_thinking=mid != "default",
                supports_tools=False,
                source="fallback_catalog",
            )
            for mid, efforts in FALLBACK_MODELS
        ]

    def build_argv(self, cmd_prefix: list[str], request: TurnRequest, cwd: str) -> list[str]:
        argv = [
            *cmd_prefix,
            "exec",
            "-C",
            cwd,
            "--json",
            "--sandbox",
            "read-only",
            "--skip-git-repo-check",
            "--ignore-user-config",
            "--strict-config",
        ]
        for entry in CODEX_SAFE_CONFIG:
            if request.allow_native_tools and entry == "features.shell_tool=false":
                continue
            argv += ["-c", entry]
        if request.model and request.model != "default":
            argv += ["--model", request.model]
        if request.effort and request.effort != "default":
            argv += ["-c", "model_reasoning_effort=" + json.dumps(request.effort)]
        if request.session_id:
            try:
                sid = str(UUID(request.session_id))
            except (ValueError, TypeError, AttributeError):
                raise ProviderBlockedError("Codex oturum kimliği (UUID) geçersiz.", reason="invalid_session") from None
            argv += ["resume", sid]
        argv.append("-")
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
            else "Do not use native shell tools, connectors, subagents or external files. Return only the requested text/JSON.\n"
        )
        combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"

        state = {
            "thread": None,
            "started": False,
            "done": False,
            "failure": False,
            "tool_violation": False,
            "answer_parts": [],
            "thinking_parts": [],
            "last_answer": "",
            "usage": {},
            "error_text": "",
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
            kind = ev.get("type")
            if kind == "thread.started":
                tid = ev.get("thread_id")
                if isinstance(tid, str):
                    state["thread"] = tid
                    safe_emit(on_event, TurnEvent("session", session_id=tid))
            elif kind == "turn.started":
                state["started"] = True
                safe_emit(on_event, TurnEvent("progress", detail="codex_turn_started"))
            elif kind in ("item.started", "item.updated", "item.completed"):
                item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                itype = item.get("type")
                if not request.allow_native_tools and itype not in ("agent_message", "reasoning", "todo_list", "plan", None):
                    state["tool_violation"] = True
                text = item.get("text")
                if itype == "agent_message" and isinstance(text, str):
                    if kind == "item.updated":
                        delta = text[len(state["last_answer"]):] if text.startswith(state["last_answer"]) else text
                        if delta:
                            safe_emit(on_event, TurnEvent("text_delta", text=delta))
                        state["last_answer"] = text
                    elif kind == "item.completed":
                        delta = text[len(state["last_answer"]):] if text.startswith(state["last_answer"]) else ""
                        if delta:
                            safe_emit(on_event, TurnEvent("text_delta", text=delta))
                        state["last_answer"] = text
                        state["answer_parts"].append(text)
                elif itype == "reasoning" and isinstance(text, str) and kind == "item.completed":
                    state["thinking_parts"].append(text)
                    safe_emit(on_event, TurnEvent("thinking_delta", text=text))
            elif kind == "turn.completed":
                state["done"] = True
                u = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
                usage = normalize_usage(
                    {
                        "input_tokens": u.get("input_tokens"),
                        "output_tokens": u.get("output_tokens"),
                        "cached_tokens": u.get("cached_input_tokens"),
                        "reasoning_tokens": u.get("reasoning_output_tokens"),
                    }
                )
                state["usage"] = usage
                safe_emit(on_event, TurnEvent("usage", usage=usage))
            elif kind in ("error", "turn.failed"):
                state["failure"] = True
                msg = ev.get("message") or (ev.get("error") or {}).get("message") if isinstance(ev.get("error"), dict) else ""
                if isinstance(msg, str):
                    state["error_text"] = msg[:240]

        with tempfile.TemporaryDirectory(prefix="polyoffice-codex-") as tmpdir:
            cwd = request.workdir or tmpdir
            argv = self.build_argv(cmd_prefix, request, cwd)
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

        diag_label = process_diagnostic(stderr_text.encode("utf-8", "replace"))
        if diag_label == "cli_auth_error":
            raise ProviderAuthError("Codex CLI oturumu açık değil. Terminalde `codex login` çalıştırın.", reason=diag_label)
        if diag_label == "cli_quota_or_rate_error" or "usage limit" in state["error_text"].lower() or "rate limit" in state["error_text"].lower():
            raise ProviderQuotaError("Codex CLI kota/hız sınırına ulaştı.", reason="codex_quota_limit", retryable=True)
        if state["tool_violation"]:
            raise ProviderUncertainError("Codex CLI izinsiz yerleşik araç çalıştırmaya teşebbüs etti.", reason="native_tool_violation")
        if returncode != 0 or state["failure"] or not state["done"]:
            raise ProviderUncertainError(
                f"Codex CLI turu tamamlanmadı (kod={returncode}, tanı={diag_label}).",
                reason=diag_label,
                diagnostics={"exit_code": returncode, "diagnostic": diag_label},
            )
        final_text = state["answer_parts"][-1] if state["answer_parts"] else state["last_answer"]
        final_text = check_output_safety(final_text)
        session_id = state["thread"] or request.session_id or ""
        safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=session_id, usage=state["usage"], model=request.model))
        return TurnResult(
            text=final_text,
            usage=state["usage"],
            session_id=session_id,
            model=request.model,
            provider_kind=self.kind,
            thinking="\n".join(state["thinking_parts"]),
            stop_reason="completed",
            diagnostics={"engine": "codex_cli", "diagnostic": diag_label},
        )
