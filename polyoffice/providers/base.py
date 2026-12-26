"""Unified ProviderAdapter v2 contract for CLI, local, API, and mock providers."""
import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from dataclasses import dataclass, field
import re
from typing import Callable, Protocol

from ..budget_guard import AccountProfile, EFFORT_LEVELS, ProviderKind
from ..data_guard import reject_credentials

MAX_PROMPT_BYTES = 128_000
MAX_RESPONSE_BYTES = 512_000
MODEL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")


class ProviderError(Exception):
    def __init__(self, message, *, reason="provider_error", retryable=False, reset_at=None, diagnostics=None):
        super().__init__(message)
        self.reason = reason
        self.retryable = retryable
        self.reset_at = reset_at
        self.diagnostics = dict(diagnostics or {})


class ProviderAuthError(ProviderError):
    pass


class ProviderQuotaError(ProviderError):
    pass


class ProviderNetworkError(ProviderError):
    pass


class ProviderBlockedError(ProviderError):
    pass


class ProviderCancelledError(ProviderError):
    pass


class ProviderUncertainError(ProviderError):
    pass


@dataclass(frozen=True)
class ModelSpec:
    id: str
    provider: ProviderKind
    display_name: str
    efforts: tuple[str, ...] = ("default",)
    supports_streaming: bool = True
    supports_thinking: bool = False
    supports_tools: bool = False
    context_window: int | None = None
    source: str = "catalog"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "provider": self.provider.value,
            "display_name": self.display_name,
            "efforts": list(self.efforts),
            "supports_streaming": self.supports_streaming,
            "supports_thinking": self.supports_thinking,
            "supports_tools": self.supports_tools,
            "context_window": self.context_window,
            "source": self.source,
        }


@dataclass(frozen=True)
class HealthStatus:
    ok: bool
    kind: ProviderKind
    detail: str
    version: str = ""
    authenticated: bool | None = None
    binary_path: str = ""
    models_count: int = 0
    diagnostics: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "kind": self.kind.value,
            "detail": self.detail,
            "version": self.version,
            "authenticated": self.authenticated,
            "binary_path": self.binary_path,
            "models_count": self.models_count,
            "diagnostics": dict(self.diagnostics),
        }


@dataclass(frozen=True)
class TurnRequest:
    account_id: str
    model: str
    effort: str = "default"
    instruction: str = field(default="", repr=False)
    prompt: str = field(default="", repr=False)
    session_id: str | None = None
    max_output_tokens: int = 4096
    timeout_seconds: int = 180
    allow_native_tools: bool = False
    workdir: str | None = None
    metadata: dict = field(default_factory=dict)
    attachments: tuple[dict, ...] = ()


@dataclass(frozen=True)
class TurnEvent:
    kind: str  # text_delta | thinking_delta | tool_event | usage | session | progress | completed | error
    text: str = ""
    usage: dict | None = None
    session_id: str | None = None
    model: str | None = None
    detail: str = ""
    data: dict | None = None


@dataclass(frozen=True)
class TurnResult:
    text: str
    usage: dict
    session_id: str
    model: str
    provider_kind: ProviderKind
    thinking: str = ""
    stop_reason: str = "completed"
    estimated_usd: float | None = None
    diagnostics: dict = field(default_factory=dict)


EventCallback = Callable[[TurnEvent], None]


class ProviderAdapter(Protocol):
    kind: ProviderKind

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus: ...

    def list_models(self, profile: AccountProfile, secret: str | None = None) -> list[ModelSpec]: ...

    def run_turn(
        self,
        profile: AccountProfile,
        request: TurnRequest,
        *,
        secret: str | None = None,
        on_event: EventCallback | None = None,
        cancel_event=None,
    ) -> TurnResult: ...


def validate_turn_request(request: TurnRequest) -> None:
    if not isinstance(request.model, str) or (request.model != "default" and not MODEL_PATTERN.fullmatch(request.model)):
        raise ProviderBlockedError("Model adı geçersiz.", reason="invalid_model")
    if request.effort not in EFFORT_LEVELS:
        raise ProviderBlockedError("Efor seviyesi geçersiz.", reason="invalid_effort")
    if not isinstance(request.instruction, str) or not isinstance(request.prompt, str) or not request.prompt.strip():
        raise ProviderBlockedError("İstem metni boş veya geçersiz.", reason="invalid_prompt")
    if len((request.instruction + request.prompt).encode("utf-8")) > MAX_PROMPT_BYTES:
        raise ProviderBlockedError(
            f"Bağlam boyutu {MAX_PROMPT_BYTES} bayt sınırını aşıyor.",
            reason="prompt_too_large",
        )
    if type(request.timeout_seconds) is not int or not 5 <= request.timeout_seconds <= 900:
        raise ProviderBlockedError("Zaman aşımı 5–900 sn arasında olmalı.", reason="invalid_timeout")
    if type(request.max_output_tokens) is not int or not 64 <= request.max_output_tokens <= 65536:
        raise ProviderBlockedError("Çıktı token tavanı geçersiz.", reason="invalid_max_tokens")
    try:
        reject_credentials(request.instruction + "\n" + request.prompt)
    except ValueError as exc:
        raise ProviderBlockedError(str(exc), reason="credential_detected") from None


def safe_emit(on_event: EventCallback | None, event: TurnEvent) -> None:
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)


def check_output_safety(text: str) -> str:
    if not isinstance(text, str) or not text.strip():
        raise ProviderUncertainError("Model yanıtı boş döndü.", reason="empty_response")
    if len(text.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ProviderUncertainError("Model yanıtı yerel boyut sınırını aştı.", reason="response_too_large")
    try:
        reject_credentials(text)
    except ValueError:
        raise ProviderUncertainError(
            "Yanıtta olası gizli kimlik bilgisi tespit edildi; kayıt reddedildi.",
            reason="output_credential_detected",
        ) from None
    return text


def normalize_usage(raw: dict | None, *, cached_is_subset: bool = True) -> dict:
    if not isinstance(raw, dict):
        return {}
    out = {}
    for key in ("input_tokens", "output_tokens", "cached_tokens", "reasoning_tokens", "total_tokens"):
        val = raw.get(key)
        if type(val) is int and 0 <= val <= 10**9:
            out[key] = val
    if cached_is_subset and "cached_tokens" in out and ("input_tokens" not in out or out["cached_tokens"] > out["input_tokens"]):
        out.pop("cached_tokens", None)
    if "total_tokens" not in out and "input_tokens" in out and "output_tokens" in out:
        out["total_tokens"] = out["input_tokens"] + out["output_tokens"]
    return out
