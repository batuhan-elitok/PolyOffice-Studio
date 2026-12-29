"""Bounded real text inference via documented SIWC Responses HTTP/SSE.
No API key, paid fallback, tool execution or implicit consent. Not the demo engine.
"""
import json
import http.client
import math
import re
import time
from dataclasses import dataclass
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError, URLError
from .oauth import RESOURCE, DIRECT, NoRedirect, credentials, request_json, AuthError
from .spending import PublishedPolicy, require_policy
from .data_guard import reject_credentials

LIMIT_ERRORS = {'subscription_sharing_usage_limit_exceeded', 'subscription_sharing_usage_unavailable', 'rate_limit_exceeded'}
MAX_EVENT = 1_000_000
MAX_TEXT = 100_000
MAX_INPUT = 32_000

class LiveFailure(Exception):
    """Only locally generated, bounded diagnostic metadata. No raw provider text."""
    def __init__(self, message, *, reason=None, **diagnostics):
        super().__init__(message)
        self.reason = reason
        self.diagnostics = {k:v for k,v in diagnostics.items() if v is not None}

class LiveBlocked(LiveFailure): pass
class LiveUncertain(LiveFailure): pass
class LiveQuota(LiveFailure): pass
class LiveQuotaUncertain(LiveUncertain): pass
class LiveRejected(LiveFailure): pass

# Unknown fields deliberately remain unknown, not arbitrary provider strings.
KNOWN_CODES = LIMIT_ERRORS | {
    'subscription_sharing_user_not_eligible', 'subscription_sharing_unsupported_capability',
    'subscription_sharing_route_not_supported', 'subscription_sharing_invalid_user',
    'chatpass_v2_scope_not_authorized', 'chatpass_v2_invalid_authorization_context',
    'subscription_sharing_user_unavailable', 'invalid_request_error', 'invalid_value',
    'unsupported_value', 'unsupported_parameter', 'invalid_parameter', 'model_not_found',
    'invalid_api_key', 'invalid_token', 'insufficient_quota', 'server_error',
    'internal_error', 'server_overloaded', 'server_is_overloaded', 'authentication_error',
    'rate_limit_error', 'invalid_grant', 'permission_denied', 'context_length_exceeded',
}
KNOWN_PARAMS = {'model','input','instructions','store','stream','reasoning','reasoning.effort',
                'max_output_tokens','service_tier','tools','temperature','prompt','background'}


def error_fields(error):
    if not isinstance(error, dict): return {}
    code=error.get('code'); param=error.get('param')
    result={}
    if code is not None: result['provider_code']=code if isinstance(code,str) and code in KNOWN_CODES else 'unknown_code'
    if param is not None: result['provider_param']=param if isinstance(param,str) and param in KNOWN_PARAMS else 'unknown_param'
    return result


def http_fields(headers, status):
    headers=headers or {}
    rid=headers.get('x-request-id') or headers.get('X-Request-Id')
    ctype=headers.get('Content-Type','')
    result={}
    if type(status) is int and 100<=status<=599: result['http_status']=status
    if isinstance(rid,str) and re.fullmatch(r'req_[A-Za-z0-9]{8,100}',rid): result['request_id']=rid
    if isinstance(ctype,str):
        media=ctype.split(';',1)[0].strip().lower()
        result['content_type']=media if media in {'text/event-stream','application/json','application/problem+json','text/html','text/plain'} else 'other' if media else 'missing'
    return result


def http_error_shape(raw):
    try: data=json.loads(raw)
    except (ValueError, UnicodeError): return {'body_shape':'non_json'}
    if not isinstance(data,dict):return {'body_shape':'json_non_object'}
    if isinstance(data.get('error'),dict):return {'body_shape':'error_object',**error_fields(data['error'])}
    if 'detail' in data:return {'body_shape':'detail'}
    return {'body_shape':'json_other'}

@dataclass(frozen=True)
class Consent:
    account: str
    client: str
    cap: int
    credits_off: bool
    expires: float
    def check(self, account, client):
        if (self.account != account or self.client != client or type(self.cap) is not int or
                not 1 <= self.cap < 100 or self.credits_off is not True or
                type(self.expires) not in (int,float) or not math.isfinite(self.expires) or time.time() >= self.expires):
            raise LiveBlocked('Hesap/kredi onayı yok veya süresi doldu.')

@dataclass(frozen=True)
class Reply:
    text: str
    usage: dict
    response_id: str
    model: str | None = None
    diagnostics: dict | None = None


def valid_cached_input(usage):
    inp=usage.get('input_tokens');cached=usage.get('cached_tokens')
    return type(inp) is int and type(cached) is int and 0<=cached<=inp


def safe_usage(raw):
    if not isinstance(raw, dict): return {}
    fields = {'input_tokens':raw.get('input_tokens'), 'output_tokens':raw.get('output_tokens'),
              'total_tokens':raw.get('total_tokens')}
    for name, group, key in [('cached_tokens','input_tokens_details','cached_tokens'),
                              ('reasoning_tokens','output_tokens_details','reasoning_tokens')]:
        obj=raw.get(group)
        fields[name]=obj.get(key) if isinstance(obj,dict) else None
    result={k:v for k,v in fields.items() if type(v) is int and v>=0}
    if not valid_cached_input(result):result.pop('cached_tokens',None)
    return result


