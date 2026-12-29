"""User-selected, immutable test input bundle. Never starts a process or runs code.

The container policy is a proposal, not isolation evidence. A future trusted
runner must verify image provenance, actual backend isolation and the bundle
before allowing execution. No project directories or secrets are mounted.
"""
import ast
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tempfile
import zipfile

from .agent_tools import safe_path
from .data_guard import reject_credentials
from .fs_atomic import publish_no_overwrite
from .workspace import MAX_BYTES
from .backup_bundle import _new_path, _identity, _checked, _verify_directory

MAX_FILES=32
MAX_TOTAL=4*1024*1024
IMAGE=re.compile(r'[a-z0-9][a-z0-9./:_-]{0,180}@sha256:[a-f0-9]{64}\Z')


def build(workspace, project, paths, kind, image):
    if kind not in ('python','verilog') or not isinstance(image,str) or not IMAGE.fullmatch(image):
        raise ValueError('Test türü ve SHA-256 ile sabitlenmiş imaj gerekli.')
    if not isinstance(paths,(tuple,list)) or not 1<=len(paths)<=MAX_FILES:
        raise ValueError('1–32 açıkça seçilmiş dosya gerekli.')
    files={}; seen=set(); total=0
    for path in paths:
        safe_path(path)
        key=path.casefold()
        if key in seen or any(key.startswith(k+'/') or k.startswith(key+'/') for k in seen):
            raise ValueError('Çakışan dosya yolları.')
        seen.add(key)
        suffix=Path(path).suffix.lower()
        if (kind=='python' and Path(path).suffix!='.py') or suffix not in ({'.py'} if kind=='python' else {'.v','.sv','.vh','.svh'}):
            raise ValueError('Test türüne ait kaynak dosyaları seç.')
        text,digest=workspace.read(project,path)
        reject_credentials(text)
        raw=text.encode('utf-8');total+=len(raw)
        if len(raw)>MAX_BYTES or b'\0' in raw or total>MAX_TOTAL or hashlib.sha256(raw).hexdigest()!=digest:
            raise ValueError('Dosya boyutu veya özeti geçersiz.')
        if kind=='python':
            try:ast.parse(text,filename=path)
            except (SyntaxError,RecursionError):raise ValueError('Python sözdizimi geçersiz: '+path) from None
        files[path]=(raw,digest)
    if kind=='python' and not any('/' not in p and p.startswith('test_') and p.endswith('.py') for p in files):
        raise ValueError('Kökte en az bir test_*.py gerekli.')
    if kind=='verilog' and 'tb.v' not in files:
        raise ValueError('Verilog planı için kökte tb.v ve top modülü tb gerekli.')
    if kind=='verilog' and not any(p!='tb.v' and Path(p).suffix.lower() in ('.v','.sv') for p in files):
        raise ValueError('Testbench dışında en az bir RTL dosyası gerekli.')
    # Catch ordinary edits during the multi-file read. Not a filesystem snapshot
    # against an adversarial writer; the resulting archive pins the bytes read.
    for path,(_,digest) in files.items():
        if workspace.read(project,path)[1]!=digest:raise ValueError('Dosya paketleme sırasında değişti.')
    commands=[['python','-B','-m','unittest','discover','-s','.','-v']] if kind=='python' else [
        ['iverilog','-g2012','-I','/src','-s','tb','-o','/tmp/test.vvp']+['/src/'+p for p in sorted(files) if Path(p).suffix.lower() in ('.v','.sv')],
        ['vvp','/tmp/test.vvp']]
    manifest={'format':1,'kind':kind,'image':image,'files':{p:d for p,(_,d) in sorted(files.items())},
        'status':'not_run','isolation_verified':False,'commands':commands,
        'policy':{'network':'none','root_read_only':True,'source_read_only':True,'pull':'never',
                  'uid':65534,'gid':65534,'cap_drop':['ALL'],'no_new_privileges':True,
                  'memory_mib':512,'swap_total_mib':512,'cpus':1,'pids':64,'tmp_mib':64,'timeout_seconds':60,
                  'workdir':'/src','host_secrets':False,'docker_socket':False,'output_limit_bytes':262144}}
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,'w',compression=zipfile.ZIP_DEFLATED) as z:
        for path,(raw,_) in sorted(files.items()):z.writestr('src/'+path,raw)
        z.writestr('TEST_PLAN.json',json.dumps(manifest,ensure_ascii=False,sort_keys=True,indent=2))
    return buf.getvalue(),manifest


def export(workspace, project, paths, kind, image, destination, *, confirmed=False):
    if confirmed is not True:raise ValueError('Açık kullanıcı onayı gerekli.')
    out=_new_path(destination)
    if out.suffix.lower()!='.zip':raise ValueError('Test paketi hedefi ZIP olmalı.')
    identity=_identity(_checked(out.parent,True))
    raw,manifest=build(workspace,project,paths,kind,image)
    fd,name=tempfile.mkstemp(prefix='.polyoffice-test-',dir=out.parent);tmp=Path(name)
    try:
        with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
        _verify_directory(out.parent,identity)
        publish_no_overwrite(tmp,out)
    finally:tmp.unlink(missing_ok=True)
    return {**manifest,'archive_sha256':hashlib.sha256(raw).hexdigest()}
