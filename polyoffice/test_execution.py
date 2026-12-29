"""Test bundle verification and operator-only Docker fixture probe.

Never runs candidate code. A fixture pass is not candidate isolation evidence,
image provenance, or authorization. Requires a trusted local Docker daemon/image.
"""
import argparse
import hashlib
import io
import json
import ntpath
import sys
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
import zlib

from . import test_plan, selfdev
from .agent_tools import safe_path
from .workspace import _check, _check_ancestors, MAX_BYTES

MAX_ARCHIVE = test_plan.MAX_TOTAL + 128 * 1024
MAX_MANIFEST = 64 * 1024
OUTPUT_LIMIT = 262144
ID = re.compile(r'[a-f0-9]{64}\Z')
SHA = re.compile(r'sha256:[a-f0-9]{64}\Z')


def _json(raw):
    return json.loads(raw.decode('utf-8'), object_pairs_hook=selfdev.unique_pairs,
                      parse_constant=lambda _: (_ for _ in ()).throw(ValueError('JSON constant')))


class _MemoryWorkspace:
    def __init__(self, files): self.files = files
    def read(self, project, path):
        raw = self.files[path]
        return raw.decode('utf-8'), hashlib.sha256(raw).hexdigest()


def verify(raw):
    """Reconstruct policy/commands from source bytes; never trust ZIP commands."""
    if type(raw) is not bytes or len(raw) > MAX_ARCHIVE:
        raise ValueError('Test ZIP boyutu geçersiz.')
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            infos = z.infolist()
            if not 2 <= len(infos) <= test_plan.MAX_FILES + 1:
                raise ValueError('Üye sayısı geçersiz.')
            names = set(); files = {}; total = 0; manifest = None
            for info in infos:
                name = info.filename
                mode = stat.S_IFMT(info.external_attr >> 16)
                if (info.orig_filename != name or info.is_dir() or mode not in (0, stat.S_IFREG)
                        or info.external_attr & 0x400 or info.flag_bits & 1
                        or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or name.casefold() in names):
                    raise ValueError('Geçersiz ZIP üyesi.')
                names.add(name.casefold())
                if name == 'TEST_PLAN.json':
                    limit = MAX_MANIFEST
                elif name.startswith('src/'):
                    safe_path(name[4:]); limit = MAX_BYTES
                else:
                    raise ValueError('Beklenmeyen ZIP üyesi.')
                if info.file_size > limit: raise ValueError('Üye çok büyük.')
                with z.open(info) as stream: data = stream.read(limit + 1)
                if len(data) != info.file_size or len(data) > limit:
                    raise ValueError('Üye boyutu uyuşmuyor.')
                if name == 'TEST_PLAN.json': manifest = _json(data)
                else:
                    total += len(data)
                    if total > test_plan.MAX_TOTAL: raise ValueError('Toplam boyut sınırı.')
                    if b'\0' in data: raise ValueError('İkili kaynak.')
                    files[name[4:]] = data
        if not isinstance(manifest, dict): raise ValueError('Manifest eksik.')
        _, expected = test_plan.build(_MemoryWorkspace(files), 'offline', sorted(files),
                                      manifest.get('kind'), manifest.get('image'))
        # Canonical byte equality also distinguishes bool from int and int from float.
        if selfdev.canonical(manifest) != selfdev.canonical(expected):
            raise ValueError('Manifest veya kaynak özeti uyuşmuyor.')
        return {**expected, 'archive_sha256': selfdev.sha(raw),
                'tree_sha256': selfdev.sha(selfdev.canonical(expected['files'])),
                'execution': 'blocked', 'image_provenance_verified': False}
    except (zipfile.BadZipFile, zlib.error, EOFError, UnicodeError, RecursionError, KeyError, TypeError):
        raise ValueError('Bozuk test paketi.') from None



