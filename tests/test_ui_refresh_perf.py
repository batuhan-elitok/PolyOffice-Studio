"""Offline UI invalidation and aggregate query regression tests."""
import json
import os
import queue
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from polyoffice.ui_refresh import revision
from polyoffice.live_office import LiveOffice
from polyoffice.live_bridge import usage_rows
from polyoffice.live_panel import LivePanel
from polyoffice.desktop import Desktop
from tests.test_live_office import agent


class RevisionTests(unittest.TestCase):
    def test_local_external_commit_and_rollback(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / 'test.sqlite'
            a = sqlite3.connect(path, isolation_level=None)
            b = sqlite3.connect(path, isolation_level=None)
            try:
                a.execute('PRAGMA journal_mode=WAL')
                a.execute('CREATE TABLE t(n)')
                before = revision(a)
                self.assertEqual(before, revision(a))
                a.execute('INSERT INTO t VALUES(1)')
                self.assertNotEqual(before, revision(a))
                before = revision(a)
                b.execute('BEGIN')
                b.execute('INSERT INTO t VALUES(2)')
                self.assertEqual(before, revision(a))
                b.rollback()
                self.assertEqual(before, revision(a))
                b.execute('INSERT INTO t VALUES(3)')
                self.assertNotEqual(before, revision(a))
            finally:
                a.close()
                b.close()

    def test_timer_updates_status_and_keeps_tick_on_idle(self):
        app = Mock()
        app.office.tick.return_value = {}
        app._rendered_revision = (1, 2)
        app.refresh_revision.return_value = (1, 2)
        Desktop.timer(app)
        app.office.tick.assert_called_once()
        app.refresh.assert_not_called()
        app.refresh_status.assert_called_once()
        app.root.after.assert_called_once()

    def test_timer_refreshes_on_change(self):
        app = Mock()
        app.office.tick.return_value = {}
        app._rendered_revision = (1, 2)
        app.refresh_revision.return_value = (1, 3)
        Desktop.timer(app)
        app.refresh.assert_called_once()
        app.root.after.assert_called_once()

    def test_hidden_poll_drains_messages_without_queries(self):
        panel = SimpleNamespace(closed=False, messages=queue.Queue(), state=Mock(),
                                app=Mock(), page='live', project='p', ledger=Mock(),
                                render=Mock(), _poll_revision=(1,), chosen=Mock())
        panel.app.tabs.select.return_value = 'chat'
        panel.poll=lambda:LivePanel.poll(panel)
        panel.messages.put('completed')
        with patch('polyoffice.live_panel.revision') as stamp:
            LivePanel.poll(panel)
            stamp.assert_not_called()
        panel.state.set.assert_called_once_with('completed')
        panel.render.assert_not_called()
        self.assertIsNone(panel._poll_revision)
        panel.app.root.after.assert_called_once()

    def test_visible_poll_only_on_revision_or_selection_change(self):
        panel = SimpleNamespace(closed=False, messages=queue.Queue(), state=Mock(),
                                app=Mock(), page='live', project='p', ledger=Mock(),
                                render=Mock(), _poll_revision=None, chosen=Mock(return_value='a'))
        panel.app.tabs.select.return_value = 'live'
        panel.poll=lambda:LivePanel.poll(panel)
        with patch('polyoffice.live_panel.revision', return_value=(1, 2)) as stamp:
            LivePanel.poll(panel)
            LivePanel.poll(panel)
            panel.render.assert_called_once()
            panel.chosen.return_value='b'
            LivePanel.poll(panel)
            self.assertEqual(panel.render.call_count,2)
            stamp.return_value=(2, 2)
            LivePanel.poll(panel)
            self.assertEqual(panel.render.call_count,3)

    def test_poll_db_error_retries_later(self):
        panel = SimpleNamespace(closed=False, messages=queue.Queue(), state=Mock(),
                                app=Mock(), page='live', project='p', ledger=Mock(),
                                render=Mock(side_effect=[sqlite3.OperationalError('busy'),None]),
                                _poll_revision=None, chosen=Mock(return_value='a'))
        panel.app.tabs.select.return_value = 'live'
        panel.poll=lambda:LivePanel.poll(panel)
        with patch('polyoffice.live_panel.revision', return_value=(1, 2)):
            LivePanel.poll(panel)
            self.assertIsNone(panel._poll_revision)
            LivePanel.poll(panel)
        self.assertEqual(panel.render.call_count,2)
        self.assertEqual(panel.app.root.after.call_count,2)


class AggregateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.o=LiveOffice(Path(self.tmp.name)/'live.sqlite')
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.o.close)

    def add(self,project='p',account='cli:a',name='a',state='completed',usage=None):
        a=agent();a['name']=name
        job=self.o.create(project,account,'goal',[a])
        self.o.db.execute('UPDATE live_step SET state=?,usage=? WHERE job=?',
                          (state,json.dumps(usage or {}),job))
        return job

    def query_count(self,call):
        statements=[]
        self.o.db.set_trace_callback(statements.append)
        try:
            result=call()
        finally:
            self.o.db.set_trace_callback(None)
        return result,len([s for s in statements if s.lstrip().upper().startswith('SELECT')])

    def test_grouping_order_unknown_and_project_scope(self):
        self.add(name='older',usage={'total_tokens':5,'input_tokens':4,'cached_tokens':3})
        self.add(name='newer',usage={'total_tokens':2,'input_tokens':1,'cached_tokens':2})
        self.add(name='unknown',state='uncertain')
        self.add(state='ready',usage={'total_tokens':999})
        self.add(project='other',usage={'total_tokens':888})
        groups,count=self.query_count(lambda:self.o.usage('p'))
        g=groups['agent','a']
        self.assertEqual((g['label'],g['reported'],g['known'],g['unknown']),('unknown',7,2,1))
        self.assertEqual(g['fields']['cached_tokens'],{'reported':3,'known':1,'unknown':2})
        self.assertEqual(count,1)

    def test_resource_rows_exclude_non_cli_and_ready(self):
        self.add(usage={'input_tokens':3,'output_tokens':2,'total_tokens':5})
        self.add(state='failed')
        self.add(account='account',usage={'total_tokens':500})
        self.add(state='ready',usage={'total_tokens':500})
        self.add(project='other',usage={'total_tokens':500})
        result,count=self.query_count(lambda:usage_rows(self.o,['p'],'project'))
        self.assertEqual(result,[('p',('p',3,2,5,1))])
        self.assertEqual(count,1)

    def test_query_count_constant_with_history(self):
        for _ in range(100):
            self.add(usage={'total_tokens':1})
        result,count=self.query_count(lambda:self.o.usage('p'))
        self.assertEqual(result['agent','a']['reported'],100)
        self.assertEqual(count,1)
        result,count=self.query_count(lambda:usage_rows(self.o,['p'],'agent'))
        self.assertEqual(result,[('a',('a','—','—',100,0))])
        self.assertEqual(count,1)


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in actual Tk display')
class ActualDesktopRefreshTests(unittest.TestCase):
    def test_idle_timer_and_external_live_commit(self):
        import tkinter as tk
        from polyoffice.demo import DemoOffice
        with tempfile.TemporaryDirectory() as td:
            root=tk.Tk()
            app=Desktop(root,DemoOffice(Path(td)/'demo.sqlite'))
            other=None
            try:
                root.update_idletasks()
                root.after_cancel(app.after)
                with patch.object(app,'refresh',wraps=app.refresh) as refresh:
                    app.timer()
                    root.after_cancel(app.after)
                    refresh.assert_not_called()
                    other=LiveOffice(Path(td)/'live-office.sqlite')
                    other.create(app.project.get(),'account','external',[agent()])
                    app.timer()
                    root.after_cancel(app.after)
                    refresh.assert_called_once()
                    self.assertFalse(app.live_panel.job_map)
                    app.open_page('live')
                    root.update()
                    self.assertTrue(app.live_panel.job_map)
            finally:
                if other:other.close()
                app.close()
