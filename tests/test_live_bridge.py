"""Desktop routing and persistent live-ledger integration, fixture-only transport."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.live_bridge import profiles,team_ids,view_jobs,agent_states,usage_rows
from polyoffice.live_runtime import Reply,LiveBlocked
from polyoffice.cli_runtime import CliRuntime
from tests.test_cli_runtime import ACCOUNT,MODEL,data,consent,encode,trace
from uuid import uuid4

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();base=Path(self.tmp.name)
        self.office=DemoOffice(base/'demo.sqlite');self.p=self.office.create_project('p');self.office.seed_base(self.p)
        self.o=LiveOffice(base/'live.sqlite');self.office.db.execute('CREATE TABLE ui_live_profile(agent TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT NOT NULL)')
        self.a={a['role']:a['id'] for a in self.office.agents(self.p)}
    def tearDown(self):self.o.close();self.office.close();self.tmp.cleanup()
    def test_default_profile_no_mock_model(self):
        a=profiles(self.office,self.p,[self.a['Manager']],{})[0];self.assertEqual((a['model'],a['effort']),('default','default'))
    def test_saved_profile_and_catalog(self):
        aid=self.a['Manager'];self.office.db.execute('INSERT INTO ui_live_profile VALUES(?,?,?)',(aid,MODEL,'low'))
        self.assertEqual(profiles(self.office,self.p,[aid],data()['catalog'])[0]['model'],MODEL)
        with self.assertRaises(LiveBlocked):profiles(self.office,self.p,[aid],{})
    def test_cross_project_profile_rejected(self):
        p=self.office.create_project('other');self.office.seed_base(p)
        with self.assertRaises(LookupError):profiles(self.office,p,[self.a['Manager']],{})
    def test_duplicate_profile_rejected(self):
        with self.assertRaises(ValueError):profiles(self.office,self.p,[self.a['Manager']]*2,{})
    def test_team_manager_first_observer_excluded(self):
        ids=team_ids(self.office,self.p);self.assertEqual(ids[0],self.a['Manager']);self.assertNotIn(self.a['Observer'],ids);self.assertIn(self.a['Prompt Architect'],ids)
    def test_team_limit_no_silent_omission(self):
        for role in ('Developer','QA','Critic','UX'):self.office.add_role(self.p,role)
        with self.assertRaises(ValueError):team_ids(self.office,self.p)
    def test_mission_origin_persists_and_old_default(self):
        a=profiles(self.office,self.p,[self.a['Manager']],{});j=self.o.create(self.p,ACCOUNT,'goal',a,origin='mission');self.assertEqual(self.o.origin(j),'mission')
        self.o.db.execute('DELETE FROM live_origin WHERE job=?',(j,));self.assertEqual(self.o.origin(j),'office')
    def test_invalid_observer_origin(self):
        a=profiles(self.office,self.p,[self.a['Manager']],{})
        with self.assertRaises(ValueError):self.o.create(self.p,ACCOUNT,'goal',a,origin='observer')
    def test_observer_separation_and_project_scope(self):
        a=profiles(self.office,self.p,[self.a['Observer']],{});j=self.o.create(self.p,ACCOUNT,'secret question',a,origin='observer')
        self.assertEqual(view_jobs(self.o,self.p),[]);self.assertEqual(view_jobs(self.o,self.p,True)[0][0]['id'],j);self.assertEqual(view_jobs(self.o,'other',True),[])
    def test_usage_dimensions_and_no_demo_usage(self):
        a=profiles(self.office,self.p,[self.a['Manager']],{});j=self.o.create(self.p,ACCOUNT,'goal',a,origin='chat')
        r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=Mock(return_value=(encode(trace()),0)))
        self.assertEqual(self.o.run(j,r,consent(1)),'completed')
        for dim in ('project','agent','department','model','task','account','provider'):
            rows=usage_rows(self.o,[self.p],dim);self.assertEqual(len(rows),1);self.assertEqual(rows[0][1][3],20007)
        self.assertEqual(usage_rows(self.o,['other'],'project'),[])
    def test_agent_state_running_priority_over_completed(self):
        a=profiles(self.office,self.p,team_ids(self.office,self.p),{});j=self.o.create(self.p,ACCOUNT,'goal',a)
        m=a[0]['id'];d=a[1]['id'];r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=Mock(return_value=(encode(trace(json.dumps({'tasks':[{'agent':d,'task':'do'}]}))),0)))
        self.o.step(j,r,consent());self.assertEqual(agent_states(self.o,self.p)[m],'ready');self.assertEqual(agent_states(self.o,self.p)[d],'ready')
        self.o.db.execute("UPDATE live_step SET state='running' WHERE job=? AND agent=? AND kind='worker'",(j,d));self.assertEqual(agent_states(self.o,self.p)[d],'running')

@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in desktop display')
class LiveDesktopTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=tk.Tk()
        self.app=Desktop(self.root,DemoOffice(Path(self.tmp.name)/'demo.sqlite'));self.addCleanup(self.app.close);self.root.update()
        gate=patch('polyoffice.live_panel.require_dispatch',return_value=None);gate.start();self.addCleanup(gate.stop)
        self.app.live_panel.enabled=True;self.app.live_mode.set(True);self.app.observer_live.set(True);self.app.live_panel.cli_info={**data(),'exe':'/fake'};self.app.refresh()
    def test_chat_dispatch_uses_shared_ledger_and_real_render(self):
        a=self.app;p=a.project.get();aid=a.office.add_role(p,'Developer');a.refresh();a.recipient.set(a.office.agent(p,aid)['name']);a.prompt.insert('1.0','write explanation')
        r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=Mock(return_value=(encode(trace('live answer')),0)))
        with patch('polyoffice.live_panel.messagebox.askyesno',return_value=True),patch('polyoffice.live_panel.CliRuntime',return_value=r):
            a.submit();a.live_panel.thread.join(5)
        a.refresh();self.assertIn('live answer',a.chat_log.get('1.0','end'));self.assertEqual(a.office.tasks(p),[]);self.assertEqual(a.live_panel.ledger.origin(a.live_panel.ledger.jobs(p)[0]['id']),'chat');self.assertEqual(a.prompt.get('1.0','end-1c'),'')
        job=a.live_panel.ledger.jobs(p)[0]['id'];a.live_panel.render(True,job);log=a.live_panel.log.get('1.0','end');self.assertIn('yerel bağlam baytı',log);self.assertIn('önbelleksiz: 11298',log);self.assertIn('abonelik kotası değildir',log)
    def test_decline_no_job_and_draft_preserved(self):
        a=self.app;p=a.project.get();a.prompt.insert('1.0','keep me')
        with patch('polyoffice.live_panel.messagebox.askyesno',return_value=False),patch.object(a.live_panel,'launch') as launch:a.submit_team()
        self.assertEqual(a.prompt.get('1.0','end-1c'),'keep me');self.assertEqual(a.live_panel.ledger.jobs(p),[]);launch.assert_not_called()
    def test_missing_account_no_demo_fallback(self):
        a=self.app;a.live_panel.cli_info=None;a.prompt.insert('1.0','keep me')
        with self.assertRaises(LiveBlocked):a.submit_team()
        self.assertEqual(a.office.tasks(a.project.get()),[]);self.assertEqual(a.prompt.get('1.0','end-1c'),'keep me')
    def test_observer_only_readonly_and_manual_transfer(self):
        a=self.app;p=a.project.get();a.question.insert('1.0','my question');r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=Mock(return_value=(encode(trace('advisor reply')),0)))
        with patch('polyoffice.live_panel.messagebox.askyesno',return_value=True),patch('polyoffice.live_panel.CliRuntime',return_value=r):a.ask();a.live_panel.thread.join(5)
        a.refresh();self.assertIn('advisor reply',a.obs.get('1.0','end'));self.assertNotIn('advisor reply',a.chat_log.get('1.0','end'));a.transfer_draft();self.assertEqual(a.prompt.get('1.0','end-1c'),'advisor reply');self.assertEqual(len(a.live_panel.ledger.jobs(p)),1)
    def test_mission_routes_to_live_ledger(self):
        a=self.app;p=a.project.get();a.mission_panel.goal.insert('1.0','mission goal')
        with patch.object(a,'form',return_value={'criteria':'check result','mode':'Metin'}),patch('polyoffice.live_panel.messagebox.askyesno',return_value=True),patch.object(a.live_panel,'launch') as launch:a.mission_panel.start_live()
        j=a.live_panel.ledger.jobs(p)[0];self.assertEqual(a.live_panel.ledger.origin(j['id']),'mission');self.assertIn('check result',j['goal']);self.assertEqual(a.office.missions.list(p),[]);launch.assert_called_once()
    def test_quota_wait_opt_in_and_bounded_consent(self):
        from tests.test_quota_wait import observed
        from polyoffice.quota_wait import MAX_AUTO_SECONDS
        import time
        p=self.app.live_panel;self.assertFalse(p.auto_wait.get());p.cli_info={**observed(False),'exe':'/fake'}
        with self.assertRaises(LiveBlocked):p.consent(max_turns=3)
        p.auto_wait.set(True)
        with patch('polyoffice.live_panel.messagebox.askyesno',return_value=True) as ask:
            _,c=p.consent(max_turns=3)
        self.assertTrue(c.auto_wait);self.assertEqual(c.calls,3);self.assertLessEqual(c.expires-time.time(),MAX_AUTO_SECONDS);self.assertIn('24 saat',ask.call_args.args[1])
        self.assertEqual(c.quota_account_tag,p.cli_info['quota_policy']['account_tag'])
    def test_quota_wait_unknown_provider_fails_closed(self):
        p=self.app.live_panel;p.auto_wait.set(True);p.cli_info={**data(),'quota_policy':{},'exe':'/fake'}
        with patch('polyoffice.live_panel.messagebox.askyesno') as ask:
            with self.assertRaises(LiveBlocked):p.consent()
        ask.assert_not_called()
    def test_quota_wait_decline_no_job(self):
        from tests.test_quota_wait import observed
        a=self.app;p=a.live_panel;p.auto_wait.set(True);p.cli_info={**observed(),'exe':'/fake'};a.prompt.insert('1.0','keep draft')
        with patch('polyoffice.live_panel.messagebox.askyesno',return_value=False),patch.object(p,'launch') as launch:a.submit_team()
        self.assertEqual(a.prompt.get('1.0','end-1c'),'keep draft');self.assertEqual(p.ledger.jobs(a.project.get()),[]);launch.assert_not_called()

    def test_manual_unknown_provider_fails_closed(self):
        p=self.app.live_panel;p.auto_wait.set(False);p.cli_info={**data(),'quota_policy':{},'exe':'/fake'}
        with patch('polyoffice.live_panel.messagebox.askyesno') as ask:
            with self.assertRaises(LiveBlocked):p.consent()
        ask.assert_not_called()
