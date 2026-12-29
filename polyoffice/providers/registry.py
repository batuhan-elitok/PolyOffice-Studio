"""Unified ProviderRegistry binding Vault v2, BudgetGuard, and all adapters."""
import logging as _po_logging
_po_log = _po_logging.getLogger(__name__)
from dataclasses import replace as dc_replace
from ..budget_guard import (
    AccountProfile,
    BillingMode,
    BudgetGuard,
    ExecutionConsent,
    PoolPausedError,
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
    TurnEvent,
    TurnRequest,
    TurnResult,
    safe_emit,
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
        auto_failover_fn=None,
        policy_check_fn=None,
    ):
        self.vault = vault
        self.budget = budget
        self.auto_failover_fn = auto_failover_fn
        self.policy_check_fn = policy_check_fn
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

    def list_models(self, account_id: str, *, force: bool = False) -> list[ModelSpec]:
        profile, secret = self.resolve_account(account_id)
        adapter = self.adapter_for(profile.kind)
        if force:
            try:
                return adapter.list_models(profile, secret, force=True)
            except TypeError:
                pass
        return adapter.list_models(profile, secret)

    def invalidate_model_cache(self, account_id: str | None = None) -> None:
        if account_id is None:
            for adapter in self._adapters.values():
                if hasattr(adapter, "invalidate_cache"):
                    try:
                        adapter.invalidate_cache(None)
                    except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)
            return
        try:
            profile, _ = self.resolve_account(account_id)
        except Exception:
            return
        adapter = self._adapters.get(profile.kind)
        if adapter is not None and hasattr(adapter, "invalidate_cache"):
            try:
                adapter.invalidate_cache(profile)
            except Exception as _po_exc: _po_log.debug('ignored %s', _po_exc)

    @staticmethod
    def _infer_model_family(model: str, fallback_family: str) -> str:
        norm_fb = "google" if fallback_family == "google_antigravity" else fallback_family
        low = str(model or "").strip().lower()
        if not low or low == "default":
            return norm_fb
        if low.startswith("claude") or any(tok in low for tok in ("sonnet", "opus", "haiku")):
            return "anthropic"
        if low.startswith(("gpt-", "gpt5", "gpt6", "o1", "o3", "o4", "codex")):
            return "openai"
        if low.startswith("gemini"):
            return "google"
        return norm_fb

    @staticmethod
    def _resolve_failover_model(primary_profile: AccountProfile, backup: AccountProfile, requested_model: str) -> str:
        if backup.kind is primary_profile.kind:
            return requested_model
        if backup.default_model:
            return backup.default_model
        low = str(requested_model or "").strip().lower()
        if backup.kind is ProviderKind.GEMINI_CLI:
            if low.startswith(("gemini-2.", "gemini-3.")):
                return requested_model
            return "gemini-2.5-pro"
        if backup.kind is ProviderKind.CLAUDE_CLI:
            if "opus" in low:
                return "opus"
            if "haiku" in low:
                return "haiku"
            return "sonnet"
        if backup.kind is ProviderKind.CODEX_CLI:
            return requested_model if low.startswith("gpt-") else "default"
        return requested_model

    def _find_failover_candidates(
        self,
        failed_profile: AccountProfile,
        consent: ExecutionConsent,
        tried_ids: set[str],
        *,
        model: str = "",
    ) -> list[AccountProfile]:
        """Find healthy sibling accounts matching the requested model family when quota hits.

        Security invariant: NEVER silently fail over from a free/subscription account
        into a paid API account unless the primary was already paid AND consent allows paid API.
        """
        if self.vault is None:
            return []
        try:
            all_accs = self.vault.list_accounts()
        except Exception:
            return []
        target_family = self._infer_model_family(model, failed_profile.family)
        same_kind: list[AccountProfile] = []
        same_family: list[AccountProfile] = []
        for cand in all_accs:
            if cand.id in tried_ids or not cand.enabled:
                continue
            if cand.kind is ProviderKind.MOCK:
                continue
            if cand.is_paid_api and not (failed_profile.is_paid_api and consent.allow_paid_api):
                continue
            cand_fam = "google" if cand.family == "google_antigravity" else cand.family
            if cand.kind is failed_profile.kind:
                same_kind.append(cand)
            elif cand_fam == target_family or (
                target_family == "anthropic" and cand.kind is ProviderKind.ANTIGRAVITY_CLI
            ):
                same_family.append(cand)
        return [*same_kind, *same_family]

    def _run_single_account(
        self,
        profile: AccountProfile,
        secret: str | None,
        request: TurnRequest,
        consent: ExecutionConsent,
        *,
        job_id: str,
        step_id: str,
        estimated_usd: float,
        on_event: EventCallback | None,
        cancel_event,
    ) -> TurnResult:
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
        auto_failover: bool | None = None,
    ) -> TurnResult:
        """Reserve budget/consent, run the bound provider adapter, and optionally auto-failover
        to a healthy sibling account (e.g. Gemini #1 -> Gemini #2) on quota exhaustion."""
        primary_profile, primary_secret = self.resolve_account(request.account_id)
        emitted_visible_text = False

        def tracked_on_event(ev: TurnEvent):
            nonlocal emitted_visible_text
            if ev.kind == "text_delta" and ev.text:
                emitted_visible_text = True
            safe_emit(on_event, ev)

        try:
            return self._run_single_account(
                primary_profile,
                primary_secret,
                request,
                consent,
                job_id=job_id,
                step_id=step_id,
                estimated_usd=estimated_usd,
                on_event=tracked_on_event if on_event is not None else None,
                cancel_event=cancel_event,
            )
        except (ProviderQuotaError, PoolPausedError) as first_exc:
            allow_fo = bool(auto_failover) if auto_failover is not None else bool(
                self.auto_failover_fn() if callable(self.auto_failover_fn) else False
            )
            # Never auto-failover mid-answer after visible text has already streamed to the user
            if not allow_fo or emitted_visible_text:
                raise
            tried = {primary_profile.id}
            last_exc: Exception = first_exc
            for backup in self._find_failover_candidates(primary_profile, consent, tried, model=request.model):
                tried.add(backup.id)
                backup_model = self._resolve_failover_model(primary_profile, backup, request.model)
                if callable(self.policy_check_fn):
                    try:
                        if not self.policy_check_fn(backup, backup_model, request.effort):
                            continue
                    except Exception:
                        continue
                safe_emit(on_event, TurnEvent("attempt_reset", detail=f"failover:{backup.id}"))
                safe_emit(
                    on_event,
                    TurnEvent(
                        "progress",
                        detail=f"Kota doldu ({primary_profile.label}) → otomatik yedek hesaba geçildi: {backup.label}",
                    ),
                )
                backup_secret = self.vault.get_secret(backup.id) if self.vault is not None else None
                backup_req = dc_replace(request, account_id=backup.id, model=backup_model, session_id=None)
                backup_consent = dc_replace(
                    consent,
                    allowed_accounts=frozenset({*consent.allowed_accounts, backup.id}),
                )
                backup_emitted = False

                def backup_on_event(ev: TurnEvent):
                    nonlocal backup_emitted
                    if ev.kind == "text_delta" and ev.text:
                        backup_emitted = True
                    safe_emit(on_event, ev)

                try:
                    res = self._run_single_account(
                        backup,
                        backup_secret,
                        backup_req,
                        backup_consent,
                        job_id=job_id,
                        step_id=step_id,
                        estimated_usd=estimated_usd,
                        on_event=backup_on_event if on_event is not None else None,
                        cancel_event=cancel_event,
                    )
                    diag = dict(res.diagnostics or {})
                    diag["failover_from"] = primary_profile.label
                    diag["failover_to"] = backup.label
                    diag["failover_account_id"] = backup.id
                    diag["failover_requested_model"] = backup_model
                    return dc_replace(res, diagnostics=diag)
                except (ProviderQuotaError, PoolPausedError) as next_exc:
                    last_exc = next_exc
                    if backup_emitted:
                        raise
                    continue
            raise last_exc