def stage_test_scope(office, project, job):
    """Read a consistent, stopped office candidate, never the active workspace.

    A failed/rejected candidate is also testable for diagnosis; this is NOT a
    release approval. Only return a content-bound snapshot, no source execution.
    """
    with office.tx():
        row = office.get(job)
        if row['project'] != project or office.stage.policy(job) is None:
            raise ValueError('Bu projeye ait araçlı görev gerekli.')
        if row['state'] not in ('completed', 'failed'):
            raise ValueError('Test paketi için görev tamamlanmış veya başarısız olmalı.')
        if office.db.execute('SELECT 1 FROM live_claim WHERE job=?', (job,)).fetchone():
            raise ValueError('Adayda sonuçlanmamış model turu var.')
        files = {f['path']: f['content'].encode('utf-8') for f in office.stage.files(job)}
        # Include write ordinals so an intervening write/restore also changes scope.
        review = office.stage._review_snapshot(job)
        scope = selfdev.sha(selfdev.canonical({'project': project, 'job': job,
                                              'state': row['state'], 'review': review}))
    return scope, files


def export_stage_test(office, project, job, paths, kind, image, destination, *,
                      expected_scope, confirmed=False):
    """Operator-only bridge from staged developer output to an inert test ZIP.

    Re-read scope after selection/confirmation; export only pinned bytes.
    Never apply staged changes, alter QA, accept a test, or start a process.
    """
    if confirmed is not True:
        raise ValueError('Açık kullanıcı onayı gerekli.')
    scope, files = stage_test_scope(office, project, job)
    if expected_scope != scope:
        raise ValueError('Aday kapsamı değişti; dosyaları yeniden seç.')
    if not isinstance(paths, (tuple, list)) or any(not isinstance(p, str) or p not in files for p in paths):
        raise ValueError('Yalnızca seçili aday kapsamındaki dosyalar kullanılabilir.')
    result = test_plan.export(_MemoryWorkspace(files), project, paths, kind, image,
                              destination, confirmed=True)
    return {**result, 'candidate_scope_sha256': scope, 'source': 'staged_candidate',
            'execution': 'blocked', 'release_approved': False}

def inspect_file(path):
    p = Path(path).absolute(); _check_ancestors(p); info = _check(p)
    if info is None or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_ARCHIVE:
        raise ValueError('Normal ve sınırlı ZIP gerekli.')
    with p.open('rb') as f: raw = f.read(MAX_ARCHIVE + 1)
    return verify(raw)


# Fixed code, no candidate data or commands. Only synthetic fixture is mounted.
FIXTURE = '''import os, pathlib, json, subprocess, sys
p = pathlib.Path

def denied(path):
    try:
        p(path).write_text("probe")
    except OSError:
        return True
    return False

status = dict(line.split(":", 1) for line in p("/proc/self/status").read_text().splitlines() if ":" in line)
checks = {
    "identity": os.getuid() == os.getgid() == 65534,
    "capabilities": int(status["CapEff"].strip(), 16) == 0,
    "no_new_privileges": status["NoNewPrivs"].strip() == "1",
    "loopback_only": sorted(os.listdir("/sys/class/net")) == ["lo"],
    "source_read": p("/src/fixture.txt").read_text() == sys.argv[1],
    "seccomp_filter": status.get("Seccomp", "").strip() == "2",
    "source_read_only": denied("/src/should_not_exist"),
    "root_read_only": denied("/should_not_exist"),
    "scratch_write": p("/tmp/probe").write_text("ok") == 2,
    "child_identity": subprocess.check_output([sys.executable, "-I", "-c", "import os;print(os.getuid())"]).strip() == b"65534",
    "docker_socket_absent": not p("/var/run/docker.sock").exists(),
}
print(json.dumps(checks, sort_keys=True))
raise SystemExit(0 if all(checks.values()) else 1)
'''
CHECK_NAMES = frozenset(('identity', 'capabilities', 'no_new_privileges', 'loopback_only',
                         'source_read', 'source_read_only', 'root_read_only', 'scratch_write',
                         'child_identity', 'docker_socket_absent', 'seccomp_filter'))


