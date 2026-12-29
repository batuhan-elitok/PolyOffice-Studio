"""v0.9.9.5 regression and comparative fixture benchmark. No real model calls."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4
from polyoffice.agent_tools import parse_action, sha
from polyoffice.cli_runtime import CliRuntime
from polyoffice.cli_team_pilot import team_run
from polyoffice.dispatch_context import digest
from polyoffice.live_office import LiveOffice
from tests.test_cli_runtime import ACCOUNT, MODEL, consent, data, encode, trace
from tests.test_live_office import agent
from tests.test_agent_tools import action, write, finish, qa_review


def combined(path='add.py', text='def add(a,b): return a+b', expected=None, summary='candidate created'):
    return action('write_finish',path=path,text=text,expected=expected,summary=summary)


def synthetic_team(compact, good=True, qa_read=True, fallback=False, verdict="approve"):
    m,d,q=(str(uuid4()) for _ in range(3))
    plan=json.dumps({'tasks':[{'agent':'dev','task':'write then finish'},{'agent':'qa','task':'read then qa_review'}]})
    source='def add(a,b): return a+b' if good else 'def add(a,b): return a-b'
    msgs=[(plan,m)]
    if compact and not fallback:msgs.append((combined(text=source),d))
    else:msgs.extend([(write('add.py',source),d),(finish('candidate created'),d)])
    msgs.extend([(action('read' if qa_read else 'check',path='add.py'),q),(finish('rejected') if verdict=='legacy_finish' else qa_review('reviewed' if verdict=='approve' else 'rejected',verdict),q),('Final: functional check separate.',m)])
    transport=Mock(side_effect=[(encode(trace(text,sid)),0) for text,sid in msgs])
    out=team_run(CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=transport),consent(),MODEL,'low',compact=compact)
    return out,transport


class CompactPilotTests(unittest.TestCase):
    def test_five_turn_compact_team(self):
        out,t=synthetic_team(True)
        self.assertEqual(out['status'],'PASS');self.assertEqual(t.call_count,5)
        self.assertEqual(out['remaining_calls'],1);self.assertTrue(out['independent_sessions'])
        self.assertTrue(out['candidate_written']);self.assertTrue(out['qa_read']);self.assertEqual(out['functional_check']['passed'],4)
        self.assertEqual(out['optimization']['combined_write_finishes'],1);self.assertFalse(out['published'])
        self.assertIn('resume',t.call_args_list[3].args[0]);self.assertIn('resume',t.call_args_list[4].args[0]);self.assertNotIn('resume',t.call_args_list[2].args[0])
    def test_legacy_comparison_measures_bytes_not_token_savings(self):
        base,_=synthetic_team(False);new,_=synthetic_team(True)
        self.assertEqual(base['status'],new['status']);self.assertEqual(base['completed_turns'],6)
        self.assertLess(new['optimization']['context_bytes'],base['optimization']['context_bytes'])
        self.assertEqual(new['optimization']['context_known_turns'],5)
    def test_fallback_legacy_actions_still_supported(self):
        out,t=synthetic_team(True,fallback=True)
        self.assertEqual(out['status'],'PASS');self.assertEqual(t.call_count,6);self.assertEqual(out['optimization']['combined_write_finishes'],0)
    def test_compact_wrong_function_rejected(self):
        out,_=synthetic_team(True,good=False)
        self.assertEqual(out['status'],'NOT_VERIFIED');self.assertFalse(out['functional_check']['ok'])
    def test_compact_qa_read_still_required(self):
        out,_=synthetic_team(True,qa_read=False)
        self.assertEqual(out['status'],'NOT_VERIFIED');self.assertFalse(out['qa_read'])


class CompactLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'live.sqlite';self.o=LiveOffice(self.path);self.c=consent();self.transport=Mock()
        self.r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=self.transport)
        self.sid=str(uuid4())
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def profile(self,role='Developer',id='dev',skills=None):
        a=agent(id,role,MODEL);a['effort']='low';a['skills']=skills or [];return a
    def create(self,files=None,compact=None,agents=None,limit=6,goal='Create candidate',reference=''):
        return self.o.create('p',ACCOUNT,goal,agents or [self.profile()],reference=reference,tool_files=files or {},max_turns=limit,compact_tools=compact)
    def responses(self,*texts):
        self.transport.side_effect=[(encode(trace(text,self.sid)),0) for text in texts]
    def packet(self,j,i):
        row=self.o.steps(j)[i];job=self.o.get(j);return json.loads(self.o._context(job,row,json.loads(job['agents']))[2])
    def receipt(self,j,i=0):return json.loads(self.o.stage.receipts(j)[i]['result'])
    def test_default_new_cli_tool_job_optimized_and_persisted(self):
        j=self.create();self.assertTrue(self.o.stage.compact(j));self.o.close();self.o=LiveOffice(self.path);self.assertTrue(self.o.stage.compact(j))
    def test_legacy_job_does_not_change_policy_on_restart(self):
        j=self.create(compact=False);self.o.close();self.o=LiveOffice(self.path);self.assertFalse(self.o.stage.compact(j))
        self.responses(combined(),finish());self.assertEqual(self.o.step(j,self.r,self.c),'ready');self.assertEqual(self.o.stage.files(j),[]);self.assertFalse(self.receipt(j)['finished'])
        self.assertEqual(self.o.run(j,self.r,self.c),'completed')
    def test_old_database_migration_does_not_enable_compact(self):
        j=self.create(compact=False);self.o.db.execute('DROP TABLE live_tool_compact');self.o.close();self.o=LiveOffice(self.path);self.assertFalse(self.o.stage.compact(j))
    def test_legacy_rest_cannot_enable_compact(self):
        with self.assertRaises(ValueError):self.o.create('p','rest','task',[self.profile()],tool_files={},compact_tools=True)
        self.assertEqual(self.o.jobs('p'),[])
    def test_text_only_job_cannot_enable_compact(self):
        with self.assertRaises(ValueError):self.o.create('p',ACCOUNT,'task',[self.profile()],compact_tools=True)
    def test_valid_combined_one_step_and_no_publish(self):
        j=self.create();self.responses(combined());self.assertEqual(self.o.run(j,self.r,self.c),'failed')
        self.assertEqual(self.transport.call_count,1);self.assertTrue(self.receipt(j)['finished']);self.assertTrue(self.receipt(j)['syntax']['ok'])
        self.assertEqual(self.o.stage.files(j)[0]['published'],0);self.assertIn('işlevsel',self.o.get(j)['detail'])
    def test_stale_digest_no_finish_no_mutation(self):
        j=self.create({'add.py':'x=1'});self.responses(combined(expected='0'*64),combined(expected=sha('x=1')))
        self.assertEqual(self.o.step(j,self.r,self.c),'ready');self.assertEqual(self.o.stage.files(j)[0]['content'],'x=1');self.assertFalse(self.receipt(j)['finished']);self.assertNotIn('summary',self.receipt(j))
        self.assertEqual(self.o.run(j,self.r,self.c),'failed');self.assertEqual(self.transport.call_count,2)
    def test_invalid_syntax_does_not_finish_can_repair(self):
        bad='def f(:';j=self.create();self.responses(combined(text=bad),combined(expected=sha(bad)))
        self.assertEqual(self.o.step(j,self.r,self.c),'ready');self.assertTrue(self.receipt(j)['ok']);self.assertFalse(self.receipt(j)['finished']);self.assertFalse(self.receipt(j)['syntax']['ok'])
        self.assertEqual(self.o.run(j,self.r,self.c),'failed');self.assertTrue(self.receipt(j,1)['finished'])
    def test_unsupported_hdl_cannot_claim_combined_finish(self):
        j=self.create();self.responses(combined(path='adder.v',text='module adder; endmodule'),finish('not compiled'))
        self.assertEqual(self.o.step(j,self.r,self.c),'ready');self.assertFalse(self.receipt(j)['finished']);self.assertEqual(self.receipt(j)['syntax']['kind'],'unsupported')
        self.assertEqual(self.o.run(j,self.r,self.c),'failed');self.assertEqual(self.o.context_report(j)['combined_write_finishes'],0)
    def test_invalid_json_does_not_finish(self):
        j=self.create();self.responses(combined(path='x.json',text='{"a":NaN}'))
        self.assertEqual(self.o.step(j,self.r,self.c),'ready');self.assertFalse(self.receipt(j)['finished'])
    def test_read_only_role_cannot_write_finish(self):
        j=self.create();
        with self.o.tx():r=self.o.stage.perform(j,0,'qa','QA',parse_action(combined()))
        self.assertFalse(r['ok']);self.assertFalse(r['finished']);self.assertEqual(self.o.stage.files(j),[])
    def test_no_path_scope_expansion(self):
        j=self.create();self.responses(combined(path='outside/a.py'));self.assertEqual(self.o.step(j,self.r,self.c),'ready');self.assertFalse(self.receipt(j)['finished']);self.assertEqual(self.o.stage.files(j),[])
    def test_rollback_atomic_write_and_receipt(self):
        j=self.create();self.responses(combined());original=self.o.stage.perform
        def fail(*a):original(*a);raise RuntimeError('injected')
        with patch.object(self.o.stage,'perform',side_effect=fail),self.assertRaises(RuntimeError):self.o.step(j,self.r,self.c)
        self.o.close();self.o=LiveOffice(self.path);self.assertEqual(self.o.stage.files(j),[]);self.assertEqual(self.o.stage.receipts(j),[])
        self.assertEqual(self.o.recover(),1);self.assertEqual(self.o.get(j)['state'],'uncertain')
    def test_ambiguous_transport_no_replay(self):
        j=self.create();self.transport.side_effect=[(b'bad',0)]
        self.assertEqual(self.o.run(j,self.r,self.c),'uncertain');self.assertEqual(self.o.run(j,self.r,self.c),'uncertain');self.assertEqual(self.transport.call_count,1);self.assertEqual(self.o.stage.files(j),[])
    def test_latest_read_retained_without_duplicate_receipt(self):
        j=self.create({'add.py':'marker\n'});self.responses(action('read',path='add.py'));self.assertEqual(self.o.step(j,self.r,self.c),'ready')
        packet=self.packet(j,1);self.assertEqual(packet['last_tool_result']['text'],'marker\n');self.assertEqual(packet['last_tool_action'],'read');self.assertEqual(packet['tool_receipts'],[]);self.assertEqual(packet['tool_manifest'][0]['sha256'],sha('marker\n'))
    def test_final_summary_only_once_and_write_code_not_repeated(self):
        out,t=synthetic_team(True);self.assertEqual(out['status'],'PASS')
        final=json.loads(t.call_args_list[-1].args[1].split('--- TASK DATA ---\n',1)[1]);self.assertEqual(len(final['expert_summaries']),2)
        self.assertEqual([s['summary'] for s in final['expert_summaries']],['candidate created','reviewed'])
        self.assertTrue(all('summary' not in r['result'] for r in final['tool_receipts']));self.assertNotIn('def add(a,b)',json.dumps(final['tool_receipts']))
    def test_required_skill_not_silently_dropped(self):
        skills=[{'name':f's{i}','content':'a'*5500,'digest':digest('a'*5500)} for i in range(3)]
        j=self.create(agents=[self.profile(skills=skills)],goal='g'*8192,reference='r'*5500)
        self.assertEqual(self.o.step(j,self.r,self.c),'failed');self.transport.assert_not_called();self.assertEqual(self.c.calls,6)
    def test_history_omission_count_and_latest_result(self):
        j=self.create({'add.py':'x=1'},limit=18)
        # Distinct receipts exercise historical cap without dispatch or repeated-action stop.
        with self.o.tx():
            for i in range(10):self.o.stage.perform(j,i,'dev','Developer',{'action':'read','path':'add.py'})
        packet=self.packet(j,0);self.assertEqual(packet['receipt_history_omitted'],2);self.assertEqual(len(packet['tool_receipts']),7);self.assertEqual(packet['last_tool_result']['text'],'x=1')
    def test_context_metrics_unknown_cache_not_zero(self):
        j=self.create();self.transport.return_value=(encode(trace(combined(),self.sid,usage={'input_tokens':100,'cached_input_tokens':101,'output_tokens':2})),0)
        self.assertEqual(self.o.run(j,self.r,self.c),'failed');m=self.o.context_report(j)
        self.assertEqual(m['reported_input_tokens'],100);self.assertEqual(m['cache_pair_unknown_turns'],1);self.assertEqual(m['cache_pair_known_turns'],0);self.assertGreater(m['context_bytes'],0)
    def test_context_metrics_known_cache(self):
        j=self.create();self.responses(combined());self.assertEqual(self.o.run(j,self.r,self.c),'failed');m=self.o.context_report(j)
        self.assertEqual(m['reported_cached_input_tokens'],8704);self.assertEqual(m['reported_uncached_input_tokens'],11298);self.assertEqual(m['cache_pair_known_turns'],1)
    def test_context_metrics_exclude_uncertain(self):
        j=self.create();self.transport.return_value=(b'bad',0);self.assertEqual(self.o.run(j,self.r,self.c),'uncertain');m=self.o.context_report(j)
        self.assertEqual(m['completed_turns'],0);self.assertEqual(m['unverified_turns'],1);self.assertEqual(m['context_bytes'],0)
    def test_combined_schema_rejects_invalid_summary_and_extra_fields(self):
        for raw in (combined(summary=''),combined(summary='a'*2501),combined(expected=True),combined(path='../a.py'),action('write_finish',path='a.py',expected=None,text='x=1',summary='x',publish=True)):
            with self.subTest(raw=raw[:60]),self.assertRaises(ValueError):parse_action(raw)
