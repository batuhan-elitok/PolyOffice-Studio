"""Codex CLI subscription pilot. No direct OAuth, API fallback or automatic replay.
Manual no-credit confirmation is not provider evidence. Native tools disabled;
read-only is not a filesystem privacy guarantee. Separate Codex and SIWC quotas.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from threading import Event, Thread
from uuid import UUID
from .codex_probe import child_environment, server, limit_fields, PROBE_ERRORS, RpcFault
from .live_runtime import Reply, LiveBlocked, LiveUncertain, LiveQuota, LiveQuotaUncertain, payload, valid_cached_input
from .data_guard import reject_credentials
from .quota_wait import provider_policy, wait_eligible, can_dispatch, reset_hint, MAX_AUTO_SECONDS

CONFIG = ('forced_login_method="chatgpt"', 'model_provider="openai"',
          'approval_policy="never"', 'sandbox_mode="read-only"', 'web_search="disabled"',
          'features.apps=false', 'features.plugins=false', 'features.hooks=false',
          'features.multi_agent=false', 'features.goals=false', 'features.shell_tool=false',
          'features.view_image=false', 'features.memories=false', 'features.fast_mode=false',
          'features.skill_mcp_dependency_install=false', 'analytics.enabled=false',
          'mcp_servers={}', 'notify=[]')
MAX_OUTPUT=4_000_000
MAX_CALLS=6
LIVE_DISPATCH_BLOCK = "Canlı gönderim kapalı: hesap bağlama ve işletim sistemi dosya izolasyonu doğrulanmadı (v0.9.9.7)."


def require_dispatch():
    # Release-wide fail-closed policy, not a user toggle.
    raise LiveBlocked(LIVE_DISPATCH_BLOCK)


def process_diagnostic(raw):
    # Categorize locally; never persist raw stderr, which can contain paths or credentials.
    text=raw[:65536].decode('utf-8','replace').lower()
    for label,needles in [('cli_argument_error',('unexpected argument','unrecognized option','invalid value','usage: codex')),('cli_configuration_error',('failed to load configuration','error loading config','unknown feature','unknown field')),('cli_auth_error',('not logged in','authentication failed','unauthorized','login required')),('cli_quota_or_rate_error',('usage limit','rate limit','quota exceeded')),('cli_sandbox_error',('sandbox setup','sandbox initialization','sandbox policy')),('cli_network_error',('connection refused','connection reset','timed out','network error'))]:
        if any(n in text for n in needles):return label
    return 'cli_other_or_unreported'


def windows_native(roots, architecture):
    """Resolve known npm layouts without launching a shell or scanning the disk.

    roots are npm prefixes containing node_modules. The official launcher now
    uses vendor/<target>/bin/codex.exe; older releases used codex/codex.exe.
    Prefer the platform package matching the host, then its legacy layout.
    """
    arch = architecture.lower()
    if arch in ('arm64', 'aarch64'):
        target, platform_package = 'aarch64-pc-windows-msvc', 'codex-win32-arm64'
    elif arch in ('amd64', 'x86_64', 'x64'):
        target, platform_package = 'x86_64-pc-windows-msvc', 'codex-win32-x64'
    else:
        return None
    for root in roots:
        scope = root / 'node_modules' / '@openai'
        package = scope / 'codex'
        for vendor in (package / 'node_modules' / '@openai' / platform_package / 'vendor',
                       scope / platform_package / 'vendor', package / 'vendor'):
            for relative in (('bin', 'codex.exe'), ('codex', 'codex.exe'), ('codex.exe',)):
                candidate = vendor.joinpath(target, *relative)
                if candidate.is_file():
                    return str(candidate.resolve())
    return None


def executable():
    # Never run a .cmd shim through a shell with user input.
    direct=shutil.which('codex.exe' if os.name=='nt' else 'codex')
    if direct and (os.name!='nt' or Path(direct).suffix.lower()=='.exe'):
        return str(Path(direct).resolve())
    if os.name=='nt':
        shim=shutil.which('codex.cmd') or shutil.which('codex.ps1')
        roots=[Path(shim).parent] if shim else []
        if os.environ.get('APPDATA'):roots.append(Path(os.environ['APPDATA'])/'npm')
        if os.environ.get('NPM_CONFIG_PREFIX'):roots.append(Path(os.environ['NPM_CONFIG_PREFIX']))
        import platform
        architecture=os.environ.get('PROCESSOR_ARCHITEW6432') or os.environ.get('PROCESSOR_ARCHITECTURE') or platform.machine()
        found=windows_native(roots,architecture)
        if found:return found
    raise LiveBlocked('Codex native CLI bulunamadi. Yeni PowerShell acip codex --version ve npm root -g ciktilarini kontrol et.')


def fingerprint(account):
    if not isinstance(account,dict) or account.get('type')!='chatgpt':raise LiveBlocked('ChatGPT CLI hesabıyla giriş gerekli.')
    ident=account.get('email')
    if not isinstance(ident,str) or not ident.strip():raise LiveBlocked('CLI hesap kimliği doğrulanamadı.')
    # Local pseudonymous identity, not an authentication secret or immutable account ID.
    return 'cli:'+hashlib.sha256(ident.strip().lower().encode()).hexdigest()


def metadata_error(exc):
    if isinstance(exc, RpcFault) and re.fullmatch(r'-?\d{1,12}', str(exc)):
        return 'rpc_' + str(exc)
    return type(exc).__name__


def metadata(exe, *, diagnostic=None, codex_home=None, include_email=False):
    # Optional diagnostics are local stage labels only, never credentials or RPC bodies.
    def mark(stage, value):
        if diagnostic is not None:
            diagnostic[stage] = value
    stage = 'initialize'
    try:
        with tempfile.TemporaryDirectory(prefix='polyoffice-meta-') as cwd:
            with server(exe,cwd,None,codex_home=codex_home) as client:
                mark('initialize', 'ok');stage='account'
                raw_acc=client.call('account/read',{'refreshToken':False})['account']
                account=fingerprint(raw_acc);mark(stage,'ok')
                active_email=str(raw_acc.get('email') or '').strip() if isinstance(raw_acc,dict) else ''
                try:
                    raw_limits=client.call('account/rateLimits/read',{})
                    limits=limit_fields(raw_limits);policy=provider_policy(raw_limits);mark('quota','ok')
                except PROBE_ERRORS as exc:limits={};policy={};mark('quota',metadata_error(exc))
                try: rows=client.call('model/list',{'limit':100})['data'];mark('catalog','ok')
                except PROBE_ERRORS as exc:rows=[];mark('catalog',metadata_error(exc))
                stage='catalog_parse'
                catalog={}
                for row in rows:
                    mid=row.get('model') or row.get('id')
                    if isinstance(mid,str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',mid):
                        catalog[mid]=[x['reasoningEffort'] for x in row.get('supportedReasoningEfforts',[]) if isinstance(x,dict) and isinstance(x.get('reasoningEffort'),str)]
                stage='account_recheck'
                if fingerprint(client.call('account/read',{'refreshToken':False})['account'])!=account:raise LiveBlocked('CLI hesabı metaveri sırasında değişti.')
                mark(stage,'ok')
                out={'account':account,'limits':limits,'catalog':catalog,'quota_policy':policy}
                if include_email and active_email:
                    out['email']=active_email
                return out
    except LiveBlocked:
        mark(stage,'blocked');raise
    except PROBE_ERRORS as exc:
        mark(stage,metadata_error(exc));raise LiveBlocked('CLI hesap metaverisi okunamadı. codex login status ve App Server kontrol et.') from None


def exhausted(limits):
    return any(type(w.get('usedPercent')) in (int,float) and w['usedPercent']>=100 for w in limits.values() if isinstance(w,dict))


@dataclass
class CliConsent:
    account:str
    expires:float
    calls:int
    zero_credits:bool
    auto_wait:bool=False
    quota_account_tag:str|None=None
    def check(self, account):
        if (self.account!=account or not account.startswith('cli:') or self.zero_credits is not True or
            type(self.calls) is not int or not 0<self.calls<=MAX_CALLS or type(self.expires) not in (int,float) or not math.isfinite(self.expires) or not time.time()<self.expires or type(self.auto_wait) is not bool or
            not isinstance(self.quota_account_tag,str) or not re.fullmatch(r'[0-9a-f]{64}',self.quota_account_tag) or
            self.expires-time.time()>(MAX_AUTO_SECONDS if self.auto_wait else 900)+1):
            raise LiveBlocked('CLI onayı yok, süresi doldu veya çağrı bütçesi bitti.')


def arguments(exe, model, effort, session=None):
    if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}',model) or effort not in ('default','none','minimal','low','medium','high','xhigh','max','ultra','persistent'):
        raise LiveBlocked('CLI model/efor geçersiz.')
    args=[exe,'exec','--json','--sandbox','read-only','--skip-git-repo-check','--ignore-user-config','--strict-config']
    for entry in CONFIG:args+=['-c',entry]
    if model!='default':args+=['--model',model]
    if effort!='default':args+=['-c','model_reasoning_effort='+json.dumps(effort)]
    if session:
        try: sid=str(UUID(session))
        except (ValueError,TypeError,AttributeError):raise LiveBlocked('CLI oturumu geçersiz.') from None
        args+=['resume',sid]
    return args+['-']


def parse_events(raw, returncode, session=None):
    if len(raw)>MAX_OUTPUT:raise LiveUncertain('CLI çıktı sınırı aşıldı.')
    thread=None;started=False;done=False;answer=None;usage={};failure=False;tool=False
    try:
        for line in raw.splitlines():
            if not line.strip():continue
            e=json.loads(line);kind=e['type']
            if not isinstance(e,dict):raise ValueError()
            if done:raise ValueError()
            if kind=='thread.started':
                if thread or started:raise ValueError()
                thread=str(UUID(e['thread_id']))
                if session and thread!=session:raise ValueError()
            elif kind=='turn.started':
                if not thread or started:raise ValueError()
                started=True
            elif kind in ('item.started','item.updated','item.completed'):
                if not started:raise ValueError()
                item=e['item'];itype=item['type']
                if itype not in ('agent_message','reasoning','todo_list','plan'):tool=True
                if kind=='item.completed' and itype=='agent_message':answer=item['text']
            elif kind=='turn.completed':
                if not started or failure:raise ValueError()
                done=True;u=e.get('usage',{})
                if not isinstance(u,dict):raise ValueError()
                for src,dst in [('input_tokens','input_tokens'),('output_tokens','output_tokens'),('cached_input_tokens','cached_tokens'),('reasoning_output_tokens','reasoning_tokens'),('cache_write_input_tokens','cache_write_input_tokens')]:
                    n=u.get(src)
                    if type(n) is int and n>=0:usage[dst]=n
                if not valid_cached_input(usage):usage.pop('cached_tokens',None)
                if 'input_tokens' in usage and 'output_tokens' in usage:usage['total_tokens']=usage['input_tokens']+usage['output_tokens']
            elif kind in ('error','turn.failed'):failure=True
            else:raise ValueError()
    except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError):raise LiveUncertain('CLI JSON olay dizisi doğrulanamadı; tekrar yok.') from None
    if returncode or failure or tool or not done or not isinstance(answer,str) or not answer.strip() or len(answer)>100000:
        # An error might be a post-dispatch quota/error. Do not guess or replay.
        raise LiveUncertain('CLI tamamlanma/araç kanıtı eksik; işlem belirsiz, otomatik tekrar yok.')
    try:reject_credentials(answer)
    except ValueError:raise LiveUncertain('Yanıtta olası kimlik bilgisi; kayıt reddedildi.') from None
    return Reply(answer,usage,thread,None,{'engine':'codex_cli','actual_model':'unreported'})


def console_progress(event):
    # Only locally generated event labels, counts and timing; never raw model output.
    print(json.dumps(event,ensure_ascii=False),flush=True)


def execute(args,prompt,*,progress=None,timeout=180,heartbeat=5):
    started=time.monotonic()
    def notify(event):
        if progress is not None:
            try:progress(event)
            except OSError:pass # A closed console must not cause a second request.
    try:
        with tempfile.TemporaryDirectory(prefix='polyoffice-cli-') as cwd:
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                stopped=Event()
                def stats():
                    return {'elapsed_s':round(time.monotonic()-started,1),
                            'stdout_bytes':os.fstat(out.fileno()).st_size,
                            'stderr_bytes':os.fstat(err.fileno()).st_size}
                def watch():
                    while not stopped.wait(heartbeat):notify({'phase':'cli_waiting',**stats(),'timeout_s':timeout})
                worker=Thread(target=watch,daemon=True) if progress is not None else None
                notify({'phase':'cli_process_start','timeout_s':timeout})
                if worker:worker.start()
                try:
                    _win_kw = {}
                    if os.name == 'nt':
                        _si = subprocess.STARTUPINFO()
                        _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                        _si.wShowWindow = 0
                        _win_kw = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000), 'startupinfo': _si}
                    proc=subprocess.run([args[0],args[1],'-C',cwd,*args[2:]],input=prompt.encode('utf-8'),stdout=out,stderr=err,cwd=cwd,
                        env=child_environment(None),timeout=timeout,check=False,**_win_kw)
                except (KeyboardInterrupt,subprocess.TimeoutExpired) as exc:
                    reason='user_interrupted' if isinstance(exc,KeyboardInterrupt) else 'cli_timeout'
                    raise LiveUncertain('CLI turu kesildi veya zaman asimina ugradi; tamamlanma bilinmiyor, otomatik tekrar yok.',reason=reason,cli_diagnostic=reason,**stats()) from None
                finally:
                    stopped.set()
                    if worker:worker.join()
                notify({'phase':'cli_process_exit','exit_code':proc.returncode,**stats()})
                out.seek(0);err.seek(0);return out.read(MAX_OUTPUT+1),proc.returncode,process_diagnostic(err.read(65536))
    except OSError:raise LiveUncertain('CLI surec hatasi; otomatik tekrar yok.',reason='cli_process_error') from None


class CliRuntime:
    def __init__(self,exe=None,*,metadata_fn=metadata,execute_fn=execute,progress=None):
        self.exe=exe or executable();self.meta=metadata_fn;self.execute=execute_fn;self.session=None;self.progress=progress
    def notify(self,event):
        if self.progress is not None:
            try:self.progress(event)
            except OSError:pass
    def verify(self,account,consent,models):
        if self.execute is execute:require_dispatch()
        consent.check(account)
        data=self.meta(self.exe)
        if data['account']!=account:raise LiveBlocked('CLI hesabı değişti; eski görev bu hesapta yürütülmez.')
        policy=data.get('quota_policy') or {}
        if policy.get('credit_conflict') is True or policy.get('spend_control_blocked') is True:raise LiveBlocked('CLI kredi/harcama durumu onayla çelişiyor; yeni çağrı yok.')
        if policy.get('account_tag')!=consent.quota_account_tag:raise LiveBlocked('Sağlayıcı hesap kimliği eksik veya değişti; yeni çağrı yok.')
        if exhausted(data['limits']) or policy.get('ordinary') is False:
            raise LiveQuota('CLI kota veya kullanım izni kapalı; yenilenme kontrolü gerekli.',reason='cli_preflight',auto_eligible=wait_eligible(data),reset_at=reset_hint(data['limits']),account_tag=policy.get('account_tag'))
        if not can_dispatch(data):raise LiveBlocked('Sağlayıcı dahil kullanım ve sıfır kredi kanıtı eksik; manuel ve otomatik gönderim kapalı.')
        catalog=data['catalog']
        if any(m!='default' and m not in catalog for m in models):raise LiveBlocked('CLI model kataloğunda seçili model doğrulanamadı.')
        return data
    def set_session(self,session):self.session=session
    def run(self,account,consent,model,effort,instruction,prompt):
        session=self.session;self.session=None
        payload(model,effort,instruction,prompt)
        self.notify({'phase':'checking_account','remaining_calls':consent.calls})
        data=self.verify(account,consent,{model})
        if model!='default' and effort!='default' and effort not in data['catalog'][model]:raise LiveBlocked('CLI eforu katalogda doğrulanamadı.')
        consent.check(account)
        args=arguments(self.exe,model,effort,session)
        # Never send project paths/credentials through command line; stdin only.
        combined='Do not use native tools, commands, connectors, subagents or files. Return only the requested text/JSON.\n'+instruction+'\n--- TASK DATA ---\n'+prompt
        reject_credentials(combined)
        consent.calls-=1
        self.notify({'phase':'dispatch','remaining_calls':consent.calls,'resume':bool(session),'requested_model':model,'effort':effort})
        try:
            result=self.execute(args,combined,progress=self.progress) if self.progress is not None and self.execute is execute else self.execute(args,combined)
        except KeyboardInterrupt:
            raise LiveUncertain('CLI turu kullanici tarafindan kesildi; otomatik tekrar yok.',reason='user_interrupted',cli_diagnostic='user_interrupted') from None
        raw,code=result[:2]
        try:
            reply=parse_events(raw,code,session)
            try:
                after=self.meta(self.exe)
                if after.get('account')!=account or (after.get('quota_policy') or {}).get('account_tag')!=consent.quota_account_tag:
                    raise LiveBlocked('Hesap değişti veya doğrulanamadı.')
            except Exception:
                raise LiveUncertain('CLI turu sonrasında hesap kimliği doğrulanamadı; yanıt kullanılmadı, otomatik tekrar yok.',reason='postflight_identity_unverified') from None
            self.notify({'phase':'turn_verified','usage':reply.usage})
            return reply
        except LiveUncertain as exc:
            exc.diagnostics['cli_exit_code']=code
            exc.diagnostics['cli_diagnostic']=result[2] if len(result)==3 else 'unreported'
            if exc.diagnostics['cli_diagnostic']=='cli_quota_or_rate_error':
                raise LiveQuotaUncertain('CLI gönderim sonrası kota hatası; tamamlanma bilinmiyor, otomatik tekrar yok.',**exc.diagnostics) from None
            raise
