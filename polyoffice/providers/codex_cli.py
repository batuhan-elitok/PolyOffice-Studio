"""OpenAI Codex CLI (ChatGPT subscription) adapter with live JSONL streaming."""
import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from contextlib import contextmanager
import json
import os
import queue
import subprocess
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
    MAX_STDERR_CAPTURE,
    ProcessTreeGuard,
    cli_sandbox_cwd,
    probe_cli_version,
    profile_env_for_account,
    resolve_cli_command,
    run_streaming_cli,
    sanitized_cli_env,
    silent_windows_popen_kwargs,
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


class CodexAppServerSession:
    """Persistent multi-turn `codex app-server --listen stdio://` JSON-RPC worker.

    Holds ONE console-free `codex.exe` process inside `ProcessTreeGuard` across turns,
    dropping Turn 2+ latency from ~4-6s cold `codex exec resume` down to ~1.0s with ~85% prompt cache hits.
    """

    def __init__(
        self,
        exe: str,
        *,
        profile: AccountProfile,
        model: str,
        workdir: str | None = None,
    ) -> None:
        self._exe = str(exe)
        self._profile = profile
        self._model = str(model or "default")
        self._workdir = workdir
        self._lock = threading.Lock()
        self._closed = False
        self._started = False
        self._seq = 0
        self._cwd_cm = None
        self._cwd = ""
        self._guard: ProcessTreeGuard | None = None
        self._proc: subprocess.Popen | None = None
        self._job_protected = False
        self._lines: queue.Queue[bytes | None] = queue.Queue()
        self._stderr_chunks: list[bytes] = []
        self._stderr_bytes = 0
        self._last_activity = time.monotonic()
        self._t_out: threading.Thread | None = None
        self._t_err: threading.Thread | None = None
        self.thread_id: str = ""
        self.reported_model: str = ""
        self.turn_count: int = 0

    def is_usable(self) -> bool:
        if self._closed:
            return False
        if not self._started:
            return True
        return self._proc is not None and self._proc.poll() is None

    def _send_rpc(self, obj: dict) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        raw = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        self._proc.stdin.write(raw)
        self._proc.stdin.flush()

    def _rpc_call(self, method: str, params: dict, *, timeout: float = 20.0, cancel_event=None) -> dict:
        self._seq += 1
        req_id = self._seq
        self._send_rpc({"id": req_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                self.close()
                raise ProviderCancelledError("Codex oturumu kullanıcı tarafından durduruldu.", reason="user_cancelled")
            try:
                raw = self._lines.get(timeout=0.05)
            except queue.Empty:
                continue
            if raw is None:
                self.close()
                raise ProviderUncertainError("Codex app-server beklenmedik şekilde kapandı.", reason="codex_server_closed")
            try:
                msg = json.loads(raw.decode("utf-8", "strict"))
            except (ValueError, UnicodeError):
                continue
            if not isinstance(msg, dict):
                continue
            if "method" in msg and "id" in msg:
                # Reject unexpected server->client requests cleanly
                try:
                    self._send_rpc({"id": msg["id"], "error": {"code": -32601, "message": "Unsupported client request"}})
                except OSError:
                    pass
                continue
            if msg.get("id") == req_id:
                if "error" in msg:
                    err = msg.get("error") or {}
                    emsg = str(err.get("message") or err.get("code") or "rpc_error")[:220]
                    low = emsg.lower()
                    if any(k in low for k in ("not logged in", "unauthorized", "auth")):
                        self.close()
                        raise ProviderAuthError("Codex CLI oturumu açık değil.", reason="cli_auth_error")
                    if any(k in low for k in ("usage limit", "rate limit", "quota")):
                        self.close()
                        raise ProviderQuotaError("Codex CLI kota/hız sınırına ulaştı.", reason="codex_quota_limit", retryable=True)
                    self.close()
                    raise ProviderUncertainError(f"Codex app-server hatası: {emsg}", reason="codex_rpc_error")
                return msg.get("result") if isinstance(msg.get("result"), dict) else {}
        self.close()
        raise ProviderUncertainError(f"Codex app-server '{method}' zaman aşımına uğradı.", reason="cli_timeout")

    def _ensure_started(self, *, allow_native_tools: bool = False, developer_instructions: str = "", cancel_event=None) -> None:
        if self._started:
            if self._proc is None or self._proc.poll() is not None:
                raise ProviderUncertainError("Codex kalıcı oturumu kapandı.", reason="persistent_session_closed")
            return
        if self._closed:
            raise ProviderUncertainError("Codex kalıcı oturumu kapatıldı.", reason="persistent_session_closed")

        self._cwd_cm = cli_sandbox_cwd(ProviderKind.CODEX_CLI, self._workdir)
        self._cwd = self._cwd_cm.__enter__()
        argv = [self._exe, "app-server", "--listen", "stdio://"]
        for entry in CODEX_SAFE_CONFIG:
            if allow_native_tools and entry == "features.shell_tool=false":
                continue
            argv += ["-c", entry]
        env = sanitized_cli_env(extra=profile_env_for_account(self._profile), strip_api_keys=True)
        kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "cwd": self._cwd,
            "env": env,
            "bufsize": 0,
        }
        if os.name == "nt":
            kwargs.update(silent_windows_popen_kwargs())
        else:
            kwargs["start_new_session"] = True

        self._guard = ProcessTreeGuard()
        try:
            self._proc = subprocess.Popen(argv, **kwargs)
        except OSError as exc:
            self.close()
            raise ProviderUncertainError(f"Codex app-server başlatılamadı ({type(exc).__name__}).", reason="cli_spawn_failed") from None
        job_assigned = self._guard.assign(self._proc)
        self._job_protected = bool(self._guard.active_job_object and job_assigned)
        self._started = True
        self._last_activity = time.monotonic()

        def _read_out():
            try:
                assert self._proc is not None and self._proc.stdout is not None
                while True:
                    line = self._proc.stdout.readline(256 * 1024)
                    if not line:
                        break
                    self._last_activity = time.monotonic()
                    self._lines.put(line)
            except OSError:
                pass
            finally:
                self._lines.put(None)

        def _read_err():
            try:
                assert self._proc is not None and self._proc.stderr is not None
                while True:
                    ch = self._proc.stderr.read(4096)
                    if not ch:
                        break
                    self._last_activity = time.monotonic()
                    if self._stderr_bytes < MAX_STDERR_CAPTURE:
                        take = ch[: MAX_STDERR_CAPTURE - self._stderr_bytes]
                        self._stderr_chunks.append(take)
                        self._stderr_bytes += len(take)
            except OSError:
                pass

        self._t_out = threading.Thread(target=_read_out, daemon=True, name="po-codex-rpc-out")
        self._t_err = threading.Thread(target=_read_err, daemon=True, name="po-codex-rpc-err")
        self._t_out.start()
        self._t_err.start()

        self._rpc_call(
            "initialize",
            {"clientInfo": {"name": "polyoffice-studio", "version": "2.44"}, "capabilities": {"experimentalApi": True}},
            timeout=15.0,
            cancel_event=cancel_event,
        )
        self._send_rpc({"method": "initialized", "params": {}})
        th_params: dict = {
            "cwd": self._cwd,
            "approvalPolicy": "never",
            "sandbox": "read-only",
            "ephemeral": True,
        }
        if self._model and self._model != "default":
            th_params["model"] = self._model
        if developer_instructions:
            th_params["developerInstructions"] = developer_instructions
        th_res = self._rpc_call("thread/start", th_params, timeout=20.0, cancel_event=cancel_event)
        th_obj = th_res.get("thread") if isinstance(th_res.get("thread"), dict) else {}
        self.thread_id = str(th_obj.get("id") or th_res.get("threadId") or th_res.get("id") or "")
        if isinstance(th_res.get("model"), str) and th_res["model"].strip():
            self.reported_model = th_res["model"].strip()
        if not self.thread_id:
            self.close()
            raise ProviderUncertainError("Codex app-server thread kimliği döndürmedi.", reason="codex_thread_missing")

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
            has_po_tools = ("<<<TOOL_CALL>>>" in (request.instruction or "")) or ("<<<TOOL_CALL>>>" in (request.prompt or ""))
            guard_prefix = (
                ""
                if (request.allow_native_tools or self.turn_count > 0)
                else (
                    "Never invoke your built-in Codex CLI shell/file tools; instead, actively emit the PolyOffice `<<<TOOL_CALL>>>` blocks defined below to run workspace/command tools.\n"
                    if has_po_tools
                    else "Do not invoke your own native CLI shell tools, connectors, subagents, or local file tools directly. Respond only with text/JSON.\n"
                )
            )
            dev_inst = f"{guard_prefix}{request.instruction}".strip() if not self._started else ""
            self._ensure_started(
                allow_native_tools=request.allow_native_tools,
                developer_instructions=dev_inst,
                cancel_event=cancel_event,
            )
            combined = request.prompt if (self.turn_count == 0 and dev_inst) else f"{request.instruction}\n--- TASK DATA ---\n{request.prompt}"
            turn_params: dict = {
                "threadId": self.thread_id,
                "input": [{"type": "text", "text": combined}],
            }
            if request.effort and request.effort != "default":
                turn_params["effort"] = request.effort
            if self.thread_id:
                safe_emit(on_event, TurnEvent("session", session_id=self.thread_id))

            tr_res = self._rpc_call("turn/start", turn_params, timeout=25.0, cancel_event=cancel_event)
            turn_id = str(((tr_res.get("turn") or {}) if isinstance(tr_res.get("turn"), dict) else {}).get("id") or "")
            safe_emit(on_event, TurnEvent("progress", detail="codex_turn_started"))

            chunks: list[str] = []
            thinking_parts: list[str] = []
            completed_answers: list[str] = []
            usage: dict = {}
            failed = False
            error_text = ""
            tool_violation = False
            done = False
            deadline = time.monotonic() + request.timeout_seconds
            eff_low = str(request.effort or "default").lower()
            idle_cap = float(min(request.timeout_seconds, 150 if eff_low in ("high", "xhigh", "max", "ultra") else 105))
            self._last_activity = time.monotonic()

            while not done:
                if cancel_event is not None and cancel_event.is_set():
                    if turn_id:
                        try:
                            self._send_rpc({"id": self._seq + 1, "method": "turn/interrupt", "params": {"threadId": self.thread_id, "turnId": turn_id}})
                        except OSError:
                            pass
                    self.close()
                    raise ProviderCancelledError("Codex CLI turu kullanıcı tarafından durduruldu.", reason="user_cancelled")
                now_m = time.monotonic()
                if now_m >= deadline:
                    self.close()
                    raise ProviderUncertainError("Codex CLI turu zaman aşımına uğradı; otomatik tekrar yok.", reason="cli_timeout")
                if idle_cap > 0.0 and (now_m - self._last_activity) >= idle_cap:
                    self.close()
                    raise ProviderUncertainError(
                        f"Codex CLI süreci {int(idle_cap)} sn boyunca hiç çıktı vermediği için durduruldu (sessiz takılma koruması).",
                        reason="cli_idle_timeout",
                    )
                try:
                    raw = self._lines.get(timeout=0.05)
                except queue.Empty:
                    continue
                if raw is None:
                    break
                try:
                    ev = json.loads(raw.decode("utf-8", "strict"))
                except (ValueError, UnicodeError):
                    continue
                if not isinstance(ev, dict):
                    continue
                meth = str(ev.get("method") or "")
                params = ev.get("params") if isinstance(ev.get("params"), dict) else {}
                if meth == "item/agentMessage/delta":
                    d = params.get("delta")
                    if isinstance(d, str) and d:
                        chunks.append(d)
                        safe_emit(on_event, TurnEvent("text_delta", text=d))
                elif meth in ("item/reasoning/delta", "item/reasoning/summaryTextDelta"):
                    d = params.get("delta") or params.get("text")
                    if isinstance(d, str) and d:
                        thinking_parts.append(d)
                        safe_emit(on_event, TurnEvent("thinking_delta", text=d))
                elif meth in ("item/started", "item/completed"):
                    item = params.get("item") if isinstance(params.get("item"), dict) else {}
                    itype = str(item.get("type") or "")
                    if not request.allow_native_tools and itype not in ("userMessage", "agentMessage", "agent_message", "reasoning", "plan", "todo_list", ""):
                        tool_violation = True
                    if meth == "item/completed" and itype in ("agentMessage", "agent_message"):
                        txt = item.get("text")
                        if isinstance(txt, str) and txt:
                            completed_answers.append(txt)
                    elif meth == "item/completed" and itype == "reasoning":
                        txt = item.get("text")
                        if isinstance(txt, str) and txt and not thinking_parts:
                            thinking_parts.append(txt)
                            safe_emit(on_event, TurnEvent("thinking_delta", text=txt))
                elif meth == "thread/tokenUsage/updated":
                    tu = params.get("tokenUsage") if isinstance(params.get("tokenUsage"), dict) else {}
                    tot = tu.get("total") if isinstance(tu.get("total"), dict) else {}
                    norm = normalize_usage(
                        {
                            "input_tokens": tot.get("inputTokens"),
                            "output_tokens": tot.get("outputTokens"),
                            "cached_tokens": tot.get("cachedInputTokens"),
                            "reasoning_tokens": tot.get("reasoningOutputTokens"),
                            "total_tokens": tot.get("totalTokens"),
                        }
                    )
                    if norm:
                        usage = norm
                        safe_emit(on_event, TurnEvent("usage", usage=usage))
                elif meth == "error":
                    err_obj = params.get("error") if isinstance(params.get("error"), dict) else {}
                    emsg = str(err_obj.get("message") or params.get("message") or "")
                    if emsg:
                        error_text = emsg[:240]
                    if params.get("willRetry") is False:
                        failed = True
                elif meth == "turn/completed":
                    done = True
                    t_obj = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                    if str(t_obj.get("status") or "").lower() in ("failed", "error", "interrupted", "cancelled"):
                        failed = True

            stderr_raw = b"".join(self._stderr_chunks)
            diag_label = process_diagnostic(stderr_raw)
            err_low = error_text.lower()
            if diag_label == "cli_auth_error" or "not logged in" in err_low or "unauthorized" in err_low:
                self.close()
                raise ProviderAuthError("Codex CLI oturumu açık değil. Terminalde `codex login` çalıştırın.", reason="cli_auth_error")
            if diag_label == "cli_quota_or_rate_error" or "usage limit" in err_low or "rate limit" in err_low:
                self.close()
                raise ProviderQuotaError("Codex CLI kota/hız sınırına ulaştı.", reason="codex_quota_limit", retryable=True)
            if tool_violation:
                self.close()
                raise ProviderUncertainError("Codex CLI izinsiz yerleşik araç çalıştırmaya teşebbüs etti.", reason="native_tool_violation")
            final_text = (completed_answers[-1] if completed_answers else "".join(chunks)).strip()
            if failed or not done or not final_text:
                self.close()
                hint = f" — {error_text}" if error_text else ""
                raise ProviderUncertainError(
                    f"Codex app-server turu tamamlanmadı (tanı={diag_label}){hint}.",
                    reason=diag_label,
                    diagnostics={"diagnostic": diag_label, "error": error_text},
                )

            final_text = check_output_safety(final_text)
            self.turn_count += 1
            rep_model = self.reported_model or request.model
            safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=self.thread_id, usage=usage, model=rep_model))
            return TurnResult(
                text=final_text,
                usage=usage,
                session_id=self.thread_id,
                model=rep_model,
                provider_kind=ProviderKind.CODEX_CLI,
                thinking="".join(thinking_parts),
                stop_reason="completed",
                diagnostics={
                    "engine": "codex_app_server_stream",
                    "persistent_session": True,
                    "ephemeral": True,
                    "turn_index": self.turn_count,
                    "job_object_active": bool(self._job_protected),
                    "reported_model": self.reported_model,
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


class CodexCliAdapter:
    kind = ProviderKind.CODEX_CLI

    def __init__(self, *, runner=run_streaming_cli, metadata_fn=codex_metadata, session_factory=None):
        self._runner = runner
        self._metadata_fn = metadata_fn
        self._session_factory = session_factory
        self._meta_cache: dict[tuple[str, str], tuple[float, dict]] = {}
        self._tls = threading.local()
        self._warm_lock = threading.Lock()
        self._warm_entries: dict[str, dict] = {}
        self._warm_reaper: threading.Timer | None = None
        self._ephemeral_thread_ids: set[str] = set()

    def close_warm_sessions(self, pool_key: str | None = None, *, only_idle: bool = False) -> None:
        to_close = []
        with self._warm_lock:
            if pool_key is not None:
                ent = self._warm_entries.pop(pool_key, None)
                if ent is not None:
                    to_close.append(ent["session"])
            elif only_idle:
                for k in list(self._warm_entries.keys()):
                    if not self._warm_entries[k]["in_use"]:
                        to_close.append(self._warm_entries.pop(k)["session"])
                if not self._warm_entries and self._warm_reaper is not None:
                    self._warm_reaper.cancel()
                    self._warm_reaper = None
            else:
                if self._warm_reaper is not None:
                    self._warm_reaper.cancel()
                    self._warm_reaper = None
                to_close = [e["session"] for e in self._warm_entries.values()]
                self._warm_entries.clear()
        for s in to_close:
            try:
                s.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def _schedule_reaper_locked(self) -> None:
        if (self._warm_reaper is not None and self._warm_reaper.is_alive()) or not self._warm_entries:
            return
        t = threading.Timer(30.0, self._reap_warm_idle)
        t.daemon = True
        t.name = "po-codex-pool-reaper"
        self._warm_reaper = t
        t.start()

    def _reap_warm_idle(self) -> None:
        now = time.monotonic()
        drop = []
        with self._warm_lock:
            self._warm_reaper = None
            for k in list(self._warm_entries.keys()):
                e = self._warm_entries[k]
                if not e["in_use"] and (not e["session"].is_usable() or (now - e["last_used"]) >= 180.0):
                    drop.append(self._warm_entries.pop(k)["session"])
            if self._warm_entries:
                self._schedule_reaper_locked()
        for s in drop:
            try:
                s.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    @contextmanager
    def persistent_session(self, profile: AccountProfile, *, model: str, effort: str, workdir: str | None = None):
        if self._runner is not run_streaming_cli and self._session_factory is None:
            yield None
            return
        try:
            cmd = self._command(profile)
        except Exception:
            yield None
            return
        factory = self._session_factory or (lambda exe, prof, mod, wd: CodexAppServerSession(exe, profile=prof, model=mod, workdir=wd))
        sess = factory(cmd[0], profile, model, workdir)
        prev = getattr(self._tls, "active_session", None)
        self._tls.active_session = (profile.id, model, sess)
        try:
            yield sess
        finally:
            self._tls.active_session = prev
            try:
                sess.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    @contextmanager
    def warm_session(self, pool_key: str, profile: AccountProfile, *, model: str, effort: str, workdir: str | None = None):
        if (self._runner is not run_streaming_cli and self._session_factory is None) or not pool_key:
            yield None
            return
        try:
            cmd = self._command(profile)
        except Exception:
            yield None
            return
        sig = (profile.id, str(model or "default"))
        factory = self._session_factory or (lambda exe, prof, mod, wd: CodexAppServerSession(exe, profile=prof, model=mod, workdir=wd))
        evict = []
        sess = None
        now = time.monotonic()
        with self._warm_lock:
            existing = self._warm_entries.get(pool_key)
            if existing is not None:
                if existing["in_use"]:
                    yield None
                    return
                if existing["sig"] == sig and existing["session"].is_usable():
                    existing["in_use"] = True
                    existing["last_used"] = now
                    sess = existing["session"]
                else:
                    evict.append(self._warm_entries.pop(pool_key)["session"])
            if sess is None:
                while len(self._warm_entries) >= 2:
                    idle_k = sorted((k for k, e in self._warm_entries.items() if not e["in_use"]), key=lambda k: self._warm_entries[k]["last_used"])
                    if not idle_k:
                        break
                    evict.append(self._warm_entries.pop(idle_k[0])["session"])
                sess = factory(cmd[0], profile, model, workdir)
                self._warm_entries[pool_key] = {"sig": sig, "session": sess, "in_use": True, "last_used": now}
            self._schedule_reaper_locked()
        for old in evict:
            try:
                old.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        prev = getattr(self._tls, "active_session", None)
        self._tls.active_session = (profile.id, model, sess)
        try:
            yield sess
        finally:
            self._tls.active_session = prev
            drop_s = False
            with self._warm_lock:
                ent = self._warm_entries.get(pool_key)
                if ent is not None and ent["session"] is sess:
                    if sess.is_usable():
                        ent["in_use"] = False
                        ent["last_used"] = time.monotonic()
                        self._schedule_reaper_locked()
                    else:
                        self._warm_entries.pop(pool_key, None)
                        drop_s = True
            if drop_s:
                try:
                    sess.close()
                except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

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

    def refresh_usage_only(self, profile: AccountProfile) -> list[dict] | None:
        """Fast silent quota-only read via Codex app-server (zero MCP spawns, zero CMD flash)."""
        cmd = resolve_cli_command(self.kind, profile.cli_path)
        if not cmd:
            return None
        if self._metadata_fn is not codex_metadata:
            try:
                meta = self._call_metadata(cmd[0], profile, use_cache=False)
                return _format_codex_limits_as_usage(meta.get("limits") or {})
            except Exception:
                return None
        from ..codex_probe import read_limits, server as codex_probe_server

        codex_home = str(getattr(profile, "profile_dir", "") or "").strip() or None
        try:
            with tempfile.TemporaryDirectory(prefix="polyoffice-quota-") as cwd:
                with codex_probe_server(cmd[0], cwd, None, codex_home=codex_home) as client:
                    limits = read_limits(client)
            return _format_codex_limits_as_usage(limits)
        except Exception:
            return None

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
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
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
        active = getattr(self._tls, "active_session", None)
        if active is not None:
            act_acc_id, act_model, act_sess = active
            if (
                act_acc_id == profile.id
                and act_model == request.model
                and act_sess is not None
                and act_sess.is_usable()
                and (not request.session_id or not act_sess.thread_id or request.session_id == act_sess.thread_id)
            ):
                res = act_sess.send_turn(request, on_event=on_event, cancel_event=cancel_event)
                if res.session_id:
                    with self._warm_lock:
                        if len(self._ephemeral_thread_ids) > 256:
                            self._ephemeral_thread_ids.clear()
                        self._ephemeral_thread_ids.add(res.session_id)
                return res

        # If a previous warm CodexAppServerSession closed, never pass its in-memory ephemeral thread_id
        # to disk-backed `codex exec resume` (which would fail with thread-not-found).
        if request.session_id:
            with self._warm_lock:
                is_eph = request.session_id in self._ephemeral_thread_ids
            if is_eph:
                request = TurnRequest(
                    account_id=request.account_id,
                    model=request.model,
                    effort=request.effort,
                    instruction=request.instruction,
                    prompt=request.prompt,
                    workdir=request.workdir,
                    session_id=None,
                    allow_native_tools=request.allow_native_tools,
                    timeout_seconds=request.timeout_seconds,
                    max_output_tokens=request.max_output_tokens,
                    attachments=request.attachments,
                    metadata={k: v for k, v in (request.metadata or {}).items() if k != "persist_session"},
                )

        cmd_prefix = self._command(profile)
        has_po_tools = ("<<<TOOL_CALL>>>" in (request.instruction or "")) or ("<<<TOOL_CALL>>>" in (request.prompt or ""))
        guard_prefix = (
            ""
            if request.allow_native_tools
            else (
                "Never invoke your built-in Codex CLI shell/file tools; instead, actively emit the PolyOffice `<<<TOOL_CALL>>>` blocks defined below to run workspace/command tools.\n"
                if has_po_tools
                else "Do not invoke your own native CLI shell tools, connectors, subagents, or local file tools directly. Respond only with text/JSON.\n"
            )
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
