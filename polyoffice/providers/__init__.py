"""Unified multi-provider package (Codex CLI, Gemini CLI, Claude CLI, Ollama, APIs, Mock)."""
from .antigravity_cli import AntigravityCliAdapter
from .api_adapters import AnthropicApiAdapter, GeminiApiAdapter, OpenAiApiAdapter, OpenAiCompatAdapter
from .base import (
    EventCallback,
    HealthStatus,
    ModelSpec,
    ProviderAdapter,
    ProviderAuthError,
    ProviderBlockedError,
    ProviderCancelledError,
    ProviderError,
    ProviderNetworkError,
    ProviderQuotaError,
    ProviderUncertainError,
    TurnEvent,
    TurnRequest,
    TurnResult,
)
from .claude_cli import ClaudeCliAdapter
from .codex_cli import CodexCliAdapter
from .gemini_cli import GeminiCliAdapter
from .mock_adapter import MockProviderAdapter
from .ollama_adapter import OllamaLocalAdapter
from .process_guard import INSTALL_HINTS, ProcessTreeGuard, detect_local_providers, resolve_cli_command
from .registry import ProviderRegistry

__all__ = [
    "AntigravityCliAdapter",
    "AnthropicApiAdapter",
    "ClaudeCliAdapter",
    "CodexCliAdapter",
    "EventCallback",
    "GeminiApiAdapter",
    "GeminiCliAdapter",
    "HealthStatus",
    "INSTALL_HINTS",
    "MockProviderAdapter",
    "ModelSpec",
    "OllamaLocalAdapter",
    "OpenAiApiAdapter",
    "OpenAiCompatAdapter",
    "ProcessTreeGuard",
    "ProviderAdapter",
    "ProviderAuthError",
    "ProviderBlockedError",
    "ProviderCancelledError",
    "ProviderError",
    "ProviderNetworkError",
    "ProviderQuotaError",
    "ProviderRegistry",
    "ProviderUncertainError",
    "TurnEvent",
    "TurnRequest",
    "TurnResult",
    "detect_local_providers",
    "resolve_cli_command",
]