class ProbeError(RuntimeError):
    pass


def _bounded_command(argv, env, timeout, limit=OUTPUT_LIMIT):
    """Bound output/time even on noisy or silent children; never use a shell."""
    _win_kw = {}
    if os.name == 'nt':
        _si = subprocess.STARTUPINFO()
        _si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        _si.wShowWindow = 0
        _win_kw = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000), 'startupinfo': _si}
    proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, shell=False, **_win_kw)
    data = bytearray(); overflow = threading.Event(); read_failed = threading.Event()
    def read():
        try:
            while True:
                block = proc.stdout.read1(min(8192, limit + 1 - len(data)))
                if not block: return
                data.extend(block)
                if len(data) > limit:
                    overflow.set(); return
        except (OSError, ValueError): read_failed.set()
    reader = threading.Thread(target=read, daemon=True); reader.start()
    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if overflow.is_set(): raise ProbeError('output_limit')
            if read_failed.is_set(): raise ProbeError('read_failed')
            if time.monotonic() >= deadline: raise ProbeError('timeout')
            time.sleep(.01)
        reader.join(max(0, min(1, deadline - time.monotonic())))
        if reader.is_alive(): raise ProbeError('output_incomplete')
        if overflow.is_set(): raise ProbeError('output_limit')
        if read_failed.is_set(): raise ProbeError('read_failed')
        return proc.returncode, bytes(data)
    finally:
        primary_error = sys.exc_info()[1]
        if proc.poll() is None:
            # Preserve the primary timeout/output error if cleanup itself fails.
            try:
                proc.kill(); proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                if isinstance(primary_error, ProbeError):
                    primary_error.cleanup_unconfirmed = True
                else:
                    raise ProbeError('process_cleanup_unconfirmed') from primary_error
        reader.join(1)
        if not reader.is_alive(): proc.stdout.close()


def _create_args(image_id, name, source, nonce):
    if not SHA.fullmatch(image_id) or not re.fullmatch(r'polyoffice-probe-[a-f0-9]{32}', name):
        raise ProbeError('invalid_identity')
    if not re.fullmatch(r'[a-f0-9]{32}', nonce): raise ProbeError('invalid_nonce')
    if any(c in str(source) for c in ',\r\n"'): raise ProbeError('invalid_mount_path')
    return ['container', 'create', '--name', name, '--label', 'polyoffice.fixture='+name,
            '--pull=never', '--network=none', '--read-only', '--user=65534:65534',
            '--cap-drop=ALL', '--security-opt=no-new-privileges=true', '--memory=512m',
            '--memory-swap=512m', '--cpus=1', '--pids-limit=64', '--ipc=none',
            '--restart=no', '--no-healthcheck', '--log-driver=none', '--workdir=/src',
            '--tmpfs=/tmp:rw,nosuid,nodev,noexec,size=64m,mode=1777',
            '--mount', 'type=bind,source='+str(source)+',target=/src,readonly',
            '--entrypoint=python', image_id, '-I', '-B', '-c', FIXTURE, nonce]


def _same_mount_source(value, source, *, windows, translated=False):
    """Only accept exact absolute paths or the known Docker Desktop drive mapping.

    No suffix matching, realpath, UNC, dot traversal or guessed VM prefixes.
    Linux paths remain case-sensitive. The translated Linux path is compared
    exactly (except drive letter); the fixture also checks a fresh nonce.
    """
    if not isinstance(value, str) or not value or any(c in value for c in '\x00\r\n'):
        return False
    expected = str(source)
    if not windows:
        return value == expected and value.startswith('/')
    drive, tail = ntpath.splitdrive(expected)
    if not re.fullmatch(r'[A-Za-z]:', drive) or not tail.startswith('\\'):
        return False
    if any(part in ('', '.', '..') for part in tail[1:].split('\\')):
        return False
    if value.startswith('/run/desktop/mnt/host/') and translated:
        return value == '/run/desktop/mnt/host/' + drive[0].lower() + tail.replace('\\', '/')
    # Native Windows path, same drive and components; no normalization of dots.
    native = value.replace('/', '\\')
    return ntpath.normcase(native) == ntpath.normcase(expected)


