"""Offline regressions for UI snapshot reads, lazy rendering and file refresh."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from polyoffice.desktop import Desktop
from polyoffice.demo import DemoOffice
from polyoffice.live_bridge import agent_states, view_jobs
from polyoffice.live_office import LiveOffice
from tests.test_live_office import agent


class HistorySnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'live.sqlite'
        self.ledger = LiveOffice(self.path)
        self.addCleanup(self.ledger.close)

    def test_display_limit_filters_project_account_and_observer_before_steps(self):
        ids = []
        for project, account, role in [('p','cli:a','Developer'),('p','cli:a','Observer'),
                                       ('q','cli:a','Developer'),('p','account','Developer'),
                                       ('p','cli:a','Developer')]:
            ids.append(self.ledger.create(project, account, 'fixture', [agent(role=role)]))
        queries = []
        self.ledger.db.set_trace_callback(queries.append)
        try:
            result = view_jobs(self.ledger, 'p', limit=1)
        finally:
            self.ledger.db.set_trace_callback(None)
        self.assertEqual([job['id'] for job, _, _ in result], [ids[-1]])
        self.assertEqual([step['job'] for step in result[0][2]], [ids[-1]])
        self.assertEqual(sum(q.lstrip().upper().startswith('SELECT') for q in queries), 2)
        self.assertEqual(view_jobs(self.ledger, 'p', observer=True, limit=1)[0][0]['id'], ids[1])

    def test_commit_between_header_and_steps_is_visible_on_next_read_only(self):
        job = self.ledger.create('p','cli:a','fixture',[agent()])
        with closing(sqlite3.connect(self.path, isolation_level=None)) as writer:
            def commit(sql):
                if sql.startswith('SELECT * FROM live_step WHERE job IN'):
                    writer.execute("UPDATE live_step SET answer='new receipt' WHERE job=?", (job,))
            self.ledger.db.set_trace_callback(commit)
            try:
                first = view_jobs(self.ledger, 'p', limit=1)
            finally:
                self.ledger.db.set_trace_callback(None)
        self.assertIsNone(first[0][2][0]['answer'])
        self.assertEqual(view_jobs(self.ledger, 'p', limit=1)[0][2][0]['answer'], 'new receipt')
        self.assertFalse(self.ledger.db.in_transaction)

    def test_agent_states_one_query_preserves_active_and_step_priority(self):
        job = self.ledger.create('p','cli:a','fixture',[agent()])
        newer = self.ledger.create('p','cli:a','fixture',[agent()])
        self.ledger.db.execute("UPDATE live_job SET state='completed' WHERE id=?", (newer,))
        self.ledger.db.execute("UPDATE live_step SET state='completed' WHERE job=?", (newer,))
        self.ledger.db.execute("INSERT INTO live_step(job,ordinal,agent,kind,task,state) VALUES(?,1,'a','worker','fixture','running')",(job,))
        statements = []
        self.ledger.db.set_trace_callback(statements.append)
        try:
            self.assertEqual(agent_states(self.ledger, 'p'), {'a':'running'})
        finally:
            self.ledger.db.set_trace_callback(None)
        self.assertEqual(sum(q.lstrip().upper().startswith('SELECT') for q in statements), 1)


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST') == '1', 'Opt-in actual Tk display')
class DesktopVisibilityTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = tk.Tk()
        self.app = Desktop(root, DemoOffice(Path(directory.name)/'demo.sqlite'))
        self.addCleanup(self.app.close)
        root.update_idletasks()
        root.after_cancel(self.app.after)

    def test_external_file_appearance_does_not_require_database_write(self):
        app = self.app
        tree = app.workspace.root(app.project.get())
        (tree/'fixture.txt').write_text('synthetic', encoding='utf-8')
        self.assertFalse(app.files.exists('fixture.txt'))
        app._next_file_scan = 0
        with patch.object(app, 'refresh', wraps=app.refresh) as render:
            app.timer()
            render.assert_not_called()
        self.assertTrue(app.files.exists('fixture.txt'))

    def test_hidden_live_and_resources_avoid_expensive_queries_until_selected(self):
        app = self.app
        app.live_panel.ledger.create(app.project.get(),'cli:fixture','fixture',[agent()])
        with patch.object(app.live_panel, 'render', wraps=app.live_panel.render) as render, \
             patch.object(app.office.office, 'totals', wraps=app.office.office.totals) as totals:
            app.refresh()
            render.assert_not_called()
            totals.assert_not_called()
            app.open_page('live')
            app.root.update()
            render.assert_called_once()
            self.assertTrue(app.live_panel.job_map)
            app.open_page('resources')
            app.root.update()
            totals.assert_called_once()

    def test_project_switch_clears_hidden_selection_and_scopes_visible_jobs(self):
        app = self.app
        first_project = app.project.get()
        second_project = app.office.create_project('Second')
        first = app.live_panel.ledger.create(first_project,'cli:fixture','first',[agent()])
        second = app.live_panel.ledger.create(second_project,'cli:fixture','second',[agent()])
        app.open_page('live')
        app.root.update()
        self.assertEqual(app.live_panel.chosen(), first)
        app.open_page('chat')
        app.root.update()
        app.project.set(second_project)
        app.refresh()
        self.assertIsNone(app.live_panel.chosen())
        app.open_page('live')
        app.root.update()
        self.assertEqual(app.live_panel.chosen(), second)



    def test_close_cancels_pending_taskbar_callback(self):
        app = self.app
        app.schedule_taskbar()
        pending = app._taskbar_after
        with patch.object(app.root, 'after_cancel', wraps=app.root.after_cancel) as cancel:
            app.close()
        cancel.assert_any_call(pending)


    def test_mission_summary_filters_legacy_unrelated_and_other_projects_in_one_select(self):
        app = self.app
        ledger = app.live_panel.ledger
        project = app.project.get()
        for i in range(12):
            ledger.create(project, 'cli:fixture', f'fixture {i}', [agent()])
        ledger.create('other', 'cli:fixture', 'other', [agent()], origin='mission')
        ledger.create(project, 'cli:fixture', 'mission', [agent()], origin='mission')
        sql = []
        ledger.db.set_trace_callback(sql.append)
        try:
            app.mission_panel.refresh(project)
        finally:
            ledger.db.set_trace_callback(None)
        self.assertIn('1 kayıt', app.mission_panel.live_summary.get())
        self.assertEqual(sum(q.lstrip().upper().startswith('SELECT') for q in sql), 1)
