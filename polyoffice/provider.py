"""Contract for the single recoverable step exercised by the Phase 0 worker."""
from dataclasses import dataclass
from enum import Enum
from typing import Protocol


class Receipt(Enum):
    APPLIED = "applied"
    ABSENT = "confirmed_absent"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Availability:
    available: bool | None
    reset_at: int | None = None  # Provider-reported Unix time only.


class QuotaReached(Exception):
    def __init__(self, reset_at: int | None):
        self.reset_at = reset_at


class RecoverableStep(Protocol):
    """ABSENT must be authoritative. apply must deduplicate by operation ID."""

    def availability(self, pool: str) -> Availability: ...
    def receipt(self, operation: str) -> Receipt: ...
    def apply(self, pool: str, operation: str) -> None: ...
