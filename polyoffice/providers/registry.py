"""Unified ProviderRegistry binding Vault v2, BudgetGuard, and all adapters."""
from ..budget_guard import (
    AccountProfile,
    BillingMode,
    BudgetGuard,
    ExecutionConsent,
    ProviderKind,
)
from ..vault_v2 import ProviderVault
from .antigravity_cli import AntigravityCliAdapter
from .api_adapters import AnthropicApiAdapter, GeminiApiAdapter, OpenAiApiAdapter, OpenAiCompatAdapter
from .base import (
    EventCallback,
    HealthStatus,
    ModelSpec,
    ProviderAdapter,
    ProviderBlockedError,
    ProviderCancelledError,
    ProviderError,
    ProviderQuotaError,
    TurnRequest,
    TurnResult,
)
from .claude_cli import ClaudeCliAdapter
from .codex_cli import CodexCliAdapter
from .gemini_cli import GeminiCliAdapter
from .mock_adapter import MockProviderAdapter
from .ollama_adapter import OllamaLocalAdapter
from .process_guard import detect_local_providers


class ProviderRegistry:
    """Central multi-provider facade used by orchestrator and desktop UI."""

    def __init__(
        self,
        vault: ProviderVault | None = None,
        budget: BudgetGuard | None = None,
        *,
        adapters: dict[ProviderKind, ProviderAdapter] | None = None,
    ):
        self.vault = vault
        self.budget = budget
        self._adapters: dict[ProviderKind, ProviderAdapter] = {
            ProviderKind.ANTIGRAVITY_CLI: AntigravityCliAdapter(),
            ProviderKind.CODEX_CLI: CodexCliAdapter(),
            ProviderKind.GEMINI_CLI: GeminiCliAdapter(),
            ProviderKind.CLAUDE_CLI: ClaudeCliAdapter(),
            ProviderKind.OLLAMA_LOCAL: OllamaLocalAdapter(),
            ProviderKind.OPENAI_API: OpenAiApiAdapter(),
            ProviderKind.GEMINI_API: GeminiApiAdapter(),
            ProviderKind.ANTHROPIC_API: AnthropicApiAdapter(),
            ProviderKind.OPENAI_COMPAT: OpenAiCompatAdapter(),
            ProviderKind.MOCK: MockProviderAdapter(),
        }
        if adapters:
            self._adapters.update(adapters)

    def adapter_for(self, kind: ProviderKind | str) -> ProviderAdapter:
        k = ProviderKind(kind)
        if k not in self._adapters:
            raise ProviderBlockedError(f"Desteklenmeyen sağlayıcı: {k.value}", reason="unknown_provider")
        return self._adapters[k]

    def detect_local(self) -> dict[ProviderKind, dict]:
        return detect_local_providers()

    def resolve_account(self, account_id: str) -> tuple[AccountProfile, str | None]:
        if account_id == "mock-local":
            return (
                AccountProfile(
                    id="mock-local",
                    label="Yerel Simülasyon (Mock)",
                    kind=ProviderKind.MOCK,
                    billing_mode=BillingMode.MOCK,
                    default_model="mock-coder",
                ),
                None,
            )
        if self.vault is None:
            raise ProviderBlockedError("Sağlayıcı kasası bağlı değil.", reason="vault_unavailable")
        profile = self.vault.get_account(account_id)
        secret = self.vault.get_secret(account_id)
        return profile, secret

    def health_check(self, account_id: str) -> HealthStatus:
        profile, secret = self.resolve_account(account_id)
        return self.adapter_for(profile.kind).health_check(profile, secret)

    def list_models(self, account_id: str) -> list[ModelSpec]:
        profile, secret = self.resolve_account(account_id)
        return self.adapter_for(profile.kind).list_models(profile, secret)

    def execute_turn(
        self,
        request: TurnRequest,
        consent: ExecutionConsent,
        *,
        job_id: str = "direct",
        step_id: str = "single",
        estimated_usd: float = 0.0,
        on_event: EventCallback | None = None,
        cancel_event=None,
    ) -> TurnResult:
        """Reserve budget/consent, run the bound provider adapter, and finalize usage."""
        profile, secret = self.resolve_account(request.account_id)
        adapter = self.adapter_for(profile.kind)
        reservation_id = None
        if self.budget is not None:
            reservation_id = self.budget.reserve(
                profile,
                consent,
                job_id=job_id,
                step_id=step_id,
                model=request.model,
                estimated_usd=estimated_usd,
            )
        else:
            consent.verify(profile)

        try:
            result = adapter.run_turn(
                profile,
                request,
                secret=secret,
                on_event=on_event,
                cancel_event=cancel_event,
            )
        except ProviderQuotaError as exc:
            if self.budget is not None:
                self.budget.mark_quota_pause(profile.id, reset_at=exc.reset_at, reason=exc.reason)
                if reservation_id:
                    self.budget.finalize(reservation_id, status="quota_paused")
            raise
        except ProviderCancelledError:
            if self.budget is not None and reservation_id:
                self.budget.finalize(reservation_id, status="cancelled")
            raise
        except ProviderBlockedError:
            if self.budget is not None and reservation_id:
                self.budget.finalize(reservation_id, status="rejected_before_send")
            raise
        except ProviderError:
            if self.budget is not None and reservation_id:
                self.budget.finalize(reservation_id, status="uncertain")
            raise
        except BaseException:
            if self.budget is not None and reservation_id:
                self.budget.finalize(reservation_id, status="uncertain")
            raise

        if self.budget is not None and reservation_id:
            self.budget.finalize(
                reservation_id,
                status="completed",
                input_tokens=result.usage.get("input_tokens"),
                output_tokens=result.usage.get("output_tokens"),
                cached_tokens=result.usage.get("cached_tokens"),
                reasoning_tokens=result.usage.get("reasoning_tokens"),
                actual_usd=result.estimated_usd,
            )
        return result
