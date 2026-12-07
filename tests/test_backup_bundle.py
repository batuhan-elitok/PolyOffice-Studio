"""Offline backup regression checks on genuine local schemas, no model calls."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

from polyoffice import backup_bundle as b, migrations
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.workspace import Workspace
from tests.test_agent_tools import action, finish, qa_review, review_plan, review_team, write
from tests.test_live_office import consent
from tests.test_live_office import FixtureRuntime
from polyoffice.live_runtime import Reply


class BackupBundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.source = self.root / 'source'
        self.source.mkdir()
        d = DemoOffice(self.source / 'demo.sqlite')
        try:
            d.create_project('P')
            d.seed_team('P')
            self.agents = d.agents('P')
            self.turn = d.queue('P', self.agents[0]['id'], 'local task')
        finally:
            d.close()
        live = LiveOffice(self.source / 'live-office.sqlite')
        try:
            self.job = live.create('P', 'fake-account', 'test', review_team(), tool_files={}, max_turns=18)
        finally:
            live.close()
        # Historic restore fixture deliberately models pre-index databases.
        for name, indexes in migrations.INDEXES.items():
            with closing(sqlite3.connect(self.source / name)) as db:
                for index, _, _ in indexes:
                    db.execute(f'DROP INDEX IF EXISTS {index}')
                if name == 'demo.sqlite':
                    db.execute('DROP TABLE ui_observer')
                db.execute(f'PRAGMA user_version={migrations.LEGACY[name]}')
                db.commit()
        w = Workspace(self.source / 'workspaces', lambda name: name == 'P')
        self.ws = w.root('P')
        (self.ws / 'rtl.v').write_bytes(b'module core;\r\nendmodule\r\n')
        (self.ws / 'empty').mkdir()
        (self.ws / 'binary.png').write_bytes(b'\x00\xff')
        (self.source / 'accounts.dpapi').write_bytes(b'not a credential, sentinel')
        self.zip = self.root / 'backup.zip'
        self.dest = self.root / 'restored'

    def create(self):
        return b.create_backup(self.source, self.zip, closed=True)

    def mutate_zip(self, change):
        with zipfile.ZipFile(self.zip) as z:
            raw = {name: z.read(name) for name in z.namelist()}
        change(raw)
        with zipfile.ZipFile(self.zip, 'w') as z:
            for name, data in raw.items():
                z.writestr(name, data)

    def test_roundtrip_actual_databases_workspace_and_credentials_excluded(self):
        self.assertEqual(self.create()['files'], 4)
        self.assertEqual(b.restore_backup(self.zip, self.dest)['files'], 4)
        with zipfile.ZipFile(self.zip) as z:
            self.assertNotIn('accounts.dpapi', z.namelist())
            self.assertNotIn('live-office.sqlite-wal', z.namelist())
        d = DemoOffice(self.dest / 'demo.sqlite')
        try:
            self.assertEqual(d.agents('P'), self.agents)
            self.assertEqual(d.db.execute('SELECT state FROM chat_turn WHERE id=?', (self.turn,)).fetchone()[0], 'ready')
        finally:
            d.close()
        l = LiveOffice(self.dest / 'live-office.sqlite')
        try:
            self.assertEqual(l.db.execute('SELECT state FROM live_job WHERE id=?', (self.job,)).fetchone()[0], 'ready')
        finally:
            l.close()
        p = self.dest / self.ws.relative_to(self.source)
        self.assertEqual((p / 'rtl.v').read_bytes(), (self.ws / 'rtl.v').read_bytes())
        self.assertEqual((p / 'binary.png').read_bytes(), b'\x00\xff')
        self.assertTrue((p / 'empty').is_dir())
        self.assertFalse((self.dest / 'accounts.dpapi').exists())

    def test_closed_confirmation_required(self):
        with self.assertRaises(ValueError):
            b.create_backup(self.source, self.zip)
        self.assertFalse(self.zip.exists())

    def test_existing_targets_preserved(self):
        self.zip.write_bytes(b'original')
        with self.assertRaises(FileExistsError): self.create()
        self.assertEqual(self.zip.read_bytes(), b'original')
        self.zip.unlink(); self.create()
        self.dest.mkdir(); sentinel = self.dest / 'sentinel'; sentinel.write_bytes(b'existing')
        with self.assertRaises(FileExistsError): b.restore_backup(self.zip, self.dest)
        self.assertEqual(sentinel.read_bytes(), b'existing')

    def test_missing_database_no_archive(self):
        (self.source / 'live-office.sqlite').unlink()
        with self.assertRaises(FileNotFoundError): self.create()
        self.assertFalse(self.zip.exists())

    def test_corrupt_database_no_archive(self):
        (self.source / 'live-office.sqlite').write_bytes(b'not sqlite')
        with self.assertRaises(sqlite3.Error): self.create()
        self.assertFalse(self.zip.exists())

    def test_running_live_blocks(self):
        with closing(sqlite3.connect(self.source / 'live-office.sqlite')) as db:
            db.execute("UPDATE live_job SET state='running'"); db.commit()
        with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.zip.exists())

    def test_dispatching_demo_blocks(self):
        with closing(sqlite3.connect(self.source / 'demo.sqlite')) as db:
            db.execute("UPDATE chat_turn SET state='dispatching'"); db.commit()
        with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.zip.exists())

    def test_hash_mismatch_no_restore(self):
        self.create()
        self.mutate_zip(lambda raw: raw.__setitem__('demo.sqlite', b'bad'))
        with self.assertRaises(ValueError): b.restore_backup(self.zip, self.dest)
        self.assertFalse(self.dest.exists())

    def test_unlisted_and_traversal_members_rejected(self):
        for name in ('workspaces/extra', 'workspaces/../../outside', 'accounts.dpapi'):
            with self.subTest(name=name):
                self.zip.unlink(missing_ok=True); self.create()
                self.mutate_zip(lambda raw: raw.__setitem__(name, b'bad'))
                with self.assertRaises(ValueError): b.restore_backup(self.zip, self.dest)
                self.assertFalse(self.dest.exists())
        self.assertFalse((self.root / 'outside').exists())

    def test_forged_hash_does_not_make_non_database_valid(self):
        self.create()
        def mutate(raw):
            m = json.loads(raw[b.MANIFEST]); data = b'not sqlite'
            raw['demo.sqlite'] = data
            m['files']['demo.sqlite'] = {'size': len(data), 'sha256': b._sha(data)}
            raw[b.MANIFEST] = json.dumps(m).encode()
        self.mutate_zip(mutate)
        with self.assertRaises(sqlite3.Error): b.restore_backup(self.zip, self.dest)
        self.assertFalse(self.dest.exists())

    def test_case_collision_rejected(self):
        self.create()
        def mutate(raw):
            manifest = json.loads(raw[b.MANIFEST]); path = self.ws.relative_to(self.source).as_posix()
            for name in (path + '/A.txt', path + '/a.txt'):
                raw[name] = b'1'; manifest['files'][name] = {'size': 1, 'sha256': b._sha(b'1')}
            raw[b.MANIFEST] = json.dumps(manifest).encode()
        self.mutate_zip(mutate)
        with self.assertRaises(ValueError): b.restore_backup(self.zip, self.dest)
        self.assertFalse(self.dest.exists())

    def test_completed_candidate_and_qa_receipts_survive_restore(self):
        live = LiveOffice(self.source / 'live-office.sqlite')
        try:
            job = live.create('P', 'account', 'candidate', review_team(), tool_files={}, max_turns=18, compact_tools=False)
            runtime = FixtureRuntime()
            runtime.run.side_effect = [Reply(x, {'total_tokens': 10}, f'r{i}') for i, x in enumerate((review_plan(), write('a.py', 'x=1'), finish(), action('read', path='a.py'), qa_review(), 'final'))]
            self.assertEqual(live.run(job, runtime, consent()), 'completed')
            expected = (live.stage.files(job), live.stage.receipts(job), live.stage.qa_status(job))
            self.assertTrue(expected[2]['approved'])
        finally:
            live.close()
        self.create(); b.restore_backup(self.zip, self.dest)
        restored = LiveOffice(self.dest / 'live-office.sqlite')
        try:
            self.assertEqual((restored.stage.files(job), restored.stage.receipts(job), restored.stage.qa_status(job)), expected)
        finally:
            restored.close()
        self.assertFalse((self.dest / self.ws.relative_to(self.source) / 'a.py').exists())

    def test_sqlite_backup_includes_committed_wal_pages(self):
        # Synthetic connection only; no application or external writer is active.
        with closing(sqlite3.connect(self.source / 'demo.sqlite')) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('PRAGMA wal_autocheckpoint=0')
            db.execute('UPDATE demo_project SET autonomy=5'); db.commit()
            self.assertGreater((self.source / 'demo.sqlite-wal').stat().st_size, 0)
            self.create()
        b.restore_backup(self.zip, self.dest)
        with closing(sqlite3.connect(self.dest / 'demo.sqlite')) as db:
            self.assertEqual(db.execute('SELECT autonomy FROM demo_project').fetchone()[0], 5)

    def test_hardlink_rejected(self):
        outside = self.root / 'outside'; outside.write_bytes(b'private')
        try: os.link(outside, self.ws / 'linked')
        except OSError: self.skipTest('Hardlinks unavailable')
        with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.zip.exists())

    def test_symlink_rejected(self):
        outside = self.root / 'outside'; outside.write_bytes(b'private')
        try: (self.ws / 'linked').symlink_to(outside)
        except OSError: self.skipTest('Symlink privilege unavailable')
        with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.zip.exists())

    def test_source_changed_during_snapshot_blocks(self):
        read = b._read
        def mutate(path, *args, **kwargs):
            data = read(path, *args, **kwargs)
            if path.name == 'rtl.v': (self.ws / 'new.v').write_bytes(b'new')
            return data
        with patch.object(b, '_read', side_effect=mutate):
            with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.zip.exists())

    def test_database_commit_during_snapshot_blocks(self):
        read = b._read
        def mutate(path, *args, **kwargs):
            data = read(path, *args, **kwargs)
            if path.name == 'rtl.v':
                with closing(sqlite3.connect(self.source / 'demo.sqlite')) as db:
                    db.execute("UPDATE demo_project SET autonomy=5"); db.commit()
            return data
        with patch.object(b, '_read', side_effect=mutate):
            with self.assertRaises(ValueError): self.create()
        self.assertFalse(self.zip.exists())

    def test_size_limit_and_output_inside_source(self):
        with patch.object(b, 'MAX_TOTAL', 10):
            with self.assertRaises(ValueError): self.create()
        with self.assertRaises(ValueError):
            b.create_backup(self.source, self.source / 'backup.zip', closed=True)
        self.assertFalse(self.zip.exists())

    def test_restore_write_error_rolls_back_new_folder(self):
        self.create()
        open_path = Path.open
        def fail(path, *args, **kwargs):
            if path.name == 'rtl.v' and path.parent.parent.parent.name == 'payload': raise OSError('synthetic write failure')
            return open_path(path, *args, **kwargs)
        with patch.object(Path, 'open', fail):
            with self.assertRaises(OSError): b.restore_backup(self.zip, self.dest)
        self.assertFalse(self.dest.exists())
        self.assertTrue(self.zip.exists())

    def test_manifest_duplicate_keys_rejected(self):
        self.create()
        self.mutate_zip(lambda raw: raw.__setitem__(b.MANIFEST, b'{"format":1,"format":2}'))
        with self.assertRaises(ValueError): b.restore_backup(self.zip, self.dest)
        self.assertFalse(self.dest.exists())
