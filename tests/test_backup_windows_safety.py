"""Additional offline backup checks. Every file is a temporary fixture."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
from threading import Barrier
import unittest
from unittest.mock import patch

from polyoffice import backup_bundle as b
from tests import test_backup_bundle as fixtures


class BackupHardeningTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.BackupBundleTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def rewrite_database(self, name, edit):
        file = self.fx.root / 'altered.sqlite'
        with closing(sqlite3.connect(file)) as db:
            edit(db)
            db.commit()
        data = file.read_bytes()
        def change(raw):
            manifest = json.loads(raw[b.MANIFEST])
            raw[name] = data
            manifest['files'][name] = {'size': len(data), 'sha256': b._sha(data)}
            raw[b.MANIFEST] = json.dumps(manifest).encode()
        self.fx.mutate_zip(change)

    def test_partial_database_matching_old_anchor_is_rejected_at_restore(self):
        self.fx.create()
        def edit(db):
            db.execute('PRAGMA user_version=1')
            db.execute('CREATE TABLE demo_project(name TEXT, autonomy INTEGER)')
        self.rewrite_database('demo.sqlite', edit)
        with self.assertRaisesRegex(ValueError, 'temel şeması'):
            b.restore_backup(self.fx.zip, self.fx.dest)
        self.assertFalse(self.fx.dest.exists())

    def test_current_database_version_is_required_before_export(self):
        with closing(sqlite3.connect(self.fx.source / 'demo.sqlite')) as db:
            db.execute('PRAGMA user_version=99')
        with self.assertRaisesRegex(ValueError, 'şema sürümü'):
            self.fx.create()
        self.assertFalse(self.fx.zip.exists())

    def test_orphan_foreign_key_detected_before_export(self):
        with closing(sqlite3.connect(self.fx.source / 'demo.sqlite')) as db:
            db.execute('PRAGMA foreign_keys=OFF')
            db.execute("UPDATE chat_turn SET session='missing-fixture'")
            db.commit()
        with self.assertRaisesRegex(ValueError, 'bütünlük'):
            self.fx.create()
        self.assertFalse(self.fx.zip.exists())

    def test_stale_live_claim_is_rejected(self):
        with closing(sqlite3.connect(self.fx.source / 'live-office.sqlite')) as db:
            db.execute('INSERT INTO live_claim VALUES(?,?)', (self.fx.job, 0))
            db.commit()
        with self.assertRaisesRegex(ValueError, 'canlı işlem'):
            self.fx.create()
        self.assertFalse(self.fx.zip.exists())

    def test_windows_device_names_and_stream_paths_are_rejected(self):
        for leaf in ('CONIN$', 'CONOUT$.txt', 'LPT1 .txt', 'ordinary.zip:stream'):
            with self.subTest(leaf=leaf), self.assertRaises(ValueError):
                b._allowed('workspaces/' + leaf)
        with self.assertRaises(ValueError):
            b.create_backup(self.fx.source, self.fx.root / 'archive.zip:stream', closed=True)
        self.assertFalse((self.fx.root / 'archive.zip').exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows publication semantics')
    def test_destination_is_not_visible_until_validated_tree_is_published(self):
        self.fx.create()
        rename = Path.rename
        seen = []
        def inspect(stage, destination):
            if destination == self.fx.dest:
                self.assertFalse(destination.exists())
                self.assertTrue((stage / 'demo.sqlite').is_file())
                self.assertEqual((stage / self.fx.ws.relative_to(self.fx.source) / 'binary.png').read_bytes(),
                                 b'\x00\xff')
                seen.append(True)
            return rename(stage, destination)
        with patch.object(Path, 'rename', inspect):
            b.restore_backup(self.fx.zip, self.fx.dest)
        self.assertEqual(seen, [True])
        self.assertTrue((self.fx.dest / 'demo.sqlite').is_file())

    @unittest.skipUnless(os.name == 'nt', 'Windows publication semantics')
    def test_concurrent_restore_keeps_exactly_one_complete_new_target(self):
        self.fx.create()
        ready = Barrier(2, timeout=10)
        rename = Path.rename
        def rendezvous(stage, destination):
            if destination == self.fx.dest:
                ready.wait()
            return rename(stage, destination)
        def restore(_):
            try:
                b.restore_backup(self.fx.zip, self.fx.dest)
                return 'restored'
            except FileExistsError:
                return 'existing'
        with patch.object(Path, 'rename', rendezvous), ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(restore, range(2)), ['restored', 'existing'])
        self.assertEqual({p.name for p in self.fx.dest.iterdir()},
                         {'demo.sqlite', 'live-office.sqlite', 'workspaces'})
        self.assertEqual(list(self.fx.root.glob('.polyoffice-restore-*')), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows publication semantics')
    def test_archive_publication_cannot_replace_concurrently_created_file(self):
        rename = Path.rename
        def arrive(stage, destination):
            if destination == self.fx.zip:
                self.assertFalse(destination.exists())
                destination.write_bytes(b'existing fixture')
            return rename(stage, destination)
        with patch.object(Path, 'rename', arrive), self.assertRaises(FileExistsError):
            self.fx.create()
        self.assertEqual(self.fx.zip.read_bytes(), b'existing fixture')
        self.assertEqual(list(self.fx.root.glob('.polyoffice-backup-*')), [])

    @unittest.skipUnless(os.name == 'nt', 'NTFS directory junction')
    def test_junctions_rejected_in_inventory_and_restore_parent(self):
        elsewhere = self.fx.root / 'outside'
        elsewhere.mkdir()
        (elsewhere / 'fixture.txt').write_text('outside', encoding='ascii')
        self.fx.create()
        for junction in (self.fx.ws / 'junction', self.fx.root / 'destination-junction'):
            with self.subTest(junction=junction.name):
                cmd = Path(os.environ['SystemRoot']) / 'System32' / 'cmd.exe'
                result = subprocess.run([str(cmd), '/d', '/c', 'mklink', '/J', str(junction), str(elsewhere)],
                                        capture_output=True, timeout=10)
                if result.returncode:
                    self.skipTest('NTFS junction unavailable')
                try:
                    is_junc = (
                        os.path.isjunction(junction)
                        if hasattr(os.path, 'isjunction')
                        else bool(getattr(os.lstat(junction), 'st_file_attributes', 0) & 0x400)
                    )
                    self.assertTrue(is_junc)
                    if junction.parent == self.fx.ws:
                        with self.assertRaises(ValueError):
                            b.create_backup(self.fx.source, self.fx.root / 'new.zip', closed=True)
                    else:
                        with self.assertRaises(ValueError):
                            b.restore_backup(self.fx.zip, junction / 'new')
                finally:
                    junction.rmdir()
        self.assertEqual((elsewhere / 'fixture.txt').read_text(encoding='ascii'), 'outside')

    def test_hardlink_sidecar_is_refused_before_opening_sqlite(self):
        external = self.fx.root / 'fixture-wal'
        external.write_bytes(b'fixture')
        try:
            os.link(external, self.fx.source / 'demo.sqlite-wal')
        except OSError:
            self.skipTest('NTFS hardlinks unavailable')
        with self.assertRaises(ValueError):
            self.fx.create()
        self.assertEqual(external.read_bytes(), b'fixture')

