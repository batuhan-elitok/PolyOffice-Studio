"""Multi-provider budget, quota pool, and execution consent guard.

Enforces hard per-job and daily limits, per-account rate-limit isolation,
and strictly blocks silent fallback from subscription/free/local accounts to
paid API accounts.
"""
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import math
from pathlib import Path
import sqlite3
import threading
import time
from uuid import uuid4


class ProviderKind(str, Enum):
    # Priority 1: Official subscription CLIs & zero-cost local runtime
    ANTIGRAVITY_CLI = "antigravity_cli"
    CODEX_CLI = "codex_cli"
    GEMINI_CLI = "gemini_cli"
    CLAUDE_CLI = "claude_cli"
    OLLAMA_LOCAL = "ollama_local"
    # Priority 2: Official API key routes & Universal OpenAI-Compatible endpoints (LM Studio, vLLM, DeepSeek, OpenRouter, Groq...)
    OPENAI_API = "openai_api"
    GEMINI_API = "gemini_api"
    ANTHROPIC_API = "anthropic_api"
    OPENAI_COMPAT = "openai_compat"
    # Deterministic offline test/simulation adapter
    MOCK = "mock"


class BillingMode(str, Enum):
    SUBSCRIPTION_CLI = "subscription_cli"
    LOCAL_ZERO_COST = "local_zero_cost"
    FREE_TIER = "free_tier"
    API_BUDGETED = "api_budgeted"
    MOCK = "mock"


PROVIDER_FAMILIES = {
    ProviderKind.ANTIGRAVITY_CLI: "google_antigravity",
    ProviderKind.CODEX_CLI: "openai",
    ProviderKind.OPENAI_API: "openai",
    ProviderKind.GEMINI_CLI: "google",
    ProviderKind.GEMINI_API: "google",
    ProviderKind.CLAUDE_CLI: "anthropic",
    ProviderKind.ANTHROPIC_API: "anthropic",
    ProviderKind.OPENAI_COMPAT: "custom",
    ProviderKind.OLLAMA_LOCAL: "local",
    ProviderKind.MOCK: "mock",
}

DEFAULT_BILLING = {
    ProviderKind.ANTIGRAVITY_CLI: BillingMode.SUBSCRIPTION_CLI,
    ProviderKind.CODEX_CLI: BillingMode.SUBSCRIPTION_CLI,
    ProviderKind.GEMINI_CLI: BillingMode.SUBSCRIPTION_CLI,
    ProviderKind.CLAUDE_CLI: BillingMode.SUBSCRIPTION_CLI,
    ProviderKind.OLLAMA_LOCAL: BillingMode.LOCAL_ZERO_COST,
    ProviderKind.GEMINI_API: BillingMode.FREE_TIER,
    ProviderKind.OPENAI_API: BillingMode.API_BUDGETED,
    ProviderKind.ANTHROPIC_API: BillingMode.API_BUDGETED,
    ProviderKind.OPENAI_COMPAT: BillingMode.API_BUDGETED,
    ProviderKind.MOCK: BillingMode.MOCK,
}

ALLOWED_BILLING_BY_KIND = {
    ProviderKind.ANTIGRAVITY_CLI: frozenset({BillingMode.SUBSCRIPTION_CLI, BillingMode.FREE_TIER}),
    ProviderKind.CODEX_CLI: frozenset({BillingMode.SUBSCRIPTION_CLI}),
    ProviderKind.GEMINI_CLI: frozenset({BillingMode.SUBSCRIPTION_CLI, BillingMode.FREE_TIER}),
    ProviderKind.CLAUDE_CLI: frozenset({BillingMode.SUBSCRIPTION_CLI}),
    ProviderKind.OLLAMA_LOCAL: frozenset({BillingMode.LOCAL_ZERO_COST}),
    ProviderKind.GEMINI_API: frozenset({BillingMode.FREE_TIER, BillingMode.API_BUDGETED}),
    ProviderKind.OPENAI_API: frozenset({BillingMode.API_BUDGETED}),
    ProviderKind.ANTHROPIC_API: frozenset({BillingMode.API_BUDGETED}),
    ProviderKind.OPENAI_COMPAT: frozenset({BillingMode.LOCAL_ZERO_COST, BillingMode.FREE_TIER, BillingMode.API_BUDGETED}),
    ProviderKind.MOCK: frozenset({BillingMode.MOCK}),
}

