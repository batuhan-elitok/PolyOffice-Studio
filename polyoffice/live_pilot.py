"""Explicit human-confirmed *single synthetic turn* for SIWC diagnostics.

Not a provider-policy attestation, not an office unlock, no auto retry or project
content. The operator must verify the actual saved provider controls first.
"""
import argparse
import json
import os
import re
import time
import threading
from pathlib import Path
from .oauth import AuthError, RenewalRequired, REAUTH, credentials, request_json, RESOURCE, DIRECT
from .vault import Vault
from .codex_probe import RpcFault
from .conversations import Blocked
from .plan import SubscriptionProvider
from .live_runtime import Consent, Reply, LiveBlocked, LiveQuota, LiveRejected, LiveUncertain, LiveFailure, safe_usage, payload, send_http

PROMPT = 'Say exactly: BLUE'

AUTH_REASONS = {
    'reauthorization_required': 'Model Merkezi → Yenile ile aynı kaydı yeniden yetkilendirin.',
    'oauth_dependency_missing': 'Paket dizininde .venv Python ile requirements.txt bağımlılıklarını kurun.',
    'oauth_record_invalid': 'Etkin DPAPI kayıt yapısı eksik veya geçersiz.',
    'inactive_account': 'Etkin hesap değişti. Doğru kaydı yeniden seçin.',
    'token_expired': 'Erişim süresi doldu ve yenileme penceresi henüz açılmadı.',
    'oauth_network_unavailable': 'OpenAI kimlik veya katalog uç noktasına TLS bağlantısı kurulamadı ya da kesildi.',
    'invalid_client': 'OpenAI kayıtlı OAuth istemcisini reddetti.',
    'invalid_oauth_response': 'OpenAI metaveri yanıtının biçimi doğrulanamadı.',
    'oauth_access_rejected': 'OpenAI katalog erişimini reddetti. Aynı kaydı ve plan paylaşımını doğrulayın.',
    'oauth_vault_unavailable': 'Windows DPAPI kasası okunamadı veya kilitlenemedi.',
    'oauth_response_unverified': 'OAuth yanıtının kimlik veya yetki alanları doğrulanamadı.',
}


class PilotAuthBlocked(LiveBlocked):
    def __init__(self, reason, *, provider_code=None):
        super().__init__(reason)
        self.provider_code = provider_code


def authentication_error(error, *, catalog=False):
    code = str(error)
    if isinstance(error, RenewalRequired):
        provider_code = error.provider_code if error.provider_code in REAUTH else None
        return PilotAuthBlocked('reauthorization_required', provider_code=provider_code)
    if catalog and code in ('http_401', 'http_403'):
        return PilotAuthBlocked('oauth_access_rejected', provider_code=code)
    if code in AUTH_REASONS:
        return PilotAuthBlocked(code)
    if re.fullmatch(r'http_[1-5][0-9]{2}', code):
        return PilotAuthBlocked('oauth_response_unverified', provider_code=code)
    return PilotAuthBlocked('oauth_response_unverified')


def record_for(vault, account, credential_fn):
    try:
        r = credential_fn(vault, account)
        if not {DIRECT, 'resource.invoke'}.issubset(r['scope'].split()) or not r.get('access') or not r.get('client'):
            raise LiveBlocked('plan_scope_missing')
        return r
    except AuthError as error:
        raise authentication_error(error) from None
    except OSError:
        raise PilotAuthBlocked('oauth_vault_unavailable') from None
    except (KeyError, TypeError, ValueError):
        raise PilotAuthBlocked('oauth_record_invalid') from None


def catalog_for(record, catalog_fn):
    try:
        raw = catalog_fn(RESOURCE+'/models', bearer=record['access'])
        rows = raw['models']
        return list(dict.fromkeys(row['slug'] for row in rows if isinstance(row,dict) and row.get('visibility')=='list' and isinstance(row.get('slug'),str) and re.fullmatch(r'[\w.:-]{1,100}',row['slug'])))
    except AuthError as error:
        raise authentication_error(error, catalog=True) from None
    except (KeyError, TypeError, ValueError):
        raise LiveBlocked('model_catalog_unavailable') from None


