"""Offline mission acceptance tests, including actual child-process termination."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from polyoffice.demo import DemoOffice
from polyoffice.conversations import Blocked
from polyoffice.provider import QuotaReached


class MissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'demo.sqlite';self.d=DemoOffice(self.path);self.addCleanup(lambda:self.d.close())
        self.d.create_project('FPGA');self.d.seed_base('FPGA')
    def make(self,project='FPGA',goal='Verilog UART yaz, test et.',**kw):
        return self.d.missions.create(project,goal,'Bağımsız doğrulama gerekli.',
                     confirmed=True,expected=self.d.missions.preview(project,goal),**kw)
    def state(self,mid,project='FPGA'):
        return next(x for x in self.d.missions.list(project) if x['id']==mid)
    def detail(self,mid):return self.d.missions.detail('FPGA',mid)
    def reopen(self):
        self.d.close();self.d=DemoOffice(self.path);self.d.recover()
    def run_to_end(self,mid,now=1000):
        for i in range(100):
            if self.state(mid)['state']!='active':return self.state(mid)
            self.d.tick(now+i)
        self.fail('Mission did not terminate')
    def test_plan_preview_and_approval_is_atomic(self):
        goal='Verilog test';plan=self.d.missions.preview('FPGA',goal)
        self.assertEqual(len(self.d.agents('FPGA')),3)
        self.assertEqual([x['role'] for x in plan][-2:],['QA','Critic'])
        with self.assertRaises(Blocked):self.d.missions.create('FPGA',goal,'test',expected=plan)
        self.d.add_role('FPGA','Developer')
        with self.assertRaises(Blocked):self.d.missions.create('FPGA',goal,'test',expected=plan,confirmed=True)
        self.assertEqual(self.d.missions.list('FPGA'),[]);self.assertEqual(self.d.tasks('FPGA'),[])
    def test_success_requires_review_evidence(self):
        mid=self.make();m=self.run_to_end(mid)
        self.assertEqual(m['state'],'succeeded');self.assertEqual(m['done'],m['total'])
        steps=self.detail(mid)['steps'];self.assertEqual([s['role'] for s in steps][-2:],['QA','Critic'])
        self.assertEqual([s['verdict'] for s in steps][-2:],['pass','pass'])
        self.assertIn('gerçek ürün testi değil',m['reason']);self.assertEqual(m['calls'],len(steps))
        self.assertEqual(m['tokens'],self.d.office.totals('task')[mid]['totalTokens']['reported'])
    def test_revision_feedback_and_checkpoint(self):
        mid=self.make(fixture='repair');m=self.run_to_end(mid)
        self.assertEqual((m['state'],m['round']),('succeeded',1));steps=self.detail(mid)['steps']
        self.assertEqual(len(steps),8);self.assertEqual(sum(s['verdict']=='fail' for s in steps),1)
        second=next(s for s in steps if s['round']==1)
        packet=json.loads(self.d.db.execute('SELECT packet FROM demo_dispatch_context WHERE turn=?',(second['turn'],)).fetchone()[0])
        self.assertEqual(packet['mission']['feedback'],[{'role':'QA','finding':'fixture_missing_edge_case'}])
        events=[s['event'] for s in self.detail(mid)['checkpoints']]
        self.assertEqual(events.count('revision'),1);self.assertEqual(events.count('receipt'),8)
    def test_stagnation_ends_even_with_more_revision_budget(self):
        mid=self.make(fixture='stalled',max_revisions=10);m=self.run_to_end(mid)
        self.assertEqual((m['state'],m['round']),('review',1));self.assertIn('ilerleme yok',m['reason'])
        self.assertFalse(self.d.tick());self.assertEqual(m['calls'],8)
    def test_low_autonomy_prevents_revision_and_is_pinned(self):
        self.d.set_autonomy('FPGA',1);mid=self.make(fixture='repair');self.d.set_autonomy('FPGA',5)
        m=self.run_to_end(mid);self.assertEqual((m['state'],m['round'],m['autonomy']),('review',0,1))
    def test_revision_limit_zero(self):
        mid=self.make(fixture='repair',max_revisions=0);m=self.run_to_end(mid)
        self.assertEqual((m['state'],m['round']),('review',0));self.assertIn('Revizyon',m['reason'])
    def test_turn_budget_is_checked_before_revision(self):
        mid=self.make(fixture='repair',max_turns=5);m=self.run_to_end(mid)
        self.assertEqual((m['state'],m['calls'],m['total']),('exhausted',4,4))
    def test_token_budget_is_admitted_before_receipt(self):
        mid=self.make(max_tokens=100);m=self.run_to_end(mid)
        self.assertEqual(m['state'],'exhausted');self.assertLessEqual(m['tokens'],100)
        self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],0)
        self.assertTrue(all(s['state']=='cancelled' for s in self.detail(mid)['steps']))
    def test_active_time_budget_at_step_boundary(self):
        mid=self.make(max_active_seconds=1);self.d.tick(1)
        self.d.db.execute('UPDATE demo_mission_permit SET elapsed_ms=1000')
        m=self.run_to_end(mid);self.assertEqual((m['state'],m['calls']),('exhausted',1))
    def test_quota_resume_after_restart_no_budget_charged_for_wait(self):
        mid=self.make(fixture='repair');self.d.tick(1);before=self.state(mid)
        self.d.simulate_quota(20,2);self.d.tick(2);waiting=self.state(mid)
        self.assertEqual(waiting['display_state'],'quota_wait');self.assertEqual(waiting['tokens'],before['tokens']);self.assertEqual(waiting['active_ms'],before['active_ms'])
        self.reopen();self.assertFalse(self.d.tick(21));self.assertEqual(self.state(mid)['calls'],1)
        self.d.tick(22);m=self.run_to_end(mid,23);self.assertEqual(m['state'],'succeeded');self.assertEqual(m['calls'],8)
    def test_pause_and_global_stop_survive_restart(self):
        mid=self.make();self.d.tick(1);self.d.missions.control('FPGA',mid,'pause');self.reopen()
        self.assertFalse(self.d.tick(2));self.assertEqual(self.state(mid)['state'],'paused')
        self.d.missions.control('FPGA',mid,'resume');self.d.stop();self.assertFalse(self.d.tick(3))
        self.d.stop(False);self.assertEqual(self.run_to_end(mid)['state'],'succeeded')
    def test_manual_cancel_preserves_completed(self):
        mid=self.make();self.d.tick();self.d.missions.control('FPGA',mid,'cancel');self.reopen()
        self.assertFalse(self.d.tick());self.assertEqual(self.state(mid)['state'],'cancelled')
        self.assertEqual([s['state'] for s in self.detail(mid)['steps']],['completed','cancelled','cancelled','cancelled'])
    def test_cross_project_access_and_paused_does_not_block_other_project(self):
        mid=self.make();self.d.missions.control('FPGA',mid,'pause');self.d.create_project('Other');other=self.make(project='Other')
        with self.assertRaises(LookupError):self.d.missions.control('Other',mid,'cancel')
        with self.assertRaises(LookupError):self.d.missions.detail('Other',mid)
        for i in range(12):self.d.tick(i)
        self.assertEqual(self.state(other,'Other')['state'],'succeeded');self.assertEqual(self.state(mid)['calls'],0)
    def test_missing_evidence_cannot_succeed(self):
        mid=self.make();self.d.tick();first=self.detail(mid)['steps'][0]['turn']
        self.d.db.execute('DELETE FROM demo_mission_evidence WHERE turn=?',(first,))
        self.assertEqual(self.run_to_end(mid)['state'],'review')
    def test_edited_evidence_cannot_succeed(self):
        mid=self.make(fixture='repair')
        for i in range(3):self.d.tick(i)
        self.d.db.execute("UPDATE demo_mission_evidence SET verdict='pass',finding='fixture_check_pass' WHERE verdict='fail'")
        self.assertEqual(self.run_to_end(mid)['state'],'review')
    def test_agent_change_requires_new_plan_before_revision(self):
        mid=self.make(fixture='repair');self.d.tick(1)
        manager=next(a for a in self.d.agents('FPGA') if a['role']=='Manager');self.d.configure('FPGA',manager['id'],'high',False)
        m=self.run_to_end(mid);self.assertEqual(m['state'],'review');self.assertIn('ayar',m['reason'])
    def test_quota_rejection_after_admission_reuses_reservation(self):
        mid=self.make();first=self.detail(mid)['steps'][0]['turn']
        with patch.object(self.d.provider,'run',side_effect=QuotaReached(10)):
            self.assertEqual(self.d.tick(1),{first:'quota_paused'})
        reserved=self.state(mid)['tokens'];self.assertGreater(reserved,0)
        self.assertEqual(self.d.tick(10),{first:'completed'});self.assertEqual(self.state(mid)['calls'],1)
        self.assertEqual(self.state(mid)['tokens'],reserved);self.assertEqual(self.run_to_end(mid)['state'],'succeeded')
    def test_uncertain_without_receipt_stops_and_does_not_retry(self):
        mid=self.make()
        with patch.object(self.d.provider,'run',side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):self.d.tick()
        self.reopen();self.assertFalse(self.d.tick());m=self.state(mid);self.assertEqual(m['state'],'review');self.assertEqual(m['calls'],1)
        self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],0)
    def test_real_child_crash_after_receipt_before_ack(self):
        mid=self.make(fixture='repair')
        script='''from polyoffice.demo import DemoOffice
from pathlib import Path
import sys,os
x=DemoOffice(Path(sys.argv[1]));original=x.provider.run
def crash(s,o,t,p,cb):
    return original(s,o,t,p,lambda _:os._exit(73))
x.provider.run=crash;x.tick(1)
'''
        result=subprocess.run([sys.executable,'-B','-c',script,str(self.path)],cwd=Path(__file__).resolve().parents[1],timeout=15)
        self.assertEqual(result.returncode,73);self.assertEqual(self.state(mid)['display_state'],'recovery')
        self.reopen();self.assertEqual(self.state(mid)['done'],1)
        m=self.run_to_end(mid);self.assertEqual((m['state'],m['calls']),('succeeded',8))
        self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],8)
        self.assertEqual(self.d.office.totals('task')[mid]['totalTokens'],{'reported':m['tokens'],'unknown_turns':0})
    def test_concurrent_workers_admit_once(self):
        mid=self.make(fixture='repair');barrier=Barrier(2)
        def run(_):
            d=DemoOffice(self.path)
            try:
                barrier.wait(timeout=5)
                for i in range(30):d.tick(100+i)
            finally:d.close()
        with ThreadPoolExecutor(2) as executor:list(executor.map(run,range(2)))
        m=self.run_to_end(mid);self.assertEqual((m['state'],m['calls']),('succeeded',8))
        self.assertEqual(self.d.db.execute('SELECT count(*) FROM demo_receipt').fetchone()[0],8)
        self.assertEqual(self.d.db.execute("SELECT count(*) FROM demo_mission_checkpoint WHERE event='revision'").fetchone()[0],1)
    def test_backup_preserves_mission_plan_and_checkpoint(self):
        mid=self.make(fixture='repair');self.d.tick(1);self.d.simulate_quota(10,2);self.d.tick(2)
        path=Path(self.tmp.name)/'copy.sqlite';self.d.backup(path);restored=DemoOffice(path)
        try:
            restored.recover();self.assertEqual(restored.missions.detail('FPGA',mid),self.detail(mid))
            self.assertFalse(restored.tick(11));restored.tick(12)
            for i in range(20):restored.tick(13+i)
            self.assertEqual(restored.missions.list('FPGA')[0]['state'],'succeeded')
        finally:restored.close()


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in desktop display required')
class MissionPanelTests(unittest.TestCase):
    def test_mission_tab_create_controls_and_project_isolation(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        from polyoffice.mission_panel import FIXTURE_TITLES
        with tempfile.TemporaryDirectory() as t:
            root=tk.Tk();app=Desktop(root,DemoOffice(Path(t)/'test.sqlite'));root.update()
            try:
                panel=app.mission_panel;app.open_page('missions');root.update()
                self.assertIn(str(app.pages['missions']),app.tabs.tabs());panel.goal.insert('1.0','Verilog test')
                values={'criteria':'test','turns':'24','tokens':'25000','seconds':'3600','revisions':'2','fixture':FIXTURE_TITLES['repair']}
                with patch.object(app,'form',return_value=values),patch.object(app,'confirm_team',return_value=True):panel.start()
                mid=panel.tree.selection()[0];panel.control('pause');app.refresh();self.assertIn('Duraklatıldı',str(panel.tree.item(mid,'values')))
                panel.control('resume');app.refresh()
                while app.office.tick():pass
                app.refresh();self.assertIn('Simülasyon geçti',str(panel.tree.item(mid,'values')));self.assertIn('receipt',panel.info.get('1.0','end'))
                for w,h in [(1500,900),(1280,720),(1050,620)]:
                    root.geometry(f'{w}x{h}+0+0');root.update();self.assertGreater(panel.info.winfo_height(),30)
                p=app.office.create_project('Other');app.project.set(p);app.refresh();self.assertFalse(panel.tree.get_children())
            finally:app.close()
