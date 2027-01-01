"""Official REST/SSE API Key adapters for Gemini, Anthropic Claude, and OpenAI GPT.

Priority-2 routes behind official subscription CLIs and local Ollama. Uses only
the Python standard library (TLS verified, no redirects, no ambient proxies,
bounded stream reads, live SSE deltas, and strict BudgetGuard / DLP enforcement).
"""
import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from contextlib import contextmanager
import http.client
import json
import re
import socket
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPHandler, HTTPSHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from ..budget_guard import AccountProfile, ProviderKind
from ..oauth import NoRedirect
from .base import (
    EventCallback,
    HealthStatus,
    ModelSpec,
    ProviderAuthError,
    ProviderBlockedError,
    ProviderCancelledError,
    ProviderNetworkError,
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

MAX_API_CATALOG_BYTES = 4 * 1024 * 1024
MAX_SSE_LINE_BYTES = 1_000_000
MAX_SSE_EVENTS = 100_000


def _opener():
    return build_opener(ProxyHandler({}), NoRedirect())


def _format_native_tool_call_block(tool_name: str, raw_args) -> str:
    """Convert provider-native JSON tool_call / functionCall into unified PolyOffice tool block."""
    name = str(tool_name or "").strip()
    if not name:
        return ""
    if isinstance(raw_args, dict):
        args_obj = raw_args
    elif isinstance(raw_args, str):
        s = raw_args.strip()
        try:
            parsed = json.loads(s) if s else {}
            args_obj = parsed if isinstance(parsed, dict) else {"value": parsed}
        except ValueError:
            args_obj = {"raw": s[:2000]}
    else:
        args_obj = {}
    payload = json.dumps({"tool": name, "args": args_obj}, ensure_ascii=False)
    return f"\n<<<TOOL_CALL>>>\n{payload}\n<<<END_TOOL_CALL>>>\n"


class _AbortTracker:
    """Tracks active HTTPConnection and response sockets so cancel_event aborts blocking reads in ~30ms."""

    def __init__(self):
        self._lock = threading.Lock()
        self._conns: list = []
        self._streams: list = []
        self.aborted_reason: str | None = None

    def add_conn(self, conn) -> None:
        with self._lock:
            self._conns.append(conn)
            reason = self.aborted_reason
        if reason is not None:
            self._kill_conn(conn)

    def add_stream(self, stream) -> None:
        with self._lock:
            self._streams.append(stream)
            reason = self.aborted_reason
        if reason is not None:
            self._kill_stream(stream)

    @staticmethod
    def _kill_sock(sock) -> None:
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        # urllib's AbstractHTTPHandler.do_open() calls HTTPConnection.close(), leaving
        # socket._closed=True with _io_refs=1 (held by SocketIO). A plain sock.close()
        # is a no-op while _io_refs > 0, so on Windows a blocked recv() would stall until
        # timeout. Calling _real_close() closes the underlying Winsock/OS handle immediately.
        real_close = getattr(sock, "_real_close", None)
        if callable(real_close):
            try:
                real_close()
            except OSError:
                pass
        try:
            sock.close()
        except OSError:
            pass

    @classmethod
    def _kill_conn(cls, conn) -> None:
        try:
            cls._kill_sock(getattr(conn, "sock", None))
        except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    @classmethod
    def _kill_stream(cls, stream) -> None:
        # Walk nested wrappers (addinfourl -> HTTPResponse -> BufferedReader -> SocketIO -> socket)
        # WITHOUT calling BufferedReader.close() from the watchdog thread (which could block on its lock).
        seen: set[int] = set()
        stack = [stream]
        found_sock = False
        while stack:
            obj = stack.pop()
            if obj is None or id(obj) in seen:
                continue
            seen.add(id(obj))
            if isinstance(obj, socket.socket):
                cls._kill_sock(obj)
                found_sock = True
                continue
            for attr in ("_sock", "sock", "raw", "fp"):
                child = getattr(obj, attr, None)
                if child is not None and id(child) not in seen:
                    stack.append(child)
        if not found_sock:
            try:
                stream.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    def abort(self, reason: str) -> None:
        with self._lock:
            if self.aborted_reason is None:
                self.aborted_reason = reason
            conns = list(self._conns)
            streams = list(self._streams)
        for c in conns:
            self._kill_conn(c)
        for s in streams:
            self._kill_stream(s)


class _TrackedHTTPHandler(HTTPHandler):
    def __init__(self, tracker: _AbortTracker):
        super().__init__()
        self._tracker = tracker

    def do_open(self, http_class, req, **http_conn_args):
        tracker = self._tracker

        def _factory(*args, **kwargs):
            conn = http_class(*args, **kwargs)
            tracker.add_conn(conn)
            return conn

        return super().do_open(_factory, req, **http_conn_args)


class _TrackedHTTPSHandler(HTTPSHandler):
    def __init__(self, tracker: _AbortTracker):
        super().__init__()
        self._tracker = tracker

    def do_open(self, http_class, req, **http_conn_args):
        tracker = self._tracker

        def _factory(*args, **kwargs):
            conn = http_class(*args, **kwargs)
            tracker.add_conn(conn)
            return conn

        return super().do_open(_factory, req, **http_conn_args)


def _tracked_opener(tracker: _AbortTracker):
    return build_opener(
        ProxyHandler({}),
        NoRedirect(),
        _TrackedHTTPHandler(tracker),
        _TrackedHTTPSHandler(tracker),
    )


@contextmanager
def _cancellable_open(custom_opener, req: Request, *, timeout: float, deadline: float, cancel_event=None):
    """Open an HTTP/HTTPS stream with active ~30ms cancellation and wall-clock deadline enforcement."""
    if cancel_event is not None and cancel_event.is_set():
        raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled")
    remaining = max(0.05, min(float(timeout), deadline - time.monotonic()))
    if deadline - time.monotonic() <= 0:
        raise ProviderUncertainError("API akış zaman aşımı.", reason="stream_timeout")

    tracker = _AbortTracker()
    done_flag = threading.Event()
    opener = custom_opener if custom_opener is not None else _tracked_opener(tracker)

    def _watchdog():
        while not done_flag.wait(0.03):
            if cancel_event is not None and cancel_event.is_set():
                tracker.abort("user_cancelled")
                return
            if time.monotonic() >= deadline:
                tracker.abort("stream_timeout")
                return

    watch = threading.Thread(target=_watchdog, daemon=True, name="polyoffice-api-watchdog")
    watch.start()
    stream = None
    try:
        stream = opener.open(req, timeout=remaining)
        tracker.add_stream(stream)
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled")
        yield stream
    except HTTPError:
        if tracker.aborted_reason == "user_cancelled" or (cancel_event is not None and cancel_event.is_set()):
            raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
        raise
    except (URLError, OSError, TimeoutError, http.client.HTTPException, ValueError):
        if tracker.aborted_reason == "user_cancelled" or (cancel_event is not None and cancel_event.is_set()):
            raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
        if tracker.aborted_reason == "stream_timeout" or time.monotonic() >= deadline:
            raise ProviderUncertainError("API akış zaman aşımı.", reason="stream_timeout") from None
        raise
    finally:
        done_flag.set()
        if stream is not None:
            try:
                stream.close()
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
        watch.join(timeout=0.5)


def _http_json(url: str, headers: dict[str, str], *, timeout: int = 15, opener=None) -> dict:
    req = Request(url, headers={"Accept": "application/json", **headers}, method="GET")
    try:
        with (opener or _opener()).open(req, timeout=timeout) as resp:
            raw = resp.read(MAX_API_CATALOG_BYTES + 1)
            if len(raw) > MAX_API_CATALOG_BYTES:
                raise ProviderUncertainError("Katalog yanıtı çok büyük.", reason="catalog_too_large")
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ProviderUncertainError("Katalog biçimi geçersiz.", reason="catalog_invalid")
            return data
    except HTTPError as exc:
        code = exc.code
        exc.close()
        if code in (401, 403):
            raise ProviderAuthError(f"API kimlik doğrulaması reddedildi (HTTP {code}).", reason=f"http_{code}") from None
        if code == 429:
            raise ProviderQuotaError("API hız/kota sınırı aşıldı (HTTP 429).", reason="http_429", retryable=True) from None
        raise ProviderNetworkError(f"API isteği başarısız (HTTP {code}).", reason=f"http_{code}") from None
    except (URLError, OSError, TimeoutError, http.client.HTTPException, ValueError, UnicodeError):
        raise ProviderNetworkError("API uç noktasına ulaşılamadı.", reason="network_unavailable") from None


def _iter_sse(stream, *, deadline: float, cancel_event=None):
    data_lines: list[bytes] = []
    event_name = ""
    count = 0
    while True:
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled")
        if time.monotonic() > deadline:
            raise ProviderUncertainError("API akış zaman aşımı.", reason="stream_timeout")
        count += 1
        if count > MAX_SSE_EVENTS:
            raise ProviderUncertainError("API akış olay sınırı aşıldı.", reason="stream_event_limit")
        try:
            raw = stream.readline(MAX_SSE_LINE_BYTES + 1)
        except (OSError, TimeoutError, http.client.HTTPException, ValueError):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
            if time.monotonic() >= deadline:
                raise ProviderUncertainError("API akış zaman aşımı.", reason="stream_timeout") from None
            raise
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError("API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled")
        if not raw:
            if time.monotonic() >= deadline:
                raise ProviderUncertainError("API akış zaman aşımı.", reason="stream_timeout")
            break
        if len(raw) > MAX_SSE_LINE_BYTES:
            raise ProviderUncertainError("SSE satırı çok büyük.", reason="sse_line_limit")
        line = raw.rstrip(b"\r\n")
        if not line:
            if data_lines:
                payload_bytes = b"\n".join(data_lines)
                if payload_bytes.strip() == b"[DONE]":
                    data_lines = []
                    event_name = ""
                    yield "__done__", {"_sse_done": True}
                    return
                try:
                    parsed = json.loads(payload_bytes.decode("utf-8"))
                except (ValueError, UnicodeError):
                    raise ProviderUncertainError("Geçersiz SSE JSON verisi.", reason="sse_invalid_json") from None
                if isinstance(parsed, dict):
                    yield event_name, parsed
                data_lines = []
                event_name = ""
        elif line.startswith(b"event:"):
            event_name = line[6:].strip().decode("utf-8", "replace")
        elif line.startswith(b"data:"):
            data_lines.append(line[5:].lstrip(b" "))


def _estimate_usd(family: str, model: str, usage: dict) -> float | None:
    """Conservative local cost estimate only; never treated as authoritative billing."""
    inp = usage.get("input_tokens")
    out = usage.get("output_tokens")
    if type(inp) is not int or type(out) is not int:
        return None
    low = model.lower()
    if family == "google":
        rate_in, rate_out = (1.25, 10.0) if "pro" in low else (0.15, 0.60)
    elif family == "anthropic":
        if "opus" in low:
            rate_in, rate_out = (15.0, 75.0)
        elif "haiku" in low:
            rate_in, rate_out = (0.80, 4.0)
        else:
            rate_in, rate_out = (3.0, 15.0)
    else:
        if "mini" in low or "nano" in low:
            rate_in, rate_out = (0.40, 1.60)
        else:
            rate_in, rate_out = (2.50, 10.0)
    return round((inp * rate_in + out * rate_out) / 1_000_000.0, 6)


class GeminiApiAdapter:
    """Official Google Gemini API adapter (AI Studio Free Tier & Paid Tier)."""

    kind = ProviderKind.GEMINI_API
    base_url = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, *, opener=None):
        self._opener = opener

    def _require_secret(self, secret: str | None) -> str:
        if not secret:
            raise ProviderAuthError("Gemini API anahtarı kayıtlı değil.", reason="api_key_missing")
        return secret

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        try:
            models = self.list_models(profile, secret)
            return HealthStatus(
                True,
                self.kind,
                f"Gemini API hazır ({profile.billing_mode.value}) · {len(models)} model",
                authenticated=True,
                models_count=len(models),
            )
        except Exception as exc:
            return HealthStatus(False, self.kind, str(exc), authenticated=False)

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        key = self._require_secret(secret)
        data = _http_json(f"{self.base_url}/models?pageSize=100", {"x-goog-api-key": key}, opener=self._opener)
        models = []
        for item in data.get("models") or []:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or []
            if "generateContent" not in methods:
                continue
            raw_name = str(item.get("name", ""))
            mid = raw_name.split("/", 1)[1] if raw_name.startswith("models/") else raw_name
            if not mid:
                continue
            thinking = bool(re.search(r"gemini-(?:2\.5|[3-9]|\d{2,})", mid) or "thinking" in mid)
            models.append(
                ModelSpec(
                    id=mid,
                    provider=self.kind,
                    display_name=str(item.get("displayName") or mid),
                    efforts=("default", "low", "medium", "high") if thinking else ("default",),
                    supports_streaming=True,
                    supports_thinking=thinking,
                    supports_tools=True,
                    context_window=item.get("inputTokenLimit") if isinstance(item.get("inputTokenLimit"), int) else None,
                    source="gemini_api",
                )
            )
        models.sort(key=lambda m: m.id)
        return models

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
        key = self._require_secret(secret)
        model = request.model if request.model != "default" else (profile.default_model or "gemini-2.5-flash")
        url = f"{self.base_url}/models/{quote(model, safe='')}:streamGenerateContent?alt=sse"
        user_parts: list[dict] = [{"text": request.prompt}]
        for att in (request.attachments or ()):
            if isinstance(att, dict) and att.get("mime") and att.get("data_b64"):
                user_parts.append({"inline_data": {"mime_type": att["mime"], "data": att["data_b64"]}})
        body: dict = {
            "contents": [{"role": "user", "parts": user_parts}],
            "generationConfig": {"maxOutputTokens": request.max_output_tokens},
        }
        if request.instruction.strip():
            body["systemInstruction"] = {"parts": [{"text": request.instruction}]}
        if request.effort in ("low", "medium", "high"):
            budgets = {"low": 1024, "medium": 4096, "high": 12288}
            body["generationConfig"]["thinkingConfig"] = {"thinkingBudget": budgets[request.effort]}
        native_schemas = (request.metadata or {}).get("native_tools_schema")
        if isinstance(native_schemas, list) and native_schemas:
            decls = []
            for item in native_schemas:
                fn = item.get("function") if isinstance(item, dict) else None
                if isinstance(fn, dict) and fn.get("name"):
                    decls.append({
                        "name": fn["name"],
                        "description": str(fn.get("description") or "")[:300],
                        "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                    })
            if decls:
                body["tools"] = [{"functionDeclarations": decls}]

        req = Request(
            url,
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "text/event-stream", "x-goog-api-key": key},
            method="POST",
        )
        deadline = time.monotonic() + request.timeout_seconds
        parts: list[str] = []
        thinking_parts: list[str] = []
        usage: dict = {}
        finish_reason = ""
        got_finish = False
        try:
            with _cancellable_open(self._opener, req, timeout=request.timeout_seconds, deadline=deadline, cancel_event=cancel_event) as stream:
                for _, payload in _iter_sse(stream, deadline=deadline, cancel_event=cancel_event):
                    if isinstance(payload.get("error"), dict):
                        err_obj = payload["error"]
                        ecode = err_obj.get("code")
                        estatus = str(err_obj.get("status") or "").upper()
                        emsg = str(err_obj.get("message") or estatus or "stream_error")[:200]
                        if ecode in (401, 403) or estatus in ("UNAUTHENTICATED", "PERMISSION_DENIED"):
                            raise ProviderAuthError(f"Gemini API yetki hatası: {emsg}", reason="gemini_stream_auth")
                        if ecode == 429 or estatus == "RESOURCE_EXHAUSTED":
                            raise ProviderQuotaError(f"Gemini API kota/hız sınırı: {emsg}", reason="gemini_stream_quota", retryable=True)
                        raise ProviderUncertainError(f"Gemini API akış hatası: {emsg}", reason="gemini_stream_error")
                    for cand in payload.get("candidates") or []:
                        if not isinstance(cand, dict):
                            continue
                        content = cand.get("content") if isinstance(cand.get("content"), dict) else {}
                        for p in content.get("parts") or []:
                            if not isinstance(p, dict):
                                continue
                            if isinstance(p.get("functionCall"), dict):
                                fc = p["functionCall"]
                                blk = _format_native_tool_call_block(fc.get("name", ""), fc.get("args"))
                                if blk:
                                    parts.append(blk)
                                continue
                            if not isinstance(p.get("text"), str):
                                continue
                            if p.get("thought") is True:
                                thinking_parts.append(p["text"])
                                safe_emit(on_event, TurnEvent("thinking_delta", text=p["text"]))
                            else:
                                parts.append(p["text"])
                                safe_emit(on_event, TurnEvent("text_delta", text=p["text"]))
                        if cand.get("finishReason"):
                            finish_reason = str(cand["finishReason"]).lower()
                            got_finish = True
                    u = payload.get("usageMetadata")
                    if isinstance(u, dict):
                        usage = normalize_usage(
                            {
                                "input_tokens": u.get("promptTokenCount"),
                                "output_tokens": u.get("candidatesTokenCount"),
                                "cached_tokens": u.get("cachedContentTokenCount"),
                                "reasoning_tokens": u.get("thoughtsTokenCount"),
                                "total_tokens": u.get("totalTokenCount"),
                            }
                        )
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise ProviderAuthError(f"Gemini API yetki hatası (HTTP {code}).", reason=f"http_{code}") from None
            if code == 429:
                raise ProviderQuotaError("Gemini API kota/hız sınırı aşıldı.", reason="http_429", retryable=True) from None
            raise ProviderUncertainError(f"Gemini API HTTP {code} hatası.", reason=f"http_{code}") from None
        except (URLError, OSError, TimeoutError, http.client.HTTPException):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderCancelledError("Gemini API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
            raise ProviderNetworkError("Gemini API bağlantısı kesildi.", reason="network_error") from None

        if not got_finish:
            raise ProviderUncertainError(
                "Gemini API akışı tamamlanma sinyali (finishReason) olmadan kesildi.",
                reason="incomplete_stream",
            )
        if finish_reason in ("safety", "recitation", "blocklist", "prohibited_content", "spii", "other", "malformed_function_call"):
            raise ProviderUncertainError(
                f"Gemini API yanıtı filtre/güvenlik nedeniyle tamamlanmadı ({finish_reason}).",
                reason=f"finish_{finish_reason}",
            )
        if finish_reason == "max_tokens":
            finish_reason = "length"

        final_text = check_output_safety("".join(parts))
        sid = request.session_id or ("gemini-" + str(uuid4()))
        if usage:
            safe_emit(on_event, TurnEvent("usage", usage=usage))
        safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=sid, usage=usage, model=model))
        est = 0.0 if not profile.is_paid_api else _estimate_usd("google", model, usage)
        return TurnResult(
            text=final_text,
            usage=usage,
            session_id=sid,
            model=model,
            provider_kind=self.kind,
            thinking="".join(thinking_parts),
            stop_reason=finish_reason,
            estimated_usd=est,
            diagnostics={"engine": "gemini_api"},
        )