def sse_events(stream):
    data=[]; size=0; deadline=time.monotonic()+240; lines=0
    while True:
        lines+=1
        if lines>100_000 or time.monotonic()>deadline:raise LiveUncertain('Akış yerel zaman/olay sınırını aştı.', reason='stream_limit')
        line=stream.readline(MAX_EVENT+1)
        if not line: break
        if len(line)>MAX_EVENT: raise LiveUncertain('SSE satırı çok büyük.', reason='sse_line_limit')
        line=line.rstrip(b'\r\n')
        if not line:
            if data:
                try: event=json.loads(b'\n'.join(data))
                except (ValueError,UnicodeError): raise LiveUncertain('SSE verisi geçersiz.', reason='sse_invalid_json') from None
                if not isinstance(event,dict): raise LiveUncertain('SSE olay türü geçersiz.', reason='sse_invalid_event')
                yield event
            data=[];size=0
        elif line.startswith(b'data:'):
            item=line[5:].lstrip(b' ');size+=len(item)
            if size>MAX_EVENT: raise LiveUncertain('SSE olayı çok büyük.', reason='sse_event_limit')
            data.append(item)
    if data: raise LiveUncertain('Akış sonlandırılmadan kesildi.', reason='sse_truncated_event')


def response_text(response):
    output=response.get('output')
    if not isinstance(output,list): return ''
    parts=[]
    for item in output:
        if isinstance(item,dict) and item.get('type')=='message' and item.get('role')=='assistant':
            content=item.get('content')
            if not isinstance(content,list):raise LiveUncertain('Yanıt içerik biçimi geçersiz.', reason='invalid_output_content')
            for c in content:
                if isinstance(c,dict) and c.get('type')=='output_text' and isinstance(c.get('text'),str): parts.append(c['text'])
    return '\n'.join(parts)


def collect(stream, model):
    pieces=[];count=0; rid=None
    for event in sse_events(stream):
        kind=event.get('type'); response=event.get('response') or {}
        if not isinstance(response,dict): raise LiveUncertain('Geçersiz yanıt kaydı.', reason='invalid_response_object')
        event_id=response.get('id')
        if event_id:
            if rid and rid!=event_id: raise LiveUncertain('Yanıt kimliği değişti.', reason='response_id_mismatch')
            rid=event_id
        if kind=='response.output_text.delta':
            delta=event.get('delta')
            if not isinstance(delta,str): raise LiveUncertain('Geçersiz metin olayı.', reason='invalid_text_delta')
            count+=len(delta)
            if count>MAX_TEXT: raise LiveUncertain('Yerel yanıt sınırı aşıldı.', reason='output_limit')
            pieces.append(delta)
        elif kind=='response.completed':
            if response.get('status')!='completed' or not isinstance(rid,str) or not rid:
                raise LiveUncertain('Tamamlanma kanıtı eksik.', reason='completion_evidence_missing', terminal_event='response.completed')
            actual=response.get('model')
            # A dated provider snapshot of the requested model is allowed, not a different family.
            if actual!=model and not (isinstance(actual,str) and re.fullmatch(re.escape(model)+r'-\d{4}-\d{2}-\d{2}',actual)):
                raise LiveUncertain('Yanıt modeli doğrulanamadı.', reason='response_model_mismatch', terminal_event='response.completed', model_present=isinstance(actual,str))
            text=response_text(response) or ''.join(pieces)
            if not text.strip() or len(text)>MAX_TEXT: raise LiveUncertain('Tamamlanan metin geçersiz.', reason='completed_text_missing_or_too_large', terminal_event='response.completed')
            return Reply(text,safe_usage(response.get('usage')),rid,actual)
        elif kind in ('response.failed','response.incomplete','error'):
            # Stream was already admitted. Even quota errors may have consumed resources.
            # Do not silently replay any partially admitted request.
            error=response.get('error') or event.get('error') or event
            code=error.get('code') if isinstance(error,dict) else None
            if isinstance(code,str) and code in LIMIT_ERRORS: raise LiveQuotaUncertain('Akış kota nedeniyle kesildi; otomatik tekrar yok.', reason='stream_quota', terminal_event=kind, **error_fields(error))
            raise LiveUncertain('Akış tamamlanmadı; otomatik tekrar yok.', reason='stream_terminal_failure', terminal_event=kind, **error_fields(error))
    raise LiveUncertain('response.completed alınmadı.', reason='missing_completed_event')


def payload(model, effort, instruction, prompt):
    if not re.fullmatch(r'[\w.:-]{1,100}',model) or effort not in ('default','none','minimal','low','medium','high','xhigh','max','ultra'):
        raise LiveBlocked('Model/efor geçersiz.')
    if len((instruction+prompt).encode('utf-8'))>MAX_INPUT: raise LiveBlocked('Bağlam bütçesi aşıldı.')
    try:reject_credentials(instruction+'\n'+prompt)
    except ValueError as exc:raise LiveBlocked(str(exc)) from None
    result={'model':model,'store':False,'stream':True,'instructions':instruction,
            'input':[{'role':'user','content':prompt}]}
    if effort!='default': result['reasoning']={'effort':effort}
    return result