def _engine_host(rootless):
    if type(rootless) is not bool:
        raise ValueError('Geçersiz Docker seçimi.')
    if not rootless:
        return 'npipe:////./pipe/docker_engine' if os.name=='nt' else 'unix:///var/run/docker.sock'
    if not sys.platform.startswith('linux') or os.geteuid() == 0:
        raise ValueError('Rootless yalnız Linux normal kullanıcı oturumunda.')
    uid = os.geteuid()
    directory = Path('/run/user') / str(uid)
    socket = directory / 'docker.sock'
    _check_ancestors(socket)
    parent = _check(directory); info = _check(socket)
    if (parent is None or parent.st_uid != uid or parent.st_mode & 0o022
            or info is None or not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid):
        raise ValueError('Doğrulanmış kullanıcı Docker soketi gerekli.')
    return 'unix://' + str(socket)


def _engine_security(raw, rootless):
    info = _json(raw)
    if not isinstance(info, dict) or info.get('OSType') != 'linux':
        raise ProbeError('linux_engine_required')
    opts = info.get('SecurityOptions')
    if not isinstance(opts, list) or not all(isinstance(v, str) for v in opts):
        raise ProbeError('engine_security_unverified')
    if [v for v in opts if v.startswith('name=seccomp')] not in (['name=seccomp,profile=default'], ['name=seccomp,profile=builtin']):
        raise ProbeError('default_seccomp_required')
    if rootless and ('name=rootless' not in opts or info.get('CgroupDriver') != 'systemd'
                     or info.get('CgroupVersion') != '2'):
        raise ProbeError('rootless_engine_unverified')


def _container_ok(info, image_id, name, source, nonce):
    """Check actual engine metadata, not just submitted switches. Strict by design."""
    try:
        h = info['HostConfig']; c = info['Config']; m = info['Mounts']
        # tmpfs may be listed in Mounts or only in HostConfig.Tmpfs.
        binds = [x for x in m if x['Type'] == 'bind']
        scratch = [x for x in m if x['Type'] == 'tmpfs']
        opts = h['Tmpfs']['/tmp'].split(',')
        requested = h['Mounts']
        mount = requested[0]
        same_source = lambda value, translated=False: _same_mount_source(value, source, windows=os.name=='nt', translated=translated)
        return bool(info['Image'] == image_id and c['Labels']['polyoffice.fixture'] == name
            and c['User'] == '65534:65534' and c['WorkingDir'] == '/src'
            and c['Entrypoint'] == ['python'] and c['Cmd'] == ['-I','-B','-c',FIXTURE,nonce]
            and h['NetworkMode'] == 'none' and h['ReadonlyRootfs'] is True
            and h['Privileged'] is False and h['CapDrop'] == ['ALL'] and not h.get('CapAdd')
            and set(h['SecurityOpt']) in ({'no-new-privileges=true'}, {'no-new-privileges'}, {'no-new-privileges:true'})
            and h['Memory'] == h['MemorySwap'] == 512*1024*1024 and h['NanoCpus'] == 10**9
            and h['PidsLimit'] == 64 and h['IpcMode'] == 'none' and h.get('PidMode','') == ''
            and h.get('UsernsMode','') == '' and h.get('CgroupnsMode','') != 'host' and h.get('UTSMode','') == ''
            and h['RestartPolicy']['Name'] == 'no' and h['LogConfig']['Type'] == 'none'
            and not h.get('Devices') and not h.get('DeviceRequests') and not h.get('PortBindings')
            and not h.get('PublishAllPorts') and not h.get('VolumesFrom') and not h.get('Binds')
            and set(h['Tmpfs']) == {'/tmp'} and set(opts) == {'rw','nosuid','nodev','noexec','size=64m','mode=1777'}
            and len(requested) == 1 and mount['Type'] == 'bind' and mount['Target'] == '/src'
            and mount['ReadOnly'] is True and same_source(mount['Source'])
            and len(binds) == 1 and binds[0]['Destination'] == '/src' and binds[0]['RW'] is False
            and same_source(binds[0]['Source'], translated=True) and binds[0].get('Propagation','rprivate') == 'rprivate'
            and len(scratch) <= 1 and all(x['Destination'] == '/tmp' for x in scratch)
            and len(m) == len(binds)+len(scratch))
    except (KeyError, IndexError, TypeError, AttributeError, ValueError): return False