class AnthropicApiAdapter:
    """Official Anthropic Messages API adapter (API Key only; never consumer OAuth)."""

    kind = ProviderKind.ANTHROPIC_API
    base_url = "https://api.anthropic.com/v1"
    api_version = "2023-06-01"

    def __init__(self, *, opener=None):
        self._opener = opener

    def _require_secret(self, secret: str | None) -> str:
        if not secret:
            raise ProviderAuthError("Anthropic API anahtarı kayıtlı değil.", reason="api_key_missing")
        return secret

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        try:
            models = self.list_models(profile, secret)
            return HealthStatus(
                True,
                self.kind,
                f"Anthropic Claude API hazır · {len(models)} model",
                authenticated=True,
                models_count=len(models),
            )
        except Exception as exc:
            return HealthStatus(False, self.kind, str(exc), authenticated=False)

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        key = self._require_secret(secret)
        data = _http_json(
            f"{self.base_url}/models?limit=100",
            {"x-api-key": key, "anthropic-version": self.api_version},
            opener=self._opener,
        )
        models = []
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            mid = item["id"]
            models.append(
                ModelSpec(
                    id=mid,
                    provider=self.kind,
                    display_name=str(item.get("display_name") or mid),
                    efforts=("default", "low", "medium", "high"),
                    supports_streaming=True,
                    supports_thinking=True,
                    supports_tools=True,
                    context_window=200_000,
                    source="anthropic_api",
                )
            )
        models.sort(key=lambda m: m.id)
        return models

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
        key = self._require_secret(secret)
        model = request.model if request.model != "default" else (profile.default_model or "claude-sonnet-4-6")
        img_atts = [
            a for a in (request.attachments or ())
            if isinstance(a, dict) and a.get("mime") and a.get("data_b64")
        ]
        if img_atts:
            user_content: str | list[dict] = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": a["mime"], "data": a["data_b64"]},
                }
                for a in img_atts
            ] + [{"type": "text", "text": request.prompt}]
        else:
            user_content = request.prompt
        body: dict = {
            "model": model,
            "max_tokens": request.max_output_tokens,
            "stream": True,
            "messages": [{"role": "user", "content": user_content}],
        }
        if request.instruction.strip():
            body["system"] = request.instruction
        if request.effort in ("low", "medium", "high"):
            budgets = {"low": 1024, "medium": 4096, "high": 10240}
            tb = min(budgets[request.effort], max(1024, request.max_output_tokens - 256))
            if request.max_output_tokens > tb:
                body["thinking"] = {"type": "enabled", "budget_tokens": tb}

        req = Request(
            f"{self.base_url}/messages",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "x-api-key": key,
                "anthropic-version": self.api_version,
            },
            method="POST",
        )
        deadline = time.monotonic() + request.timeout_seconds
        parts: list[str] = []
        thinking_parts: list[str] = []
        raw_usage: dict = {}
        msg_id = request.session_id or ("claude-" + str(uuid4()))
        actual_model = model
        stop_reason = "completed"
        stopped = False
        try:
            with _cancellable_open(self._opener, req, timeout=request.timeout_seconds, deadline=deadline, cancel_event=cancel_event) as stream:
                for _, ev in _iter_sse(stream, deadline=deadline, cancel_event=cancel_event):
                    etype = ev.get("type")
                    if etype == "message_start":
                        m = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                        if isinstance(m.get("id"), str) and m["id"]:
                            msg_id = m["id"]
                        if isinstance(m.get("model"), str) and m["model"]:
                            actual_model = m["model"]
                        u = m.get("usage") if isinstance(m.get("usage"), dict) else {}
                        raw_usage.update(
                            {
                                "input_tokens": u.get("input_tokens"),
                                "cached_tokens": u.get("cache_read_input_tokens"),
                            }
                        )
                    elif etype == "content_block_delta":
                        delta = ev.get("delta") if isinstance(ev.get("delta"), dict) else {}
                        if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                            parts.append(delta["text"])
                            safe_emit(on_event, TurnEvent("text_delta", text=delta["text"]))
                        elif delta.get("type") == "thinking_delta" and isinstance(delta.get("thinking"), str):
                            thinking_parts.append(delta["thinking"])
                            safe_emit(on_event, TurnEvent("thinking_delta", text=delta["thinking"]))
                    elif etype == "message_delta":
                        delta = ev.get("delta") if isinstance(ev.get("delta"), dict) else {}
                        if delta.get("stop_reason"):
                            stop_reason = str(delta["stop_reason"])
                        u = ev.get("usage") if isinstance(ev.get("usage"), dict) else {}
                        if u.get("output_tokens") is not None:
                            raw_usage["output_tokens"] = u["output_tokens"]
                    elif etype == "message_stop":
                        stopped = True
                        break
                    elif etype == "error":
                        err = ev.get("error") if isinstance(ev.get("error"), dict) else {}
                        if err.get("type") in ("rate_limit_error", "overloaded_error"):
                            raise ProviderQuotaError("Claude API hız/kota sınırı aşıldı.", reason="claude_rate_limit", retryable=True)
                        raise ProviderUncertainError("Claude API akış hatası.", reason=str(err.get("type", "stream_error")))
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise ProviderAuthError(f"Claude API yetki hatası (HTTP {code}).", reason=f"http_{code}") from None
            if code in (429, 529):
                raise ProviderQuotaError("Claude API kota/yoğunluk sınırı.", reason=f"http_{code}", retryable=True) from None
            raise ProviderUncertainError(f"Claude API HTTP {code} hatası.", reason=f"http_{code}") from None
        except (URLError, OSError, TimeoutError, http.client.HTTPException):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderCancelledError("Claude API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
            raise ProviderNetworkError("Claude API bağlantısı kesildi.", reason="network_error") from None

        if not stopped:
            raise ProviderUncertainError("Claude akışı message_stop olmadan kesildi.", reason="missing_message_stop")
        final_text = check_output_safety("".join(parts))
        usage = normalize_usage(raw_usage)
        if usage:
            safe_emit(on_event, TurnEvent("usage", usage=usage))
        safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=msg_id, usage=usage, model=actual_model))
        return TurnResult(
            text=final_text,
            usage=usage,
            session_id=msg_id,
            model=actual_model,
            provider_kind=self.kind,
            thinking="".join(thinking_parts),
            stop_reason=stop_reason,
            estimated_usd=_estimate_usd("anthropic", actual_model, usage),
            diagnostics={"engine": "anthropic_api"},
        )


