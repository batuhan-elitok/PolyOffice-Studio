"""Regression coverage for the operator-only probe and test ZIP selection."""
import json
import os
from pathlib import Path, PureWindowsPath
import stat
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from polyoffice import test_execution as te
from tests.test_execution_v09916 import FakeDocker, IMAGE, IMAGE_ID


class MountAndEngine(unittest.TestCase):
    def test_windows_drive_translation(self):
        p=PureWindowsPath(r'C:\Users\Local\source')
        self.assertTrue(te._same_mount_source(r'c:\users\local\source',p,windows=True))
        self.assertTrue(te._same_mount_source('/run/desktop/mnt/host/c/Users/Local/source',p,windows=True,translated=True))
        self.assertFalse(te._same_mount_source('/run/desktop/mnt/host/c/Users/Local/source',p,windows=True))
        for bad in ('/run/desktop/mnt/host/d/Users/Local/source','/run/desktop/mnt/host/c/Users/Local/../Local/source', '/mnt/c/Users/Local/source',r'C:\Users\Local\source\extra',r'\\host\share\source'):
            with self.subTest(bad=bad):self.assertFalse(te._same_mount_source(bad,p,windows=True,translated=True))

    def test_linux_exact_case(self):
        for bad in ('/tmp/SOURCE','/tmp/x/../source','/tmp/source/'):
            self.assertFalse(te._same_mount_source(bad,'/tmp/source',windows=False))
        self.assertTrue(te._same_mount_source('/tmp/source','/tmp/source',windows=False))

    def test_seccomp_default_and_builtin(self):
        for profile in ('default','builtin'):
            te._engine_security(json.dumps({'OSType':'linux','SecurityOptions':['name=seccomp,profile='+profile]}).encode(),False)
        for opts in ([],['name=seccomp,profile=unconfined'],['name=seccomp,profile=builtin','name=seccomp,profile=unconfined']):
            with self.assertRaises(te.ProbeError):te._engine_security(json.dumps({'OSType':'linux','SecurityOptions':opts}).encode(),False)

    def test_rootless_requires_cgroup_v2_systemd(self):
        info={'OSType':'linux','SecurityOptions':['name=seccomp,profile=builtin','name=rootless'],'CgroupVersion':'2','CgroupDriver':'systemd'}
        te._engine_security(json.dumps(info).encode(),True)
        for key,value in [('CgroupVersion','1'),('CgroupDriver','none'),('SecurityOptions',['name=seccomp,profile=builtin'])]:
            with self.assertRaises(te.ProbeError):te._engine_security(json.dumps(dict(info,**{key:value})).encode(),True)

    @unittest.skipUnless(os.name=='posix' and hasattr(os,'geteuid'),'Linux contract')
    def test_rootless_socket_identity(self):
        uid=1234
        def check(path):return SimpleNamespace(st_uid=uid,st_mode=(stat.S_IFSOCK|0o600) if path.name=='docker.sock' else (stat.S_IFDIR|0o700))
        with patch.object(te.sys,'platform','linux'),patch.object(te.os,'geteuid',return_value=uid),patch.object(te,'_check_ancestors'),patch.object(te,'_check',side_effect=check):
            self.assertEqual(te._engine_host(True),'unix:///run/user/1234/docker.sock')
        with patch.object(te.sys,'platform','linux'),patch.object(te.os,'geteuid',return_value=uid),patch.object(te,'_check_ancestors'),patch.object(te,'_check',return_value=SimpleNamespace(st_uid=0,st_mode=stat.S_IFSOCK|0o600)):
            with self.assertRaises(ValueError):te._engine_host(True)

    def test_nonce_and_work_dir(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);exe=root/('docker.exe' if os.name=='nt' else 'docker');exe.write_bytes(b'fixture only')
            scratch=root/'scratch';scratch.mkdir();nonces=[]
            for _ in range(2):
                fake=FakeDocker()
                with patch.object(te,'_bounded_command',side_effect=fake):r=te.probe(exe,IMAGE,confirmed=True,work_dir=scratch)
                self.assertEqual(r['status'],'fixture_passed');self.assertEqual(r['candidate_execution'],'blocked');self.assertFalse(r['isolation_verified'])
                self.assertEqual(Path(fake.source).parent.parent,scratch);nonces.append(fake.nonce)
                self.assertEqual(list(scratch.iterdir()),[])
            self.assertNotEqual(*nonces)
            with patch.object(te,'_bounded_command') as call:
                with self.assertRaises(ValueError):te.probe(exe,IMAGE,confirmed=True,work_dir=root/'missing')
                call.assert_not_called()

    def test_nonce_metadata_mismatch(self):
        fake=FakeDocker();fake.name='polyoffice-probe-'+'a'*32;fake.source=str(Path.cwd());fake.nonce='b'*32
        self.assertTrue(te._container_ok(fake.meta(),IMAGE_ID,fake.name,fake.source,fake.nonce))
        self.assertFalse(te._container_ok(fake.meta(),IMAGE_ID,fake.name,fake.source,'c'*32))


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','opt-in Tk UI')
class TestPickerUI(unittest.TestCase):
    def test_real_listbox_preserves_commas_and_kind(self):
        import tkinter as tk
        from tkinter import ttk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        with tempfile.TemporaryDirectory() as t:
            a=Desktop(tk.Tk(),DemoOffice(Path(t)/'demo.sqlite'))
            try:
                p=a.project.get()
                for name in ('test_x.py','helper,one.py','tb.v','ALU.V','notes.txt'):
                    a.workspace.create(p,name)
                a.test_images['python']=[IMAGE]
                def descendants(w):
                    for child in w.winfo_children():
                        yield child;yield from descendants(child)
                def choose(dialog,listing):
                    names=listing.get(0,'end')
                    self.assertIn('helper,one.py',names);self.assertNotIn('ALU.V',names)
                    for name in ('test_x.py','helper,one.py'):listing.selection_set(names.index(name))
                    btn=next(w for w in descendants(dialog) if isinstance(w,ttk.Button) and w.cget('text')=='Devam')
                    btn.invoke()
                with patch.object(a,'show_dialog',side_effect=choose):result=a.test_bundle_selection(p)
                self.assertEqual(set(result['paths']),{'test_x.py','helper,one.py'});self.assertEqual(result['image'],IMAGE)
            finally:a.close()