class SinglePilot:
    def __init__(self, vault, account, record, models, *, credential_fn=credentials, catalog_fn=request_json, transport=send_http):
        self.vault, self.account = vault, account
        self.client = record['client']
        self.models = tuple(models)
        self.credential_fn, self.catalog_fn, self.transport = credential_fn, catalog_fn, transport
        self.used = False
        self._lock = threading.Lock()

    def run(self, model, consent, *, explicit=False, effort='default', minimal=False):
        with self._lock:
            return self._run_once(model, consent, explicit=explicit, effort=effort, minimal=minimal)

    def _run_once(self, model, consent, *, explicit, effort, minimal):
        if self.transport is send_http:raise LiveBlocked('live_dispatch_disabled_pending_isolation')
        if self.used or explicit is not True or model not in self.models:
            raise LiveBlocked('pilot_not_approved_or_already_used')
        consent.check(self.account, self.client)
        r = record_for(self.vault,self.account,self.credential_fn)
        consent.check(self.account,r['client'])
        if model not in catalog_for(r,self.catalog_fn):raise LiveBlocked('model_not_available')
        r2 = record_for(self.vault,self.account,self.credential_fn)
        consent.check(self.account,r2['client'])
        if r2['access'] != r['access']:raise LiveBlocked('credential_changed_reconfirm')
        # A pilot may never send a project prompt or an arbitrary tool call. Consume
        # the one-shot permit before the network side effect, including failure.
        if minimal and effort!='default':raise LiveBlocked('minimal_requires_default_effort')
        body = payload(model,effort,'',PROMPT)
        if minimal:body.pop('instructions')  # exactly the documented minimal shape
        self.used = True
        reply = self.transport(r2['access'],body)
        if not isinstance(reply,Reply) or not isinstance(reply.text,str) or not isinstance(reply.usage,dict) or not reply.response_id:
            raise LiveUncertain('pilot_response_unverified')
        return {'status':'PASS' if reply.text.strip()=='BLUE' else 'FAIL_EXPECTED_TEXT',
                'model':model,'reported_model':reply.model,'effort':effort,
                'expected_text_matched':reply.text.strip()=='BLUE',
                'usage':{k:v for k,v in reply.usage.items() if k in ('input_tokens','output_tokens','total_tokens','reasoning_tokens','cached_tokens') and type(v) is int and v>=0},
                'request_attempted':True,'credit_policy':'operator_checked_provider_settings_not_machine_verified',
                'office_unlocked':False,'diagnostics':reply.diagnostics or {}}


