"""All CLI responses in these tests are fixtures or a local test process; no inference."""
import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from uuid import uuid4
from polyoffice.cli_runtime import (CliRuntime,CliConsent,arguments,parse_events,execute,
    fingerprint,exhausted,MAX_OUTPUT)
from polyoffice.live_runtime import LiveBlocked,LiveUncertain,LiveQuota
from polyoffice.live_office import LiveOffice
from tests.test_live_office import agent

ACCOUNT=fingerprint({'type':'chatgpt','email':'test@example.invalid'})
MODEL='gpt-example'
TAG=hashlib.sha256(b'fixture-provider-account').hexdigest()

def data(account=ACCOUNT, limits=None):
    from polyoffice.quota_wait import provider_policy
    windows={'primary':{'usedPercent':20,'resetsAt':1900000000}} if limits is None else limits
    raw={'accountId':'fixture-provider-account','ordinaryUsageAllowed':True,'rateLimits':{'limitId':'codex','credits':{'balance':'0','hasCredits':False,'unlimited':False},'spendControlReached':False,'rateLimitReachedType':None,**windows}}
    return {'account':account,'catalog':{MODEL:['low','medium']},'limits':windows,'quota_policy':provider_policy(raw)}

def consent(calls=6,credits=True,expires=None):return CliConsent(ACCOUNT,time.time()+100 if expires is None else expires,calls,credits,quota_account_tag=TAG)

def trace(text='BLUE',sid=None,usage=None):
    sid=sid or str(uuid4())
    return [{'type':'thread.started','thread_id':sid},{'type':'turn.started'},
            {'type':'item.completed','item':{'id':'i','type':'agent_message','text':text}},
            {'type':'turn.completed','usage':usage if usage is not None else {'input_tokens':20002,'cached_input_tokens':8704,'output_tokens':5,'reasoning_output_tokens':0,'cache_write_input_tokens':0}}]

def encode(events):return '\n'.join(json.dumps(e) for e in events).encode()

class EventTests(unittest.TestCase):
    def test_user_blue_shape(self):
        r=parse_events(encode(trace()),0);self.assertEqual(r.text,'BLUE');self.assertEqual(r.usage['total_tokens'],20007);self.assertEqual(r.usage['cached_tokens'],8704);self.assertEqual(r.usage['reasoning_tokens'],0);self.assertIsNone(r.model)
    def test_usage_missing_not_invented(self):self.assertEqual(parse_events(encode(trace(usage={})),0).usage,{})
    def test_invalid_usage_not_counted(self):self.assertEqual(parse_events(encode(trace(usage={'input_tokens':True,'output_tokens':-1})),0).usage,{})
    def test_nonzero_even_completed_uncertain(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace()),1)
    def test_missing_completion_uncertain(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace()[:-1]),0)
    def test_malformed_json(self):
        with self.assertRaises(LiveUncertain):parse_events(b'not json',0)
    def test_duplicate_turn(self):
        t=trace();t.insert(2,t[1]);
        with self.assertRaises(LiveUncertain):parse_events(encode(t),0)
    def test_missing_thread(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace()[1:]),0)
    def test_resumed_id_mismatch(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace()),0,str(uuid4()))
    def test_resumed_id_match(self):
        sid=str(uuid4());self.assertEqual(parse_events(encode(trace(sid=sid)),0,sid).response_id,sid)
    def test_tool_events_rejected(self):
        for kind in ('command_execution','file_change','mcp_tool_call','web_search','collab_tool_call'):
            with self.subTest(kind=kind):
                t=trace();t.insert(2,{'type':'item.started','item':{'type':kind}})
                with self.assertRaises(LiveUncertain):parse_events(encode(t),0)
    def test_provider_error_rejected_without_raw_text(self):
        t=trace();t.insert(2,{'type':'error','message':'private'});
        with self.assertRaises(LiveUncertain) as cm:parse_events(encode(t),1)
        self.assertNotIn('private',str(cm.exception))
    def test_output_cap(self):
        with self.assertRaises(LiveUncertain):parse_events(b'x'*(MAX_OUTPUT+1),0)
    def test_credential_like_output_rejected(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace('sk-proj-'+'a'*40)),0)
    def test_blank_answer_rejected(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace(' ')),0)
    def test_extra_event_after_completion_rejected(self):
        with self.assertRaises(LiveUncertain):parse_events(encode(trace()+[{'type':'error'}]),0)

