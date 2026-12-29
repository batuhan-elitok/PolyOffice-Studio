import json, tempfile, unittest, os
from pathlib import Path
from unittest.mock import Mock,patch
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.live_bridge import profiles
from polyoffice import live_management as m
from polyoffice.live_runtime import LiveBlocked
from polyoffice.conversations import Blocked
from polyoffice.cli_runtime import CliRuntime
from polyoffice.live_lock import dispatch_lock
from tests.test_cli_runtime import ACCOUNT,data,consent,encode,trace

class ManagementTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.base=Path(self.tmp.name)
        self.d=DemoOffice(self.base/'demo.sqlite');self.d.create_project('P');self.d.seed_base('P')
        self.d.db.execute('CREATE TABLE ui_live_profile(agent TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT NOT NULL)')
        self.o=LiveOffice(self.base/'live.sqlite');self.ids={a['role']:a['id'] for a in self.d.agents('P')};self.manager=self.ids['Manager']
    def tearDown(self):self.o.close();self.d.close();self.tmp.cleanup()
    def skill(self,approve=True):
        sid=self.d.import_text('---\nname: implementation-engineer\ndescription: fixture\n---\nReview the task.','fixture');self.d.inspect_skill(sid)
        if approve:self.d.decide_skill(sid,True,confirmed=True)
        return sid
    def req(self):return m.reference(self.d,self.o,'P',self.manager)
    def propose(self,actions,raw=None,origin='management'):
        ref=self.req();a=profiles(self.d,'P',[self.manager]);j=self.o.create('P',ACCOUNT,'Plan team',a,reference=ref,origin=origin)
        r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=Mock(return_value=(encode(trace(raw if raw is not None else json.dumps({'actions':actions}))),0)))
        result=self.o.run(j,r,consent(1));self.assertEqual(r.execute.call_count,1);return j,result
    def plan(self,j):return m.preview(self.d,self.o,'P',j)
    def apply(self,j,p):return m.apply(self.d,self.o,'P',j,p,confirmed=True)
    def test_real_route_fixture_creates_nothing_until_approved(self):
        sid=self.skill();before=self.d.agents('P');j,state=self.propose([{'op':'create_specialist','role':'Developer','skill':sid}]);self.assertEqual(state,'completed');self.assertEqual(self.o.turn_limit(j),1);self.assertEqual(self.d.agents('P'),before)
        p=self.plan(j);self.assertEqual(self.d.agents('P'),before)
        with self.assertRaises(LiveBlocked):m.apply(self.d,self.o,'P',j,p)
        self.apply(j,p);a=next(a for a in self.d.agents('P') if a['role']=='Developer');self.assertEqual(self.d.assigned(a['id'])[0]['id'],sid)
        self.assertIn(a['id'],[x['id'] for x in profiles(self.d,'P',[self.manager,a['id']])])
        with self.assertRaises(LiveBlocked):self.apply(j,p)
    def test_archive_and_assign_existing(self):
        dev=self.d.add_role('P','Developer');ux=self.d.add_role('P','UX');sid=self.skill();j,state=self.propose([{'op':'assign_skill','agent':dev,'skill':sid},{'op':'archive_agent','agent':ux}]);self.assertEqual(state,'completed');self.apply(j,self.plan(j));self.assertEqual(self.d.assigned(dev)[0]['id'],sid);self.assertIn(ux,[a['id'] for a in self.d.agents('P',True)])
    def test_remove_skill(self):
        dev=self.d.add_role('P','Developer');sid=self.skill();self.d.activate_skill('P',sid);self.d.assign_skill('P',dev,sid);j,state=self.propose([{'op':'remove_skill','agent':dev,'skill':sid}]);self.assertEqual(state,'completed');self.apply(j,self.plan(j));self.assertEqual(self.d.assigned(dev),[])
    def test_noop(self):
        j,state=self.propose([]);self.assertEqual(state,'completed');self.assertIsNone(self.plan(j))
    def test_bad_json_fails(self):
        j,state=self.propose([],raw='{"actions":[],"actions":[]}');self.assertEqual(state,'failed');self.assertEqual(len(self.o.steps(j)),1)
    def test_unapproved_skill_fails(self):
        sid=self.skill(False);j,state=self.propose([{'op':'create_specialist','role':'Developer','skill':sid}]);self.assertEqual(state,'failed')
    def test_observer_and_manager_not_mutable(self):
        for role in ('Observer','Manager'):
            with self.subTest(role=role):
                j,state=self.propose([{'op':'archive_agent','agent':self.ids[role]}]);self.assertEqual(state,'failed')
    def test_locked_target_rejected(self):
        dev=self.d.add_role('P','Developer');self.d.configure('P',dev,'medium',True);j,state=self.propose([{'op':'archive_agent','agent':dev}]);self.assertEqual(state,'failed')
    def test_proposal_stale_after_roster_change(self):
        j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''}]);p=self.plan(j);self.d.add_role('P','UX')
        with self.assertRaises(LiveBlocked):self.apply(j,p)
        self.assertFalse(any(a['role']=='QA' for a in self.d.agents('P')))
    def test_reopened_proposal_and_replay(self):
        j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''}]);self.o.close();self.o=LiveOffice(self.base/'live.sqlite');self.apply(j,self.plan(j));self.o.close();self.o=LiveOffice(self.base/'live.sqlite')
        with self.assertRaises(LiveBlocked):self.plan(j)
    def test_other_project_rejected(self):
        j,state=self.propose([]);self.d.create_project('Q')
        with self.assertRaises(LiveBlocked):m.preview(self.d,self.o,'Q',j)
    def test_open_job_blocks_proposal_and_apply(self):
        j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''}]);p=self.plan(j);other=self.o.create('P',ACCOUNT,'work',profiles(self.d,'P',[self.manager]))
        with self.assertRaises(LiveBlocked):self.req()
        with self.assertRaises(LiveBlocked):self.apply(j,p)
    def test_dispatch_lock_blocks_apply(self):
        j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''}]);p=self.plan(j)
        with dispatch_lock(self.o.lock_path) as held:
            self.assertTrue(held)
            with self.assertRaises(LiveBlocked):self.apply(j,p)
    def test_ordinary_response_not_executable(self):
        j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''}],origin='chat');self.assertEqual(state,'completed')
        with self.assertRaises(LiveBlocked):self.plan(j)
    def test_unauthorized_action_rejected(self):
        j,state=self.propose([{'op':'set_effort','agent':self.manager,'effort':'high'}]);self.assertEqual(state,'failed')
    def test_bad_second_action_rolls_back_preview(self):
        dev=self.d.add_role('P','Developer');sid=self.skill();before=self.d.agents('P');j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''},{'op':'archive_agent','agent':dev},{'op':'assign_skill','agent':dev,'skill':sid}]);self.assertEqual(state,'failed')
        with self.assertRaises(LiveBlocked):self.plan(j)
        self.assertEqual(self.d.agents('P'),before)
    def test_wrong_role_create_blocked(self):
        with self.assertRaises(ValueError):self.o.create('P',ACCOUNT,'bad',profiles(self.d,'P',[self.ids['Observer']]),origin='management')
    def test_action_limit_and_duplicates(self):
        ref=self.req();a={'op':'create_specialist','role':'QA','skill':''}
        for actions in ([a]*2,[a]*5):
            with self.assertRaises(ValueError):m.actions_from(json.dumps({'actions':actions}),ref)
    def test_mutated_approval_is_rejected(self):
        from dataclasses import replace
        j,state=self.propose([{'op':'create_specialist','role':'QA','skill':''}]);p=self.plan(j)
        with self.assertRaises(LiveBlocked):self.apply(j,replace(p,summary=('another',)))
    def test_metadata_excludes_skill_text_and_observer_is_immutable(self):
        sid=self.skill();r=json.loads(self.req());self.assertIn(sid,[s['id'] for s in r['skills']]);self.assertNotIn('Review the task.',json.dumps(r));self.assertFalse(next(a for a in r['agents'] if a['role']=='Observer')['mutable'])