def failure_result(exc, attempted):
    # Transport diagnostics contain no raw provider body, prompt or credentials.
    known={'no_active_account','plan_scope_missing','model_catalog_unavailable','empty_catalog','invalid_model_selection','model_effort_unverified','invalid_cap','pilot_not_approved_or_already_used','model_not_available','credential_changed_reconfirm','pilot_response_unverified','minimal_requires_default_effort'}
    reason=(exc.reason if isinstance(exc,LiveFailure) and exc.reason else
            str(exc) if type(exc) in (LiveBlocked,LiveUncertain) and str(exc) in known else type(exc).__name__)
    status='BLOCKED' if not attempted else 'REJECTED' if isinstance(exc,LiveRejected) else 'QUOTA' if isinstance(exc,LiveQuota) else 'INCOMPLETE'
    return {'status':status,'reason':reason,'error':type(exc).__name__,
            'request_attempted':bool(attempted),'office_unlocked':False,'retry':'manual_only',
            'diagnostics':exc.diagnostics if isinstance(exc,LiveFailure) else {}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata-only', action='store_true',
                        help='Read authorized model and quota metadata. No inference.')
    parser.add_argument('--minimal-request', action='store_true',
                        help='Fixed BLUE pilot with only documented minimal fields; no effort override.')
    args = parser.parse_args()
    if not args.metadata_only:
        print(json.dumps({'status':'BLOCKED','reason':'live_dispatch_disabled_pending_isolation','request_attempted':False,'office_unlocked':False}));return 1
    if os.name!='nt':
        print('BLOCKED: Windows DPAPI hesabı gerekli.');return 1
    pilot=None
    try:
        vault=Vault(Path(os.environ['LOCALAPPDATA'])/'PolyOffice')
        try:
            with vault.locked() as state: account=state['active']
        except (OSError, ValueError, KeyError):
            raise PilotAuthBlocked('oauth_vault_unavailable') from None
        if not account:raise LiveBlocked('no_active_account')
        print('Etkin PolyOffice kaydı: …'+account[-8:])
        print('Bu tanılama yalnızca mevcut OAuth kaydını yenileyebilir ve model listesini okuyabilir.')
        if input('Metaveri/kimlik yenilemeye izin veriyor musun? EVET: ').strip()!='EVET':return 0
        record=record_for(vault,account,credentials);models=catalog_for(record,request_json)
        if not models:raise LiveBlocked('empty_catalog')
        if args.metadata_only:
            provider = SubscriptionProvider(vault, vault.root)
            data = {'status':'PASS','models':models,'request_attempted':False,'office_unlocked':False}
            for key in ('efforts', 'limits'):
                try:
                    data[key] = provider.metadata(account, limits=key == 'limits')
                except RpcFault as error:
                    data[key] = {'status':'UNAVAILABLE',
                                 'rpc_code':str(error) if re.fullmatch(r'-?\d+', str(error)) else None}
                except (Blocked, AuthError, OSError, ValueError, KeyError):
                    data[key] = {'status':'UNAVAILABLE'}
            print(json.dumps(data, ensure_ascii=False, indent=2))
            return 0
        for i,m in enumerate(models,1):print(f'{i:2d}. {m}')
        print('Kısa pilot için hesabındaki ekonomik modeli seç.')
        n=int(input('Model numarası: '))
        if not 1<=n<=len(models):raise LiveBlocked('invalid_model_selection')
        model=models[n-1];pilot=SinglePilot(vault,account,record,models)
        if args.minimal_request:
            effort='default'
        else:
            try:
                supported=SubscriptionProvider(vault,vault.root).metadata(account).get(model, ())
            except (RpcFault, Blocked, AuthError, OSError, ValueError, KeyError):
                raise LiveBlocked('model_effort_unverified') from None
            effort=next((level for level in ('none','minimal','low') if level in supported), None)
            if not effort:raise LiveBlocked('model_effort_unverified')
        print('Tarayıcıda https://chatgpt.com/settings/usage aç. Aynı hesap ve PolyOffice uygulaması için KAYDEDİLMİŞ limiti kontrol et.')
        print('Uygulama limiti 1–99, ek kredi izni kapalı ve dahil kota kullanılabilir olmalı. Belirsizse iptal et. Bu kontrolleri program otomatik okuyamaz.')
        cap=int(input('Resmî ekranda görünen kaydedilmiş yüzde: '))
        if not 1<=cap<100:raise LiveBlocked('invalid_cap')
        if input('Aynı hesapta limit kaydedildi, ek kredi kapalı ve kota kullanılabilir mi? EVET: ').strip()!='EVET':return 0
        print('Yalnızca bir gerçek istek: '+PROMPT+' / '+model+' / '+effort+'. Proje/Skill dosyası gönderilmez. Dahil kota tüketilir. Otomatik tekrar yok.')
        if input('Bu tek canlı tura izin veriyorsan TEK-TUR-ONAY: ').strip()!='TEK-TUR-ONAY':return 0
        consent=Consent(account,record['client'],cap,True,time.time()+120)
        started=time.monotonic()
        result=pilot.run(model,consent,explicit=True,effort=effort,minimal=args.minimal_request)
        result['elapsed_seconds']=round(time.monotonic()-started,3)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0 if result['status']=='PASS' else 1
    except (KeyboardInterrupt,EOFError):
        print('İptal. Otomatik tekrar yok.');return 1
    except PilotAuthBlocked as error:
        reason = str(error)
        print(json.dumps({'status':'BLOCKED','reason':reason,'detail':AUTH_REASONS[reason],
                          'provider_code':error.provider_code,'request_attempted':False,
                          'office_unlocked':False,'retry':'manual_only'},ensure_ascii=False))
        return 1
    except Exception as exc:
        # Never emit provider error bodies, credentials, raw replies or user input.
        result=failure_result(exc,bool(pilot and pilot.used))
        if 'started' in locals():result['elapsed_seconds']=round(time.monotonic()-started,3)
        print(json.dumps(result,ensure_ascii=False))
        return 1


if __name__=='__main__':raise SystemExit(main())
