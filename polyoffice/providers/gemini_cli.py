"""Google Gemini CLI (Google account OAuth / subscription) adapter with NDJSON streaming."""
import json
from pathlib import Path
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
    TurnResult,
    TurnRequest,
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
    silent_windows_popen_kwargs,
)

GEMINI_CLI_MODELS = (
    ("auto", "Gemini CLI Otomatik (Önerilen)", 1_048_576, True),
    ("gemini-2.5-pro", "Gemini 2.5 Pro (Gemini CLI)", 1_048_576, True),
    ("gemini-3.5-flash", "Gemini 3.5 Flash (Gemini CLI)", 1_048_576, True),
    ("gemini-3.1-flash-lite", "Gemini 3.1 Flash-Lite (Gemini CLI)", 1_048_576, False),
)

_GEMINI_MODEL_HEAD_RE = re.compile(r"^([a-z0-9][a-z0-9._-]{1,80})\s+\(([^()]{1,120})\)\s*$")
_GEMINI_CTX_RE = re.compile(r"context\s+limit\s*:\s*([0-9][0-9.,_]*)\s*input", re.IGNORECASE)


def parse_gemini_models_output(text: str) -> list[ModelSpec]:
    """Parse live `gemini --list-models` output into ModelSpec entries."""
    specs: list[ModelSpec] = []
    seen: set[str] = set()
    cur: dict | None = None

    def _flush() -> None:
        nonlocal cur
        if not cur:
            return
        mid = cur["id"]
        if mid not in seen:
            seen.add(mid)
            low = mid.lower()
            thinking = ("lite" not in low) or ("thinking" in low)
            disp = cur["display"]
            if disp.lower() == mid.lower():
                disp = f"{mid} (Gemini CLI)"
            elif "(gemini cli)" not in disp.lower():
                disp = f"{disp} (Gemini CLI)"
            specs.append(
                ModelSpec(
                    id=mid,
                    provider=ProviderKind.GEMINI_CLI,
                    display_name=disp,
                    efforts=("default", "low", "medium", "high") if thinking else ("default",),
                    supports_streaming=True,
                    supports_thinking=thinking,
                    supports_tools=False,
                    context_window=cur.get("ctx"),
                    source="gemini_cli_live",
                )
            )
        cur = None

    for raw_line in (text or "").splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if not raw_line.startswith((" ", "\t")):
            m = _GEMINI_MODEL_HEAD_RE.match(stripped)
            if m:
                _flush()
                cur = {"id": m.group(1).strip(), "display": m.group(2).strip(), "ctx": None}
            continue
        if cur is not None:
            mc = _GEMINI_CTX_RE.search(stripped)
            if mc:
                digits = re.sub(r"[^0-9]", "", mc.group(1))
                if digits:
                    try:
                        cur["ctx"] = int(digits)
                    except ValueError:
                        pass
    _flush()
    return specs


def _run_gemini_subcommand(
    cmd_prefix: list[str],
    *subargs: str,
    profile: AccountProfile | None = None,
    timeout: float = 12.0,
) -> tuple[int, str]:
    extra = profile_env_for_account(profile) if profile is not None else None
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "timeout": timeout,
        "check": False,
        "env": sanitized_cli_env(extra=extra, strip_api_keys=True),
        **silent_windows_popen_kwargs(),
    }
    try:
        proc = subprocess.run([*cmd_prefix, *subargs], **kwargs)
        combined = (proc.stdout or b"") + (b"\n" + proc.stderr if proc.stderr else b"")
        return proc.returncode, combined.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def _classify_gemini_stderr(stderr_text: str) -> str:
    low = stderr_text.lower()
    if any(k in low for k in ("no longer supported", "migrate to the antigravity", "google_cloud_project")):
        return "gemini_cli_deprecated_individual"
    if any(k in low for k in ("not authenticated", "login required", "oauth", "unauthorized", "401", "credentials")):
        return "gemini_auth_error"
    if any(k in low for k in ("quota", "rate limit", "resource_exhausted", "429", "too many requests")):
        return "gemini_quota_limit"
    if any(k in low for k in ("network", "econnrefused", "timed out", "enotfound")):
        return "gemini_network_error"
    return "gemini_cli_error"


