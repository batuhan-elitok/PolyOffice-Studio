"""Offline plan acceptance, atomicity, and persistence."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from polyoffice.demo import DemoOffice, Blocked
from polyoffice.team import plan_roles

class PlannedTeamTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.path=Path(self.tmp.name)/'test.sqlite'
        self.d=DemoOffice(self.path);self.addCleanup(lambda:self.d.close());self.d.create_project('P');self.d.seed_base('P')
    def test_rules_are_small_and_role_specific(self):
        self.assertEqual(plan_roles('Merhaba'),('Manager',))
        self.assertEqual(plan_roles('Verilog UART modülü yaz, test et'),('Manager','Developer','QA'))
        self.assertEqual(plan_roles('Bir web sitesi geliştir, arayüzü incele, test et'),('Prompt Architect','Manager','Developer','UX','QA'))
        self.assertEqual(plan_roles('Kaynak araştır ve güvenlik denetimi yap'),('Manager','Researcher','Critic'))
        for p in ('', ' '*9,'x'*8193):
            with self.assertRaises(ValueError):plan_roles(p)
    def test_preview_is_read_only_and_dynamic(self):
        before=self.d.agents('P');plan=self.d.preview_team('P','Verilog UART modülü yaz, test et')
        self.assertEqual([{k:x[k] for k in ('role','action')} for x in plan],[{'role':'Manager','action':'reuse'},{'role':'Developer','action':'create'},{'role':'QA','action':'create'}]);self.assertEqual(plan[0]['agent']['id'],next(a['id'] for a in before if a['role']=='Manager'));self.assertEqual(before,self.d.agents('P'));self.assertEqual(self.d.tasks('P'),[])
        refs=self.d.queue_planned('P','Verilog UART modülü yaz, test et',expected=plan)
        self.assertEqual(len(refs),3);self.assertEqual({a['role'] for a in self.d.agents('P')},{'Manager','Prompt Architect','Observer','Developer','QA'})
        for ref in refs:self.assertEqual(self.d.tick(),{ref:'completed'})
        self.assertEqual(self.d.tick(),{});self.assertEqual(len({t['task'] for t in self.d.tasks('P')}),1)
    def test_reuse_does_not_remove_extras(self):
        a=self.d.add_role('P','Developer');b=self.d.add_role('P','UX');self.d.queue_planned('P','Verilog yaz')
        self.assertIn(a,{x['id'] for x in self.d.agents('P')});self.assertIn(b,{x['id'] for x in self.d.agents('P')});self.assertEqual(sum(x['role']=='Developer' for x in self.d.agents('P')),1)
        self.assertNotIn('UX',[t['role'] for t in self.d.tasks('P')])
    def test_failure_atomic_no_partial_agents_or_jobs(self):
        qa=self.d.add_role('P','QA');self.d.queue('P',qa,'already busy');before=self.d.agents('P')
        with self.assertRaises(Blocked):self.d.queue_planned('P','Verilog yaz, test et')
        self.assertEqual(before,self.d.agents('P'));self.assertEqual(len(self.d.tasks('P')),1)
    def test_stale_preview_blocks(self):
        plan=self.d.preview_team('P','Verilog yaz');self.d.add_role('P','Developer')
        with self.assertRaises(Blocked):self.d.queue_planned('P','Verilog yaz',expected=plan)
        self.assertEqual(self.d.tasks('P'),[])
    def test_palette_add_archive_restore_and_unique_names(self):
        a=self.d.add_role('P','Researcher');b=self.d.add_role('P','Researcher');self.assertIn('Araştırma',self.d.departments('P'));self.assertNotEqual(a,b);self.assertEqual(self.d.agent('P',b)['name'],'Araştırmacı 2')
        self.d.archive('P',a);c=self.d.add_role('P','Researcher');self.assertEqual(self.d.agent('P',c)['name'],'Araştırmacı 3');self.d.archive('P',a,restore=True);self.assertEqual(self.d.agent('P',a)['name'],'Araştırmacı')
    def test_plan_quota_survives_restart(self):
        refs=self.d.queue_planned('P','Verilog yaz, test et');self.d.simulate_quota(20,100);self.assertEqual(self.d.tick(100),{refs[0]:'quota_paused'})
        self.d.close();self.d=DemoOffice(self.path);self.d.recover();self.assertEqual(self.d.tick(119),{});self.assertEqual(self.d.tick(120),{refs[0]:'completed'})
        for i,ref in enumerate(refs[1:],121):self.assertEqual(self.d.tick(i),{ref:'completed'})
        self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],3)
    def test_other_project_isolation(self):
        self.d.create_project('Q');self.d.seed_base('Q');self.d.queue_planned('P','Verilog yaz')
        self.assertEqual(len(self.d.agents('Q')),3);self.assertEqual(self.d.tasks('Q'),[])
