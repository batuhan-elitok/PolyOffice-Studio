"""Common turn boundary. Existing ledgers retain ownership of approvals and receipts.

An adapter's capabilities describe implementation, not permission or account proof.
No automatic provider selection, model switching, or billing fallback.
"""
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Protocol

from .live_runtime import LiveBlocked, Reply


class Route(str, Enum):
    CLI = 'codex-cli'
    SIWC = 'siwc-direct'
    OLLAMA = 'ollama-local'
    FIXTURE = 'fixture'


@dataclass(frozen=True)
class Capabilities:
    route: Route
    turn_state: str
    session_resume: bool
    usage: str
    reason: str


# Descriptive only. None of these entries is an authorization token.
CAPABILITIES = (
    Capabilities(Route.CLI, 'blocked', True, 'provider_reported', 'account_and_os_isolation_unverified'),
    Capabilities(Route.SIWC, 'blocked', False, 'provider_reported', 'bound_spending_policy_unverified'),
    Capabilities(Route.OLLAMA, 'protocol_preview', False, 'server_reported', 'local_process_and_egress_unverified'),
    Capabilities(Route.FIXTURE, 'test_only', False, 'synthetic', 'not_a_real_provider'),
)


@dataclass(frozen=True)
class TurnRequest:
    account: str = field(repr=False)
    model: str
    effort: str
    instruction: str = field(repr=False)
    prompt: str = field(repr=False)


class ProviderAdapter(Protocol):
    route: Route
    def prepare(self, account: str, consent, models: set[str]) -> None: ...
    def run_turn(self, request: TurnRequest, consent) -> Reply: ...


def _check_route(route, account):
    if not isinstance(account, str) or not account.strip():
        raise LiveBlocked('Sağlayıcı hesabı geçersiz.')
    if account.startswith('ollama:') or route is Route.OLLAMA:
        raise LiveBlocked('Yerel model yürütme izolasyonu doğrulanmadı; gönderim kapalı.', reason='local_isolation_unverified')
    if route is Route.CLI and not account.startswith('cli:'):
        raise LiveBlocked('Eski REST görevi CLI ile yürütülmez.')
    if route in (Route.SIWC, Route.FIXTURE) and account.startswith('cli:'):
        raise LiveBlocked('CLI görevi farklı rota ile yürütülmez.')


@dataclass(frozen=True)
class LegacyTurnAdapter:
    route: Route
    runtime: object = field(repr=False)

    def prepare(self, account, consent, models):
        _check_route(self.route, account)
        return self.runtime.verify(account, consent, models)

    def run_turn(self, request, consent):
        _check_route(self.route, request.account)
        return self.runtime.run(request.account, consent, request.model, request.effort,
                                request.instruction, request.prompt)


@dataclass(frozen=True)
class FixtureTurnAdapter:
    """Explicit internal test seam; never a user-facing provider selection."""
    runtime: object = field(repr=False)
    route = Route.FIXTURE

    def prepare(self, account, consent, models):
        return LegacyTurnAdapter(self.route, self.runtime).prepare(account, consent, models)

    def run_turn(self, request, consent):
        return LegacyTurnAdapter(self.route, self.runtime).run_turn(request, consent)


class OllamaAdapter:
    """Fail-closed production boundary. No user flag can fabricate isolation.

    The wire protocol is exercised separately with synthetic responses. A future
    managed service must bind process, model and OS egress evidence before use.
    """
    route = Route.OLLAMA

    def prepare(self, account, consent, models):
        _check_route(self.route, account)

    def run_turn(self, request, consent):
        _check_route(self.route, request.account)


def adapter_for(runtime):
    """Bridge the existing explicit runtime selection; never pick a fallback.

    Synthetic tests must explicitly wrap their runtime in FixtureTurnAdapter.
    Neither a fixture nor its marker is a production authorization.
    """
    from .cli_runtime import CliRuntime
    from .live_runtime import PlanRuntime
    if issubclass(type(runtime), OllamaAdapter):
        return runtime
    if issubclass(type(runtime), CliRuntime):
        return LegacyTurnAdapter(Route.CLI, runtime)
    if issubclass(type(runtime), PlanRuntime):
        return LegacyTurnAdapter(Route.SIWC, runtime)
    if (issubclass(type(runtime), FixtureTurnAdapter) and runtime.route is Route.FIXTURE
            and not issubclass(type(runtime.runtime), (CliRuntime, PlanRuntime, OllamaAdapter, LegacyTurnAdapter, FixtureTurnAdapter))):
        return runtime
    raise LiveBlocked('Bilinmeyen sağlayıcı runtime; gönderim engellendi.', reason='unknown_runtime')


def capability_status():
    """Static implementation status; no provider request or inferred quota."""
    return [dict(asdict(row), route=row.route.value) for row in CAPABILITIES]


def main():
    import json
    print(json.dumps({'source': 'implementation_status', 'providers': capability_status()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
