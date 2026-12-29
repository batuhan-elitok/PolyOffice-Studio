"""Managed workspace regression tests. No real account or network."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from polyoffice.workspace import Workspace,MAX_BYTES,components

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.w=Workspace(self.base/'workspaces',lambda p:p in ('one','two'))
    def test_create_nested_read_save_and_reopen(self):
        self.w.create('one','rtl',True);self.w.create('one','rtl/core.v')
        text,digest=self.w.read('one','rtl/core.v');self.assertEqual(text,'')
        self.w.save('one','rtl/core.v','module core;\nendmodule\n',digest)
        reopened=Workspace(self.base/'workspaces',lambda p:True)
        self.assertIn('endmodule',reopened.read('one','rtl/core.v')[0]);self.assertEqual(reopened.entries('one'),[('rtl',True),('rtl/core.v',False)])
    def test_project_separation_and_missing_project(self):
        self.w.create('one','a.txt');self.assertEqual(self.w.entries('two'),[])
        with self.assertRaises(ValueError):self.w.read('two','a.txt')
        with self.assertRaises(LookupError):self.w.root('absent')
    def test_traversal_absolute_windows_names(self):
        for name in ('../evil','a/../b','/tmp/evil','C:/secret','a\\b','foo//bar','CON','aux.txt','a/COM1','bad.','bad ','a:stream','.', 'x\x00y'):
            with self.subTest(name=name),self.assertRaises(ValueError):self.w.path('one',name)
    def test_no_overwrite_create_or_import(self):
        p=self.w.create('one','note.txt');p.write_text('original',encoding='utf-8')
        with self.assertRaises(FileExistsError):self.w.create('one','note.txt')
        source=self.base/'source.txt';source.write_text('other',encoding='utf-8')
        with self.assertRaises(FileExistsError):self.w.import_file('one',source,'note.txt')
        self.assertEqual(p.read_text(),'original');self.w.import_file('one',source,'copied.txt');self.assertEqual(self.w.read('one','copied.txt')[0],'other')
    def test_conflicting_external_edit_preserved(self):
        p=self.w.create('one','x.txt');_,digest=self.w.read('one','x.txt');p.write_text('external',encoding='utf-8')
        with self.assertRaises(ValueError):self.w.save('one','x.txt','mine',digest)
        self.assertEqual(p.read_text(),'external')
    def test_binary_and_size_limits(self):
        p=self.w.create('one','bin');p.write_bytes(b'\0a');self.assertRaises(ValueError,self.w.read,'one','bin')
        p.write_bytes(b'\xff');self.assertRaises(ValueError,self.w.read,'one','bin')
        p.write_bytes(b'a'*(MAX_BYTES+1));self.assertRaises(ValueError,self.w.read,'one','bin')
        q=self.w.create('one','a.txt');_,digest=self.w.read('one','a.txt');self.assertRaises(ValueError,self.w.save,'one','a.txt','a'*(MAX_BYTES+1),digest);self.assertEqual(q.read_bytes(),b'')
    def test_symlink_escape(self):
        outside=self.base/'outside';outside.mkdir();(outside/'secret.txt').write_text('secret')
        link=self.w.root('one')/'link'
        try:link.symlink_to(outside,target_is_directory=True)
        except (OSError,NotImplementedError):self.skipTest('Symlinks unavailable in this environment')
        self.assertNotIn(('link',True),self.w.entries('one'))
        self.assertRaises(ValueError,self.w.read,'one','link/secret.txt');self.assertRaises(ValueError,self.w.create,'one','link/new.txt');self.assertFalse((outside/'new.txt').exists())
    def test_save_failure_preserves_original_and_cleans_tmp(self):
        p=self.w.create('one','a.txt');_,digest=self.w.read('one','a.txt')
        with patch('polyoffice.workspace.os.replace',side_effect=OSError('test')):
            with self.assertRaises(OSError):self.w.save('one','a.txt','new',digest)
        self.assertEqual(p.read_bytes(),b'');self.assertEqual(self.w.entries('one'),[('a.txt',False)])
