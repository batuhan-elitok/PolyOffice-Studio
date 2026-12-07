"""Restore/migration and cooperative maintenance tests, all local fixtures."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from polyoffice import backup_bundle as b, migrations as m
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from tests import test_backup_bundle as fixtures


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.BackupBundleTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def versions(self, root):
        result = {}
        for name in m.CURRENT:
            with closing(sqlite3.connect(root / name)) as db:
                result[name] = db.execute('PRAGMA user_version').fetchone()[0]
        return result

    def test_restore_upgrade_preserves_source_archive_and_records(self):
        self.fx.create()
        original = self.fx.zip.read_bytes()
        before = {n: (self.fx.source / n).read_bytes() for n in m.CURRENT}
        result = b.restore_backup(self.fx.zip, self.fx.dest, upgrade=True)
        self.assertEqual(result['migration'], {n: {'from': m.LEGACY[n], 'to': m.CURRENT[n]} for n in m.CURRENT})
        self.assertEqual(self.versions(self.fx.dest), m.CURRENT)
        self.assertEqual(self.versions(self.fx.source), m.LEGACY)
        self.assertEqual(original, self.fx.zip.read_bytes())
        for n in before:
            self.assertEqual(before[n], (self.fx.source / n).read_bytes())
        d = DemoOffice(self.fx.dest / 'demo.sqlite')
        l = LiveOffice(self.fx.dest / 'live-office.sqlite')
        try:
            self.assertEqual(d.agents('P'), self.fx.agents)
            self.assertEqual(l.db.execute('SELECT state FROM live_job WHERE id=?', (self.fx.job,)).fetchone()[0], 'ready')
        finally:
            d.close(); l.close()
        self.assertEqual((self.fx.dest / self.fx.ws.relative_to(self.fx.source) / 'rtl.v').read_bytes(), b'module core;\r\nendmodule\r\n')

    def test_legacy_restore_remains_default(self):
        self.fx.create()
        self.assertNotIn('migration', b.restore_backup(self.fx.zip, self.fx.dest))
        self.assertEqual(self.versions(self.fx.dest), m.LEGACY)

    def test_upgraded_backup_roundtrip_idempotent_indexes(self):
        self.fx.create(); b.restore_backup(self.fx.zip, self.fx.dest, upgrade=True)
        archive = self.fx.root / 'second.zip'; target = self.fx.root / 'second'
        b.create_backup(self.fx.dest, archive, closed=True)
        r = b.restore_backup(archive, target, upgrade=True)
        for name, indexes in m.INDEXES.items():
            self.assertEqual(r['migration'][name], {'from': m.CURRENT[name], 'to': m.CURRENT[name]})
            with closing(sqlite3.connect(target / name)) as db:
                for index, _, columns in indexes:
                    self.assertEqual(tuple(row[2] for row in db.execute(f'PRAGMA index_info({index})')), columns)

    def test_second_database_failure_never_publishes(self):
        self.fx.create()
        original = m.upgrade_copy
        def fail(path, name):
            if name == 'live-office.sqlite':
                raise ValueError('fixture')
            return original(path, name)
        with patch.object(b, 'upgrade_copy', side_effect=fail), self.assertRaises(ValueError):
            b.restore_backup(self.fx.zip, self.fx.dest, upgrade=True)
        self.assertFalse(self.fx.dest.exists())
        self.assertEqual(self.versions(self.fx.source), m.LEGACY)

    def test_index_collision_rolls_back(self):
        path = self.fx.source / 'demo.sqlite'
        with closing(sqlite3.connect(path)) as db:
            db.execute('CREATE INDEX po_chat_session_project ON chat_session(agent)')
            db.commit()
        with self.assertRaisesRegex(ValueError, 'indeks'):
            m.upgrade_copy(path, 'demo.sqlite')
        with closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='po_chat_turn_session_state'").fetchone())

    def test_unknown_live_schema_refused_by_runtime(self):
        with closing(sqlite3.connect(self.fx.source / 'live-office.sqlite')) as db:
            db.execute('PRAGMA user_version=99')
        with self.assertRaisesRegex(ValueError, 'şema sürümü'):
            LiveOffice(self.fx.source / 'live-office.sqlite')

    def test_demo_db_is_not_live_db(self):
        with self.assertRaisesRegex(ValueError, 'Beklenmeyen'):
            LiveOffice(self.fx.source / 'demo.sqlite')

    def test_lock_blocks_another_process_and_releases(self):
        script = ('from polyoffice.backup_bundle import create_backup\n'
                  'import sys\n'
                  'try: create_backup(sys.argv[1],sys.argv[2],closed=True)\n'
                  'except ValueError: sys.exit(17)\n')
        with b.maintenance_lock(self.fx.source):
            r = subprocess.run([sys.executable,'-B','-c',script,str(self.fx.source),str(self.fx.zip)], capture_output=True,timeout=20)
            self.assertEqual(r.returncode,17,r.stderr)
            self.assertFalse(self.fx.zip.exists())
        self.fx.create()
        self.assertTrue(self.fx.zip.exists())

    def test_invalid_lock_type_refused(self):
        (self.fx.source / '.maintenance.lock').mkdir()
        with self.assertRaises(ValueError):
            self.fx.create()
        self.assertFalse(self.fx.zip.exists())

    def test_migration_does_not_replace_existing_directory(self):
        self.fx.create(); self.fx.dest.mkdir()
        with self.assertRaises(FileExistsError):
            b.restore_backup(self.fx.zip, self.fx.dest, upgrade=True)
        self.assertEqual(list(self.fx.dest.iterdir()), [])

    def test_partial_index_collision_is_rejected(self):
        path = self.fx.source / 'demo.sqlite'
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE INDEX po_chat_session_project ON chat_session(project) WHERE project='P'")
            db.commit()
        with self.assertRaisesRegex(ValueError,'indeks'):
            m.upgrade_copy(path,'demo.sqlite')


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in: desktop display required')
class MaintenanceUITests(unittest.TestCase):
    def test_offline_screen_and_closed_confirmation(self):
        import tkinter as tk
        from polyoffice.maintenance_ui import MaintenanceWindow
        root = tk.Tk(); self.addCleanup(root.destroy)
        panel = MaintenanceWindow(root); root.update_idletasks()
        with patch('polyoffice.maintenance_ui.messagebox.showwarning') as warning, patch('polyoffice.maintenance_ui.filedialog.asksaveasfilename') as dialog:
            panel.backup(); warning.assert_called_once(); dialog.assert_not_called()
        panel.closed.set(True)
        with patch('polyoffice.maintenance_ui.filedialog.asksaveasfilename',return_value=''):
            panel.backup(); self.assertFalse(panel.busy)
