"""Fail-closed, non-inference quota observation. No reset redemption or paid fallback.
A clock or a percentage is not proof of ordinary usage permission.
"""
from decimal import Decimal, InvalidOperation
import hashlib
import math

POLL_SECONDS = 60
MAX_AUTO_SECONDS = 24 * 3600


def provider_policy(result):
    """Keep only sanitized fields. Older App Servers yield unknown, not permission."""
    if not isinstance(result, dict):return {}
    snap=result.get('rateLimits')
    if not isinstance(snap,dict):return {}
    bucket=snap.get('limitId')
    buckets=result.get('rateLimitsByLimitId')
    # Automatic recovery supports only an unambiguous Codex bucket.
    single=(bucket=='codex' and (buckets is None or
        isinstance(buckets,dict) and set(buckets)=={'codex'} and buckets['codex']==snap))
    credits=snap.get('credits')
    zero=False;credit_conflict=False
    if isinstance(credits,dict):
        credit_conflict=credits.get('hasCredits') is True or credits.get('unlimited') is True
        balance=credits.get('balance')
        if isinstance(balance,str) and len(balance)<=64:
            try:
                amount=Decimal(balance)
                credit_conflict=credit_conflict or (amount.is_finite() and not amount.is_zero())
            except InvalidOperation:pass
        elif type(balance) in (int,float):
            credit_conflict = credit_conflict or balance != 0
    if isinstance(credits,dict) and credits.get('hasCredits') is False and credits.get('unlimited') is False:
        balance=credits.get('balance')
        if isinstance(balance,str) and len(balance)<=64:
            try:zero=Decimal(balance).is_zero()
            except InvalidOperation:pass
    ident=result.get('accountId')
    tag=hashlib.sha256(ident.encode('utf-8')).hexdigest() if isinstance(ident,str) and 0<len(ident)<=200 else None
    permission=result.get('ordinaryUsageAllowed')
    reason=snap.get('rateLimitReachedType')
    declared={k:snap[k] for k in ('primary','secondary') if snap.get(k) is not None}
    windows_complete=bool(declared) and len(known_windows(declared))==len(declared)
    return {'ordinary':permission if type(permission) is bool else None,
            'zero_credits':zero,'credit_conflict':credit_conflict,'account_tag':tag,'single_codex_bucket':single,
            'spend_control_blocked':snap.get('spendControlReached') is True,
            'spend_control_clear':snap.get('spendControlReached') is False,
            'rate_limit':reason=='rate_limit_reached',
            'no_limit_reason': 'rateLimitReachedType' in snap and reason is None,
            'windows_complete': windows_complete}


def known_windows(limits):
    if not isinstance(limits,dict):return []
    return [w for w in limits.values() if isinstance(w,dict) and
        type(w.get('usedPercent')) in (int,float) and 0<=w['usedPercent']<=100 and math.isfinite(w['usedPercent'])]


def reset_hint(limits):
    full=[w for w in known_windows(limits) if w['usedPercent']>=100]
    if not full or any(type(w.get('resetsAt')) is not int or not 0<w['resetsAt']<=4102444800 for w in full):return None
    return max(w['resetsAt'] for w in full)


def base_proof(data):
    p=data.get('quota_policy') or {}
    return bool(p.get('account_tag')) and p.get('credit_conflict') is False and all(p.get(k) is True for k in ('zero_credits','single_codex_bucket','spend_control_clear'))


def wait_eligible(data):
    p=data.get('quota_policy') or {}
    return base_proof(data) and p.get('ordinary') is False and p.get('rate_limit') is True


def can_dispatch(data):
    p=data.get('quota_policy') or {}
    windows=known_windows(data.get('limits'))
    return (base_proof(data) and p.get('ordinary') is True and p.get('no_limit_reason') is True
            and p.get('windows_complete') is True and bool(windows) and all(w['usedPercent']<100 for w in windows))
