"""Offline source-release preview. Never executes candidate code or installs a release.

Inputs are operator-selected trusted source ZIP and Stage changes-only ZIP. Hashes
provide integrity, not signature/authenticity or independent QA evidence.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import zipfile
import zlib
from .workspace import components, _check_ancestors
from .fs_atomic import publish_no_overwrite
from .agent_tools import safe_path, check_text, unique_pairs, MAX_FILES

MAX_ARCHIVE = 16 * 1024 * 1024
MAX_TOTAL = 32 * 1024 * 1024
MAX_MEMBER = 2 * 1024 * 1024
MAX_ENTRIES = 2048
REVIEW = 'SELFDEV_REVIEW.json'
# These modules form the current execution, authorization and data integrity boundary.
# This is a preview-layer restriction, not a runtime sandbox or proof of safe code.
TRUST_ROOT = frozenset({
    '__init__.py', '__main__.py', 'account.py', 'agent_runtime.py', 'agent_tools.py', 'backup_bundle.py',
    'brain_mcp_server.py', 'cli_pilot.py', 'cli_runtime.py', 'cli_team_pilot.py', 'codex_probe.py',
    'conversations.py', 'data_guard.py', 'demo.py', 'dispatch_context.py',
    'functional_check.py', 'fs_atomic.py', 'limits.py', 'live_bridge.py', 'live_lock.py',
    'live_management.py', 'live_office.py', 'live_panel.py', 'live_pilot.py', 'live_runtime.py',
    'manager.py', 'missions.py', 'oauth.py', 'plan.py', 'provider.py',
    'quota_wait.py', 'selfdev.py', 'skill_lab.py', 'spending.py', 'store.py',
    'turn_evidence.py', 'vault.py', 'windows_isolation.py', 'workspace.py',
    'bound_transport.py', 'secure_transport.py', 'secure_runtime.py', 'release_bundle.py',
    'isolated_test.py', 'selfdev_sandbox.py',
    'appearance.py', 'attachments.py', 'auto_planner.py', 'blueprint.py', 'budget_guard.py', 'chat.py', 'desktop.py', 'desktop_launcher.py', 'mcp_client.py', 'mission_panel.py',
    'mock.py', 'memory_store.py', 'model_policy.py', 'multimodel_panel.py', 'orchestrator.py', 'pc_fs_tool.py', 'profile_backup.py', 'provider_adapter.py', 'ollama_protocol.py', 'migrations.py', 'maintenance_ui.py', 'provider_center.py', 'provider_panel.py', 'remote_access.py', 'safe_cmd_tool.py', 'second_brain.py', 'skill_panel.py', 'studio_realtime.py',
    'tabs.py', 'team.py', 'team_handoff.py', 'test_plan.py', 'test_execution.py', 'ui_refresh.py', 'ui_widgets.py',
    'vault_v2.py', 'web_fetch_tool.py', 'web_server.py', 'worker.py',
    'analytics_engine.py', 'brain_embeddings.py', 'browser_tool.py', 'capability_resolver.py', 'connectors.py', 'draft_codec.py', 'folder_tree.py', 'google_oauth_helper.py', 'http_handler.py', 'image_gen_tool.py', 'local_model_hub.py', 'media_tool.py', 'next_prompt_predictor.py', 'plugin_loader.py', 'scheduler.py', 'shared_commands.py', 'studio_brain_ops.py', 'studio_control_tool.py', 'studio_git_ops.py', 'studio_observer_ops.py', 'team_skill_router.py', 'updater.py', 'video_gen_tool.py', 'voice_transcriber.py', 'windows_tray.py',
})
TOP_FILES = {'AGENTS.md','README.md','POLYOFFICE_MASTER_SPEC.md','START_CODEX.md',
             'KULLANICI_TESTI.md','requirements.txt','TEST.bat','BASLAT.bat',
             'BASLAT_TEST.bat','CANLI_PILOT.bat','CLI_KONTROL.bat','CLI_PILOT.bat',
             'CLI_TEAM_PILOT.bat','SELFDEV.bat','BAKIM.bat'}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def input_bytes(path):
    p = Path(path).absolute()
    _check_ancestors(p)
    info = p.lstat()
    if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400 or info.st_size > MAX_ARCHIVE:
        raise ValueError('Girdi normal, boyutu sınırlı bir ZIP olmalı.')
    with p.open('rb') as f:
        raw = f.read(MAX_ARCHIVE + 1)
    if len(raw) > MAX_ARCHIVE:
        raise ValueError('ZIP boyutu sınırı aşıldı.')
    return raw


def members(raw):
    """Read only; never extract. Reject links, ambiguous names and oversize files."""
    if not isinstance(raw, bytes) or len(raw) > MAX_ARCHIVE:
        raise ValueError('ZIP boyutu sınırı aşıldı.')
    files, names, dirs = {}, {}, set()
    total = 0
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ValueError('ZIP üye sınırı aşıldı.')
        for info in infos:
            name = info.filename.rstrip('/') if info.is_dir() else info.filename
            parts = components(name)
            if info.orig_filename != info.filename or any(p.startswith('.') for p in parts):
                raise ValueError('Gizli veya geçersiz ZIP üyesi.')
            mode = stat.S_IFMT(info.external_attr >> 16)
            if mode not in (0, stat.S_IFDIR if info.is_dir() else stat.S_IFREG) or info.external_attr & 0x400 or info.flag_bits & 1:
                raise ValueError('ZIP bağlantısı, özel dosya veya şifreli üye reddedildi.')
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise ValueError('Desteklenmeyen sıkıştırma.')
            key = name.casefold()
            if key in names:
                raise ValueError('Yinelenen veya çakışan ZIP adı.')
            names[key] = name
            if info.is_dir():
                if info.file_size:
                    raise ValueError('Klasör veri içeriyor.')
                dirs.add(name)
                continue
            total += info.file_size
            if info.file_size > MAX_MEMBER or total > MAX_TOTAL:
                raise ValueError('Açılmış ZIP boyutu sınırı aşıldı.')
            try:
                with z.open(info) as stream:
                    data = stream.read(MAX_MEMBER + 1)
            except (zlib.error, zipfile.BadZipFile, EOFError):
                raise ValueError('Bozuk kaynak ZIP üyesi.') from None
            if len(data) != info.file_size:
                raise ValueError('ZIP boyutu uyuşmuyor.')
            files[name] = data
    prefixes = {}
    file_keys = {p.casefold() for p in files}
    for name in names.values():
        parts = name.split('/')
        for i in range(1, len(parts)+1):
            prefix = '/'.join(parts[:i]); key = prefix.casefold()
            if key in prefixes and prefixes[key] != prefix:
                raise ValueError('Klasör adı çakışması.')
            prefixes[key] = prefix
            if i < len(parts) and key in file_keys:
                raise ValueError('Dosya ve klasör çakışması.')
    return files


def source_path(path):
    parts = components(path)
    if len(parts) == 1:
        if path in TOP_FILES or re.fullmatch(r'TEST_V[0-9.]+\.log', path):
            return
    elif parts[0] in ('polyoffice', 'tests', 'docs', 'samples'):
        if not any(p.startswith('.') or p.casefold() in ('__pycache__','auth.json','config.toml','credentials.json') for p in parts):
            if Path(path).suffix.lower() in ('.py','.md','.log','.json','.txt'):
                return
    raise ValueError('Kaynak paketinde beklenmeyen dosya: '+path)


def base_files(raw):
    items = members(raw)
    roots = {p.split('/')[0] for p in items}
    if len(roots) != 1 or not all('/' in p for p in items):
        raise ValueError('Tek köklü PolyOffice kaynak ZIP gerekli.')
    root = next(iter(roots))
    if not root.startswith('PolyOffice_'):
        raise ValueError('PolyOffice kaynak kökü gerekli.')
    files = {p.split('/',1)[1]: content for p,content in items.items()}
    for p in files: source_path(p)
    if not {'polyoffice/__init__.py','README.md','tests/__init__.py'} <= files.keys():
        raise ValueError('Kaynak paketi eksik.')
    return files


def candidate_changes(raw, base):
    items = members(raw)
    if 'manifest.json' not in items:
        raise ValueError('Aday manifesti eksik.')
    manifest = json.loads(items.pop('manifest.json').decode('utf-8'), object_pairs_hook=unique_pairs)
    if (not isinstance(manifest,dict) or manifest.get('format') != 'polyoffice-candidate-v1'
        or manifest.get('published') is not False or manifest.get('scope') != 'selected_files_only'
        or not isinstance(manifest.get('qa'),dict) or manifest['qa'].get('approved') is not True
        or manifest['qa'].get('state') != 'approved'):
        raise ValueError('Aday manifestinde onay iddiası/kapsam geçersiz.')
    rows = manifest.get('files')
    if not isinstance(rows,list) or not 1 <= len(rows) <= MAX_FILES:
        raise ValueError('Aday dosya listesi geçersiz.')
    changes, seen, reviewed = {}, set(), []
    base_keys = {p.casefold(): p for p in base}
    for row in rows:
        if not isinstance(row,dict) or set(row) != {'path','original_sha256','candidate_sha256','changed'}:
            raise ValueError('Aday kayıt biçimi geçersiz.')
        path = safe_path(row['path']); source_path(path)
        # Initial self-development preview is source/test/document text only.
        if not path.startswith(('polyoffice/','tests/','docs/')) or Path(path).suffix not in ('.py','.md','.json','.txt'):
            raise ValueError('Bu aşamada yalnız kaynak/test/doküman adayları kabul edilir.')
        key = path.casefold()
        if key in seen or (key in base_keys and base_keys[key] != path):
            raise ValueError('Aday yol çakışması.')
        seen.add(key)
        old = row['original_sha256']; new = row['candidate_sha256']
        for digest in (old,new):
            if digest is not None and (not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest)):
                raise ValueError('Geçersiz SHA-256.')
        if new is None or type(row['changed']) is not bool or row['changed'] != (old != new):
            raise ValueError('Aday değişiklik işareti tutarsız.')
        if (sha(base[path]) if path in base else None) != old:
            raise ValueError('Orijinal veya referans değişmiş: '+path)
        if row['changed']:
            if path.casefold().startswith('polyoffice/') and Path(path).name.casefold() in TRUST_ROOT:
                raise ValueError('Güven kökü değişikliği normal aday akışında yasak: '+path)
            data = items.pop('candidate/'+path, None)
            if data is None or sha(data) != new:
                raise ValueError('Aday içerik özeti uyuşmuyor: '+path)
            check_text(data.decode('utf-8'))
            changes[path] = data
        reviewed.append(row)
    if items or not changes:
        raise ValueError('Fazladan ZIP üyesi veya değişiklik yok.')
    merged = {**base, **changes}
    # Also reject new cross-tree case and file/directory conflicts.
    paths = {}
    keys = {p.casefold() for p in merged}
    for p in merged:
        parts = p.split('/')
        for i in range(1,len(parts)+1):
            pref='/'.join(parts[:i]); k=pref.casefold()
            if (k in paths and paths[k]!=pref) or (i<len(parts) and k in keys):
                raise ValueError('Birleştirilmiş kaynakta yol çakışması.')
            paths[k]=pref
    return merged, reviewed, changes


def inspect(base_raw, candidate_raw):
    base = base_files(base_raw)
    merged, reviewed, changes = candidate_changes(candidate_raw,base)
    checks = 0
    for p, data in merged.items():
        if p.endswith('.py'):
            try: compile(data, p, 'exec', dont_inherit=True)
            except (SyntaxError, ValueError, OverflowError, RecursionError):
                raise ValueError('Python sözdizimi geçersiz: '+p) from None
            checks += 1
    for p,data in changes.items():
        if p.endswith('.json'):
            json.loads(data.decode('utf-8'),object_pairs_hook=unique_pairs,
                       parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Geçersiz JSON sabiti')))
    report = {'format':'polyoffice-selfdev-preview-v1','base_sha256':sha(base_raw),
              'candidate_sha256':sha(candidate_raw),'reviewed':reviewed,
              'files':{p:sha(data) for p,data in sorted(merged.items())},
              'python_syntax_checked':checks,'qa_evidence':'manifest_claim_only',
              'runtime_tests':'not_run','installation':'not_performed','release_approved':False}
    report['review_sha256']=sha(canonical(report))
    return report,merged


def prepare(base_raw,candidate_raw,expected_review,output):
    report,files=inspect(base_raw,candidate_raw)
    if expected_review != report['review_sha256']:
        raise ValueError('İncelenen paket veya kaynak değişti; yeniden incele.')
    out=Path(output).absolute()
    _check_ancestors(out)
    components(out.name)
    if out.suffix.lower()!='.zip':raise ValueError('Çıktı ZIP olmalı.')
    root='PolyOffice_candidate_'+expected_review[:12]
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for p,data in sorted(files.items()): z.writestr(root+'/'+p,data)
        z.writestr(root+'/'+REVIEW,canonical(report))
    raw=buf.getvalue()
    actual=members(raw)
    if actual != {**{root+'/'+p:data for p,data in files.items()},root+'/'+REVIEW:canonical(report)}:
        raise ValueError('Hazırlanan ZIP doğrulanamadı.')
    # No overwrite; no extraction, execution, database modification or active pointer.
    # Complete the ZIP in the destination directory, then publish without overwrite.
    # Windows rename is no-replace; POSIX rename would overwrite, so use link there.
    fd,tmp=tempfile.mkstemp(prefix='polyoffice-preview-',suffix='.tmp',dir=out.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        _check_ancestors(out)
        publish_no_overwrite(tmp,out)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return {**report,'output_sha256':sha(raw),'status':'PREVIEW_ONLY'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('inspect','prepare'))
    parser.add_argument('--base',required=True);parser.add_argument('--candidate',required=True)
    parser.add_argument('--review-sha256');parser.add_argument('--output')
    args=parser.parse_args(argv)
    try:
        base,candidate=input_bytes(args.base),input_bytes(args.candidate)
        if args.action=='inspect':result=inspect(base,candidate)[0]
        else:
            if not args.review_sha256 or not args.output:raise ValueError('İnceleme SHA-256 ve yeni çıktı yolu gerekli.')
            result=prepare(base,candidate,args.review_sha256,args.output)
        print(json.dumps(result,ensure_ascii=True,indent=2));return 0
    except (ValueError,OSError,zipfile.BadZipFile,RuntimeError,TypeError,RecursionError) as exc:
        print(json.dumps({'status':'BLOCKED','detail':str(exc)},ensure_ascii=True));return 1


if __name__=='__main__':raise SystemExit(main())