def _one(raw):
    rows = _json(raw)
    if not isinstance(rows, list) or len(rows) != 1 or not isinstance(rows[0],dict):
        raise ProbeError('invalid_engine_metadata')
    return rows[0]


def probe(docker, image, *, confirmed=False, rootless=False, work_dir=None):
    """Explicit operator fixture only. No image pulling, no candidate execution.

    Docker CLI/daemon/image must already be independently trusted by the operator.
    No assertion of OS isolation beyond reported fixture observations.
    """
    if confirmed is not True or not isinstance(image,str) or not test_plan.IMAGE.fullmatch(image):
        raise ValueError('Sabit imaj ve açık sentetik test onayı gerekli.')
    exe = Path(docker)
    if not exe.is_absolute() or exe.name.lower() not in ('docker','docker.exe'):
        raise ValueError('Güvenilen yerel Docker ikilisinin tam yolu gerekli.')
    _check_ancestors(exe); info = _check(exe)
    if info is None or not stat.S_ISREG(info.st_mode): raise ValueError('Docker ikilisi bulunamadı.')
    host = _engine_host(rootless)
    scratch = Path(work_dir if work_dir is not None else tempfile.gettempdir()).absolute()
    _check_ancestors(scratch); scratch_info = _check(scratch)
    if scratch_info is None or not stat.S_ISDIR(scratch_info.st_mode):
        raise ValueError('Doğrulanmış --work-dir gerekli.')
    name = 'polyoffice-probe-'+uuid.uuid4().hex
    nonce = uuid.uuid4().hex
    result = {'status':'blocked','fixture_only':True,'candidate_execution':'blocked',
              'isolation_verified':False,'image_provenance_verified':False,'cleanup':'not_needed',
              'fixture_sha256':selfdev.sha(FIXTURE.encode()), 'checks':{}}
    container = None; create_attempted = False
    with tempfile.TemporaryDirectory(prefix='polyoffice-probe-', dir=scratch) as tmp:
        base=Path(tmp); config=base/'config'; config.mkdir(); source=base/'source'; source.mkdir()
        _check_ancestors(source); _check(source)
        (source/'fixture.txt').write_bytes(nonce.encode('ascii'))
        source.chmod(0o755); (source/'fixture.txt').chmod(0o644)
        env = {k:os.environ[k] for k in ('SYSTEMROOT','WINDIR') if k in os.environ}
        env.update({k:str(base) for k in ('HOME','USERPROFILE','TEMP','TMP','TMPDIR')})
        prefix = [str(exe),'--config',str(config),'--host',host]
        def call(args, timeout=10):
            code, output = _bounded_command(prefix+args,env,timeout)
            if code != 0: raise ProbeError('engine_command_failed')
            return output
        try:
            # Linux container engine required; no Windows container emulation.
            _engine_security(call(['info','--format','{"OSType":{{json .OSType}},"SecurityOptions":{{json .SecurityOptions}},"CgroupDriver":{{json .CgroupDriver}},"CgroupVersion":{{json .CgroupVersion}}}']), rootless)
            meta=_one(call(['image','inspect',image]))
            image_id=meta.get('Id')
            if (not isinstance(image_id,str) or not SHA.fullmatch(image_id) or image not in (meta.get('RepoDigests') or [])
                    or meta.get('Os')!='linux' or meta.get('Config',{}).get('Volumes')):
                raise ProbeError('image_identity_or_volumes')
            result['image_id']=image_id; result['image_ref']=image
            args=_create_args(image_id,name,source,nonce); create_attempted=True
            value=call(args,20).decode('ascii').strip()
            if not ID.fullmatch(value): raise ProbeError('invalid_container_id')
            container=value
            before=_one(call(['container','inspect',container]))
            if before.get('Id')!=container or before.get('State',{}).get('Status')!='created' or not _container_ok(before,image_id,name,source,nonce):
                raise ProbeError('container_policy_mismatch')
            raw=call(['container','start','--attach',container],60)
            checks=_json(raw)
            if not isinstance(checks,dict) or set(checks)!=CHECK_NAMES or not all(v is True for v in checks.values()):
                raise ProbeError('fixture_check_failed')
            after=_one(call(['container','inspect',container]))
            if (after.get('Id')!=container or not _container_ok(after,image_id,name,source,nonce)
                    or after.get('State',{}).get('Status')!='exited' or after['State'].get('ExitCode')!=0
                    or (source/'should_not_exist').exists() or (source/'fixture.txt').read_bytes()!=nonce.encode('ascii')):
                raise ProbeError('fixture_postcheck_failed')
            result.update(status='fixture_passed',checks=checks)
        except ProbeError as exc:
            result.update(status='blocked',reason=str(exc))
            if getattr(exc, 'cleanup_unconfirmed', False):
                result['cli_process_cleanup']='unconfirmed'
        except (OSError, ValueError, TypeError, AttributeError, KeyError, subprocess.SubprocessError, RecursionError):
            result.update(status='blocked',reason='engine_or_protocol_error')
        finally:
            if create_attempted:
                result['cleanup']='unconfirmed'
                try:
                    # A failed create may have left a container; only remove if our label matches.
                    target=container or name
                    current=_one(call(['container','inspect',target]))
                    cid=current.get('Id','')
                    if (not isinstance(cid,str) or not ID.fullmatch(cid) or (container and cid!=container)
                            or current.get('Config',{}).get('Labels',{}).get('polyoffice.fixture')!=name):
                        raise ProbeError('cleanup_identity_mismatch')
                    call(['container','rm','--force','--volumes',cid]); result['cleanup']='removed'
                except (ProbeError,OSError,ValueError,TypeError,AttributeError,KeyError,subprocess.SubprocessError,RecursionError):
                    result.update(status='blocked',prior_reason=result.get('reason'),reason='cleanup_unconfirmed',container_name=name)
    return result


def main(argv=None):
    p=argparse.ArgumentParser(description='Test ZIP doğrulaması / yalnız sentetik Docker deneyi')
    sub=p.add_subparsers(dest='action',required=True)
    a=sub.add_parser('inspect');a.add_argument('bundle')
    a=sub.add_parser('probe');a.add_argument('--docker',required=True);a.add_argument('--image',required=True)
    a.add_argument('--confirm-fixture',action='store_true');a.add_argument('--rootless',action='store_true');a.add_argument('--work-dir')
    args=p.parse_args(argv)
    try:
        r=inspect_file(args.bundle) if args.action=='inspect' else probe(args.docker,args.image,confirmed=args.confirm_fixture,rootless=args.rootless,work_dir=args.work_dir)
        print(json.dumps(r,ensure_ascii=False,sort_keys=True,indent=2))
        return 0 if args.action=='inspect' or r['status']=='fixture_passed' else 2
    except (ValueError,OSError,ProbeError,subprocess.SubprocessError):
        print(json.dumps({'status':'blocked','reason':'invalid_input_or_unavailable','candidate_execution':'blocked'}));return 2

if __name__=='__main__': raise SystemExit(main())
