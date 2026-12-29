"""Windows maintenance regressions with generated data only."""
from contextlib import closing
from pathlib import Path
import os
import errno
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from polyoffice import backup_bundle as backup, migrations
from tests import test_backup_bundle


class MaintenanceRegression(unittest.TestCase):
    def setUp(self):
        self.fixture = test_backup_bundle.BackupBundleTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_index_definition_includes_collation_and_order(self):
        path = self.fixture.source / 'demo.sqlite'
        for definition in ('project COLLATE NOCASE', 'project DESC'):
            with self.subTest(definition=definition), closing(sqlite3.connect(path)) as db:
                db.execute(f'CREATE INDEX po_chat_session_project ON chat_session({definition})')
                db.commit()
                with self.assertRaisesRegex(ValueError, 'indeks'):
                    migrations.upgrade_copy(path, 'demo.sqlite')
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 1)
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='po_chat_turn_session_state'").fetchone())
                db.execute('DROP INDEX po_chat_session_project')
                db.commit()

    def test_open_lock_must_match_visible_file(self):
        lock = self.fixture.source / '.maintenance.lock'
        different = self.fixture.source / 'different-lock'
        different.touch()
        original = Path.open

        def redirected(path, *args, **kwargs):
            if path == lock:
                lock.touch()
                path = different
            return original(path, *args, **kwargs)

        with patch.object(Path, 'open', redirected), self.assertRaisesRegex(ValueError, 'kilidi açılış'):
            with backup.maintenance_lock(self.fixture.source):
                self.fail('Wrong file admitted as the maintenance lock')

    def test_maintenance_lock_hardlink_is_rejected(self):
        outside = self.fixture.root / 'sentinel'
        outside.write_bytes(b'local fixture')
        try:
            os.link(outside, self.fixture.source / '.maintenance.lock')
        except NotImplementedError:
            self.skipTest('Hardlinks unavailable')
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EPERM, errno.ENOSYS, errno.ENOTSUP) and getattr(exc, 'winerror', None) not in (1, 5, 50, 1314):
                raise
            self.skipTest('Hardlinks unavailable')
        with self.assertRaisesRegex(ValueError, 'hardlink'):
            self.fixture.create()
        self.assertEqual(outside.read_bytes(), b'local fixture')
        self.assertFalse(self.fixture.zip.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows directory junction')
    def test_desktop_rejects_junction_before_creating_data_directory(self):
        from polyoffice import desktop
        junction = self.fixture.root / 'alias'
        external = self.fixture.root / 'neighbor'
        external.mkdir()
        result = subprocess.run(['cmd.exe', '/d', '/c', 'mklink', '/J', str(junction), str(external)],
                                capture_output=True, timeout=15)
        if result.returncode != 0:
            self.skipTest('Windows junction creation unavailable')
        self.addCleanup(junction.rmdir)
        with patch.object(sys, 'argv', ['desktop', '--data-dir', str(junction / 'new-data')]), patch(
                'polyoffice.desktop.tk.Tk') as tk, self.assertRaisesRegex(SystemExit, 'bakım kilidini'):
            desktop.main()
        tk.assert_not_called()
        self.assertEqual(list(external.iterdir()), [])

    @unittest.skipUnless(os.name == 'nt', 'Windows staged restore and publication')
    def test_interruption_between_database_upgrades_leaves_source_intact(self):
        self.fixture.create()
        source = self.fixture.source
        archive = self.fixture.zip
        destination = self.fixture.dest
        originals = {name: (source / name).read_bytes() for name in migrations.CURRENT}
        original_zip = archive.read_bytes()
        script = '\n'.join((
            'import os, sys',
            'from polyoffice import backup_bundle as b',
            'original = b.upgrade_copy',
            'def abort(path, name):',
            '    if name == "live-office.sqlite": os._exit(47)',
            '    return original(path, name)',
            'b.upgrade_copy = abort',
            'with b.maintenance_lock(sys.argv[1]):',
            '    b.restore_backup(sys.argv[2], sys.argv[3], upgrade=True)',
        ))
        result = subprocess.run(
            [sys.executable, '-B', '-c', script, str(source), str(archive), str(destination)],
            capture_output=True, timeout=25,
        )
        self.assertEqual(result.returncode, 47, result.stderr)
        self.assertFalse(destination.exists())
        self.assertEqual(archive.read_bytes(), original_zip)
        for name, raw in originals.items():
            self.assertEqual((source / name).read_bytes(), raw)
        with backup.maintenance_lock(source):
            self.assertTrue(backup.restore_backup(archive, destination, upgrade=True)['migration'])

    @unittest.skipUnless(os.name == 'nt', 'Windows exclusive directory publication')
    def test_restore_target_created_after_migration_is_preserved(self):
        self.fixture.create()
        destination = self.fixture.dest
        original = backup.upgrade_copy

        def occupy(path, name):
            result = original(path, name)
            if name == 'live-office.sqlite':
                destination.mkdir()
                (destination / 'sentinel').write_bytes(b'owned by another operation')
            return result

        with patch.object(backup, 'upgrade_copy', side_effect=occupy), self.assertRaises(FileExistsError):
            backup.restore_backup(self.fixture.zip, destination, upgrade=True)
        self.assertEqual([path.name for path in destination.iterdir()], ['sentinel'])
        self.assertEqual((destination / 'sentinel').read_bytes(), b'owned by another operation')


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST') == '1', 'Opt-in Tk display')
class MaintenanceUIRegression(unittest.TestCase):
    def test_empty_or_relative_source_does_not_open_save_dialog(self):
        import tkinter as tk
        from polyoffice.maintenance_ui import MaintenanceWindow
        root = tk.Tk()
        self.addCleanup(root.destroy)
        panel = MaintenanceWindow(root)
        panel.closed.set(True)
        with patch('polyoffice.maintenance_ui.messagebox.showwarning') as warning, patch(
                'polyoffice.maintenance_ui.filedialog.asksaveasfilename') as dialog:
            for source in (' ', '.', 'relative'):
                panel.source.set(source)
                panel.backup()
            self.assertEqual(warning.call_count, 3)
            dialog.assert_not_called()
