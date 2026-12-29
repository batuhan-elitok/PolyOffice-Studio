"""Offline targeted regressions for v0.9.9.10 audit fixes."""
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, patch
import zipfile
import zlib

from polyoffice import backup_bundle as backup, selfdev, workspace, plan, codex_probe
from polyoffice.conversations import Blocked
from polyoffice.live_runtime import LiveBlocked
from tests.test_selfdev import BASE, base_zip, candidate


class ArchiveBounds(unittest.TestCase):
    def test_bounded_read_and_declared_length(self):
        info = zipfile.ZipInfo('x')
        info.file_size = 2
        z = Mock()
        stream = MagicMock()
        stream.__enter__.return_value = stream
        z.open.return_value = stream
        stream.read.return_value = b'ab'
        self.assertEqual(backup._bounded_member(z, info, 2), b'ab')
        stream.read.assert_called_once_with(3)
        for content in (b'a', b'abc'):
            stream.read.return_value = content
            with self.assertRaises(ValueError):
                backup._bounded_member(z, info, 2)

    def test_no_read_when_declared_exceeds_budget(self):
        info = zipfile.ZipInfo('x')
        info.file_size = 3
        z = Mock()
        with self.assertRaises(ValueError):
            backup._bounded_member(z, info, 2)
        z.open.assert_not_called()

    def test_bad_deflate_is_structured_error(self):
        info = zipfile.ZipInfo('x')
        info.file_size = 1
        z = Mock()
        z.open.side_effect = zlib.error('bad compressed data')
        with self.assertRaisesRegex(ValueError, 'Bozuk ZIP'):
            backup._bounded_member(z, info, 1)

    def test_real_backup_loader_does_not_use_zip_read(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / 'x.zip'
            content = {'demo.sqlite': b'x', 'live-office.sqlite': b'y'}
            manifest = {'format': backup.FORMAT, 'directories': ['workspaces'],
                        'files': {k: {'size': len(v), 'sha256': backup._sha(v)} for k,v in content.items()}}
            with zipfile.ZipFile(p, 'w', compression=zipfile.ZIP_DEFLATED) as z:
                z.writestr(backup.MANIFEST, json.dumps(manifest))
                for k,v in content.items(): z.writestr(k,v)
            # Only archive parsing; real database schema validated separately during restore.
            with patch.object(zipfile.ZipFile, 'read', side_effect=AssertionError('unbounded read')):
                self.assertEqual(backup._load(p), (['workspaces'], content))

    def test_selfdev_corrupt_stream_rejected(self):
        raw = base_zip()
        with patch.object(zipfile.ZipFile, 'open', side_effect=zlib.error('bad')):
            with self.assertRaisesRegex(ValueError, 'Bozuk kaynak ZIP'):
                selfdev.members(raw)


class TrustRoot(unittest.TestCase):
    def test_protected_existing_files_and_new_names(self):
        for name in ('spending.py', 'vault.py', 'selfdev.py', 'windows_isolation.py', 'secure_runtime.py', '__init__.py', 'OAUTH.PY'):
            with self.subTest(name=name):
                path = 'polyoffice/' + name
                base = {**BASE, path: b'X=1\n'}
                with self.assertRaises(ValueError):
                    selfdev.inspect(base_zip(base), candidate(base=base, changes={path: b'X=2\n'}))
        with self.assertRaisesRegex(ValueError, 'Güven kökü'):
            selfdev.inspect(base_zip(), candidate(changes={'polyoffice/spending.py': b'X=2\n'}))

    def test_unmodified_trust_root_preserved(self):
        base = {**BASE, 'polyoffice/spending.py': b'X=1\n'}
        report, files = selfdev.inspect(base_zip(base), candidate(base=base))
        self.assertEqual(files['polyoffice/spending.py'], b'X=1\n')
        self.assertFalse(report['release_approved'])


class WorkspaceSafety(unittest.TestCase):
    def test_windows_device_aliases(self):
        for name in ('CONIN$', 'CONOUT$.txt', 'CON .txt', 'NUL .md', 'COM¹ .txt', 'nested/LPT1 .v'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                workspace.components(name)
        self.assertEqual(workspace.components('console.txt'), ['console.txt'])

    def test_read_and_import_external_hardlink_blocked(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t).resolve()
            w = workspace.Workspace(root/'ws', lambda _:True)
            source = root/'outside.txt';source.write_text('private')
            target = w.root('p')/'link.txt'
            try: os.link(source,target)
            except OSError: self.skipTest('Hardlinks unavailable')
            with self.assertRaises(ValueError): w.read('p','link.txt')
            with self.assertRaises(ValueError): w.import_file('p',source,'copy.txt')
            self.assertFalse((w.root('p')/'copy.txt').exists())
            self.assertEqual(source.read_text(),'private')

    def test_symlink_ancestor_rejected_before_creation(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve(); outside=root/'real';outside.mkdir()
            alias=root/'alias'
            try: alias.symlink_to(outside,target_is_directory=True)
            except OSError: self.skipTest('Symlinks unavailable')
            with self.assertRaises(ValueError): workspace.Workspace(alias/'nested', lambda _:True)
            self.assertFalse((outside/'nested').exists())


class ProviderMetadata(unittest.TestCase):
    def test_missing_efforts_does_not_authorize_default(self):
        rpc=Mock();rpc.call.return_value={'data':[{'id':'unknown'},{'id':'known','supportedReasoningEfforts':[{'reasoningEffort':'low'}]}]}
        self.assertEqual(plan.effort_catalog(rpc),{'unknown':set(),'known':{'low'}})

    def test_invalid_effort_types_and_duplicate_ids(self):
        for rows in ([{'id':'m','supportedReasoningEfforts':None}], [{'id':'m','supportedReasoningEfforts':[{}]}], [{'id':'m'},{'id':'m'}], [None]):
            with self.subTest(rows=rows):
                rpc=Mock();rpc.call.return_value={'data':rows}
                with self.assertRaisesRegex(Blocked,'invalid_model_catalog'): plan.effort_catalog(rpc)

    def test_common_discovery_unavailable(self):
        with patch('polyoffice.cli_runtime.executable',side_effect=LiveBlocked('not installed')) as detect:
            self.assertEqual(codex_probe.probe(False)['initialize']['reason'],'codex_missing')
            with self.assertRaisesRegex(Blocked,'codex_unavailable'):
                with plan.subscription_server(Path('.'),{},'fake'): self.fail('server started')
            self.assertEqual(detect.call_count,2)
