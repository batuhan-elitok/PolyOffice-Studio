"""Read-only subscription diagnostics and explicit account selection.
No inference, quota bypass, API keys or simulated capacity proof.
"""
import argparse
import json
import math
import os
from pathlib import Path
import re
import time
from uuid import UUID

from .oauth import DIRECT, RESOURCE, AuthError, connect, credentials, request_json
from .plan import SubscriptionProvider
from .vault import Vault

ACTIONS = ('status', 'catalog', 'limits', 'connect', 'renew', 'select', 'direct-catalog', 'codex-check')


def valid_ref(value):
    try:
        return str(UUID(value)) == value
    except (ValueError, TypeError, AttributeError):
        return False


def snapshot(vault):
    with vault.locked() as state:
        active = state['active']
        accounts = []
        for ref, record in state['accounts'].items():
            if not valid_ref(ref):
                continue
            scopes = record.get('scope', '').split()
            expires = record.get('expires')
            accounts.append({'id': ref, 'active': ref == active,
                'plan_scope': {DIRECT, 'resource.invoke'}.issubset(scopes),
                'credential_state': 'missing' if not record.get('access') else
                    'expired' if type(expires) is not int or expires <= time.time() else 'stored'})
        return {'accounts': accounts, 'active': active if valid_ref(active) else None,
                'credit_policy': 'unverified', 'inference': 'blocked'}


