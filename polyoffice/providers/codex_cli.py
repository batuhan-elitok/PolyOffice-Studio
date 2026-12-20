"""OpenAI Codex CLI (ChatGPT subscription) adapter with live JSONL streaming."""
import json
import tempfile
import threading
import time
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
    cli_sandbox_cwd,
    probe_cli_version,
    profile_env_for_account,
    resolve_cli_command,
    run_streaming_cli,
    sanitized_cli_env,
)

FALLBACK_MODELS = (
    ("gpt-6.3-astra", ("high", "medium", "low", "xhigh", "max", "ultra", "persistent")),
    ("gpt-6.2-sol", ("high", "medium", "low", "xhigh")),
    ("gpt-6.2-astra", ("high", "medium", "low", "xhigh")),
    ("gpt-6.1-terra", ("high", "medium", "low")),
    ("gpt-6-sol", ("high", "medium", "low")),
    ("default", ("default",)),
)


def _format_codex_limits_as_usage(limits: dict) -> list[dict]:
    """Normalize Codex CLI app-server quota limits into standard Studio usage rows."""
    if not isinstance(limits, dict):
        return []
    from datetime import datetime, timezone

    rows = []
    for key, fallback_win in (("primary", "5 Saatlik Kalan"), ("secondary", "Haftalık Kalan")):
        entry = limits.get(key)
        if not isinstance(entry, dict):
            continue
        used = entry.get("usedPercent")
        if not isinstance(used, (int, float)):
            continue
        rem = max(0, min(100, int(round(100 - float(used)))))
        mins = entry.get("windowDurationMins")
        if mins == 300:
            win = "Five Hour Limit Remaining"
        elif mins == 10080:
            win = "Weekly Limit Remaining"
        else:
            win = fallback_win
        reset_at = ""
        raw_reset = entry.get("resetsAt")
        if isinstance(raw_reset, (int, float)) and raw_reset > 0:
            reset_at = datetime.fromtimestamp(float(raw_reset), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows.append(
            {
                "bucket": "Codex (GPT)",
                "window": win,
                "remaining": f"{rem}%",
                "reset_at": reset_at,
            }
        )
    return rows


class CodexCliAdapter:
    kind = ProviderKind.CODEX_CLI

    def __init__(self, *, runner=run_streaming_cli, metadata_fn=codex_metadata):
        self._runner = runner
        self._metadata_fn = metadata_fn
        self._meta_cache: dict[tuple[str, str], tuple[float, dict]] = {}

    def invalidate_cache(self, profile: AccountProfile | None = None) -> None:
        if profile is None:
            self._meta_cache.clear()
            return
        pdir = str(getattr(profile, "profile_dir", "") or "").strip()
        for key in [k for k in self._meta_cache if k[1] == pdir]:
            self._meta_cache.pop(key, None)

    def _command(self, profile: AccountProfile) -> list[str]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            raise ProviderBlockedError(
                "Codex CLI (codex.exe) bulunamadı. Kurulu olduğundan emin olun.",
                reason="codex_cli_missing",
            )
        return cmd

    def _call_metadata(
        self,
        exe: str,
        profile: AccountProfile,
        *,
        diagnostic: dict | None = None,
        include_email: bool = False,
        use_cache: bool = False,
    ) -> dict:
        pdir = str(getattr(profile, "profile_dir", "") or "").strip()
        cache_key = (str(exe), pdir)
        now = time.monotonic()
        if use_cache and diagnostic is None and self._metadata_fn is codex_metadata:
            cached = self._meta_cache.get(cache_key)
            if cached and (now - cached[0]) < 25.0:
                return cached[1]
        kwargs: dict = {}
        if diagnostic is not None:
            kwargs["diagnostic"] = diagnostic
        if pdir:
            kwargs["codex_home"] = pdir
        if include_email:
            kwargs["include_email"] = True
        try:
            res = self._metadata_fn(exe, **kwargs)
        except TypeError:
            kwargs.pop("include_email", None)
            try:
                res = self._metadata_fn(exe, **kwargs)
            except TypeError:
                kwargs.pop("codex_home", None)
                res = self._metadata_fn(exe, **kwargs)
        if isinstance(res, dict) and self._metadata_fn is codex_metadata:
            self._meta_cache[cache_key] = (time.monotonic(), res)
        return res

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return HealthStatus(False, self.kind, "Codex CLI kurulu değil (codex bulunamadı).")
        ver = probe_cli_version(cmd)
        diag: dict = {}
        try:
            meta = self._call_metadata(cmd[0], profile, diagnostic=diag, include_email=True)
            limits = meta.get("limits", {})
            usage_rows = _format_codex_limits_as_usage(limits)
            quota_str = " · ".join(f"{r['window']}: {r['remaining']}" for r in usage_rows[:2])
            detail = f"Codex CLI hazır · {len(meta.get('catalog', {}))} canlı model"
            if quota_str:
                detail += f" · {quota_str}"
            active_email = str(meta.get("email") or "").strip()
            return HealthStatus(
                True,
                self.kind,
                detail,
                version=ver,
                authenticated=True,
                binary_path=cmd[0],
                models_count=len(meta.get("catalog", {})),
                diagnostics={"stages": diag, "limits": limits, "usage": usage_rows, "active_email": active_email},
            )
        except Exception as exc:
            iso_hint = " (izole profil — 🔑 Tarayıcıdan Giriş yapın)" if getattr(profile, "profile_dir", "") else ""
            return HealthStatus(
                bool(ver),
                self.kind,
                f"Codex CLI bulundu ({ver or 'sürüm bilinmiyor'}), hesap/metaveri doğrulaması bekliyor{iso_hint}.",
                version=ver,
                authenticated=False if getattr(profile, "profile_dir", "") else None,
                binary_path=cmd[0],
                models_count=0,
                diagnostics={"stages": diag, "meta_error": type(exc).__name__},
            )

    def list_models(self, profile: AccountProfile, secret: str | None = None, *, force: bool = False) -> list[ModelSpec]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if cmd:
            try:
                meta = self._call_metadata(cmd[0], profile, use_cache=not force)
                catalog = meta.get("catalog") or {}
                if catalog:
                    pref_order = ("high", "medium", "xhigh", "low", "max", "ultra", "persistent", "default")
                    models = []
                    for mid, efforts in sorted(catalog.items()):
                        eff_list = list(efforts) if efforts else ["default"]
                        eff_list.sort(key=lambda e: pref_order.index(e) if e in pref_order else 99)
                        models.append(
                            ModelSpec(
                                id=mid,
                                provider=self.kind,
                                display_name=f"{mid} (Codex CLI)",
                                efforts=tuple(eff_list),
                                supports_streaming=True,
                                supports_thinking=bool(efforts),
                                supports_tools=False,
                                source="codex_app_server",
                            )
                        )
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
            "--ignore-rules",
            "--strict-config",
        ]
        if not request.session_id and not (request.metadata or {}).get("persist_session"):
            argv.append("--ephemeral")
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
            else "Do not invoke your own native CLI shell tools, connectors, subagents, or local file tools directly. Respond only with text/JSON (or the prompt's <<<TOOL_CALL>>> / <<<FILE:...>>> protocol blocks when requested).\n"
        )
        combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"

        state = {
            "thread": None,
            "reported_model": "",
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

        result_done_ev = threading.Event()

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
            if isinstance(ev.get("model"), str) and ev["model"].strip():
                state["reported_model"] = ev["model"].strip()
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
                result_done_ev.set()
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
                err_obj = ev.get("error")
                msg = ev.get("message") or (err_obj.get("message") if isinstance(err_obj, dict) else (err_obj if isinstance(err_obj, str) else ""))
                if isinstance(msg, str):
                    state["error_text"] = msg[:240]

        with cli_sandbox_cwd(self.kind, request.workdir) as cwd:
            argv = self.build_argv(cmd_prefix, request, cwd)
            env = sanitized_cli_env(extra=profile_env_for_account(profile), strip_api_keys=True)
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
                combined,
                cwd=cwd,
                env=env,
                timeout=request.timeout_seconds,
                cancel_event=cancel_event,
                on_line=handle_line,
                **runner_extra,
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
            model=state["reported_model"] or request.model,
            provider_kind=self.kind,
            thinking="\n".join(state["thinking_parts"]),
            stop_reason="completed",
            diagnostics={
                "engine": "codex_cli",
                "diagnostic": diag_label,
                "job_object_active": bool(job_protected),
                "reported_model": state["reported_model"],
            },
        )
