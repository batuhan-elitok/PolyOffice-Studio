"""Pairing and recovery regressions; no execution of supplied source or model calls."""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from polyoffice import backup_bundle as backup, release_bundle as release, selfdev
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.workspace import Workspace
from tests.test_selfdev import BASE, base_zip, candidate, archive


class ReleaseBundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.data = self.root / 'original'
        self.data.mkdir()
        demo = DemoOffice(self.data / 'demo.sqlite')
        try:
            demo.create_project('P')
            demo.seed_team('P')
        finally:
            demo.close()
        live = LiveOffice(self.data / 'live-office.sqlite')
        live.close()
        ws = Workspace(self.data / 'workspaces', lambda p: p == 'P')
        self.file = ws.create('P', 'rtl.v')
        self.file.write_bytes(b'original\r\n')
        ws.create('P', 'empty', True)
        (self.data / 'accounts.dpapi').write_bytes(b'sentinel, not actual credentials')
        self.src = self.root / 'source.zip'
        self.src.write_bytes(base_zip())
        self.bak = self.root / 'data.zip'
        backup.create_backup(self.data, self.bak, closed=True)
        self.pair = self.root / 'pair.zip'
        self.dest = self.root / 'copy'

    def create(self, **kw):
        return release.create_pair(self.src, self.bak, self.pair, confirmed=True, **kw)

    def recover(self, report, **kw):
        return release.recover_pair(self.pair, self.dest, expected_pair=report['pair_sha256'], confirmed=True, **kw)

    def evidence(self, log=b'synthetic external test log\n'):
        source = release.source_tree(self.src.read_bytes())
        return {'source_sha256': source['archive_sha256'], 'tree_sha256': source['tree_sha256'],
                'log_sha256': selfdev.sha(log), 'passed': 10, 'failed': 0, 'skipped': 1}, log

    def rewrite_pair(self, change):
        with zipfile.ZipFile(self.pair) as z:
            items = {p: z.read(p) for p in z.namelist()}
        change(items)
        with zipfile.ZipFile(self.pair, 'w', compression=zipfile.ZIP_STORED) as z:
            for name, raw in items.items():
                z.writestr(name, raw)

    def test_roundtrip_actual_databases_and_workspace(self):
        report = self.create()
        self.assertEqual(release.inspect_pair(self.pair), report)
        self.assertEqual(report['test_evidence'], 'not_run')
        # Change the live workspace AFTER capture. Recovery uses old paired bytes.
        self.file.write_bytes(b'new live content')
        original_db = (self.data / 'demo.sqlite').read_bytes()
        result = self.recover(report)
        self.assertEqual(result['status'], 'RECOVERED_COPY_ONLY')
        self.assertFalse(result['active_release_changed'])
        self.assertEqual(self.file.read_bytes(), b'new live content')
        self.assertEqual((self.data / 'demo.sqlite').read_bytes(), original_db)
        self.assertEqual((self.dest / 'source.zip').read_bytes(), self.src.read_bytes())
        self.assertEqual((self.dest / 'data.zip').read_bytes(), self.bak.read_bytes())
        copied = self.dest / 'data' / self.file.relative_to(self.data)
        self.assertEqual(copied.read_bytes(), b'original\r\n')
        self.assertTrue(copied.with_name('empty').is_dir())
        self.assertFalse((self.dest / 'data/accounts.dpapi').exists())
        self.assertEqual(json.loads((self.dest / release.RECOVERY).read_bytes()), result)
        with contextlib.closing(sqlite3.connect(self.dest / 'data/demo.sqlite')) as db:
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0], 'ok')
            self.assertEqual(db.execute('SELECT name FROM demo_project').fetchone()[0], 'P')

    def test_two_pairs_rollback_uses_selected_source_and_data(self):
        old = self.create()
        self.file.write_bytes(b'next')
        newer_src = self.root / 'new.zip'
        newer_src.write_bytes(base_zip({**BASE, 'polyoffice/fixture.py': b'VALUE=2\n'}))
        newer_bak = self.root / 'newdata.zip'
        backup.create_backup(self.data, newer_bak, closed=True)
        newer_pair = self.root / 'newpair.zip'
        newer = release.create_pair(newer_src, newer_bak, newer_pair, confirmed=True)
        self.assertNotEqual(old['pair_sha256'], newer['pair_sha256'])
        release.recover_pair(newer_pair, self.root / 'next', expected_pair=newer['pair_sha256'], confirmed=True)
        self.recover(old)
        self.assertEqual((self.dest / 'source.zip').read_bytes(), self.src.read_bytes())
        self.assertEqual((self.root / 'next/source.zip').read_bytes(), newer_src.read_bytes())
        rel = self.file.relative_to(self.data)
        self.assertEqual((self.dest / 'data' / rel).read_bytes(), b'original\r\n')
        self.assertEqual((self.root / 'next/data' / rel).read_bytes(), b'next')

    def test_confirmation_and_wrong_pair(self):
        with self.assertRaises(ValueError):
            release.create_pair(self.src, self.bak, self.pair)
        report = self.create()
        for expected, confirmed in [(report['pair_sha256'], False), ('f'*64, True), ('wrong', True)]:
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                release.recover_pair(self.pair, self.dest, expected_pair=expected, confirmed=confirmed)
        self.assertFalse(self.dest.exists())

    def test_existing_targets_preserved(self):
        self.pair.write_bytes(b'existing')
        with self.assertRaises(FileExistsError): self.create()
        self.assertEqual(self.pair.read_bytes(), b'existing')
        self.pair.unlink()
        report = self.create()
        self.dest.mkdir()
        sentinel = self.dest / 'keep'
        sentinel.write_bytes(b'keep')
        with self.assertRaises(FileExistsError): self.recover(report)
        self.assertEqual(sentinel.read_bytes(), b'keep')

    def test_source_comparison_added_removed_modified(self):
        modified = {**BASE, 'polyoffice/fixture.py': b'VALUE=3\n', 'docs/new.md': b'notes'}
        del modified['polyoffice/reference.py']
        result = release.compare_sources(self.src.read_bytes(), base_zip(modified))
        changes = {r['path']: r for r in result['changes']}
        self.assertEqual(changes['docs/new.md']['kind'], 'added')
        self.assertEqual(changes['polyoffice/reference.py']['kind'], 'removed')
        self.assertTrue(changes['polyoffice/fixture.py']['runtime_or_launcher'])
        self.assertEqual(result['authorization'], 'none')

    def test_preview_is_inert_and_matches_embedded_review(self):
        marker = self.root / 'should-not-exist'
        code = f'from pathlib import Path\nPath({str(marker)!r}).touch()\n'.encode()
        change = candidate(changes={'polyoffice/fixture.py': code})
        review, _ = selfdev.inspect(self.src.read_bytes(), change)
        preview = self.root / 'preview.zip'
        selfdev.prepare(self.src.read_bytes(), change, review['review_sha256'], preview)
        self.src = preview
        report = self.create()
        self.assertEqual(report['source']['kind'], 'selfdev_preview_claim')
        self.recover(report)
        self.assertFalse(marker.exists())
        self.assertFalse(report['release_approved'])

    def test_tampered_preview_rejected(self):
        change = candidate()
        review, _ = selfdev.inspect(self.src.read_bytes(), change)
        preview = self.root / 'preview.zip'
        selfdev.prepare(self.src.read_bytes(), change, review['review_sha256'], preview)
        items = selfdev.members(preview.read_bytes())
        name = next(p for p in items if p.endswith('/polyoffice/fixture.py'))
        items[name] = b'VALUE=999\n'
        with self.assertRaises(ValueError): release.source_tree(archive(list(items.items())))

    def test_external_test_claim_never_authorizes(self):
        claim, log = self.evidence()
        report = self.create(claim=claim, log=log)
        self.assertEqual(report['test_evidence'], 'unverified_external_claim')
        self.assertFalse(report['isolation_verified'])
        self.assertFalse(report['release_approved'])
        self.assertEqual(release.inspect_pair(self.pair), report)
        self.recover(report)
        self.assertEqual((self.dest / 'test-log.txt').read_bytes(), log)

    def test_mismatched_claim_and_invalid_counts(self):
        claim, log = self.evidence()
        for key, value in [('source_sha256','a'*64), ('tree_sha256','b'*64), ('log_sha256','c'*64),
                           ('passed',True), ('failed',-1), ('skipped',1000001), ('extra', 'x')]:
            with self.subTest(key=key), self.assertRaises(ValueError): self.create(claim={**claim, key:value}, log=log)
        self.assertFalse(self.pair.exists())

    def test_log_credential_pattern_and_missing_claim(self):
        claim, log = self.evidence(b'key=sk-' + b'a'*35)
        with self.assertRaises(ValueError): self.create(claim=claim, log=log)
        with self.assertRaises(ValueError): self.create(log=b'log')
        self.assertFalse(self.pair.exists())

    def test_tampered_data_member_rejected(self):
        report = self.create()
        self.rewrite_pair(lambda x: x.update({'data.zip': b'bad'}))
        with self.assertRaises(ValueError): self.recover(report)
        self.assertFalse(self.dest.exists())

    def test_rehashed_but_invalid_database_archive_rejected(self):
        self.create()
        bad = b'not a backup zip'
        self.rewrite_pair(lambda x: x.update({'data.zip': bad, release.MANIFEST: selfdev.canonical(release._manifest(x['source.zip'], bad))}))
        with self.assertRaises(zipfile.BadZipFile): release.inspect_pair(self.pair)
        with self.assertRaises(zipfile.BadZipFile):
            release.recover_pair(self.pair, self.dest, expected_pair=release._manifest(self.src.read_bytes(), bad)['pair_sha256'], confirmed=True)
        self.assertFalse(self.dest.exists())

    def test_forged_release_approval_rejected(self):
        report = self.create()
        def forge(items):
            r = json.loads(items[release.MANIFEST]); r.pop('pair_sha256')
            r['release_approved'] = True
            r['pair_sha256'] = selfdev.sha(selfdev.canonical(r))
            items[release.MANIFEST] = selfdev.canonical(r)
        self.rewrite_pair(forge)
        with self.assertRaises(ValueError): release.inspect_pair(self.pair)
        with self.assertRaises(ValueError): self.recover(report)

    def test_extra_member_rejected(self):
        self.create()
        self.rewrite_pair(lambda x: x.update({'../escape':b'bad'}))
        with self.assertRaises(ValueError): release.inspect_pair(self.pair)
        self.assertFalse((self.root / 'escape').exists())

    def test_invalid_source_or_data_no_pair(self):
        self.src.write_bytes(base_zip({**BASE, 'polyoffice/auth.json': b'{}'}))
        with self.assertRaises(ValueError): self.create()
        self.src.write_bytes(base_zip())
        self.bak.write_bytes(b'not zip')
        with self.assertRaises(zipfile.BadZipFile): self.create()
        self.assertFalse(self.pair.exists())

    def test_publish_error_leaves_no_pair(self):
        with patch('polyoffice.release_bundle.publish_no_overwrite', side_effect=OSError('simulated')), self.assertRaises(OSError): self.create()
        self.assertFalse(self.pair.exists())
        self.assertFalse(list(self.root.glob('.polyoffice-pair-*')))

    def test_interrupted_recovery_never_marks_ready(self):
        report = self.create()
        original = release._write
        def fail(path, raw):
            if path.name == 'data.zip': raise OSError('simulated')
            return original(path, raw)
        with patch('polyoffice.release_bundle._write', side_effect=fail), self.assertRaises(OSError): self.recover(report)
        self.assertFalse(self.dest.exists())
        self.assertFalse(list(self.root.glob('.polyoffice-recover-stage-*')))
        self.assertEqual(self.file.read_bytes(), b'original\r\n')

    def test_modified_restored_tree_never_marks_ready(self):
        report = self.create()
        original = backup.restore_backup
        def change(archive, dest, **kw):
            result = original(archive, dest, **kw)
            if dest.name == 'data':
                (dest / self.file.relative_to(self.data)).write_bytes(b'changed')
            return result
        with patch('polyoffice.backup_bundle.restore_backup', side_effect=change), self.assertRaises(ValueError): self.recover(report)
        self.assertFalse((self.dest / release.RECOVERY).exists())

    def test_cli_returns_safe_failure_and_success(self):
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(release.main(['create',str(self.src),str(self.bak),str(self.pair),'--confirmed']),0)
        report=json.loads(stream.getvalue())
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(release.main(['recover',str(self.pair),str(self.dest),'--expected-pair',report['pair_sha256'],'--confirmed']),0)
        self.assertEqual(json.loads(stream.getvalue())['status'],'RECOVERED_COPY_ONLY')
        with contextlib.redirect_stdout(io.StringIO()) as stream:
            self.assertEqual(release.main(['inspect',str(self.root/'missing.zip')]),1)
        self.assertEqual(json.loads(stream.getvalue())['status'],'BLOCKED')
        self.assertNotIn(str(self.root),stream.getvalue())

    def test_symlink_input_rejected(self):
        link = self.root / 'linked.zip'
        try: link.symlink_to(self.src)
        except OSError: self.skipTest('Symlinks unavailable')
        with self.assertRaises(ValueError): release.create_pair(link,self.bak,self.pair,confirmed=True)
        self.assertFalse(self.pair.exists())