def send_http(token, body):
    req=Request(RESOURCE+'/responses',json.dumps(body,ensure_ascii=False).encode('utf-8'),
                {'Authorization':'Bearer '+token,'Content-Type':'application/json','Accept':'text/event-stream'},method='POST')
    # Fixed HTTPS destination, default certificate validation, no proxy or redirect.
    metadata={}
    try:
        with build_opener(ProxyHandler({}),NoRedirect()).open(req,timeout=120) as stream:
            metadata=http_fields(stream.headers,getattr(stream,'status',None))
            if metadata.get('content_type')!='text/event-stream':
                raise LiveUncertain('Beklenen SSE yanıtı alınmadı.', reason='unexpected_content_type')
            reply=collect(stream,body['model'])
            return Reply(reply.text,reply.usage,reply.response_id,reply.model,metadata)
    except HTTPError as exc:
        with exc:
            metadata=http_fields(exc.headers,exc.code)
            try: metadata.update(http_error_shape(exc.read(8192)))
            except (OSError,http.client.HTTPException): metadata['body_shape']='unreadable'
        code=metadata.get('provider_code')
        if exc.code==429 and code in LIMIT_ERRORS: raise LiveQuota('Sağlayıcı kota/erişim sınırı; yenilenme zamanı bilinmiyor.', reason='http_quota', **metadata) from None
        if exc.code in (400,401,403,404,422): raise LiveRejected('Sağlayıcı isteği reddetti (HTTP '+str(exc.code)+').', reason='http_rejected', **metadata) from None
        raise LiveUncertain('HTTP '+str(exc.code)+'; otomatik tekrar yok.', reason='http_uncertain', **metadata) from None
    except LiveFailure as exc:
        exc.diagnostics.update(metadata)
        raise
    except (URLError,OSError,TimeoutError,http.client.HTTPException) as exc:
        cause=exc.reason if isinstance(exc,URLError) else exc
        reason='transport_timeout' if isinstance(cause,TimeoutError) else 'transport_interrupted' if isinstance(cause,http.client.HTTPException) else 'transport_unavailable'
        raise LiveUncertain('Bağlantı kesildi; otomatik tekrar yok.', reason=reason, **metadata) from None


class PlanRuntime:
    """OAuth credentials only. Caller must explicitly attest official spending controls.
    Manual attestation is NOT a provider verification; policy gate remains separate.
    """
    def __init__(self,vault,*,credential_fn=credentials,catalog_fn=request_json,transport=send_http,policies=None):
        self.vault=vault; self.credential_fn=credential_fn;self.catalog_fn=catalog_fn;self.transport=transport
        self.policies=PublishedPolicy() if policies is None else policies
    def _record(self, account, consent):
        # Match the CLI release gate: a real transport cannot be enabled by
        # passing a local policy object. Injected fixture transports remain testable.
        if self.transport is send_http:
            raise LiveBlocked('Canlı SIWC gönderimi kapalı; bağlı harcama kanıtı doğrulanmadı.', reason='siwc_dispatch_disabled')
        try: record=self.credential_fn(self.vault,account)
        except (AuthError,KeyError,RuntimeError,OSError): raise LiveBlocked('Etkin OAuth hesabı kullanılamıyor.') from None
        consent.check(account,record.get('client'))
        if not {DIRECT,'resource.invoke'}.issubset(record.get('scope','').split()) or not record.get('access'):
            raise LiveBlocked('ChatGPT plan paylaşımı izni eksik.')
        try:
            require_policy(self.policies,account,record['client'],capacity=True)
        except PermissionError as exc:
            raise LiveBlocked(str(exc)) from None
        return record
    def _catalog(self,record):
        try: raw=self.catalog_fn(RESOURCE+'/models',bearer=record['access'])
        except (AuthError,OSError,ValueError): raise LiveBlocked('Model kataloğu okunamadı.') from None
        if not isinstance(raw,dict) or not isinstance(raw.get('models'),list):raise LiveBlocked('Model kataloğu biçimi geçersiz.')
        allowed={x['slug'] for x in raw['models'] if isinstance(x,dict) and isinstance(x.get('slug'),str) and x.get('visibility')=='list'}
        return allowed
    def verify(self,account,consent,models):
        if not set(models)<=self._catalog(self._record(account,consent)): raise LiveBlocked('Seçilen model bu hesap kataloğunda yok.')
    def run(self,account,consent,model,effort,instruction,prompt):
        body=payload(model,effort,instruction,prompt)
        record=self._record(account,consent)
        if model not in self._catalog(record):raise LiveBlocked('Seçilen model artık katalogda yok.')
        current=self._record(account,consent) # last dispatch boundary
        if current['access']!=record['access']:raise LiveBlocked('Kimlik bilgisi değişti; yeniden doğrula.')
        return self.transport(current['access'],body)