EFFORT_LEVELS = ("default", "none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra", "persistent")


class GuardError(Exception):
    def __init__(self, message, *, reason="guard_blocked", retryable=False, reset_at=None):
        super().__init__(message)
        self.reason = reason
        self.retryable = retryable
        self.reset_at = reset_at


class BudgetExceededError(GuardError):
    pass


class PolicyDeniedError(GuardError):
    pass


class PoolPausedError(GuardError):
    pass


def provider_family(kind: ProviderKind) -> str:
    return PROVIDER_FAMILIES[ProviderKind(kind)]


def default_billing_mode(kind: ProviderKind) -> BillingMode:
    return DEFAULT_BILLING[ProviderKind(kind)]


@dataclass(frozen=True)
class AccountProfile:
    """Public metadata for a configured provider account. Never stores secrets."""
    id: str
    label: str
    kind: ProviderKind
    billing_mode: BillingMode
    enabled: bool = True
    max_calls_per_job: int = 24
    max_daily_calls: int = 200
    max_daily_usd: float = 0.0
    max_concurrency: int = 2
    cli_path: str = ""
    base_url: str = ""
    default_model: str = ""
    default_effort: str = "default"
    created_at: int = 0
    has_secret: bool = False
    notes: str = ""
    profile_dir: str = ""

    def __post_init__(self):
        if not isinstance(self.id, str) or not self.id.strip() or len(self.id) > 80:
            raise ValueError("Hesap kimliği geçersiz.")
        if not isinstance(self.label, str) or not 1 <= len(self.label.strip()) <= 80 or any(ord(c) < 32 for c in self.label):
            raise ValueError("Hesap etiketi 1–80 karakter olmalı.")
        if not isinstance(self.kind, ProviderKind):
            raise ValueError("Sağlayıcı türü geçersiz.")
        if not isinstance(self.billing_mode, BillingMode) or self.billing_mode not in ALLOWED_BILLING_BY_KIND[self.kind]:
            raise ValueError("Bu sağlayıcı için faturalama modu izinli değil.")
        if type(self.enabled) is not bool:
            raise ValueError("enabled alanı boolean olmalı.")
        if type(self.max_calls_per_job) is not int or not 1 <= self.max_calls_per_job <= 500:
            raise ValueError("Görev başı çağrı sınırı 1–500 olmalı.")
        if type(self.max_daily_calls) is not int or not 1 <= self.max_daily_calls <= 10000:
            raise ValueError("Günlük çağrı sınırı 1–10000 olmalı.")
        if type(self.max_daily_usd) not in (int, float) or not math.isfinite(self.max_daily_usd) or self.max_daily_usd < 0 or self.max_daily_usd > 10000:
            raise ValueError("Günlük USD sınırı geçersiz.")
        if self.billing_mode is not BillingMode.API_BUDGETED and self.max_daily_usd != 0:
            raise ValueError("Ücretsiz/CLI/yerel hesapta ücretli USD tavanı tanımlanamaz.")
        if type(self.max_concurrency) is not int or not 1 <= self.max_concurrency <= 8:
            raise ValueError("Eşzamanlılık sınırı 1–8 olmalı.")
        if self.default_effort not in EFFORT_LEVELS:
            raise ValueError("Varsayılan efor seviyesi geçersiz.")

    @property
    def family(self) -> str:
        return provider_family(self.kind)

    @property
    def is_paid_api(self) -> bool:
        return self.billing_mode is BillingMode.API_BUDGETED

    @property
    def is_cli(self) -> bool:
        return self.kind in (
            ProviderKind.ANTIGRAVITY_CLI,
            ProviderKind.CODEX_CLI,
            ProviderKind.GEMINI_CLI,
            ProviderKind.CLAUDE_CLI,
        )

    def to_public_dict(self) -> dict:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind.value,
            "family": self.family,
            "billing_mode": self.billing_mode.value,
            "enabled": self.enabled,
            "max_calls_per_job": self.max_calls_per_job,
            "max_daily_calls": self.max_daily_calls,
            "max_daily_usd": float(self.max_daily_usd),
            "max_concurrency": self.max_concurrency,
            "cli_path": self.cli_path,
            "base_url": self.base_url,
            "default_model": self.default_model,
            "default_effort": self.default_effort,
            "created_at": self.created_at,
            "has_secret": self.has_secret,
            "notes": self.notes,
            "profile_dir": self.profile_dir,
        }


