"""Persistent AI Model, Family, and Reasoning-Effort Policy for PolyOffice Studio.

Allows the operator to configure granular rules such as:
  - Mode: 'all_except_blocked' (use everything except disabled rules) OR
          'only_allowed' (strict allowlist: use ONLY explicitly checked models)
  - Family switches: disable entire families (e.g. 'anthropic' -> "Claude kullanma")
  - Effort switches: globally disable tiers (e.g. 'xhigh') or cap maximum effort
  - Model switches: block specific models (e.g. 'claude-opus-5-5-high') or allowlist specific models
  - Per-model/family effort rules: e.g. allow Claude Sonnet but disable its 'high' tier
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import tempfile
import threading
import time

VALID_MODES = ("all_except_blocked", "only_allowed")
VALID_FAMILIES = ("gemini", "anthropic", "openai", "ollama", "custom")
VALID_EFFORTS = ("low", "medium", "high", "xhigh")
VALID_NETWORK_MODES = ("default", "saver", "limit", "offline")
VALID_ACCESS_MODES = ("safe", "project", "full")
EFFORT_RANK = {"default": 1, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 4, "ultra": 4, "persistent": 4}
_TIER_SUFFIXES = ("-low", "-medium", "-high", "-xhigh", "-max", "-ultra", "-persistent")


def model_base_id(model_id: str) -> str:
    """Strip tier suffix (-low/-medium/-high/-xhigh/-max/-ultra) when matching base model rules."""
    low = (model_id or "").strip().lower()
    for suf in _TIER_SUFFIXES:
        if low.endswith(suf):
            return low[: -len(suf)]
    return low


def effective_effort_for_model(model_id: str, effort: str) -> str:
    """Resolve effective reasoning tier from model slug suffix or explicit effort."""
    low = (model_id or "").strip().lower()
    for t in ("persistent", "ultra", "max", "xhigh", "high", "medium", "low"):
        if low.endswith(f"-{t}"):
            return t
    eff = (effort or "default").strip().lower()
    return eff if eff in EFFORT_RANK else "default"


@dataclass
class ModelPolicy:
    mode: str = "all_except_blocked"  # all_except_blocked | only_allowed
    disabled_families: list[str] = field(default_factory=list)
    disabled_models: list[str] = field(default_factory=list)
    allowed_models: list[str] = field(default_factory=list)
    disabled_efforts: list[str] = field(default_factory=list)
    # List of "model_id::effort" OR "family::effort" (e.g. "claude-sonnet-5-5::high" or "anthropic::xhigh")
    disabled_model_efforts: list[str] = field(default_factory=list)
    max_effort: str = "xhigh"  # low | medium | high | xhigh
    auto_scale_complexity: bool = True
    auto_failover: bool = True
    network_mode: str = "default"  # default | saver (<=2MB dl) | limit (min data, 0 dl) | offline (0 internet)
    access_mode: str = "safe"  # safe | project | full (PC-only developer power)
    require_tool_approval: bool = False  # HITL desktop approval gate before high-risk Agent actions
    full_access_expires_at: int = 0  # Optional Unix timestamp for timed Full Dev Mode auto-revert

    def normalized(self) -> "ModelPolicy":
        mode = self.mode if self.mode in VALID_MODES else "all_except_blocked"
        max_eff = self.max_effort if self.max_effort in VALID_EFFORTS else "xhigh"
        net_mode = str(self.network_mode or "default").strip().lower()
        if net_mode not in VALID_NETWORK_MODES:
            net_mode = "default"
        acc_mode = str(self.access_mode or "safe").strip().lower()
        if acc_mode not in VALID_ACCESS_MODES:
            acc_mode = "safe"
        try:
            fa_exp = max(0, int(self.full_access_expires_at or 0))
        except (TypeError, ValueError):
            fa_exp = 0
        if acc_mode != "full":
            fa_exp = 0
        elif fa_exp > 0 and int(time.time()) >= fa_exp:
            # Timed Full Dev Mode expired -> automatically revert to project-scoped mode!
            acc_mode = "project"
            fa_exp = 0
        return ModelPolicy(
            mode=mode,
            disabled_families=sorted({str(x).strip().lower() for x in self.disabled_families if str(x).strip().lower() in VALID_FAMILIES}),
            disabled_models=sorted({str(x).strip().lower() for x in self.disabled_models if str(x).strip()}),
            allowed_models=sorted({str(x).strip().lower() for x in self.allowed_models if str(x).strip()}),
            disabled_efforts=sorted({str(x).strip().lower() for x in self.disabled_efforts if str(x).strip().lower() in VALID_EFFORTS}),
            disabled_model_efforts=sorted(
                {str(x).strip().lower() for x in self.disabled_model_efforts if "::" in str(x)}
            ),
            max_effort=max_eff,
            auto_scale_complexity=bool(self.auto_scale_complexity),
            auto_failover=bool(self.auto_failover),
            network_mode=net_mode,
            access_mode=acc_mode,
            require_tool_approval=bool(self.require_tool_approval),
            full_access_expires_at=fa_exp,
        )

    def to_dict(self) -> dict:
        n = self.normalized()
        rem_sec = max(0, n.full_access_expires_at - int(time.time())) if (n.access_mode == "full" and n.full_access_expires_at > 0) else 0
        return {
            "mode": n.mode,
            "disabled_families": n.disabled_families,
            "disabled_models": n.disabled_models,
            "allowed_models": n.allowed_models,
            "disabled_efforts": n.disabled_efforts,
            "disabled_model_efforts": n.disabled_model_efforts,
            "max_effort": n.max_effort,
            "auto_scale_complexity": n.auto_scale_complexity,
            "auto_failover": n.auto_failover,
            "network_mode": n.network_mode,
            "access_mode": n.access_mode,
            "require_tool_approval": n.require_tool_approval,
            "full_access_expires_at": n.full_access_expires_at,
            "full_access_remaining_sec": rem_sec,
            "summary": n.summary_tr(),
        }

    @classmethod
    def from_dict(cls, raw: dict | None) -> "ModelPolicy":
        if not isinstance(raw, dict):
            return cls()
        fa_exp = 0
        if "full_access_minutes" in raw and raw.get("full_access_minutes") is not None:
            try:
                mins = int(raw.get("full_access_minutes") or 0)
                if mins > 0:
                    fa_exp = int(time.time()) + min(mins, 24 * 60) * 60
            except (TypeError, ValueError):
                fa_exp = 0
        elif "full_access_expires_at" in raw:
            try:
                fa_exp = max(0, int(raw.get("full_access_expires_at") or 0))
            except (TypeError, ValueError):
                fa_exp = 0
        return cls(
            mode=str(raw.get("mode") or "all_except_blocked"),
            disabled_families=list(raw.get("disabled_families") or []),
            disabled_models=list(raw.get("disabled_models") or []),
            allowed_models=list(raw.get("allowed_models") or []),
            disabled_efforts=list(raw.get("disabled_efforts") or []),
            disabled_model_efforts=list(raw.get("disabled_model_efforts") or []),
            max_effort=str(raw.get("max_effort") or "xhigh"),
            auto_scale_complexity=bool(raw.get("auto_scale_complexity", True)),
            auto_failover=bool(raw.get("auto_failover", True)),
            network_mode=str(raw.get("network_mode") or "default"),
            access_mode=str(raw.get("access_mode") or "safe"),
            require_tool_approval=bool(raw.get("require_tool_approval", False)),
            full_access_expires_at=fa_exp,
        ).normalized()

    def allows(self, *, family: str, model_id: str, effort: str = "default") -> bool:
        """Return True iff the given (family, model_id, effort) complies with this policy."""
        fam = (family or "").strip().lower()
        mid = (model_id or "").strip().lower()
        base = model_base_id(mid)
        if fam == "mock" or mid.startswith("mock-"):
            return True

        eff = effective_effort_for_model(mid, effort)
        n = self.normalized()

        # 1. Family block
        if fam in n.disabled_families:
            return False

        # 2. Global effort block or max_effort cap
        if eff in n.disabled_efforts:
            return False
        if eff in EFFORT_RANK and EFFORT_RANK[eff] > EFFORT_RANK.get(n.max_effort, 4):
            return False

        # 3. Granular model/family + effort block
        if f"{fam}::{eff}" in n.disabled_model_efforts:
            return False
        if f"{mid}::{eff}" in n.disabled_model_efforts or f"{base}::{eff}" in n.disabled_model_efforts:
            return False

        # 4. Mode-specific model check
        if n.mode == "only_allowed":
            if not n.allowed_models:
                return False
            return (mid in n.allowed_models) or (base in n.allowed_models)
        else:
            if (mid in n.disabled_models) or (base in n.disabled_models):
                return False
            return True

    def clamp_effort(self, effort: str, *, family: str = "", model_id: str = "") -> str:
        """Return the highest allowed effort <= requested effort under this policy."""
        n = self.normalized()
        order = ("xhigh", "high", "medium", "low")
        req_rank = EFFORT_RANK.get((effort or "medium").lower(), 2)
        cap_rank = EFFORT_RANK.get(n.max_effort, 4)
        limit = min(req_rank, cap_rank)
        for cand in order:
            if EFFORT_RANK[cand] <= limit:
                if cand not in n.disabled_efforts and f"{family.lower()}::{cand}" not in n.disabled_model_efforts:
                    base = model_base_id(model_id)
                    if f"{model_id.lower()}::{cand}" not in n.disabled_model_efforts and f"{base}::{cand}" not in n.disabled_model_efforts:
                        return cand
        return "low"

    def summary_tr(self) -> str:
        n = self.normalized()
        parts = []
        if n.mode == "only_allowed":
            parts.append(f"Sadece seçili ({len(n.allowed_models)} model)")
        else:
            if n.disabled_families:
                fam_names = {"gemini": "Gemini", "anthropic": "Claude", "openai": "GPT/Codex", "ollama": "Ollama"}
                parts.append("Kapalı: " + ", ".join(fam_names.get(f, f) for f in n.disabled_families))
            if n.disabled_models:
                parts.append(f"{len(n.disabled_models)} model engelli")
        if n.max_effort != "xhigh":
            parts.append(f"Maks. efor: {n.max_effort}")
        if n.disabled_efforts:
            parts.append("Kapalı seviye: " + ",".join(n.disabled_efforts))
        if n.disabled_model_efforts:
            parts.append(f"{len(n.disabled_model_efforts)} seviye kuralı")
        return " · ".join(parts) if parts else "Hepsi Açık"


class ModelPolicyStore:
    """Thread-safe atomic JSON store for persistent ModelPolicy."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()

    def load(self) -> ModelPolicy:
        with self._lock:
            if not self.path.is_file():
                return ModelPolicy()
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                return ModelPolicy.from_dict(raw)
            except (OSError, ValueError):
                return ModelPolicy()

    def save(self, policy: ModelPolicy | dict) -> ModelPolicy:
        p = policy.normalized() if isinstance(policy, ModelPolicy) else ModelPolicy.from_dict(policy)
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            data = json.dumps(p.to_dict(), ensure_ascii=False, indent=2).encode("utf-8")
            fd, tmp_name = tempfile.mkstemp(prefix=".policy-", dir=self.path.parent)
            tmp = Path(tmp_name)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, self.path)
            finally:
                tmp.unlink(missing_ok=True)
            return p