class OpenAiApiAdapter:
    """Official OpenAI Responses API adapter (API Key route with BudgetGuard)."""

    kind = ProviderKind.OPENAI_API
    base_url = "https://api.openai.com/v1"

    def __init__(self, *, opener=None):
        self._opener = opener

    def _require_secret(self, secret: str | None) -> str:
        if not secret:
            raise ProviderAuthError("OpenAI API anahtarı kayıtlı değil.", reason="api_key_missing")
        return secret

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        try:
            models = self.list_models(profile, secret)
            return HealthStatus(
                True,
                self.kind,
                f"OpenAI API hazır · {len(models)} model",
                authenticated=True,
                models_count=len(models),
            )
        except Exception as exc:
            return HealthStatus(False, self.kind, str(exc), authenticated=False)

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        key = self._require_secret(secret)
        data = _http_json(f"{self.base_url}/models", {"Authorization": "Bearer " + key}, opener=self._opener)
        models = []
        for item in data.get("data") or []:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                continue
            mid = item["id"]
            if not re.match(r"^(gpt-|o[1-9]|codex)", mid):
                continue
            reasoning = bool(re.match(r"^(o[1-9]|gpt-[5-9]|gpt-\d{2,})", mid)) or "codex" in mid
            models.append(
                ModelSpec(
                    id=mid,
                    provider=self.kind,
                    display_name=mid,
                    efforts=("default", "low", "medium", "high", "xhigh") if reasoning else ("default",),
                    supports_streaming=True,
                    supports_thinking=reasoning,
                    supports_tools=True,
                    source="openai_api",
                )
            )
        models.sort(key=lambda m: m.id)
        return models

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
        key = self._require_secret(secret)
        model = request.model if request.model != "default" else (profile.default_model or "gpt-5.4")
        img_atts = [
            a for a in (request.attachments or ())
            if isinstance(a, dict) and a.get("mime") and a.get("data_b64")
        ]
        if img_atts:
            oai_content: str | list[dict] = [{"type": "input_text", "text": request.prompt}] + [
                {"type": "input_image", "image_url": f"data:{a['mime']};base64,{a['data_b64']}"}
                for a in img_atts
            ]
        else:
            oai_content = request.prompt
        body: dict = {
            "model": model,
            "store": False,
            "stream": True,
            "max_output_tokens": request.max_output_tokens,
            "input": [{"role": "user", "content": oai_content}],
        }
        if request.instruction.strip():
            body["instructions"] = request.instruction
        if request.effort != "default":
            body["reasoning"] = {"effort": request.effort}
        native_schemas = (request.metadata or {}).get("native_tools_schema")
        if isinstance(native_schemas, list) and native_schemas:
            oai_tools = []
            for item in native_schemas:
                fn = item.get("function") if isinstance(item, dict) else None
                if isinstance(fn, dict) and fn.get("name"):
                    oai_tools.append({
                        "type": "function",
                        "name": fn["name"],
                        "description": str(fn.get("description") or "")[:300],
                        "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
                    })
            if oai_tools:
                body["tools"] = oai_tools

        req = Request(
            f"{self.base_url}/responses",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "Authorization": "Bearer " + key,
            },
            method="POST",
        )
        deadline = time.monotonic() + request.timeout_seconds
        parts: list[str] = []
        thinking_parts: list[str] = []
        usage: dict = {}
        response_id = request.session_id or ""
        actual_model = model
        completed = False
        try:
            with _cancellable_open(self._opener, req, timeout=request.timeout_seconds, deadline=deadline, cancel_event=cancel_event) as stream:
                for _, ev in _iter_sse(stream, deadline=deadline, cancel_event=cancel_event):
                    etype = ev.get("type")
                    resp = ev.get("response") if isinstance(ev.get("response"), dict) else {}
                    if isinstance(resp.get("id"), str) and resp["id"]:
                        response_id = resp["id"]
                    if etype == "response.output_text.delta" and isinstance(ev.get("delta"), str):
                        parts.append(ev["delta"])
                        safe_emit(on_event, TurnEvent("text_delta", text=ev["delta"]))
                    elif etype == "response.reasoning_summary_text.delta" and isinstance(ev.get("delta"), str):
                        thinking_parts.append(ev["delta"])
                        safe_emit(on_event, TurnEvent("thinking_delta", text=ev["delta"]))
                    elif etype == "response.output_item.done":
                        item = ev.get("item") if isinstance(ev.get("item"), dict) else {}
                        if item.get("type") == "function_call" and item.get("name"):
                            blk = _format_native_tool_call_block(item.get("name", ""), item.get("arguments"))
                            if blk:
                                parts.append(blk)
                    elif etype == "response.completed":
                        completed = resp.get("status") == "completed"
                        if isinstance(resp.get("model"), str) and resp["model"]:
                            actual_model = resp["model"]
                        u = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
                        inp_det = u.get("input_tokens_details") if isinstance(u.get("input_tokens_details"), dict) else {}
                        out_det = u.get("output_tokens_details") if isinstance(u.get("output_tokens_details"), dict) else {}
                        usage = normalize_usage(
                            {
                                "input_tokens": u.get("input_tokens"),
                                "output_tokens": u.get("output_tokens"),
                                "cached_tokens": inp_det.get("cached_tokens"),
                                "reasoning_tokens": out_det.get("reasoning_tokens"),
                                "total_tokens": u.get("total_tokens"),
                            }
                        )
                        break
                    elif etype in ("response.failed", "response.incomplete", "error"):
                        err = resp.get("error") or ev.get("error") or {}
                        code = err.get("code") if isinstance(err, dict) else ""
                        if code in ("rate_limit_exceeded", "insufficient_quota"):
                            raise ProviderQuotaError("OpenAI API kota/hız sınırı aşıldı.", reason=code, retryable=True)
                        raise ProviderUncertainError("OpenAI API yanıtı tamamlanmadı.", reason=str(code or etype))
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise ProviderAuthError(f"OpenAI API yetki hatası (HTTP {code}).", reason=f"http_{code}") from None
            if code == 429:
                raise ProviderQuotaError("OpenAI API hız/kota sınırı (HTTP 429).", reason="http_429", retryable=True) from None
            raise ProviderUncertainError(f"OpenAI API HTTP {code} hatası.", reason=f"http_{code}") from None
        except (URLError, OSError, TimeoutError, http.client.HTTPException):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderCancelledError("OpenAI API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
            raise ProviderNetworkError("OpenAI API bağlantısı kesildi.", reason="network_error") from None

        if not completed:
            raise ProviderUncertainError("OpenAI response.completed alınmadı.", reason="missing_completed")
        final_text = check_output_safety("".join(parts))
        sid = response_id or ("openai-" + str(uuid4()))
        if usage:
            safe_emit(on_event, TurnEvent("usage", usage=usage))
        safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=sid, usage=usage, model=actual_model))
        return TurnResult(
            text=final_text,
            usage=usage,
            session_id=sid,
            model=actual_model,
            provider_kind=self.kind,
            thinking="".join(thinking_parts),
            stop_reason="completed",
            estimated_usd=_estimate_usd("openai", actual_model, usage),
            diagnostics={"engine": "openai_api"},
        )