def clean_catalog(raw):
    result = {}
    if not isinstance(raw, dict):
        raise ValueError('invalid_catalog')
    for model, efforts in raw.items():
        if isinstance(model, str) and re.fullmatch(r'[\w./:-]{1,100}', model) and isinstance(efforts, (list, set, tuple)):
            result[model] = sorted(set(e for e in efforts if isinstance(e, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,30}', e)))
    return dict(sorted(result.items()))


def clean_limits(raw):
    if not isinstance(raw, dict):
        raise ValueError('invalid_limits')
    result = {}
    for key in ('primary', 'secondary'):
        window = raw.get(key)
        window = window if isinstance(window, dict) else {}
        row = {}
        for field, low, high in [('usedPercent', 0, 100), ('windowDurationMins', 1, 525600), ('resetsAt', 0, 253402300799)]:
            val = window.get(field)
            row[field] = val if type(val) in (int, float) and low <= val <= high and math.isfinite(val) else None
        result[key] = row
    return result



def direct_catalog(vault, account):
    """Official SIWC GET only; independent of Codex installation or app-server.

    Explicit metadata action may renew the selected OAuth record via credentials().
    No POST /responses, no tool requests and no model entitlement claim.
    """
    record = credentials(vault, account)
    if not {DIRECT, 'resource.invoke'}.issubset(record.get('scope', '').split()):
        raise AuthError('plan_permission_missing')
    binding = {k: record.get(k) for k in ('access','client','subject','scope','expires')}
    raw = request_json(RESOURCE + '/models', bearer=binding['access'])
    rows = raw.get('models') if isinstance(raw, dict) else None
    if not isinstance(rows, list) or len(rows) > 10000:
        raise ValueError('invalid_direct_catalog')
    models = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid_direct_catalog')
        if row.get('visibility') != 'list':
            continue
        model = row.get('slug')
        if not isinstance(model, str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', model):
            raise ValueError('invalid_direct_catalog')
        models.add(model)
    with vault.locked() as state:
        current = state['accounts'].get(account, {})
        if state['active'] != account or any(current.get(k) != v for k, v in binding.items()):
            raise ValueError('registration_changed')
    return sorted(models)


def codex_check():
    """Metadata-only native CLI diagnosis. No account identifiers leave this report."""
    from .cli_runtime import executable, metadata
    from .live_runtime import LiveBlocked
    from .quota_wait import can_dispatch
    report = {'stages': {}, 'catalog': {}, 'limits': clean_limits({}), 'policy': {},
              'inference': 'blocked', 'isolation': 'unverified', 'source': 'native_cli_metadata'}
    stages = report['stages']
    try:
        exe = executable()
    except LiveBlocked:
        stages['executable'] = 'missing';return report
    stages['executable'] = 'ok'
    try:
        data = metadata(exe, diagnostic=stages)
    except LiveBlocked:
        return report
    report['catalog'] = clean_catalog(data['catalog'])
    report['limits'] = clean_limits(data['limits'])
    p = data.get('quota_policy') or {}
    for key in ('ordinary','zero_credits','credit_conflict','single_codex_bucket','spend_control_clear','spend_control_blocked','no_limit_reason','windows_complete'):
        report['policy'][key] = p.get(key) if type(p.get(key)) is bool else None
    # Never expose even a pseudonymous account ID/hash.
    report['policy']['account_tag_present'] = bool(p.get('account_tag'))
    report['policy']['metadata_gate_satisfied'] = can_dispatch(data)
    return report


def safe_error(exc):
    from .codex_probe import RpcFault
    if isinstance(exc, RpcFault) and re.fullmatch(r'-?\d{1,12}', str(exc)):
        return 'rpc_' + str(exc)
    if isinstance(exc, AuthError):
        code = str(exc)
        if re.fullmatch(r'http_[1-5]\d{2}', code) or code in {
            'inactive_account','oauth_record_invalid','plan_permission_missing','reauthorization_required',
            'token_expired','oauth_dependency_missing','oauth_network_unavailable','invalid_oauth_response',
            'response_too_large','invalid_access_token','invalid_client'}:
            return code
    if isinstance(exc, ValueError) and str(exc) in {'registration_changed','inactive_registration','registration_not_found','invalid_direct_catalog'}:
        return str(exc)
    return type(exc).__name__

def perform(vault, root, action, account=None, *, provider_factory=SubscriptionProvider, connect_fn=connect):
    if action not in ACTIONS:
        raise ValueError('unsupported_action')
    if account is not None and not valid_ref(account):
        raise ValueError('invalid_registration')
    if action == 'codex-check':
        if account is not None:raise ValueError('unexpected_registration')
        return codex_check()
    if action == 'status':
        return snapshot(vault)
    if action == 'connect':
        if account is not None:
            raise ValueError('unexpected_registration')
        connect_fn(vault)
        return snapshot(vault)
    before = snapshot(vault)
    known = {a['id'] for a in before['accounts']}
    if account not in known:
        raise ValueError('registration_not_found')
    if action == 'select':
        with vault.locked() as state:
            if account not in state['accounts']:
                raise ValueError('registration_not_found')
            state['active'] = account
        return snapshot(vault)
    if action == 'renew':
        connect_fn(vault, account)
        return snapshot(vault)
    if account != before['active']:
        raise ValueError('inactive_registration')
    if action == 'direct-catalog':
        models = direct_catalog(vault, account)
        return {'account': account, 'observed_at': int(time.time()), 'models': models,
                'source': 'siwc_direct_get_models', 'inference': 'blocked', 'credit_policy': 'unverified'}
    provider = provider_factory(vault, root)
    raw = provider.metadata(account, limits=action == 'limits')
    if snapshot(vault)['active'] != account:
        raise ValueError('registration_changed')
    return {'account': account, 'observed_at': int(time.time()),
        'data': clean_limits(raw) if action == 'limits' else clean_catalog(raw),
        'inference': 'blocked', 'credit_policy': 'unverified'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=ACTIONS)
    parser.add_argument('--account')
    args = parser.parse_args()
    if os.name != 'nt':
        print(json.dumps({'ok': False, 'error': 'windows_dpapi_required'})); return 1
    try:
        if args.action == 'codex-check':
            result = perform(None, None, args.action, args.account)
        else:
            root = Path(os.environ['LOCALAPPDATA']) / 'PolyOffice'
            result = perform(Vault(root), root, args.action, args.account)
        print(json.dumps({'ok': True, 'result': result})); return 0
    except Exception as exc:
        # Never show arbitrary provider response bodies, tokens or personal details.
        code = safe_error(exc)
        print(json.dumps({'ok': False, 'error': code})); return 1


if __name__ == '__main__':
    raise SystemExit(main())
