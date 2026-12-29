"""Antigravity .17 follow-up: synthetic local data and real SQLite/Tk, no live inference."""
from contextlib import closing, redirect_stdout
import base64
import errno
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from polyoffice import backup_bundle, migrations, release_bundle
from polyoffice.data_guard import reject_credentials
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.workspace import Workspace
from tests.test_demo import SKILL
from tests import test_maintenance_regressions as maintenance
from tests import test_release_bundle_v09915 as release_fixtures
from tests.test_agent_tools import review_team


class FreshSchema(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        self.data=self.root/'data'; self.data.mkdir()

    def verify(self, root):
        for name, expected in migrations.INDEXES.items():
            with closing(sqlite3.connect(root/name)) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],migrations.CURRENT[name])
                self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
                self.assertIsNone(db.execute('PRAGMA foreign_key_check').fetchone())
                for index, table, columns in expected:
                    self.assertEqual(db.execute('SELECT tbl_name FROM sqlite_master WHERE name=?',(index,)).fetchone(),(table,))
                    self.assertEqual(tuple(r[2] for r in db.execute(f'PRAGMA index_info({index})')),columns)

    def make(self):
        with closing(DemoOffice(self.data/'demo.sqlite')) as d:
            d.create_project('P'); d.seed_team('P')
            d.db.execute('INSERT INTO ui_observer(project,question,answer) VALUES(?,?,?)',('P','q','a'))
        with closing(LiveOffice(self.data/'live-office.sqlite')) as l:
            l.create('P','fixture','offline plan',review_team())
        Workspace(self.data/'workspaces',lambda p:p=='P').root('P')

    def test_fresh_current_index_contract(self):
        self.make(); self.verify(self.data)
        with closing(sqlite3.connect(self.data/'demo.sqlite')) as db:
            plan=db.execute('EXPLAIN QUERY PLAN SELECT question,answer FROM ui_observer WHERE project=? ORDER BY id DESC LIMIT 100',('P',)).fetchall()
            self.assertIn('po_ui_observer_project',str(plan))
        with closing(sqlite3.connect(self.data/'live-office.sqlite')) as db:
            self.assertIn('po_live_job_project_state',str(db.execute('EXPLAIN QUERY PLAN SELECT * FROM live_job WHERE project=?',('P',)).fetchall()))
            self.assertIn('sqlite_autoindex_live_step_1',str(db.execute('EXPLAIN QUERY PLAN SELECT * FROM live_step WHERE job=? ORDER BY ordinal',('fixture',)).fetchall()))

    def test_current_backup_and_restore_no_migration(self):
        self.make(); archive=self.root/'backup.zip'; restored=self.root/'restored'
        backup_bundle.create_backup(self.data,archive,closed=True)
        self.assertNotIn('migration',backup_bundle.restore_backup(archive,restored))
        self.verify(restored)
        with closing(DemoOffice(restored/'demo.sqlite')) as d:
            self.assertEqual(d.db.execute('SELECT question,answer FROM ui_observer').fetchone()[:],('q','a'))
        with closing(LiveOffice(restored/'live-office.sqlite')) as l:
            self.assertEqual(len(l.jobs('P')),1)

    def test_legacy_runtime_does_not_upgrade(self):
        self.make()
        for name, indexes in migrations.INDEXES.items():
            with closing(sqlite3.connect(self.data/name)) as db:
                for index,_,_ in indexes: db.execute(f'DROP INDEX {index}')
                db.execute(f'PRAGMA user_version={migrations.LEGACY[name]}'); db.commit()
        for name, cls in (('demo.sqlite',DemoOffice),('live-office.sqlite',LiveOffice)):
            with closing(cls(self.data/name)) as obj:
                self.assertEqual(obj.db.execute('PRAGMA user_version').fetchone()[0], migrations.LEGACY[name])
                self.assertFalse(obj.db.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name LIKE 'po_%'").fetchall())

    def test_failed_fresh_schema_is_transactional_and_retryable(self):
        for name, cls, module in (('demo.sqlite',DemoOffice,'demo'),('live-office.sqlite',LiveOffice,'live_office')):
            path=self.data/name
            with self.subTest(name=name):
                real=migrations.initialize_indexes
                def fail(db, n):
                    real(db,n); raise RuntimeError('synthetic initialization failure')
                with patch(f'polyoffice.{module}.initialize_indexes',side_effect=fail),self.assertRaises(RuntimeError):
                    cls(path)
                with closing(sqlite3.connect(path)) as db:
                    self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],0)
                    self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[])
                with closing(cls(path)) as obj:
                    self.assertEqual(obj.db.execute('PRAGMA user_version').fetchone()[0],migrations.CURRENT[name])
        self.verify(self.data)

    def test_existing_current_without_observer_index_not_silently_changed(self):
        self.make(); path=self.data/'demo.sqlite'
        with closing(sqlite3.connect(path)) as db:
            db.execute('DROP INDEX po_ui_observer_project'); db.commit()
        with closing(DemoOffice(path)) as d:
            self.assertIsNone(d.db.execute("SELECT 1 FROM sqlite_master WHERE name='po_ui_observer_project'").fetchone())
        # Explicit private copy upgrade installs the additive index without changing the accepted version.
        archive=self.root/'backup.zip'; copy=self.root/'copy'
        backup_bundle.create_backup(self.data,archive,closed=True)
        backup_bundle.restore_backup(archive,copy,upgrade=True)
        self.verify(copy)
        with closing(sqlite3.connect(path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='po_ui_observer_project'").fetchone())


class GraphQueries(unittest.TestCase):
    def test_project_skill_counts_and_latest_state_match_old_logic(self):
        with tempfile.TemporaryDirectory() as tmp,closing(DemoOffice(Path(tmp)/'demo.sqlite')) as d:
            for p in ('P','Q'):
                d.create_project(p); d.seed_team(p)
            agents=d.agents('P'); worker=next(a for a in agents if a['role']=='Developer')
            skill=d.import_text(SKILL,'fixture');d.inspect_skill(skill);d.decide_skill(skill,True,confirmed=True)
            d.activate_skill('P',skill);d.assign_skill('P',worker['id'],skill)
            d.queue('P',worker['id'],'first');d.tick();d.queue('P',worker['id'],'second')
            q=next(a for a in d.agents('Q') if a['role']=='Developer');d.queue('Q',q['id'],'other project')
            expected={}
            for row in reversed(d.tasks('P')):expected[row['session']]=row['state']
            counts={a['id']:len(d.assigned(a['id'])) for a in agents}
            traced=[];d.db.set_trace_callback(traced.append)
            try:
                self.assertEqual(d.graph_skill_counts('P'),counts)
                self.assertEqual(d.graph_task_states('P'),expected)
            finally:d.db.set_trace_callback(None)
            self.assertEqual(len(traced),2)
            self.assertEqual(expected[worker['session']],'ready');self.assertNotIn(q['session'],expected)


class PlatformAndGuard(unittest.TestCase):
    def test_link_permission_skips_only_fixture_creation(self):
        fx=maintenance.MaintenanceRegression('test_maintenance_lock_hardlink_is_rejected');fx.setUp()
        try:
            with patch('os.link',side_effect=PermissionError(errno.EACCES,'fixture')),self.assertRaises(unittest.SkipTest):
                fx.test_maintenance_lock_hardlink_is_rejected()
            with patch('os.link',side_effect=OSError(errno.ENOSPC,'fixture')),self.assertRaises(OSError) as caught:
                fx.test_maintenance_lock_hardlink_is_rejected()
            self.assertEqual(caught.exception.errno,errno.ENOSPC)
        finally:fx.doCleanups()

    def test_short_basic_is_still_a_possible_real_credential(self):
        # Antigravity's Ojk is canonical unpadded Base64 for b':9'.
        token=base64.b64encode(b':9').decode().rstrip('=')
        self.assertEqual(token,'Ojk')
        with self.assertRaises(ValueError):reject_credentials('Basic '+token)
        with self.assertRaises(ValueError):reject_credentials('Authorization: Basic credentials')
        reject_credentials('Authorization: Basic <base64>')

    def test_scratch_policy_reports_action_without_following_link(self):
        fx=release_fixtures.ReleaseBundleTests();fx.setUp();self.addCleanup(fx.doCleanups)
        fx.create(); missing=fx.root/'missing-scratch'
        with self.assertRaisesRegex(release_bundle.InspectionWorkDirError,'--work-dir'):
            release_bundle.inspect_pair(fx.pair,work_dir=missing)
        out=io.StringIO()
        with redirect_stdout(out):status=release_bundle.main(['inspect',str(fx.pair),'--work-dir',str(missing)])
        self.assertEqual(status,1);report=json.loads(out.getvalue());self.assertIn('--work-dir',report['detail']);self.assertNotIn(str(missing),report['detail']);self.assertFalse(missing.exists())
        scratch=fx.root/'scratch';scratch.mkdir()
        self.assertEqual(release_bundle.inspect_pair(fx.pair,work_dir=scratch)['format'],'polyoffice-release-pair-v1')

    def test_case_rename_actual_filesystem_and_distinct_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp).resolve()/'ws',lambda p:p=='P');root=w.root('P')
            w.create('P','foo.py').write_bytes(b'original')
            w.rename('P','foo.py','Foo.py',confirmed=True)
            self.assertEqual([p.name for p in root.iterdir()],['Foo.py']);self.assertEqual((root/'Foo.py').read_bytes(),b'original')
            w.create('P','dir',True);w.rename('P','dir','Dir',confirmed=True);self.assertIn('Dir',[p.name for p in root.iterdir()])
            w.create('P','other.py').write_bytes(b'keep')
            with self.assertRaises(FileExistsError):w.rename('P','Foo.py','other.py',confirmed=True)
            self.assertEqual((root/'other.py').read_bytes(),b'keep')

    @unittest.skipUnless(os.name=='nt','Windows case-insensitive filesystem contract')
    def test_windows_case_alias_is_same_file_and_only_name_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            w=Workspace(Path(tmp).resolve()/'ws',lambda p:p=='P');root=w.root('P')
            src=w.create('P','foo.py');src.write_bytes(b'content')
            if not (root/'Foo.py').exists():self.skipTest('Case-sensitive Windows directory')
            self.assertTrue(os.path.samefile(src,root/'Foo.py'))
            w.rename('P','foo.py','Foo.py',confirmed=True)
            self.assertEqual([p.name for p in root.iterdir()],['Foo.py']);self.assertEqual((root/'Foo.py').read_bytes(),b'content')


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in: desktop display required')
class GraphUI(unittest.TestCase):
    def test_real_tk_graph_constant_queries_and_live_no_demo_history(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        root=tk.Tk();app=Desktop(root,DemoOffice(Path(tmp.name)/'demo.sqlite'));self.addCleanup(app.close);root.update()
        app.open_page('office');root.update()
        d=app.office;project=app.project.get()
        def count_graph():
            sql=[];d.db.set_trace_callback(sql.append)
            try:app.redraw_graph(True)
            finally:d.db.set_trace_callback(None)
            return sql
        first=count_graph();d.seed_team(project);second=count_graph()
        self.assertEqual(len(first),3);self.assertEqual(len(second),3)
        self.assertTrue(app.graph_nodes)
        agent=d.agents(project)[0]
        d.db.execute('INSERT INTO ui_live_profile VALUES(?,?,?)',(agent['id'],'fixture-model','fixture-effort'))
        with patch.object(app,'live_active',return_value=True),patch.object(d,'graph_task_states',side_effect=AssertionError('demo history loaded')):
            live=count_graph()
        self.assertEqual(len(live),3);self.assertFalse(any('chat_turn' in q for q in live))
        self.assertTrue(any(x[3:5]==('fixture-model','fixture-effort') for x in app.graph_signature[3]))