class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.transport=Mock(return_value=(encode(trace()),0));self.meta=Mock(return_value=data());self.r=CliRuntime('/fake/codex',metadata_fn=self.meta,execute_fn=self.transport)
    def test_fingerprint_no_email_in_key(self):self.assertTrue(ACCOUNT.startswith('cli:'));self.assertNotIn('test@example',ACCOUNT)
    def test_non_chatgpt_rejected(self):
        with self.assertRaises(LiveBlocked):fingerprint({'type':'apiKey','email':'x'})
    def test_missing_account_id_rejected(self):
        with self.assertRaises(LiveBlocked):fingerprint({'type':'chatgpt'})
    def test_account_change_blocks(self):
        self.meta.return_value=data('cli:other')
        with self.assertRaises(LiveBlocked):self.r.run(ACCOUNT,consent(),MODEL,'low','','hello')
        self.transport.assert_not_called()
    def test_expired_consent_blocks(self):
        with self.assertRaises(LiveBlocked):self.r.run(ACCOUNT,consent(expires=0),MODEL,'low','','hello')
        self.transport.assert_not_called()
    def test_credits_not_confirmed(self):
        with self.assertRaises(LiveBlocked):self.r.run(ACCOUNT,consent(credits=False),MODEL,'low','','hello')
        self.transport.assert_not_called()
    def test_quota_preflight_no_request(self):
        self.meta.return_value=data(limits={'primary':{'usedPercent':100}})
        with self.assertRaises(LiveQuota):self.r.run(ACCOUNT,consent(),MODEL,'low','','hello')
        self.transport.assert_not_called()
    def test_missing_quota_is_not_zero(self):self.assertFalse(exhausted({}));self.assertFalse(exhausted({'primary':{'usedPercent':None}}))
    def test_unknown_model_rejected(self):
        with self.assertRaises(LiveBlocked):self.r.run(ACCOUNT,consent(),'gpt-other','low','','hello')
        self.transport.assert_not_called()
    def test_unsupported_effort_rejected(self):
        with self.assertRaises(LiveBlocked):self.r.run(ACCOUNT,consent(),MODEL,'high','','hello')
        self.transport.assert_not_called()
    def test_exact_call_budget(self):
        c=consent(1);self.r.run(ACCOUNT,c,MODEL,'low','','hello')
        with self.assertRaises(LiveBlocked):self.r.run(ACCOUNT,c,MODEL,'low','','hello')
        self.assertEqual(self.transport.call_count,1)
    def test_uncertain_still_consumes_call(self):
        c=consent(1);self.transport.return_value=(b'bad',0)
        with self.assertRaises(LiveUncertain):self.r.run(ACCOUNT,c,MODEL,'low','','hello')
        self.assertEqual(c.calls,0);self.assertEqual(self.transport.call_count,1)
    def test_prompt_not_in_args_and_no_shell(self):
        self.r.run(ACCOUNT,consent(),MODEL,'low','instruction','task & echo test')
        args,prompt=self.transport.call_args.args;self.assertNotIn('task & echo test',args);self.assertIn('task & echo test',prompt);self.assertIn('read-only',args);self.assertIn('forced_login_method="chatgpt"',args);self.assertIn('--ignore-user-config',args);self.assertNotIn('--yolo',args)
    def test_model_effort_config(self):
        a=arguments('codex',MODEL,'low');self.assertIn(MODEL,a);self.assertIn('model_reasoning_effort="low"',a)
    def test_default_model_not_sent(self):self.assertNotIn('--model',arguments('codex','default','default'))
    def test_session_id_only(self):
        sid=str(uuid4());self.assertEqual(arguments('codex',MODEL,'low',sid)[-3:],['resume',sid,'-'])
        with self.assertRaises(LiveBlocked):arguments('codex',MODEL,'low','--last')
    def test_invalid_model_argument(self):
        with self.assertRaises(LiveBlocked):arguments('codex','x;cmd','low')
    def test_local_process_no_credentials_env(self):
        # Python fixture stands in for the executable. -C is a Python unsupported switch;
        # inspect subprocess arguments rather than launching a real provider here.
        with patch('polyoffice.cli_runtime.subprocess.run') as run,patch.dict(os.environ,{'OPENAI_API_KEY':'secret','CODEX_API_KEY':'secret'}):
            run.return_value.returncode=0;execute(['codex','exec','-'],'test')
            kw=run.call_args.kwargs;self.assertNotIn('OPENAI_API_KEY',kw['env']);self.assertNotIn('CODEX_API_KEY',kw['env']);self.assertEqual(kw['input'],b'test');self.assertFalse(kw.get('shell',False));self.assertEqual(run.call_args.args[0][2],'-C')