class GeminiCliAdapter:
    """Runs official @google/gemini-cli in headless `--output-format stream-json` mode."""

    kind = ProviderKind.GEMINI_CLI
    META_CACHE_TTL = 25.0

    def __init__(self, *, runner=run_streaming_cli, subcmd_runner=_run_gemini_subcommand):
        self._runner = runner
        self._subcmd_runner = subcmd_runner
        self._cache_lock = threading.Lock()
        self._models_cache: dict[tuple[tuple[str, ...], str], tuple[float, list[ModelSpec]]] = {}

    def _cache_key(self, cmd: list[str], profile: AccountProfile) -> tuple[tuple[str, ...], str]:
        pdir = str(getattr(profile, "profile_dir", "") or "").strip()
        return (tuple(cmd), pdir)

    def invalidate_cache(self, profile: AccountProfile | None = None) -> None:
        with self._cache_lock:
            if profile is None:
                self._models_cache.clear()
                return
            pdir = str(getattr(profile, "profile_dir", "") or "").strip()
            for key in [k for k in self._models_cache if k[1] == pdir]:
                self._models_cache.pop(key, None)

    def refresh_usage_only(self, profile: AccountProfile) -> list[dict]:
        """Gemini CLI does not expose live quota windows; avoid unnecessary periodic subprocess spawns."""
        return []

    def _query_live_models(self, cmd: list[str], profile: AccountProfile, *, force: bool = False) -> list[ModelSpec]:
        key = self._cache_key(cmd, profile)
        if not force:
            with self._cache_lock:
                cached = self._models_cache.get(key)
            if cached and (time.monotonic() - cached[0]) < self.META_CACHE_TTL:
                return list(cached[1])
        try:
            rc, out = self._subcmd_runner(cmd, "--list-models", profile=profile)
        except TypeError:
            rc, out = self._subcmd_runner(cmd, "--list-models")
        live = parse_gemini_models_output(out) if rc == 0 else []
        if live:
            with self._cache_lock:
                self._models_cache[key] = (time.monotonic(), list(live))
        return live

    def _command(self, profile: AccountProfile) -> list[str]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            raise ProviderBlockedError(
                "Gemini CLI bulunamadı. Kurmak için: npm install -g @google/gemini-cli ardından `gemini` ile Google girişi yapın.",
                reason="gemini_cli_missing",
            )
        return cmd

    @staticmethod
    def _has_oauth_creds(base_dir: Path) -> bool:
        for rel in (
            (".gemini", "oauth_creds.json"),
            ("oauth_creds.json",),
            (".gemini", "google_accounts.json"),
            ("google_accounts.json",),
        ):
            cand = base_dir.joinpath(*rel)
            try:
                if cand.is_file() and cand.stat().st_size > 2:
                    return True
            except OSError:
                continue
        return False

    @staticmethod
    def _read_active_email(base_dir: Path) -> str:
        """Read non-secret active Google account email from Gemini CLI's google_accounts.json."""
        for rel in ((".gemini", "google_accounts.json"), ("google_accounts.json",)):
            cand = base_dir.joinpath(*rel)
            try:
                if cand.is_file() and cand.stat().st_size <= 32_768:
                    data = json.loads(cand.read_text(encoding="utf-8", errors="ignore"))
                    if isinstance(data, dict):
                        active = str(data.get("active") or "").strip()
                        if "@" in active and len(active) <= 120:
                            return active
            except (OSError, ValueError):
                continue
        return ""

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return HealthStatus(
                False,
                self.kind,
                "Gemini CLI kurulu değil (kurulum: npm install -g @google/gemini-cli).",
            )
        ver = probe_cli_version(cmd)
        live_models = self._query_live_models(cmd, profile, force=True)
        n_models = len(live_models) if live_models else len(GEMINI_CLI_MODELS)
        pdir = str(getattr(profile, "profile_dir", "") or "").strip()
        if pdir:
            base = Path(pdir).expanduser()
            has_auth = self._has_oauth_creds(base)
            active_email = self._read_active_email(base)
            detail = (
                f"Gemini CLI hazır ({ver or 'kurulu'}) · {n_models} {'canlı ' if live_models else ''}model · Google OAuth aktif (izole profil)."
                if has_auth
                else f"Gemini CLI kurulu ({ver or 'kurulu'}) · Tarayıcıdan Google girişi bekleniyor (🔑 butonuna tıklayın)."
            )
            return HealthStatus(
                True,
                self.kind,
                detail,
                version=ver,
                authenticated=has_auth,
                binary_path=cmd[-1],
                models_count=n_models,
                diagnostics={"active_email": active_email} if active_email else {},
            )
        has_default_auth = self._has_oauth_creds(Path.home())
        active_email = self._read_active_email(Path.home())
        return HealthStatus(
            True,
            self.kind,
            f"Gemini CLI hazır ({ver or 'kurulu'}) · {n_models} {'canlı ' if live_models else ''}model · {'Google OAuth aktif' if has_default_auth else 'Google OAuth oturumu kullanılır'}.",
            version=ver,
            authenticated=True if has_default_auth else None,
            binary_path=cmd[-1],
            models_count=n_models,
            diagnostics={"active_email": active_email} if active_email else {},
        )

    def list_models(self, profile: AccountProfile, secret: str | None = None, *, force: bool = False) -> list[ModelSpec]:
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if cmd:
            live = self._query_live_models(cmd, profile, force=force)
            if live:
                return live
        models = [
            ModelSpec(
                id=mid,
                provider=self.kind,
                display_name=title,
                efforts=("default", "low", "medium", "high") if thinking else ("default",),
                supports_streaming=True,
                supports_thinking=thinking,
                supports_tools=False,
                context_window=ctx,
                source="gemini_cli_fallback",
            )
            for mid, title, ctx, thinking in GEMINI_CLI_MODELS
        ]
        if profile.default_model and all(m.id != profile.default_model for m in models):
            models.insert(
                0,
                ModelSpec(
                    id=profile.default_model,
                    provider=self.kind,
                    display_name=f"{profile.default_model} (Özel Gemini CLI)",
                    efforts=("default", "low", "medium", "high"),
                    supports_streaming=True,
                    supports_thinking=True,
                    source="user_configured",
                ),
            )
        return models

    def build_argv(self, cmd_prefix: list[str], request: TurnRequest) -> list[str]:
        # Gemini CLI 0.73+ (yargs) rejects empty `-p ""`; pass a minimal non-empty directive + `--skip-trust`.
        argv = [*cmd_prefix, "-p", "Follow the instructions provided on stdin.", "--skip-trust", "--output-format", "stream-json"]
        if request.model and request.model not in ("default", "auto"):
            argv += ["-m", request.model]
        if request.session_id:
            argv += ["-r", request.session_id]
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
            else "Do not invoke your own built-in CLI shell, web, or file tools directly. Respond only with text/JSON (or the prompt's <<<TOOL_CALL>>> / <<<FILE:...>>> protocol blocks when requested).\n"
        )
        combined = f"{guard_prefix}{request.instruction}\n--- TASK DATA ---\n{request.prompt}"

        state = {
            "session_id": request.session_id or "",
            "model": request.model,
            "model_reported": False,
            "chunks": [],
            "result_text": "",
            "usage": {},
            "done": False,
            "failed": False,
            "error_msg": "",
            "tool_violation": False,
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
            if etype == "init":
                sid = ev.get("session_id")
                if isinstance(sid, str) and sid:
                    state["session_id"] = sid
                    safe_emit(on_event, TurnEvent("session", session_id=sid))
                if isinstance(ev.get("model"), str) and ev["model"]:
                    state["model"] = ev["model"]
                    state["model_reported"] = True
            elif etype == "message":
                role = ev.get("role")
                content = ev.get("content")
                if role in ("assistant", "model", None) and isinstance(content, str) and content:
                    if ev.get("delta") is True:
                        state["chunks"].append(content)
                        safe_emit(on_event, TurnEvent("text_delta", text=content))
                    else:
                        state["chunks"].append(content)
                        safe_emit(on_event, TurnEvent("text_delta", text=content))
            elif etype == "tool_use":
                if not request.allow_native_tools:
                    state["tool_violation"] = True
                safe_emit(on_event, TurnEvent("tool_event", detail=str(ev.get("tool_name", "tool"))[:80]))
            elif etype == "error":
                state["failed"] = True
                msg = ev.get("message") or ev.get("error") or ""
                state["error_msg"] = str(msg)[:240]
            elif etype == "result":
                state["done"] = True
                status = str(ev.get("status", "success")).lower()
                if status not in ("success", "ok", "completed"):
                    state["failed"] = True
                if isinstance(ev.get("response"), str) and ev["response"]:
                    state["result_text"] = ev["response"]
                stats = ev.get("stats") if isinstance(ev.get("stats"), dict) else {}
                usage = normalize_usage(
                    {
                        "input_tokens": stats.get("input_tokens") or stats.get("prompt_tokens"),
                        "output_tokens": stats.get("output_tokens") or stats.get("candidates_tokens"),
                        "cached_tokens": stats.get("cached") or stats.get("cached_tokens"),
                        "total_tokens": stats.get("total_tokens"),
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

        diag = _classify_gemini_stderr(stderr_text + " " + state["error_msg"])
        if diag == "gemini_cli_deprecated_individual":
            raise ProviderAuthError(
                "Google, bireysel hesaplar için Gemini CLI desteğini Antigravity'ye taşıdı — lütfen Antigravity (agy) hesabını seçin "
                "(Google Cloud/Enterprise hesabınız varsa GOOGLE_CLOUD_PROJECT tanımlanmalıdır).",
                reason=diag,
            )
        if diag == "gemini_auth_error":
            raise ProviderAuthError("Gemini CLI Google oturumu doğrulanamadı. Terminalde `gemini` ile giriş yapın.", reason=diag)
        if diag == "gemini_quota_limit":
            raise ProviderQuotaError("Gemini CLI kota/hız sınırına ulaştı.", reason=diag, retryable=True)
        if state["tool_violation"]:
            raise ProviderUncertainError("Gemini CLI izinsiz yerleşik araç çalıştırmaya teşebbüs etti.", reason="native_tool_violation")
        if returncode != 0 or state["failed"] or not state["done"]:
            raise ProviderUncertainError(
                f"Gemini CLI turu tamamlanmadı (kod={returncode}, tanı={diag}).",
                reason=diag,
                diagnostics={"exit_code": returncode, "diagnostic": diag},
            )
        final_text = "".join(state["chunks"]).strip() or state["result_text"]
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
            stop_reason="completed",
            diagnostics={
                "engine": "gemini_cli",
                "job_object_active": bool(job_protected),
                "reported_model": state["model"] if state["model_reported"] else "",
            },
        )
