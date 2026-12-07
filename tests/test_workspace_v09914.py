import os
import tempfile
import unittest
import hashlib
import io
import json
import zipfile
from pathlib import Path
from unittest.mock import patch
from polyoffice.workspace import Workspace
from polyoffice.test_plan import build,export

IMAGE='local/python@sha256:'+'a'*64

class WorkspaceMutations(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.w=Workspace(self.base/'workspaces',lambda p:p in ('one','two'))
    def test_move_preserves_bytes_and_project(self):
        f=self.w.create('one','a.v');f.write_bytes(b'abc\r\n');self.w.create('one','rtl',True)
        target=self.w.rename('one','a.v','rtl/b.v',confirmed=True)
        self.assertEqual(target.read_bytes(),b'abc\r\n');self.assertFalse(f.exists());self.assertEqual(self.w.entries('two'),[])
    def test_confirmation_and_collision(self):
        a=self.w.create('one','a');b=self.w.create('one','b');b.write_text('keep')
        with self.assertRaises(ValueError):self.w.rename('one','a','c')
        with self.assertRaises(ValueError):self.w.delete('one','a')
        with self.assertRaises(FileExistsError):self.w.rename('one','a','b',confirmed=True)
        self.assertTrue(a.exists());self.assertEqual(b.read_text(),'keep')
    def test_destination_appears_after_check(self):
        from polyoffice import workspace
        source=self.w.create('one','a');source.write_text('original');target=self.w.root('one')/'b';original=workspace._check
        calls=0
        def check(path):
            nonlocal calls
            result=original(path)
            if path==target:
                calls+=1
                if calls==2:target.write_text('concurrent');return None
            return result
        with patch('polyoffice.workspace._check',side_effect=check),self.assertRaises(FileExistsError):
            self.w.rename('one','a','b',confirmed=True)
        self.assertEqual(source.read_text(),'original');self.assertEqual(target.read_text(),'concurrent')
    def test_empty_directory_only(self):
        self.w.create('one','dir',True);self.w.rename('one','dir','new',confirmed=True)
        self.w.create('one','new/a');
        with self.assertRaises(ValueError):self.w.rename('one','new','other',confirmed=True)
        with self.assertRaises(ValueError):self.w.delete('one','new',confirmed=True)
        self.w.delete('one','new/a',confirmed=True);self.w.delete('one','new',confirmed=True)
        self.assertEqual(self.w.entries('one'),[])
    def test_hidden_staging_and_traversal(self):
        a=self.w.create('one','.polyoffice-candidate-a')
        with self.assertRaises(ValueError):self.w.delete('one',a.name,confirmed=True)
        with self.assertRaises(ValueError):self.w.rename('one',a.name,'b',confirmed=True)
        b=self.w.create('one','b')
        for path in ('../escape','.polyoffice-stage','NUL.txt','/absolute'):
            with self.assertRaises(ValueError):self.w.rename('one','b',path,confirmed=True)
        self.assertTrue(a.exists());self.assertTrue(b.exists())
    def test_binary_delete(self):
        f=self.w.create('one','binary');f.write_bytes(b'\0\xff');self.w.delete('one','binary',confirmed=True);self.assertFalse(f.exists())
    def test_hardlink_rejected(self):
        f=self.w.create('one','a');out=self.base/'external'
        try:os.link(f,out)
        except OSError:self.skipTest('Hardlinks unavailable')
        with self.assertRaises(ValueError):self.w.delete('one','a',confirmed=True)
        with self.assertRaises(ValueError):self.w.rename('one','a','b',confirmed=True)
        self.assertTrue(out.exists());self.assertTrue(f.exists())
    def test_symlink_rejected(self):
        outside=self.base/'outside';outside.write_text('keep');link=self.w.root('one')/'link'
        try:link.symlink_to(outside)
        except OSError:self.skipTest('Symlinks unavailable')
        with self.assertRaises(ValueError):self.w.delete('one','link',confirmed=True)
        with self.assertRaises(ValueError):self.w.rename('one','link','b',confirmed=True)
        self.assertEqual(outside.read_text(),'keep')

class TestBundle(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.w=Workspace(self.base/'workspaces',lambda p:p=='one')
        self.put('test_core.py','import unittest\nclass T(unittest.TestCase):\n def test_ok(self): self.assertEqual(1,1)\n')
    def put(self,name,text):self.w.create('one',name).write_text(text,encoding='utf-8')
    def test_manifest_and_exact_bytes(self):
        self.put('core.py','raise RuntimeError("must not run")\n')
        raw,m=build(self.w,'one',['test_core.py','core.py'],'python',IMAGE)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(set(z.namelist()),{'src/core.py','src/test_core.py','TEST_PLAN.json'})
            self.assertEqual(json.loads(z.read('TEST_PLAN.json')),m)
            for p,d in m['files'].items():self.assertEqual(hashlib.sha256(z.read('src/'+p)).hexdigest(),d)
        self.assertEqual(m['status'],'not_run');self.assertFalse(m['isolation_verified']);self.assertEqual(m['policy']['network'],'none');self.assertEqual(m['policy']['pull'],'never')
    def test_verilog_plan(self):
        self.put('tb.v','module tb; endmodule');self.put('core.v','module core; endmodule')
        _,m=build(self.w,'one',['tb.v','core.v'],'verilog',IMAGE)
        self.assertEqual(m['commands'][1],['vvp','/tmp/test.vvp']);self.assertIn('/src/core.v',m['commands'][0])
    def test_invalid_inputs(self):
        for paths,kind,image in [([], 'python',IMAGE),(['test_core.py'],'python','python:latest'),(['test_core.py','test_core.py'],'python',IMAGE),(['../x.py'],'python',IMAGE),(['test_core.py'],'verilog',IMAGE),(['test_core.py'],'bad',IMAGE)]:
            with self.subTest(paths=paths,kind=kind),self.assertRaises(ValueError):build(self.w,'one',paths,kind,image)
    def test_secret_and_invalid_syntax(self):
        self.put('bad.py','def :');self.put('token.py','x=1');self.put('other.py','x="sk-'+('a'*35)+'"')
        for p in ('bad.py','token.py','other.py'):
            with self.assertRaises(ValueError):build(self.w,'one',['test_core.py',p],'python',IMAGE)
    def test_export_no_overwrite(self):
        out=self.base/'plan.zip'
        with self.assertRaises(ValueError):export(self.w,'one',['test_core.py'],'python',IMAGE,out)
        self.assertFalse(out.exists())
        result=export(self.w,'one',['test_core.py'],'python',IMAGE,out,confirmed=True)
        self.assertEqual(result['archive_sha256'],hashlib.sha256(out.read_bytes()).hexdigest())
        with self.assertRaises(FileExistsError):export(self.w,'one',['test_core.py'],'python',IMAGE,out,confirmed=True)
    def test_source_change_rejected(self):
        original=self.w.read;counter=0
        def read(*args):
            nonlocal counter
            counter+=1
            if counter==2:self.w.path('one','test_core.py').write_text('x=2')
            return original(*args)
        with patch.object(self.w,'read',side_effect=read),self.assertRaises(ValueError):build(self.w,'one',['test_core.py'],'python',IMAGE)

@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in: desktop display required')
class WorkspaceMutationUI(unittest.TestCase):
    def test_context_mutations_and_open_editor_guard(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        with tempfile.TemporaryDirectory() as t:
            a=Desktop(tk.Tk(),DemoOffice(Path(t)/'demo.sqlite'))
            try:
                p=a.project.get();a.workspace.create(p,'a.py');a.refresh_files(True);a.open_file('a.py')
                with patch('polyoffice.desktop.messagebox.askyesno',return_value=True),self.assertRaises(ValueError):a.delete_entry('a.py')
                self.assertTrue(a.workspace.path(p,'a.py').exists());a.close_editor((p,'a.py'))
                with patch('polyoffice.desktop.simpledialog.askstring',return_value='b.py'),patch('polyoffice.desktop.messagebox.askyesno',return_value=True):a.rename_entry('a.py')
                self.assertTrue(a.files.exists('b.py'))
                with patch('polyoffice.desktop.messagebox.askyesno',return_value=False):a.delete_entry('b.py')
                self.assertTrue(a.files.exists('b.py'))
                with patch('polyoffice.desktop.messagebox.askyesno',return_value=True):a.delete_entry('b.py')
                self.assertFalse(a.files.exists('b.py'))
            finally:a.close()
    def test_live_job_blocks_file_mutation_and_test_export(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        from polyoffice.live_runtime import LiveBlocked
        with tempfile.TemporaryDirectory() as t:
            a=Desktop(tk.Tk(),DemoOffice(Path(t)/'demo.sqlite'))
            try:
                p=a.project.get();a.workspace.create(p,'test_x.py').write_text('x=1')
                ledger=a.live_panel.ledger
                ledger.db.execute("INSERT INTO live_job VALUES(?,?,?,?,?,?,?,?,?,?)",('pending',p,'mock','goal','[]',0,'','uncertain',0,''))
                with patch('polyoffice.desktop.messagebox.askyesno',return_value=True),self.assertRaises(LiveBlocked):a.delete_entry('test_x.py')
                self.assertTrue(a.workspace.path(p,'test_x.py').exists())
                # Export is read-only with respect to the project, but explicitly approved.
                out=Path(t)/'plan.zip'
                with patch.object(a,'test_bundle_selection',return_value={'paths':['test_x.py'],'kind':'python','image':IMAGE}),patch('polyoffice.desktop.filedialog.asksaveasfilename',return_value=str(out)),patch('polyoffice.desktop.messagebox.askyesno',return_value=True),patch('polyoffice.desktop.messagebox.showinfo'):
                    a.prepare_test_bundle()
                self.assertTrue(out.is_file());self.assertEqual(ledger.get('pending')['state'],'uncertain')
            finally:a.close()
