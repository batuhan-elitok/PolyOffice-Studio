"""Offline regressions of the independent audit: explicit, version-bound QA.
No real inference or network access. SQLite and the candidate filesystem are real.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from polyoffice.agent_tools import parse_action, sha
from polyoffice.cli_runtime import parse_events
from polyoffice.live_office import LiveOffice
from polyoffice.live_runtime import Reply, safe_usage, LiveUncertain
from polyoffice.workspace import Workspace
from tests.test_agent_tools import action, write, finish, qa_review, review_team, review_plan
from tests.test_live_office import consent, agent
from tests.test_live_office import FixtureRuntime
from tests.test_cli_runtime import encode, trace
from tests.test_compact_live import synthetic_team


class QAGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'office.sqlite'
        self.o=LiveOffice(self.path);self.r=FixtureRuntime();self.c=consent()
        self.ws=Workspace(Path(self.tmp.name)/'workspaces',lambda p:p=='p')
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def create(self,agents=None,files=None):
        return self.o.create('p','account','task',agents or review_team(),tool_files=files or {},max_turns=18)
    def replies(self,*texts):
        self.r.run.side_effect=[x if isinstance(x,Exception) else Reply(x,{'total_tokens':10},f'r{i}') for i,x in enumerate(texts)]
    def run_steps(self,j,*texts):self.replies(*texts);return self.o.run(j,self.r,self.c)
    def approved(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),finish(),action('read',path='a.py'),qa_review(),'final'),'completed');return j
    def assert_denied(self,j,path='a.py',text='x=1'):
        with self.assertRaises(ValueError):self.o.stage.publish(j,'p',path,sha(text),self.ws)
        self.assertFalse(self.ws.path('p',path).exists())
    def test_missing_qa_in_plan_stops_before_worker(self):
        j=self.create();plan=json.dumps({'tasks':[{'agent':'dev','task':'write'}]})
        self.assertEqual(self.run_steps(j,plan),'failed');self.assertEqual(self.r.run.call_count,1);self.assertEqual(self.o.stage.files(j),[])
    def test_qa_before_last_developer_stops_plan(self):
        j=self.create(agents=review_team()+[agent('dev2')]);plan=json.dumps({'tasks':[{'agent':a,'task':'x'} for a in ('dev','qa','dev2')]})
        self.assertEqual(self.run_steps(j,plan),'failed');self.assertEqual(self.r.run.call_count,1)
    def test_explicit_rejection_never_overridden_by_manager(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),finish(),action('read',path='a.py'),qa_review('Reject due to defect','reject'),'manager says approved'),'failed')
        self.assertEqual(self.r.run.call_count,5);self.assertEqual(self.o.stage.qa_status(j)['state'],'rejected');self.assert_denied(j)
        self.assertEqual(self.o.run(j,self.r,self.c),'failed');self.assertEqual(self.r.run.call_count,5)
        self.assertEqual(self.o.stage.files(j)[0]['content'],'x=1')
    def test_plain_finish_even_positive_is_not_qa_review(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),finish(),action('read',path='a.py'),finish('APPROVED'),'final'),'failed')
        self.assertEqual(self.o.stage.qa_status(j)['state'],'missing');self.assert_denied(j)
    def test_no_read_or_only_check_is_not_approval(self):
        for prior in ([],[action('check',path='a.py')]):
            j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),finish(),*prior,qa_review(),'final'),'failed')
            self.assertFalse(self.o.stage.qa_status(j)['approved']);self.assert_denied(j)
    def test_two_files_both_must_be_read(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),write('b.py','y=2'),finish(),action('read',path='a.py'),qa_review(),'final'),'failed')
        receipt=json.loads(self.o.stage.receipts(j)[-1]['result']);self.assertEqual(receipt['missing_reads'],['b.py']);self.assert_denied(j)
    def test_other_qa_read_cannot_substitute_for_own_read(self):
        j=self.create(agents=review_team()+[agent('qa2','QA')]);plan=json.dumps({'tasks':[{'agent':a,'task':'x'} for a in ('dev','qa','qa2')]})
        self.assertEqual(self.run_steps(j,plan,write('a.py','x=1'),finish(),action('read',path='a.py'),qa_review(),qa_review(),'final'),'failed');self.assertFalse(self.o.stage.qa_status(j)['approved']);self.assert_denied(j)
    def test_approved_multi_file_and_reopen(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),write('b.py','y=2'),finish(),action('read',path='a.py'),action('read',path='b.py'),qa_review(),'final'),'completed')
        self.o.close();self.o=LiveOffice(self.path);self.assertTrue(self.o.stage.qa_status(j)['approved']);self.assertFalse(self.ws.path('p','a.py').exists())
        for p,t in [('a.py','x=1'),('b.py','y=2')]:
            with self.assertRaisesRegex(ValueError,'Çok dosyalı'):self.o.stage.publish(j,'p',p,sha(t),self.ws)
            self.assertFalse(self.ws.path('p',p).exists())
        self.assertTrue(self.o.stage.qa_status(j)['approved'])
    def test_stale_approval_after_write_even_same_digest(self):
        j=self.approved();self.assertTrue(self.o.stage.qa_status(j)['approved'])
        with self.o.tx():self.o.stage.perform(j,10,'dev','Developer',parse_action(write('a.py','x=1',sha('x=1'))))
        self.assertEqual(self.o.stage.qa_status(j)['state'],'stale_or_incomplete');self.assert_denied(j)
    def test_new_file_after_approval_invalidates_entire_review(self):
        j=self.approved()
        with self.o.tx():self.o.stage.perform(j,10,'dev','Developer',parse_action(write('b.py','y=2')))
        self.assertFalse(self.o.stage.qa_status(j)['approved']);self.assert_denied(j)
    def test_stale_read_even_if_content_restored(self):
        j=self.create()
        with self.o.tx():
            self.o.stage.perform(j,1,'dev','Developer',parse_action(write('a.py','x=1')))
            self.o.stage.perform(j,2,'qa','QA',parse_action(action('read',path='a.py')))
            self.o.stage.perform(j,3,'dev','Developer',parse_action(write('a.py','x=2',sha('x=1'))))
            self.o.stage.perform(j,4,'dev','Developer',parse_action(write('a.py','x=1',sha('x=2'))))
            review=self.o.stage.perform(j,5,'qa','QA',parse_action(qa_review()))
        self.assertFalse(review['ok']);self.assertEqual(review['missing_reads'],['a.py']);self.assertFalse(self.o.stage.qa_status(j)['approved'])
    def test_developer_cannot_approve_as_qa(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),qa_review(),'final'),'failed');self.assertFalse(self.o.stage.qa_status(j)['approved']);self.assert_denied(j)
    def test_unregistered_qa_cannot_approve(self):
        j=self.create()
        with self.o.tx():r=self.o.stage.perform(j,0,'unknown','QA',parse_action(qa_review()))
        self.assertFalse(r['ok']);self.assertFalse(self.o.stage.qa_status(j)['approved'])
    def test_qa_pass_but_final_uncertain_cannot_publish(self):
        j=self.create();self.assertEqual(self.run_steps(j,review_plan(),write('a.py','x=1'),finish(),action('read',path='a.py'),qa_review(),LiveUncertain('interrupted')),'uncertain')
        self.assertTrue(self.o.stage.qa_status(j)['approved']);self.assert_denied(j)
    def test_legacy_completed_without_review_cannot_publish(self):
        j=self.approved()
        # Equivalent pre-upgrade receipt: historical QA finish, not structured decision.
        self.o.db.execute("UPDATE live_tool_receipt SET action='finish',result=? WHERE job=? AND action='qa_review'",(json.dumps({'ok':True,'summary':'reviewed'}),j))
        self.o.close();self.o=LiveOffice(self.path)
        self.assertEqual(self.o.get(j)['state'],'completed');self.assertEqual(self.o.stage.qa_status(j)['state'],'missing');self.assert_denied(j)
    def test_qa_review_strict_schema(self):
        for data in (action('qa_review',decision=True,summary='x'),action('qa_review',decision='maybe',summary='x'),action('qa_review',decision='approve',summary=''),action('qa_review',decision='approve',summary='x',agent='qa'),'{"action":"qa_review","decision":"reject","decision":"approve","summary":"x"}'):
            with self.subTest(data=data),self.assertRaises(ValueError):parse_action(data)
    def test_team_pilot_rejects_even_when_functional_check_passes(self):
        for compact in (False,True):
            out,t=synthetic_team(compact,verdict='reject')
            self.assertEqual(out['status'],'NOT_VERIFIED');self.assertEqual(out['qa_review']['state'],'rejected');self.assertTrue(out['qa_read']);self.assertTrue(out['functional_check']['ok']);self.assertEqual(t.call_count,4 if compact else 5)
    def test_team_pilot_plain_negative_finish_no_pass(self):
        out,t=synthetic_team(True,verdict='legacy_finish')
        self.assertEqual(out['status'],'NOT_VERIFIED');self.assertTrue(out['qa_read']);self.assertTrue(out['functional_check']['ok']);self.assertEqual(t.call_count,4)
    def test_invalid_cached_pairs_consistent_in_legacy_ledger(self):
        for inp,cached,known in [(100,101,False),(100,0,True),(None,0,False),(True,0,False),(100,100,True),(0,0,True),(-1,0,False)]:
            j=self.o.create(str((inp,cached)),'account','text',[agent()]);usage={'input_tokens':inp,'cached_tokens':cached,'output_tokens':1,'total_tokens':101}
            self.r.run.side_effect=None;self.r.run.return_value=Reply('ok',usage,'r')
            self.assertEqual(self.o.run(j,self.r,self.c),'completed');m=self.o.context_report(j);u=self.o.usage(str((inp,cached)))[('agent','a')]['fields']['cached_tokens']
            self.assertEqual(m['cache_pair_known_turns'],int(known));self.assertEqual(u['known'],int(known));self.assertEqual(u['unknown'],int(not known));self.assertEqual(u['reported'],cached if known else 0)
    def test_transport_rejects_impossible_cached_input(self):
        self.assertNotIn('cached_tokens',parse_events(encode(trace(usage={'input_tokens':100,'cached_input_tokens':101,'output_tokens':1})),0).usage)
        self.assertNotIn('cached_tokens',safe_usage({'input_tokens':100,'input_tokens_details':{'cached_tokens':101}}))
        self.assertEqual(safe_usage({'input_tokens':0,'input_tokens_details':{'cached_tokens':0}})['cached_tokens'],0)

if __name__=='__main__':unittest.main()