@dataclass(frozen=True)
class ExecutionConsent:
    """Explicit bounded user authorization for a live turn or multi-agent run."""
    allowed_accounts: frozenset[str] = field(default_factory=frozenset)
    allow_paid_api: bool = False
    allow_native_cli_tools: bool = False
    max_calls: int = 24
    expires_at: float = 0.0
    confirmed_by_user: bool = False

    def verify(self, profile: AccountProfile, *, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if self.confirmed_by_user is not True:
            raise PolicyDeniedError("Kullanıcı gönderim onayı olmadan model çağrısı yapılamaz.", reason="consent_missing")
        if type(self.expires_at) not in (int, float) or not math.isfinite(self.expires_at) or now >= self.expires_at:
            raise PolicyDeniedError("Kullanıcı onayı süresi doldu; yeni onay gerekli.", reason="consent_expired")
        if type(self.max_calls) is not int or self.max_calls <= 0:
            raise PolicyDeniedError("Onay çağrı dilimi geçersiz.", reason="consent_calls_exhausted")
        if not profile.enabled:
            raise PolicyDeniedError(f"Hesap devre dışı: {profile.label}", reason="account_disabled")
        if profile.kind is not ProviderKind.MOCK and profile.id not in self.allowed_accounts:
            raise PolicyDeniedError(f"Bu hesap ({profile.label}) mevcut görev için onaylanmadı.", reason="account_not_consented")
        if profile.is_paid_api and self.allow_paid_api is not True:
            raise PolicyDeniedError(
                f"Ücretli API hesabı ({profile.label}) için açık ücretli harcama onayı gerekli.",
                reason="paid_api_not_consented",
            )


def ensure_no_paid_fallback(primary: AccountProfile, candidate: AccountProfile) -> None:
    """Block any automatic fallback from non-paid accounts to paid API accounts."""
    if not primary.is_paid_api and candidate.is_paid_api:
        raise PolicyDeniedError(
            "Ücretsiz/abonelik/yerel hesaptan ücretli API hesabına otomatik geçiş yasaktır.",
            reason="paid_fallback_forbidden",
        )


def utc_day(ts: float | None = None) -> str:
    return datetime.fromtimestamp(time.time() if ts is None else ts, tz=timezone.utc).strftime("%Y-%m-%d")


SCHEMA = (
    """CREATE TABLE IF NOT EXISTS budget_reservation(
        id TEXT PRIMARY KEY,
        day TEXT NOT NULL,
        account_id TEXT NOT NULL,
        job_id TEXT NOT NULL,
        step_id TEXT NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        estimated_usd REAL NOT NULL DEFAULT 0.0,
        actual_usd REAL,
        input_tokens INTEGER,
        output_tokens INTEGER,
        cached_tokens INTEGER,
        reasoning_tokens INTEGER,
        status TEXT NOT NULL,
        created_at INTEGER NOT NULL,
        finished_at INTEGER
    )""",
    "CREATE INDEX IF NOT EXISTS budget_res_day_acc ON budget_reservation(day, account_id)",
    "CREATE INDEX IF NOT EXISTS budget_res_job ON budget_reservation(job_id, account_id)",
    """CREATE TABLE IF NOT EXISTS budget_pool_pause(
        account_id TEXT PRIMARY KEY,
        paused_at INTEGER NOT NULL,
        reset_at INTEGER,
        reason TEXT NOT NULL
    )""",
)


class BudgetGuard:
    """Durable SQLite WAL guard enforcing hard call/USD limits and quota pools."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.db_path, isolation_level=None, timeout=15, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        with self.tx():
            for sql in SCHEMA:
                self.db.execute(sql)

    def close(self):
        with self._lock:
            self.db.close()

    @contextmanager
    def tx(self):
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                yield
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise

    def pool_pause_info(self, account_id: str, *, now: float | None = None) -> dict | None:
        now = time.time() if now is None else now
        with self._lock:
            row = self.db.execute(
                "SELECT account_id, paused_at, reset_at, reason FROM budget_pool_pause WHERE account_id=?",
                (account_id,),
            ).fetchone()
        if not row:
            return None
        info = dict(row)
        if info["reset_at"] is not None and now >= info["reset_at"]:
            with self.tx():
                self.db.execute("DELETE FROM budget_pool_pause WHERE account_id=?", (account_id,))
            return None
        return info

    def mark_quota_pause(self, account_id: str, *, reset_at: int | None = None, reason: str = "quota_reached") -> None:
        now = int(time.time())
        clean_reset = int(reset_at) if type(reset_at) in (int, float) and reset_at > now else None
        with self.tx():
            self.db.execute(
                "INSERT OR REPLACE INTO budget_pool_pause(account_id, paused_at, reset_at, reason) VALUES(?,?,?,?)",
                (account_id, now, clean_reset, str(reason)[:240]),
            )

    def clear_quota_pause(self, account_id: str) -> None:
        with self.tx():
            self.db.execute("DELETE FROM budget_pool_pause WHERE account_id=?", (account_id,))

    def reserve(
        self,
        profile: AccountProfile,
        consent: ExecutionConsent,
        *,
        job_id: str,
        step_id: str,
        model: str,
        estimated_usd: float = 0.0,
        now: float | None = None,
    ) -> str:
        """Atomically verify consent, quota pool, and daily/job ceilings before dispatch."""
        now = time.time() if now is None else now
        consent.verify(profile, now=now)
        if type(estimated_usd) not in (int, float) or not math.isfinite(estimated_usd) or estimated_usd < 0:
            raise ValueError("Tahmini maliyet geçersiz.")
        day = utc_day(now)
        res_id = str(uuid4())
        with self.tx():
            pause = self.db.execute(
                "SELECT paused_at, reset_at, reason FROM budget_pool_pause WHERE account_id=?",
                (profile.id,),
            ).fetchone()
            if pause:
                if pause["reset_at"] is not None and now >= pause["reset_at"]:
                    self.db.execute("DELETE FROM budget_pool_pause WHERE account_id=?", (profile.id,))
                else:
                    raise PoolPausedError(
                        f"Hesap kotası beklemede ({profile.label}): {pause['reason']}",
                        reason="account_quota_paused",
                        retryable=True,
                        reset_at=pause["reset_at"],
                    )
            job_calls = self.db.execute(
                "SELECT COUNT(*) FROM budget_reservation WHERE job_id=? AND account_id=? AND status!='rejected_before_send'",
                (job_id, profile.id),
            ).fetchone()[0]
            if job_calls >= profile.max_calls_per_job:
                raise BudgetExceededError(
                    f"Görev çağrı sınırı doldu ({profile.label}: {job_calls}/{profile.max_calls_per_job}).",
                    reason="job_call_limit",
                )
            total_job_calls = self.db.execute(
                "SELECT COUNT(*) FROM budget_reservation WHERE job_id=? AND status!='rejected_before_send'",
                (job_id,),
            ).fetchone()[0]
            if total_job_calls >= consent.max_calls:
                raise BudgetExceededError(
                    f"Onay çağrı dilimi doldu ({total_job_calls}/{consent.max_calls}).",
                    reason="consent_call_limit",
                )
            row = self.db.execute(
                """SELECT COUNT(*) AS calls,
                          COALESCE(SUM(CASE WHEN actual_usd IS NOT NULL THEN actual_usd ELSE estimated_usd END), 0.0) AS usd
                   FROM budget_reservation
                   WHERE day=? AND account_id=? AND status!='rejected_before_send'""",
                (day, profile.id),
            ).fetchone()
            if row["calls"] >= profile.max_daily_calls:
                raise BudgetExceededError(
                    f"Günlük çağrı tavanı doldu ({profile.label}: {row['calls']}/{profile.max_daily_calls}).",
                    reason="daily_call_limit",
                )
            if profile.is_paid_api:
                if profile.max_daily_usd <= 0:
                    raise BudgetExceededError(
                        f"Ücretli API hesabı ({profile.label}) için pozitif günlük USD tavanı tanımlı değil.",
                        reason="daily_usd_cap_required",
                    )
                if row["usd"] + float(estimated_usd) > profile.max_daily_usd:
                    raise BudgetExceededError(
                        f"Günlük harcama tavanı aşılacak ({profile.label}: ${row['usd']:.4f} / ${profile.max_daily_usd:.2f}).",
                        reason="daily_usd_limit",
                    )
            self.db.execute(
                """INSERT INTO budget_reservation(
                    id, day, account_id, job_id, step_id, provider, model,
                    estimated_usd, status, created_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    res_id,
                    day,
                    profile.id,
                    job_id,
                    step_id,
                    profile.kind.value,
                    model,
                    float(estimated_usd),
                    "reserved",
                    int(now),
                ),
            )
        return res_id

    def finalize(
        self,
        reservation_id: str,
        *,
        status: str,
        input_tokens: int | None = None,
        output_tokens: int | None = None,
        cached_tokens: int | None = None,
        reasoning_tokens: int | None = None,
        actual_usd: float | None = None,
    ) -> None:
        if status not in ("completed", "failed", "cancelled", "uncertain", "quota_paused", "rejected_before_send"):
            raise ValueError("Geçersiz rezervasyon son durumu.")
        clean_usd = float(actual_usd) if type(actual_usd) in (int, float) and math.isfinite(actual_usd) and actual_usd >= 0 else None
        clean_tok = lambda v: v if type(v) is int and v >= 0 else None
        with self.tx():
            self.db.execute(
                """UPDATE budget_reservation
                   SET status=?, input_tokens=?, output_tokens=?, cached_tokens=?,
                       reasoning_tokens=?, actual_usd=?, finished_at=?
                   WHERE id=?""",
                (
                    status,
                    clean_tok(input_tokens),
                    clean_tok(output_tokens),
                    clean_tok(cached_tokens),
                    clean_tok(reasoning_tokens),
                    clean_usd,
                    int(time.time()),
                    reservation_id,
                ),
            )

    def daily_summary(self, *, day: str | None = None, account_id: str | None = None) -> list[dict]:
        day = utc_day() if day is None else day
        sql = """SELECT account_id, provider,
                        COUNT(*) AS calls,
                        COALESCE(SUM(input_tokens), 0) AS input_tokens,
                        COALESCE(SUM(output_tokens), 0) AS output_tokens,
                        COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                        COALESCE(SUM(reasoning_tokens), 0) AS reasoning_tokens,
                        COALESCE(SUM(CASE WHEN actual_usd IS NOT NULL THEN actual_usd ELSE estimated_usd END), 0.0) AS estimated_or_actual_usd,
                        SUM(CASE WHEN status='completed' THEN 1 ELSE 0 END) AS completed_calls,
                        SUM(CASE WHEN status IN ('uncertain','failed') THEN 1 ELSE 0 END) AS error_calls
                 FROM budget_reservation
                 WHERE day=? AND status!='rejected_before_send'"""
        params: list = [day]
        if account_id is not None:
            sql += " AND account_id=?"
            params.append(account_id)
        sql += " GROUP BY account_id, provider ORDER BY account_id"
        with self._lock:
            return [dict(r) for r in self.db.execute(sql, params).fetchall()]
