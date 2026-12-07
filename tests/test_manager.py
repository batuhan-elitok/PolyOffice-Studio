"""Local next-stage integration: approvals, organization, Skill and handoffs."""
import json
import tempfile
import unittest
from pathlib import Path
from polyoffice.conversations import Blocked
from polyoffice.demo import DemoOffice
from polyoffice.dispatch_context import MAX_CONTEXT_BYTES, digest

class ManagerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'test.sqlite'
        self.d=DemoOffice(self.path);self.d.create_project('P');self.d.seed_base('P');self.addCleanup(self.tmp.cleanup);self.addCleanup(lambda:self.d.close())
        self.manager=self.agent('Manager')['id']
    def agent(self,role,project='P'):return next(x for x in self.d.agents(project) if x['role']==role)
    def skill(self,name,body='Check result.',approve=True):
        sid=self.d.import_text(f'---\nname: {name}\ndescription: Test fixture.\n---\n'+body,'test')
        self.assertTrue(self.d.inspect_skill(sid)['passed'])
        if approve:self.d.decide_skill(sid,True,confirmed=True)
        return sid
    def execute(self,*actions):
        p=self.d.manager.preview('P',self.manager,list(actions));return self.d.manager.execute(p,confirmed=True)
    def packet(self,ref):
        row=self.d.db.execute('SELECT packet,digest FROM demo_dispatch_context WHERE turn=?',(ref,)).fetchone();self.assertIsNotNone(row);self.assertEqual(digest(row['packet']),row['digest']);self.assertLessEqual(len(row['packet'].encode()),MAX_CONTEXT_BYTES);return json.loads(row['packet'])
    def reopen(self):self.d.close();self.d=DemoOffice(self.path);self.d.recover()
    def test_manager_preview_is_read_only_and_requires_confirmation(self):
        count=self.d.db.execute('SELECT count(*) FROM demo_audit').fetchone()[0];before=self.d.agents('P');plan=self.d.manager.preview('P',self.manager,[{'op':'create_agent','role':'Developer'}]);self.assertEqual(before,self.d.agents('P'));self.assertEqual(count,self.d.db.execute('SELECT count(*) FROM demo_audit').fetchone()[0]);self.assertEqual(len(plan.summary),1)
        with self.assertRaises(Blocked):self.d.manager.execute(plan)
        self.d.manager.execute(plan,confirmed=True);self.assertEqual(len(self.d.agents('P')),4)
        with self.assertRaises(Blocked):self.d.manager.execute(plan,confirmed=True)
    def test_manager_changes_and_session_history_preserved(self):
        aid=self.d.add_role('P','Developer');old=self.agent('Developer');ref=self.d.queue('P',aid,'history');self.d.tick()
        self.execute({'op':'create_department','name':'RTL'},{'op':'move_agent','agent':aid,'department':'RTL'},{'op':'set_effort','agent':aid,'effort':'high'},{'op':'rename_agent','agent':aid,'name':'RTL uzmanı'})
        a=self.agent('Developer');self.assertEqual((a['id'],a['name'],a['department'],a['effort']),(aid,'RTL uzmanı','RTL','high'));self.assertNotEqual(a['session'],old['session']);self.assertEqual(self.d.tasks('P')[0]['id'],ref);self.assertEqual(self.d.tasks('P')[0]['department'],old['department'])
        self.execute({'op':'archive_agent','agent':aid});self.assertEqual(self.d.agents('P',True)[0]['id'],aid);self.d.archive('P',aid,True);self.assertEqual(self.agent('Developer')['name'],'RTL uzmanı')
    def test_lock_observer_wrong_project_and_busy_guards(self):
        aid=self.d.add_role('P','QA');self.d.configure('P',aid,'medium',True)
        for action in ({'op':'archive_agent','agent':aid},{'op':'set_effort','agent':aid,'effort':'high'}, {'op':'archive_agent','agent':self.agent('Observer')['id']}, {'op':'create_agent','role':'Observer'},{'op':'archive_agent','agent':self.manager}):
            with self.assertRaises(Blocked):self.d.manager.preview('P',self.manager,[action])
        self.d.create_project('Q');self.d.seed_base('Q');other=self.d.add_role('Q','Developer')
        with self.assertRaises(LookupError):self.d.manager.preview('P',self.manager,[{'op':'archive_agent','agent':other}])
        with self.assertRaises(Blocked):self.d.manager.preview('P',aid,[{'op':'create_agent','role':'Developer'}])
        self.d.configure('P',aid,'medium',False);self.d.queue('P',aid,'busy')
        with self.assertRaises(Blocked):self.d.manager.preview('P',self.manager,[{'op':'archive_agent','agent':aid}])
    def test_atomic_invalid_batch_and_stale_plan(self):
        before=self.d.agents('P');n=self.d.db.execute('SELECT count(*) FROM demo_audit').fetchone()[0]
        with self.assertRaises(ValueError):self.d.manager.preview('P',self.manager,[{'op':'create_agent','role':'Developer'},{'op':'set_effort','agent':self.manager,'effort':'unknown'}])
        self.assertEqual(before,self.d.agents('P'));self.assertEqual(n,self.d.db.execute('SELECT count(*) FROM demo_audit').fetchone()[0])
        p=self.d.manager.preview('P',self.manager,[{'op':'create_agent','role':'Developer'}]);self.d.add_role('P','Developer')
        with self.assertRaises(Blocked):self.d.manager.execute(p,confirmed=True)
        self.assertEqual(sum(a['role']=='Developer' for a in self.d.agents('P')),1)
    def test_manager_approved_skill_only_and_remove(self):
        aid=self.d.add_role('P','Developer');lab=self.skill('implementation-engineer',approve=False)
        with self.assertRaises(Blocked):self.d.manager.preview('P',self.manager,[{'op':'assign_skill','agent':aid,'skill':lab}])
        self.assertEqual(self.d.assigned(aid),[])
        self.d.decide_skill(lab,True,confirmed=True);self.execute({'op':'assign_skill','agent':aid,'skill':lab});self.assertEqual(self.d.assigned(aid)[0]['id'],lab)
        self.execute({'op':'remove_skill','agent':aid,'skill':lab});self.assertEqual(self.d.assigned(aid),[])
    def test_team_automatically_activates_approved_pinned_skill(self):
        pm=self.skill('project-manager');dev=self.skill('implementation-engineer');self.skill('implementation-engineer','New unapproved',approve=False);qa=self.skill('qa-bug-hunter');plan=self.d.preview_team('P','Verilog kodu yaz, test et')
        self.assertEqual([[s['id'] for s in a['skills']] for a in plan],[[pm],[dev],[qa]])
        self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_project_skill').fetchone()[0],0)
        refs=self.d.queue_planned('P','Verilog kodu yaz, test et',expected=plan);self.assertEqual(self.d.assigned(self.agent('Developer')['id'])[0]['id'],dev)
        # A newly approved version after queueing must not change the running snapshot.
        new=self.skill('implementation-engineer','Second approved version');self.assertNotEqual(dev,new)
        while self.d.tick():pass
        packet=self.packet(refs[1]);self.assertEqual(packet['skills'][0]['digest'],self.d.assigned(self.agent('Developer')['id'])[0]['digest']);self.assertIn('Check result.',packet['skills'][0]['content'])
        self.assertEqual(self.packet(refs[2])['handoff']['turn'],refs[1])
    def test_locked_agent_no_automatic_skill_and_active_version_preferred(self):
        aid=self.d.add_role('P','Developer');old=self.skill('implementation-engineer');self.d.activate_skill('P',old);new=self.skill('implementation-engineer','New version')
        plan=self.d.preview_team('P','Verilog yaz');self.assertEqual(next(x for x in plan if x['role']=='Developer')['skills'][0]['id'],old);self.assertNotEqual(old,new)
        self.d.configure('P',aid,'medium',True);plan=self.d.preview_team('P','Verilog yaz');self.assertEqual(next(x for x in plan if x['role']=='Developer')['skills'],[])
        self.d.queue_planned('P','Verilog yaz',expected=plan);self.assertEqual(self.d.assigned(aid),[])
    def test_skill_change_invalidates_plan(self):
        plan=self.d.preview_team('P','Verilog yaz');self.skill('implementation-engineer')
        with self.assertRaises(Blocked):self.d.queue_planned('P','Verilog yaz',expected=plan)
        self.assertEqual(self.d.tasks('P'),[])
    def test_handoff_and_qa_developer_reference_across_restart(self):
        refs=self.d.queue_planned('P','Verilog geliştir, arayüzü test et ve denetle.');roles={t['role']:t['id'] for t in self.d.tasks('P')}
        for ref in refs[:3]:self.assertEqual(self.d.tick(),{ref:'completed'})
        self.d.simulate_quota(20,100);self.assertEqual(self.d.tick(100),{refs[3]:'quota_paused'});self.reopen();self.assertEqual(self.d.tick(119),{});self.assertEqual(self.d.tick(120),{refs[3]:'completed'})
        while self.d.tick(121):pass
        packet=self.packet(roles['QA']);self.assertEqual(packet['handoff']['turn'],roles['UX']);self.assertIn(roles['Developer'],[r['turn'] for r in packet['references']]);self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_dispatch_context').fetchone()[0],len(refs));self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],len(refs))
    def test_context_size_and_no_partial_skill(self):
        aid=self.d.add_role('P','Developer');sid=self.skill('implementation-engineer','x'*6000);self.d.activate_skill('P',sid);self.d.assign_skill('P',aid,sid)
        ref=self.d.queue('P',aid,'small');self.d.tick();p=self.packet(ref);self.assertEqual(p['skills'],[]);self.assertEqual(p['omitted'][0]['reason'],'skill_size')
    def test_tampered_skill_blocks_and_failed_dependency_propagates(self):
        sid=self.skill('project-manager');refs=self.d.queue_planned('P','Verilog yaz, test et');self.d.db.execute('UPDATE demo_skill SET content=? WHERE id=?',('modified',sid));self.assertEqual(self.d.tick(),{refs[0]:'failed'});self.assertEqual(self.d.tick(),{});self.assertTrue(all(t['state']=='failed' for t in self.d.tasks('P')));self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],0)
    def test_other_project_not_in_context(self):
        self.d.create_project('Q');self.d.seed_base('Q');q=self.agent('Manager','Q');ref=self.d.queue('Q',q['id'],'SECRET Q');self.d.tick();refs=self.d.queue_planned('P','Verilog yaz');
        while self.d.tick():pass
        for ref in refs:self.assertNotIn('SECRET Q',json.dumps(self.packet(ref),ensure_ascii=False))