class OpenAiCompatAdapter:
    """Universal OpenAI-compatible Chat Completions adapter.

    Connects ANY local (LM Studio, vLLM, llama.cpp, LocalAI) or cloud (DeepSeek,
    OpenRouter, Groq, Mistral, Qwen, Together) model server using standard
    `/models` and `/chat/completions` SSE streaming with zero external libraries.
    """

    kind = ProviderKind.OPENAI_COMPAT

    def __init__(self, *, opener=None):
        self._opener = opener

    @staticmethod
    def _headers(secret: str | None, *, stream: bool = False) -> dict[str, str]:
        hdrs = {
            "Accept": "text/event-stream" if stream else "application/json",
            "User-Agent": "PolyOffice-Studio/1.1",
        }
        if stream:
            hdrs["Content-Type"] = "application/json"
        if secret:
            hdrs["Authorization"] = "Bearer " + secret
        return hdrs

    def _base_url(self, profile: AccountProfile) -> str:
        base = (profile.base_url or "").strip().rstrip("/")
        if not base:
            raise ProviderBlockedError("OpenAI-uyumlu sağlayıcı için Base URL tanımlı değil.", reason="base_url_missing")
        return base

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        try:
            base = self._base_url(profile)
            models = self.list_models(profile, secret)
            return HealthStatus(
                True,
                self.kind,
                f"OpenAI-uyumlu uç nokta hazır ({base}) · {len(models)} model",
                authenticated=True,
                binary_path=base,
                models_count=len(models),
            )
        except Exception as exc:
            return HealthStatus(False, self.kind, str(exc), authenticated=False, binary_path=profile.base_url or "")

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        base = self._base_url(profile)
        models: list[ModelSpec] = []
        try:
            data = _http_json(f"{base}/models", self._headers(secret, stream=False), opener=self._opener)
            items = data.get("data") if isinstance(data.get("data"), list) else []
            for item in items[:250]:
                if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                    continue
                mid = item["id"].strip()
                if not mid:
                    continue
                low = mid.lower()
                thinking = any(k in low for k in ("r1", "reasoner", "qwq", "thinking", "o1", "o3", "o4"))
                models.append(
                    ModelSpec(
                        id=mid,
                        provider=self.kind,
                        display_name=str(item.get("name") or mid),
                        efforts=("default", "low", "medium", "high") if thinking else ("default",),
                        supports_streaming=True,
                        supports_thinking=thinking,
                        supports_tools=True,
                        source="openai_compat",
                    )
                )
        except ProviderNetworkError:
            raise
        except ProviderAuthError:
            raise
        except Exception:
            models = []

        if not models and profile.default_model:
            models.append(
                ModelSpec(
                    id=profile.default_model,
                    provider=self.kind,
                    display_name=profile.default_model,
                    efforts=("default",),
                    supports_streaming=True,
                    supports_thinking=False,
                    supports_tools=True,
                    source="openai_compat_default",
                )
            )
        models.sort(key=lambda m: m.id)
        return models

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
        base = self._base_url(profile)
        model = request.model if request.model != "default" else (profile.default_model or "default")
        messages: list[dict] = []
        if request.instruction.strip():
            messages.append({"role": "system", "content": request.instruction})
        img_atts = [
            a for a in (request.attachments or ())
            if isinstance(a, dict) and a.get("mime") and a.get("data_b64")
        ]
        if img_atts:
            compat_content: str | list[dict] = [{"type": "text", "text": request.prompt}] + [
                {"type": "image_url", "image_url": {"url": f"data:{a['mime']};base64,{a['data_b64']}"}}
                for a in img_atts
            ]
            messages.append({"role": "user", "content": compat_content})
        else:
            messages.append({"role": "user", "content": request.prompt})

        body: dict = {
            "model": model,
            "messages": messages,
            "stream": True,
            "max_tokens": request.max_output_tokens,
        }
        if request.effort in ("low", "medium", "high"):
            body["reasoning_effort"] = request.effort
        native_schemas = (request.metadata or {}).get("native_tools_schema")
        if isinstance(native_schemas, list) and native_schemas:
            body["tools"] = native_schemas
            body["tool_choice"] = "auto"

        req = Request(
            f"{base}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(secret, stream=True),
            method="POST",
        )
        deadline = time.monotonic() + request.timeout_seconds
        parts: list[str] = []
        thinking_parts: list[str] = []
        streamed_tool_calls: dict[int, dict[str, str]] = {}
        usage: dict = {}
        actual_model = model
        finish_reason = ""
        saw_done = False
        saw_finish = False
        comp_id = request.session_id or ("compat-" + str(uuid4())[:12])

        try:
            with _cancellable_open(self._opener, req, timeout=request.timeout_seconds, deadline=deadline, cancel_event=cancel_event) as stream:
                ctype = str(getattr(stream, "headers", {}).get("Content-Type", "")).lower()
                if "application/json" in ctype and "text/event-stream" not in ctype:
                    # Non-streaming JSON fallback for local servers that ignore stream=true
                    raw = stream.read(MAX_API_CATALOG_BYTES + 1)
                    if len(raw) > MAX_API_CATALOG_BYTES:
                        raise ProviderUncertainError("Model yanıtı çok büyük.", reason="response_too_large")
                    data = json.loads(raw.decode("utf-8"))
                    if isinstance(data.get("error"), dict):
                        emsg = str(data["error"].get("message") or data["error"].get("type") or "api_error")[:200]
                        raise ProviderUncertainError(f"OpenAI-uyumlu API hatası: {emsg}", reason="compat_error")
                    if isinstance(data.get("id"), str) and data["id"]:
                        comp_id = data["id"]
                    if isinstance(data.get("model"), str) and data["model"]:
                        actual_model = data["model"]
                    choices = data.get("choices") or []
                    for ch in choices:
                        msg = ch.get("message") if isinstance(ch, dict) else {}
                        if isinstance(msg, dict):
                            rc = msg.get("reasoning_content") or msg.get("reasoning") or ""
                            if isinstance(rc, str) and rc:
                                thinking_parts.append(rc)
                                safe_emit(on_event, TurnEvent("thinking_delta", text=rc))
                            txt = msg.get("content") or ""
                            if isinstance(txt, str) and txt:
                                parts.append(txt)
                                safe_emit(on_event, TurnEvent("text_delta", text=txt))
                            for tc in msg.get("tool_calls") or []:
                                if isinstance(tc, dict) and isinstance(tc.get("function"), dict):
                                    fn = tc["function"]
                                    blk = _format_native_tool_call_block(fn.get("name", ""), fn.get("arguments"))
                                    if blk:
                                        parts.append(blk)
                        if isinstance(ch, dict) and ch.get("finish_reason"):
                            finish_reason = str(ch["finish_reason"]).lower()
                            saw_finish = True
                    saw_done = bool(choices)
                    u = data.get("usage")
                    if isinstance(u, dict):
                        usage = normalize_usage(
                            {
                                "input_tokens": u.get("prompt_tokens"),
                                "output_tokens": u.get("completion_tokens"),
                                "total_tokens": u.get("total_tokens"),
                            }
                        )
                else:
                    for ev_name, ev in _iter_sse(stream, deadline=deadline, cancel_event=cancel_event):
                        if ev_name == "__done__":
                            saw_done = True
                            break
                        if ev_name == "error" or ev.get("error"):
                            err_obj = ev.get("error") if isinstance(ev.get("error"), dict) else {"message": str(ev.get("error") or "stream_error")}
                            etype = str(err_obj.get("type") or err_obj.get("code") or "").lower()
                            emsg = str(err_obj.get("message") or etype or "stream_error")[:200]
                            if etype in ("rate_limit_exceeded", "insufficient_quota"):
                                raise ProviderQuotaError(f"Sağlayıcı hız/kota sınırı: {emsg}", reason=etype, retryable=True)
                            raise ProviderUncertainError(f"OpenAI-uyumlu akış hatası: {emsg}", reason=etype or "compat_stream_error")
                        if isinstance(ev.get("id"), str) and ev["id"]:
                            comp_id = ev["id"]
                        if isinstance(ev.get("model"), str) and ev["model"]:
                            actual_model = ev["model"]
                        for ch in ev.get("choices") or []:
                            if not isinstance(ch, dict):
                                continue
                            delta = ch.get("delta") if isinstance(ch.get("delta"), dict) else {}
                            rc = delta.get("reasoning_content") or delta.get("reasoning")
                            if isinstance(rc, str) and rc:
                                thinking_parts.append(rc)
                                safe_emit(on_event, TurnEvent("thinking_delta", text=rc))
                            txt = delta.get("content")
                            if isinstance(txt, str) and txt:
                                parts.append(txt)
                                safe_emit(on_event, TurnEvent("text_delta", text=txt))
                            for tc in delta.get("tool_calls") or []:
                                if not isinstance(tc, dict):
                                    continue
                                idx_tc = int(tc.get("index") or 0)
                                slot = streamed_tool_calls.setdefault(idx_tc, {"name": "", "arguments": ""})
                                fn = tc.get("function") if isinstance(tc.get("function"), dict) else {}
                                if isinstance(fn.get("name"), str) and fn["name"]:
                                    slot["name"] += fn["name"]
                                if isinstance(fn.get("arguments"), str) and fn["arguments"]:
                                    slot["arguments"] += fn["arguments"]
                            if ch.get("finish_reason"):
                                finish_reason = str(ch["finish_reason"]).lower()
                                saw_finish = True
                        u = ev.get("usage")
                        if isinstance(u, dict):
                            usage = normalize_usage(
                                {
                                    "input_tokens": u.get("prompt_tokens"),
                                    "output_tokens": u.get("completion_tokens"),
                                    "total_tokens": u.get("total_tokens"),
                                }
                            )
        except HTTPError as exc:
            code = exc.code
            exc.close()
            if code in (401, 403):
                raise ProviderAuthError(f"Sağlayıcı yetki hatası (HTTP {code}).", reason=f"http_{code}") from None
            if code == 429:
                raise ProviderQuotaError("Sağlayıcı hız/kota sınırı aşıldı (HTTP 429).", reason="http_429", retryable=True) from None
            raise ProviderUncertainError(f"Sağlayıcı HTTP {code} hatası.", reason=f"http_{code}") from None
        except (URLError, OSError, TimeoutError, http.client.HTTPException):
            if cancel_event is not None and cancel_event.is_set():
                raise ProviderCancelledError("OpenAI-uyumlu API akışı kullanıcı tarafından durduruldu.", reason="user_cancelled") from None
            raise ProviderNetworkError("OpenAI-uyumlu uç noktaya ulaşılamadı.", reason="network_error") from None

        if not saw_done and not saw_finish:
            raise ProviderUncertainError(
                "OpenAI-uyumlu API akışı tamamlanma sinyali ([DONE]/finish_reason) olmadan kesildi.",
                reason="incomplete_stream",
            )
        if finish_reason in ("content_filter", "error"):
            raise ProviderUncertainError(
                f"OpenAI-uyumlu yanıt tamamlanmadı ({finish_reason}).",
                reason=f"finish_{finish_reason}",
            )
        if not parts and not thinking_parts and not saw_finish:
            raise ProviderUncertainError(
                "OpenAI-uyumlu API boş yanıt döndürdü.",
                reason="empty_response",
            )
        if not finish_reason:
            finish_reason = "completed"
        if streamed_tool_calls:
            for idx_tc in sorted(streamed_tool_calls):
                slot = streamed_tool_calls[idx_tc]
                blk = _format_native_tool_call_block(slot["name"], slot["arguments"])
                if blk:
                    parts.append(blk)

        final_text = check_output_safety("".join(parts))
        if usage:
            safe_emit(on_event, TurnEvent("usage", usage=usage))
        safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=comp_id, usage=usage, model=actual_model))
        est_usd = None if not profile.is_paid_api else _estimate_usd("openai", actual_model, usage)
        return TurnResult(
            text=final_text,
            usage=usage,
            session_id=comp_id,
            model=actual_model,
            provider_kind=self.kind,
            thinking="".join(thinking_parts),
            stop_reason=finish_reason,
            estimated_usd=est_usd,
            diagnostics={"engine": "openai_compat", "base_url": base},
        )