@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in desktop display')
class ManagementUITests(unittest.TestCase):
    def test_mode_submit_and_explicit_apply(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        with tempfile.TemporaryDirectory() as t:
            root=tk.Tk();app=Desktop(root,DemoOffice(Path(t)/'demo.sqlite'))
            try:
                root.update();p=app.live_panel;p.enabled=True;p.cli_info={**data(),'exe':'/fake'};project=app.project.get();p.refresh(project)
                aid=next(a['id'] for a in app.office.agents(project) if a['role']=='Manager');p.agent_tree.selection_set(aid);p.mode.set('Ekip önerisi');p.goal.insert('1.0','need QA')
                r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=Mock(return_value=(encode(trace('{"actions":[{"op":"create_specialist","role":"QA","skill":""}]}')),0)))
                with patch('polyoffice.live_panel.require_dispatch',return_value=None),patch('polyoffice.live_panel.messagebox.askyesno',return_value=True),patch('polyoffice.live_panel.CliRuntime',return_value=r):p.submit();p.thread.join(5)
                p.render(True);self.assertEqual(p.review_button.cget('text'),'Öneriyi uygula');self.assertFalse(any(a['role']=='QA' for a in app.office.agents(project)))
                with patch.object(app,'confirm_change',return_value=False):p.review_or_apply()
                self.assertFalse(any(a['role']=='QA' for a in app.office.agents(project)))
                with patch.object(app,'confirm_change',return_value=True):p.review_or_apply()
                self.assertTrue(any(a['role']=='QA' for a in app.office.agents(project)))
            finally:app.close()