class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.o=LiveOffice(Path(self.tmp.name)/'live.sqlite')
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def profile(self,**kw):
        a=agent(**kw);a['model']=MODEL;a['effort']='low';return a
    def test_independent_team_and_manager_resume(self):
        manager=self.profile(role="Manager");worker=dict(manager,id='dev',name='Dev',role='Developer',department='Engineering')
        j=self.o.create('p',ACCOUNT,'task',[manager,worker]);m=str(uuid4());d=str(uuid4());t=Mock(side_effect=[(encode(trace(json.dumps({'tasks':[{'agent':'dev','task':'do'}]}),m)),0),(encode(trace('work done',d)),0),(encode(trace('summary',m)),0)])
        r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t)
        self.assertEqual(self.o.run(j,r,consent()),'completed');self.assertEqual(t.call_count,3)
        self.assertNotIn('resume',t.call_args_list[0].args[0]);self.assertNotIn('resume',t.call_args_list[1].args[0]);self.assertIn(m,t.call_args_list[2].args[0]);self.assertNotIn(d,t.call_args_list[2].args[0]);self.assertEqual(self.o.usage('p')[('agent',manager['id'])]['reported'],40014)
    def test_old_rest_job_cannot_dispatch(self):
        j=self.o.create('p','old-account','task',[self.profile()]);t=Mock();r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t)
        self.assertEqual(self.o.run(j,r,consent()),'paused');t.assert_not_called()
    def test_quota_pause_and_manual_resume(self):
        j=self.o.create('p',ACCOUNT,'task',[self.profile()]);t=Mock(return_value=(encode(trace()),0));meta=Mock(return_value=data(limits={'primary':{'usedPercent':100}}));r=CliRuntime('/fake',metadata_fn=meta,execute_fn=t)
        self.assertEqual(self.o.run(j,r,consent()),'paused');t.assert_not_called();self.assertTrue(self.o.pool_paused(ACCOUNT))
        with self.assertRaises(LiveBlocked):self.o.resume(j)
        self.o.resume(j,quota_checked=True);meta.return_value=data();self.assertEqual(self.o.run(j,r,consent()),'completed');self.assertEqual(t.call_count,1)
    def test_uncertain_no_replay(self):
        j=self.o.create('p',ACCOUNT,'task',[self.profile()]);t=Mock(return_value=(b'bad',0));r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t)
        self.assertEqual(self.o.run(j,r,consent()),'uncertain');self.assertEqual(self.o.run(j,r,consent()),'uncertain');self.assertEqual(t.call_count,1)
    def test_no_session_cross_job(self):
        t=Mock(side_effect=[(encode(trace()),0),(encode(trace()),0)]);r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t)
        for i in range(2):self.assertEqual(self.o.run(self.o.create('p',ACCOUNT,'task',[self.profile()]),r,consent()),'completed')
        self.assertTrue(all('resume' not in c.args[0] for c in t.call_args_list))


