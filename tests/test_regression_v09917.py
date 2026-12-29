"""Offline regressions for Antigravity findings. No provider or candidate execution."""
import base64
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from polyoffice.data_guard import reject_credentials
from polyoffice import test_plan, test_execution, release_bundle, fs_atomic
from polyoffice.workspace import Workspace
from tests import test_release_bundle_v09915 as fixtures

IMAGE='local/fixture@sha256:'+'a'*64

class CredentialGuard(unittest.TestCase):
    def test_ordinary_technical_language(self):
        for word in ('implementation','configuration','architecture','verification','authentication','documentation'):
            for prefix in ('basic','Basic','BASIC'):
                with self.subTest(word=word,prefix=prefix):
                    reject_credentials(f'Please add {prefix} {word} to the module.')

    def test_headers_and_valid_standalone_basic(self):
        for raw in (b'u:p', b'fixture:password', b':password', b'fixture:', b'fixture:p\xffss'):
            token=base64.b64encode(raw).decode('ascii')
            for value in (token,token.rstrip('=')):
                with self.subTest(length=len(value)), self.assertRaises(ValueError):
                    reject_credentials('basic '+value)
        for value in ('Authorization: Basic AAAA','authorization : BASIC Zg==','Proxy-Authorization:\tBasic AAAA'):
            with self.subTest(value=value),self.assertRaises(ValueError):reject_credentials(value)

    def test_other_credential_patterns_remain(self):
        for text in ('Bearer '+'a'*32, 'sk-'+'b'*32, 'ghp_'+'c'*32):
            with self.assertRaises(ValueError):reject_credentials(text)

class PlanRegressions(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();self.ws=Workspace(self.root/'work',lambda p:p=='P')
    def put(self,name,text):
        self.ws.create('P',name).write_text(text,encoding='utf-8')
    def test_uppercase_rtl_all_included_and_verified(self):
        self.put('tb.v','module tb; endmodule')
        self.put('ALU.V','// basic implementation\nmodule alu; endmodule')
        self.put('extra.SV','module extra; endmodule')
        self.put('defs.VH','// header')
        raw,manifest=test_plan.build(self.ws,'P',['tb.v','ALU.V','extra.SV','defs.VH'],'verilog',IMAGE)
        cmd=manifest['commands'][0]
        self.assertIn('/src/ALU.V',cmd);self.assertIn('/src/extra.SV',cmd)
        self.assertNotIn('/src/defs.VH',cmd);self.assertEqual(cmd[cmd.index('-I')+1],'/src')
        result=test_execution.verify(raw);self.assertEqual(result['execution'],'blocked')
        self.assertFalse(result['isolation_verified'])
    def test_uppercase_only_rtl(self):
        self.put('tb.v','module tb; endmodule');self.put('ALU.V','module alu; endmodule')
        raw,_=test_plan.build(self.ws,'P',['ALU.V','tb.v'],'verilog',IMAGE)
        self.assertEqual(test_execution.verify(raw)['status'],'not_run')
    def test_old_verilog_command_requires_reexport(self):
        self.put('tb.v','module tb; endmodule');self.put('alu.v','module alu; endmodule')
        raw,manifest=test_plan.build(self.ws,'P',['alu.v','tb.v'],'verilog',IMAGE)
        manifest['commands'][0][2:4]=[]
        buf=io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(raw)) as src,zipfile.ZipFile(buf,'w') as dst:
            for name in src.namelist():
                dst.writestr(name,json.dumps(manifest) if name=='TEST_PLAN.json' else src.read(name))
        with self.assertRaises(ValueError):test_execution.verify(buf.getvalue())
    def test_destination_contract(self):
        self.put('test_core.py','x=1')
        for name in ('plan.txt','NUL.zip','LPT1.zip','plan.zip:stream'):
            with self.subTest(name=name),self.assertRaises(ValueError):
                test_plan.export(self.ws,'P',['test_core.py'],'python',IMAGE,self.root/name,confirmed=True)
        self.assertEqual([p.name for p in self.root.iterdir()],['work'])
    def test_destination_collision_at_publish(self):
        self.put('test_core.py','x=1');target=self.root/'plan.zip'
        original=test_plan.publish_no_overwrite
        def collide(src,dst):
            dst.write_bytes(b'keep');original(src,dst)
        with patch.object(test_plan,'publish_no_overwrite',side_effect=collide),self.assertRaises(FileExistsError):
            test_plan.export(self.ws,'P',['test_core.py'],'python',IMAGE,target,confirmed=True)
        self.assertEqual(target.read_bytes(),b'keep');self.assertFalse(list(self.root.glob('.polyoffice-test-*')))
    def test_uppercase_python_not_discoverable(self):
        self.put('test_core.py','x=1');self.put('test_extra.PY','x=1')
        with self.assertRaises(ValueError):test_plan.build(self.ws,'P',['test_core.py','test_extra.PY'],'python',IMAGE)
    def test_builder_and_verifier_share_file_limit(self):
        mock=Mock();raw=b'x'*(test_plan.MAX_BYTES+1)
        mock.read.return_value=(raw.decode(),hashlib.sha256(raw).hexdigest())
        with self.assertRaises(ValueError):test_plan.build(mock,'P',['test_core.py'],'python',IMAGE)

class RecoveryRegressions(unittest.TestCase):
    def setUp(self):
        self.fx=fixtures.ReleaseBundleTests();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
    def test_inspection_uses_independent_scratch(self):
        report=self.fx.create();scratch=self.fx.root/'scratch';scratch.mkdir()
        original=release_bundle._validate_data
        with patch.object(release_bundle,'_validate_data',wraps=original) as verify:
            self.assertEqual(release_bundle.inspect_pair(self.fx.pair,work_dir=scratch),report)
            self.assertEqual(verify.call_args.args[1],scratch)
        self.assertEqual(list(scratch.iterdir()),[])
    def test_failed_publication_is_retryable(self):
        report=self.fx.create()
        with patch.object(release_bundle,'rename_no_overwrite',side_effect=OSError('fixture')),self.assertRaises(OSError):self.fx.recover(report)
        self.assertFalse(self.fx.dest.exists());self.assertFalse(list(self.fx.root.glob('.polyoffice-recover-stage-*')))
        self.assertEqual(self.fx.recover(report)['status'],'RECOVERED_COPY_ONLY')
    def test_late_empty_destination_is_not_replaced(self):
        report=self.fx.create();original=fs_atomic.rename_no_overwrite
        def collide(src,dst):
            dst.mkdir();original(src,dst)
        with patch.object(release_bundle,'rename_no_overwrite',side_effect=collide),self.assertRaises(OSError):self.fx.recover(report)
        self.assertEqual(list(self.fx.dest.iterdir()),[])
        self.assertFalse(list(self.fx.root.glob('.polyoffice-recover-stage-*')))
    def test_restore_once_and_no_active_change(self):
        report=self.fx.create();original=release_bundle.backup.restore_backup
        with patch.object(release_bundle.backup,'restore_backup',wraps=original) as restore:
            marker=self.fx.recover(report)
        self.assertEqual(restore.call_count,1);self.assertFalse(marker['active_release_changed']);self.assertFalse(marker['release_approved'])
