"""Local Ollama adapter (127.0.0.1 loopback only, NDJSON live streaming)."""
import http.client
import json
import socket
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from ..budget_guard import AccountProfile, ProviderKind
from ..ollama_protocol import (
    CATALOG_SECONDS,
    CONNECT_SECONDS,
    MAX_CATALOG,
    MAX_EVENTS,
    MAX_LINE,
    MAX_STREAM,
    MAX_THINKING,
    TurnProfile,
    _local_name,
    parse_catalog,
)
from ..vault_v2 import validate_loopback_url
from .base import (
    EventCallback,
    HealthStatus,
    ModelSpec,
    ProviderBlockedError,
    ProviderCancelledError,
    ProviderError,
    ProviderNetworkError,
    ProviderUncertainError,
    TurnEvent,
    TurnRequest,
    TurnResult,
    check_output_safety,
    normalize_usage,
    safe_emit,
    validate_turn_request,
)


def _port_from_profile(profile: AccountProfile) -> int:
    url = validate_loopback_url(profile.base_url)
    return urlsplit(url).port or 11434


class OllamaLocalAdapter:
    kind = ProviderKind.OLLAMA_LOCAL

    def __init__(self, *, turn_profile: TurnProfile | None = None):
        # Keep local Ollama models warm in VRAM for 5 minutes and allow generous local generation
        # without altering legacy ollama_protocol.TurnProfile defaults.
        self.turn_profile = turn_profile or TurnProfile(
            seconds=240,
            num_predict=4096,
            num_ctx=16384,
            keep_alive_seconds=300,
        )

    def _get_tags(self, port: int) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=CATALOG_SECONDS)
        try:
            conn.request("GET", "/api/tags", headers={"Accept": "application/json", "Connection": "close"})
            resp = conn.getresponse()
            if resp.status != 200:
                raise ProviderNetworkError(f"Ollama katalog yanıtı HTTP {resp.status}.", reason="ollama_http_error")
            raw = resp.read(MAX_CATALOG + 1)
            if len(raw) > MAX_CATALOG:
                raise ProviderBlockedError("Ollama katalog boyutu sınırı aşıldı.", reason="ollama_catalog_limit")
            return parse_catalog(raw)
        except (OSError, http.client.HTTPException) as exc:
            raise ProviderNetworkError(
                f"Yerel Ollama servisine (127.0.0.1:{port}) ulaşılamadı.",
                reason="ollama_unreachable",
            ) from None
        finally:
            conn.close()

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        port = _port_from_profile(profile)
        try:
            models = self._get_tags(port)
            return HealthStatus(
                True,
                self.kind,
                f"Ollama yerel servisi hazır (127.0.0.1:{port}) · {len(models)} yerel GGUF model.",
                version="loopback",
                authenticated=True,
                binary_path=f"http://127.0.0.1:{port}",
                models_count=len(models),
            )
        except Exception as exc:
            return HealthStatus(
                False,
                self.kind,
                f"Ollama erişilemiyor (127.0.0.1:{port}): {exc}",
                binary_path=f"http://127.0.0.1:{port}",
            )

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]:
        port = _port_from_profile(profile)
        models = self._get_tags(port)
        return [
            ModelSpec(
                id=name,
                provider=self.kind,
                display_name=f"{name} (Ollama Yerel)",
                efforts=("default",),
                supports_streaming=True,
                supports_thinking=False,
                supports_tools=False,
                source="ollama_local_tags",
            )
            for name in sorted(models)
        ]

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
        if cancel_event is not None and cancel_event.is_set():
            raise ProviderCancelledError("Yerel Ollama turu iptal edildi.", reason="user_cancelled")
        port = _port_from_profile(profile)
        catalog = self._get_tags(port)
        model_name = request.model if request.model != "default" else (profile.default_model or next(iter(sorted(catalog)), ""))
        if not model_name or not _local_name(model_name) or model_name not in catalog:
            raise ProviderBlockedError(
                f"Yerel Ollama kataloğunda doğrulanmış GGUF model yok: {model_name or '(boş)'}.",
                reason="ollama_model_not_found",
            )
        pinned = catalog[model_name]
        user_msg: dict = {"role": "user", "content": request.prompt}
        img_b64s = [
            a["data_b64"] for a in (request.attachments or ())
            if isinstance(a, dict) and a.get("data_b64")
        ]
        if img_b64s:
            user_msg["images"] = img_b64s
        body = json.dumps(
            {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": request.instruction},
                    user_msg,
                ],
                "stream": True,
                "keep_alive": self.turn_profile.keep_alive_seconds,
                "think": self.turn_profile.think,
                "options": {
                    "num_predict": min(request.max_output_tokens, self.turn_profile.num_predict),
                    "num_ctx": self.turn_profile.num_ctx,
                },
            },
            ensure_ascii=False,
        ).encode("utf-8")

        timeout_s = min(request.timeout_seconds, self.turn_profile.seconds)
        deadline = time.monotonic() + timeout_s
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=min(CONNECT_SECONDS, timeout_s))
        done_flag = threading.Event()
        aborted_reason = {"reason": None}

        def abort_socket(reason: str):
            aborted_reason["reason"] = reason
            sock = conn.sock
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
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

        def watchdog():
            while not done_flag.wait(0.05):
                if cancel_event is not None and cancel_event.is_set():
                    abort_socket("user_cancelled")
                    return
                if time.monotonic() >= deadline:
                    abort_socket("ollama_timeout")
                    return

        watch = threading.Thread(target=watchdog, daemon=True)
        watch.start()
        parts: list[str] = []
        thinking_parts: list[str] = []
        usage: dict = {}
        completed = False
        stop_reason = "completed"
        wire_bytes = 0
        thinking_bytes = 0
        try:
            # Fast connect timeout (5s), then raise socket read timeout to full turn timeout so
            # cold-loading / prefill of large local GGUF models never falsely dies after 5 seconds.
            conn.connect()
            if conn.sock is not None:
                conn.sock.settimeout(timeout_s)
            conn.request(
                "POST",
                "/api/chat",
                body=body,
                headers={"Content-Type": "application/json", "Accept": "application/x-ndjson", "Connection": "close"},
            )
            resp = conn.getresponse()
            if resp.status != 200:
                raise ProviderUncertainError(f"Ollama HTTP {resp.status} hatası.", reason="ollama_http_error")
            ctype = resp.getheader("Content-Type", "").split(";", 1)[0].strip().lower()
            if ctype not in ("application/x-ndjson", "application/json"):
                raise ProviderUncertainError("Beklenmeyen Ollama yanıt biçimi.", reason="ollama_invalid_mime")
            for _ in range(MAX_EVENTS):
                raw = resp.readline(MAX_LINE + 1)
                if not raw:
                    break
                wire_bytes += len(raw)
                if len(raw) > MAX_LINE or wire_bytes > MAX_STREAM or not raw.endswith(b"\n"):
                    raise ProviderUncertainError("Ollama akış boyutu/biçimi geçersiz.", reason="ollama_wire_limit")
                ev = json.loads(raw.decode("utf-8"))
                if not isinstance(ev, dict) or "error" in ev or ev.get("model") != model_name:
                    raise ProviderUncertainError("Ollama olay doğrulaması başarısız.", reason="ollama_invalid_event")
                msg = ev.get("message") if isinstance(ev.get("message"), dict) else {}
                content = msg.get("content", "")
                if isinstance(content, str) and content:
                    parts.append(content)
                    safe_emit(on_event, TurnEvent("text_delta", text=content))
                think = msg.get("thinking", "")
                if isinstance(think, str) and think:
                    thinking_bytes += len(think.encode("utf-8"))
                    if thinking_bytes > MAX_THINKING:
                        raise ProviderUncertainError("Ollama düşünme verisi sınırı aşıldı.", reason="ollama_thinking_limit")
                    thinking_parts.append(think)
                    safe_emit(on_event, TurnEvent("thinking_delta", text=think))
                if ev.get("done") is True:
                    d_reason = ev.get("done_reason")
                    if d_reason not in ("stop", "length", None, ""):
                        raise ProviderUncertainError("Ollama yanıtı tamamlanmadan kesildi.", reason="ollama_truncated")
                    if d_reason == "length":
                        stop_reason = "length"
                    usage = normalize_usage(
                        {
                            "input_tokens": ev.get("prompt_eval_count"),
                            "output_tokens": ev.get("eval_count"),
                        }
                    )
                    if usage:
                        safe_emit(on_event, TurnEvent("usage", usage=usage))
                    completed = True
                    break
        except (OSError, http.client.HTTPException, ValueError, UnicodeError):
            if aborted_reason["reason"] == "user_cancelled":
                raise ProviderCancelledError("Yerel Ollama turu durduruldu.", reason="user_cancelled") from None
            raise ProviderUncertainError(
                "Yerel Ollama akışı kesildi veya zaman aşımına uğradı.",
                reason=aborted_reason["reason"] or "ollama_stream_error",
            ) from None
        finally:
            done_flag.set()
            watch.join(timeout=1.0)
            conn.close()

        if aborted_reason["reason"] == "user_cancelled":
            raise ProviderCancelledError("Yerel Ollama turu durduruldu.", reason="user_cancelled")
        if not completed:
            raise ProviderUncertainError("Ollama terminal tamamlanma olayı alınmadı.", reason="ollama_missing_done")
        # Post-check local catalog digest consistency
        try:
            after = self._get_tags(port)
            if after.get(model_name) != pinned:
                raise ProviderUncertainError("Yerel model digest'i tur sırasında değişti.", reason="ollama_digest_drift")
        except ProviderError:
            raise
        final_text = check_output_safety("".join(parts))
        sid = request.session_id or ("ollama-" + str(uuid4()))
        safe_emit(on_event, TurnEvent("completed", text=final_text, session_id=sid, usage=usage, model=model_name))
        return TurnResult(
            text=final_text,
            usage=usage,
            session_id=sid,
            model=model_name,
            provider_kind=self.kind,
            thinking="".join(thinking_parts),
            stop_reason=stop_reason,
            estimated_usd=0.0,
            diagnostics={"engine": "ollama_local", "digest": pinned.digest},
        )