class TeamPilotTests(unittest.TestCase):
    def make(self,good=True,qa_read=True):
        m,d,q=(str(uuid4()) for _ in range(3));plan={'tasks':[{'agent':'dev','task':'write then finish'},{'agent':'qa','task':'read then finish'}]}
        replies=[(json.dumps(plan),m),(json.dumps({'action':'write','path':'add.py','expected':None,'text':'def add(a,b): return a+b' if good else 'def add(a,b): return a-b'}),d),(json.dumps({'action':'finish','summary':'candidate created'}),d),(json.dumps({'action':'read','path':'add.py'} if qa_read else {'action':'check','path':'add.py'}),q),(json.dumps({'action':'qa_review','decision':'approve','summary':'reviewed'}),q),('summary',m)]
        t=Mock(side_effect=[(encode(trace(text,sid)),0) for text,sid in replies]);return CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t),t
    def test_six_call_team_independent_functional_evidence(self):
        from polyoffice.cli_team_pilot import team_run
        r,t=self.make();out=team_run(r,consent(),MODEL,'low');self.assertEqual(out['status'],'PASS');self.assertEqual(t.call_count,6);self.assertTrue(out['independent_sessions']);self.assertEqual(out['functional_check']['passed'],4);self.assertFalse(out['published']);self.assertIn('resume',t.call_args_list[2].args[0]);self.assertIn('resume',t.call_args_list[4].args[0]);self.assertIn('resume',t.call_args_list[5].args[0])
    def test_wrong_function_not_accepted(self):
        from polyoffice.cli_team_pilot import team_run
        r,t=self.make(good=False);out=team_run(r,consent(),MODEL,'low');self.assertEqual(out['status'],'NOT_VERIFIED');self.assertFalse(out['functional_check']['ok']);self.assertEqual(t.call_count,6)
    def test_qa_must_read_not_only_claim(self):
        from polyoffice.cli_team_pilot import team_run
        r,t=self.make(qa_read=False);out=team_run(r,consent(),MODEL,'low');self.assertEqual(out['status'],'NOT_VERIFIED');self.assertFalse(out['qa_read'])

class PilotSafetyTests(unittest.TestCase):
    def test_release_blocks_single_pilot_before_confirmation(self):
        from polyoffice import cli_pilot
        with patch.object(cli_pilot,'executable',return_value='/fake'),patch.object(cli_pilot,'metadata',return_value=data()),patch.object(cli_pilot,'CliRuntime') as runtime,patch('builtins.input',return_value='HAYIR') as ask,patch('sys.argv',['pilot']),patch('builtins.print'):
            self.assertEqual(cli_pilot.main(),1);runtime.assert_not_called();ask.assert_not_called()
    def test_metadata_only_no_model(self):
        from polyoffice import cli_pilot
        with patch.object(cli_pilot,'executable',return_value='/fake'),patch.object(cli_pilot,'metadata',return_value=data()),patch.object(cli_pilot,'CliRuntime') as runtime,patch('sys.argv',['pilot','--metadata-only']),patch('builtins.print'):
            self.assertEqual(cli_pilot.main(),0);runtime.assert_not_called()
    def test_release_blocks_team_pilot_before_confirmation(self):
        from polyoffice import cli_team_pilot
        with patch.object(cli_team_pilot,'executable',return_value='/fake'),patch.object(cli_team_pilot,'metadata',return_value=data()),patch.object(cli_team_pilot,'CliRuntime') as runtime,patch('builtins.input',return_value='HAYIR') as ask,patch('sys.argv',['pilot']),patch('builtins.print'):
            self.assertEqual(cli_team_pilot.main(),1);runtime.assert_not_called();ask.assert_not_called()
    def test_stderr_classification_never_contains_raw(self):
        from polyoffice.cli_runtime import process_diagnostic
        self.assertEqual(process_diagnostic(b'error: unexpected argument --secret sk-abc'),'cli_argument_error')
        self.assertEqual(process_diagnostic(b'private text'),'cli_other_or_unreported')
    def test_process_diagnostics_propagate(self):
        r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=lambda *a:(b'',2,'cli_argument_error'))
        with self.assertRaises(LiveUncertain) as cm:r.run(ACCOUNT,consent(),MODEL,'low','','hello')
        self.assertEqual(cm.exception.diagnostics,{'cli_exit_code':2,'cli_diagnostic':'cli_argument_error'})
