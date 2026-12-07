import copy
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

from polyoffice import test_execution as te, test_plan
from polyoffice.workspace import Workspace

IMAGE='local/python@sha256:'+'a'*64
IMAGE_ID='sha256:'+'b'*64
CID='c'*64


class BundleVerification(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.w=Workspace(self.root/'work',lambda p:p=='p')
        self.w.create('p','test_core.py').write_text('raise RuntimeError("never execute this")\n')
        self.raw,self.manifest=test_plan.build(self.w,'p',['test_core.py'],'python',IMAGE)
    def change(self,fn=None,entries=None):
        m=copy.deepcopy(self.manifest)
        if fn:fn(m)
        with zipfile.ZipFile(io.BytesIO(self.raw)) as z:items=[(n,z.read(n)) for n in z.namelist() if n!='TEST_PLAN.json']
        items.append(('TEST_PLAN.json',json.dumps(m).encode()))
        if entries:items=entries(items)
        b=io.BytesIO()
        with warnings.catch_warnings(),zipfile.ZipFile(b,'w') as z:
            warnings.simplefilter('ignore',UserWarning)
            for n,v in items:z.writestr(n,v)
        return b.getvalue()
    def test_valid_no_execution(self):
        r=te.verify(self.raw);self.assertEqual(r['execution'],'blocked');self.assertFalse(r['isolation_verified']);self.assertEqual(r['files'],self.manifest['files'])
        p=self.root/'bundle.zip';p.write_bytes(self.raw);self.assertEqual(te.inspect_file(p),r)
    def test_command_injection(self):
        with self.assertRaises(ValueError):te.verify(self.change(lambda m:m.update(commands=[['sh','-c','x']])))
    def test_policy_relaxation(self):
        for key,value in [('network','host'),('pull','always'),('uid',0),('memory_mib',True),('cpus',1.0)]:
            with self.subTest(key=key),self.assertRaises(ValueError):te.verify(self.change(lambda m:m['policy'].__setitem__(key,value)))
    def test_forged_approval(self):
        for key,value in [('status','passed'),('isolation_verified',True),('execution','allowed')]:
            with self.subTest(key=key),self.assertRaises(ValueError):te.verify(self.change(lambda m:m.__setitem__(key,value)))
    def test_changed_source(self):
        with self.assertRaises(ValueError):te.verify(self.change(entries=lambda items:[(n,b'x=1') if n.startswith('src/') else (n,v) for n,v in items]))
    def test_unlisted_source_and_traversal(self):
        for path in ('src/extra.py','src/../bad.py','src/.hidden.py','src/CON .py','outside.py','src/TEST_CORE.py'):
            with self.subTest(path=path),self.assertRaises(ValueError):te.verify(self.change(entries=lambda items:items+[(path,b'x=1')]))
    def test_duplicate_and_directory(self):
        for path in ('TEST_PLAN.json','src/test_core.py','src/dir/'):
            with self.subTest(path=path),self.assertRaises(ValueError):te.verify(self.change(entries=lambda items:items+[(path,b'')]))
    def test_link_zip_member(self):
        info=zipfile.ZipInfo('src/link.py');info.create_system=3;info.external_attr=(stat.S_IFLNK|0o777)<<16
        with self.assertRaises(ValueError):te.verify(self.change(entries=lambda items:items+[(info,b'/host')]))
    def test_duplicate_json_and_corrupt_zip(self):
        for raw in (b'not zip',self.raw[:-8],self.change(entries=lambda items:[(n,b'{"kind":"python","kind":"verilog"}') if n=='TEST_PLAN.json' else (n,v) for n,v in items])):
            with self.assertRaises(ValueError):te.verify(raw)
    def test_limits(self):
        with self.assertRaises(ValueError):te.verify(b'x'*(te.MAX_ARCHIVE+1))
        with self.assertRaises(ValueError):te.verify(self.change(entries=lambda items:items+[('src/big.py',b'x'*(te.MAX_BYTES+1))]))
    def test_verilog_plan(self):
        self.w.create('p','tb.v').write_text('module tb; endmodule');self.w.create('p','rtl.v').write_text('module rtl; endmodule')
        raw,m=test_plan.build(self.w,'p',['rtl.v','tb.v'],'verilog',IMAGE)
        self.assertEqual(te.verify(raw)['commands'],m['commands'])
    def test_symlink_file_rejected(self):
        p=self.root/'bundle.zip';p.write_bytes(self.raw);link=self.root/'link.zip'
        try:link.symlink_to(p)
        except OSError:self.skipTest('Symlink unavailable')
        with self.assertRaises(ValueError):te.inspect_file(link)


class BoundedProcess(unittest.TestCase):
    def cmd(self,code,timeout=3,limit=1024):
        return te._bounded_command([sys.executable,'-I','-c',code],dict(os.environ),timeout,limit)
    def test_fixed_process(self):self.assertEqual(self.cmd('print("OK")'),(0,b'OK\n' if os.name!='nt' else b'OK\r\n'))
    def test_output_limit(self):
        with self.assertRaisesRegex(te.ProbeError,'output_limit'):self.cmd('print("x"*100000)')
    def test_timeout(self):
        with self.assertRaisesRegex(te.ProbeError,'timeout'):self.cmd('import time;time.sleep(5)',timeout=.1)


class FakeDocker:
    """Synthetic engine transport, never a real Docker invocation."""
    def __init__(self, fault=None):self.fault=fault;self.calls=[];self.name=None;self.source=None;self.nonce=None;self.started=False
    def meta(self):
        m={'Id':CID,'Image':IMAGE_ID,'Config':{'Labels':{'polyoffice.fixture':self.name},'User':'65534:65534','WorkingDir':'/src','Entrypoint':['python'],'Cmd':['-I','-B','-c',te.FIXTURE,self.nonce]},
           'State':{'Status':'exited' if self.started else 'created','ExitCode':0},
           'HostConfig':{'NetworkMode':'none','ReadonlyRootfs':True,'Privileged':False,'CapDrop':['ALL'],'SecurityOpt':['no-new-privileges=true'],'Memory':536870912,'MemorySwap':536870912,'NanoCpus':1000000000,'PidsLimit':64,'IpcMode':'none','RestartPolicy':{'Name':'no'},'LogConfig':{'Type':'none'},'Tmpfs':{'/tmp':'rw,nosuid,nodev,noexec,size=64m,mode=1777'},'Mounts':[{'Type':'bind','Source':self.source,'Target':'/src','ReadOnly':True}]},
           'Mounts':[{'Type':'bind','Source':self.source,'Destination':'/src','RW':False,'Propagation':'rprivate'}]}
        if self.fault=='policy':m['HostConfig']['NetworkMode']='host'
        if self.fault=='mount':m['Mounts'][0]['Source']='other'
        if self.fault=='extra':m['Mounts'].append({'Type':'volume','Destination':'/other'})
        if self.fault=='post' and self.started:m['HostConfig']['ReadonlyRootfs']=False
        if self.fault=='cleanup_identity':m['Config']['Labels']['polyoffice.fixture']='other'
        return m
    def __call__(self,argv,env,timeout):
        a=argv[5:];self.calls.append(a)
        assert '--host' in argv and 'DOCKER_HOST' not in env and 'OPENAI_API_KEY' not in env
        def reply(v):return 0,json.dumps(v).encode()
        if a[0]=='info':return reply({'OSType':'linux','SecurityOptions':['name=seccomp,profile=default']})
        if a[:2]==['image','inspect']:
            return reply([{'Id':IMAGE_ID,'RepoDigests':[] if self.fault=='image' else [IMAGE],'Os':'linux','Config':{'Volumes':{'/hidden':{}} if self.fault=='volume' else None}}])
        if a[:2]==['container','create']:
            self.name=a[a.index('--name')+1];self.source=a[a.index('--mount')+1].split('source=',1)[1].split(',target=',1)[0]
            self.nonce=a[-1]
            assert (Path(self.source)/'fixture.txt').read_bytes()==self.nonce.encode('ascii')
            if self.fault=='create_timeout':raise te.ProbeError('timeout')
            return 0,CID.encode()+b'\n'
        if a[:2]==['container','inspect']:return reply([self.meta()])
        if a[:2]==['container','start']:
            self.started=True
            if self.fault=='timeout':raise te.ProbeError('timeout')
            return reply({k:(1 if self.fault=='fake_bool' else True) for k in te.CHECK_NAMES})
        if a[:2]==['container','rm']:
            return (1 if self.fault=='cleanup' else 0),b''
        raise AssertionError(a)


class ProbeContract(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.exe=Path(self.tmp.name)/('docker.exe' if os.name=='nt' else 'docker');self.exe.write_bytes(b'not executable')
    def simulate(self,fault=None):
        fake=FakeDocker(fault)
        with patch.object(te,'_bounded_command',side_effect=fake):r=te.probe(self.exe,IMAGE,confirmed=True)
        return r,fake
    def test_consent_and_image_required(self):
        with patch.object(te,'_bounded_command') as run:
            for image,consent in [(IMAGE,False),('python:latest',True)]:
                with self.assertRaises(ValueError):te.probe(self.exe,image,confirmed=consent)
            run.assert_not_called()
    def test_fixture_success_is_not_candidate_acceptance(self):
        r,f=self.simulate();self.assertEqual(r['status'],'fixture_passed');self.assertEqual(r['cleanup'],'removed');self.assertFalse(r['isolation_verified']);self.assertEqual(r['candidate_execution'],'blocked');self.assertTrue(f.started)
        create=next(a for a in f.calls if a[:2]==['container','create'])
        for flag in ('--pull=never','--network=none','--read-only','--cap-drop=ALL','--pids-limit=64','--no-healthcheck','--log-driver=none'):self.assertIn(flag,create)
        self.assertEqual(create[-2],te.FIXTURE);self.assertIn(IMAGE_ID,create)
    def test_reject_wrong_image_and_volumes(self):
        for fault in ('image','volume'):
            with self.subTest(fault=fault):
                r,f=self.simulate(fault);self.assertEqual(r['status'],'blocked');self.assertFalse(f.started);self.assertEqual(len(f.calls),2)
    def test_preflight_mismatch_no_start(self):
        for fault in ('policy','mount','extra'):
            with self.subTest(fault=fault):
                r,f=self.simulate(fault);self.assertEqual(r['reason'],'container_policy_mismatch');self.assertFalse(f.started);self.assertEqual(r['cleanup'],'removed')
    def test_create_timeout_cleanup(self):
        r,f=self.simulate('create_timeout');self.assertEqual(r['reason'],'timeout');self.assertEqual(r['cleanup'],'removed');self.assertFalse(f.started)
    def test_timeout_and_invalid_result(self):
        for fault in ('timeout','fake_bool','post'):
            with self.subTest(fault=fault):
                r,f=self.simulate(fault);self.assertEqual(r['status'],'blocked');self.assertEqual(r['cleanup'],'removed');self.assertTrue(f.started)
    def test_cleanup_failure_does_not_pass(self):
        r,f=self.simulate('cleanup');self.assertEqual(r['status'],'blocked');self.assertEqual(r['cleanup'],'unconfirmed');self.assertEqual(r['container_name'],f.name)
    def test_never_remove_wrong_identity(self):
        r,f=self.simulate('cleanup_identity');self.assertEqual(r['cleanup'],'unconfirmed');self.assertFalse(any(a[:2]==['container','rm'] for a in f.calls));self.assertFalse(f.started)
    def test_mount_path_option_injection(self):
        with self.assertRaises(te.ProbeError):te._create_args(IMAGE_ID,'polyoffice-probe-'+'a'*32,'bad,readonly=false','b'*32)
