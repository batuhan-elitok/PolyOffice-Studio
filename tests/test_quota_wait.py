"""No live network or account access. Explicit fake clock/provider transport."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from polyoffice.quota_wait import provider_policy, can_dispatch, wait_eligible, reset_hint, MAX_AUTO_SECONDS
from polyoffice.cli_runtime import CliRuntime, CliConsent
from polyoffice.live_runtime import LiveBlocked, LiveQuota, LiveQuotaUncertain
from polyoffice.live_office import LiveOffice
from tests.test_cli_runtime import ACCOUNT, MODEL, data, encode, trace
from tests.test_live_office import agent


def snapshot(allowed=True, **kwargs):
    snap={'limitId':'codex','credits':{'balance':'0','hasCredits':False,'unlimited':False},
          'spendControlReached':False,'rateLimitReachedType':None if allowed else 'rate_limit_reached',
          'primary':{'usedPercent':20 if allowed else 100,'resetsAt':1900000000,'windowDurationMins':300}}
    snap.update(kwargs)
    return {'accountId':'fixture-provider-account','ordinaryUsageAllowed':allowed,'rateLimits':snap,'rateLimitsByLimitId':{'codex':snap}}


def observed(allowed=True, **kwargs):
    raw=snapshot(allowed,**kwargs)
    return {**data(limits={'primary':raw['rateLimits']['primary']}),'quota_policy':provider_policy(raw)}


def consent(auto=True, calls=6, expires=None):
    return CliConsent(ACCOUNT,time.time()+900 if expires is None else expires,calls,True,auto_wait=auto,quota_account_tag=observed()['quota_policy']['account_tag'])


class ProofTests(unittest.TestCase):
    def test_authority_and_credit_proof(self):
        self.assertTrue(can_dispatch(observed()));self.assertTrue(wait_eligible(observed(False)))
        self.assertFalse(can_dispatch(observed(False)));self.assertFalse(wait_eligible(observed()))
    def test_no_permission_not_inferred_from_percent(self):
        raw=snapshot();del raw['ordinaryUsageAllowed']
        self.assertFalse(can_dispatch({**data(limits={'primary':{'usedPercent':0}}),'quota_policy':provider_policy(raw)}))
    def test_positive_unlimited_missing_or_malformed_credit(self):
        for credits in ({'hasCredits':True,'unlimited':False,'balance':'1'}, {'hasCredits':False,'unlimited':True,'balance':'0'}, {'hasCredits':False,'unlimited':False}, {'hasCredits':False,'unlimited':False,'balance':'NaN'},None):
            with self.subTest(credits=credits):self.assertFalse(can_dispatch(observed(credits=credits)))
    def test_multibucket_ambiguous(self):
        raw=snapshot();raw['rateLimitsByLimitId']['other']={}
        self.assertFalse(can_dispatch({**observed(),'quota_policy':provider_policy(raw)}))
    def test_spend_control_unknown_or_reached(self):
        for val in (None,True,0):self.assertFalse(can_dispatch(observed(spendControlReached=val)))
    def test_other_limit_reason_not_recoverable(self):
        self.assertFalse(wait_eligible(observed(False,rateLimitReachedType='workspace_member_credits_depleted')))
    def test_unknown_window_and_full_window_block(self):
        self.assertFalse(can_dispatch({**observed(),'limits':{}}))
        self.assertFalse(can_dispatch(observed(primary={'usedPercent':100})))
    def test_reset_hint_latest_full_only(self):
        self.assertEqual(reset_hint({'p':{'usedPercent':100,'resetsAt':100},'s':{'usedPercent':100,'resetsAt':200}}),200)
        self.assertIsNone(reset_hint({'p':{'usedPercent':100,'resetsAt':100},'s':{'usedPercent':100}}))
        self.assertIsNone(reset_hint({'p':{'usedPercent':10,'resetsAt':100}}))
        self.assertIsNone(reset_hint({'p':{'usedPercent':100,'resetsAt':10**100}}))
    def test_auto_consent_expiry_and_cap(self):
        for c in (consent(expires=0),consent(expires=time.time()+MAX_AUTO_SECONDS+100)):
            with self.assertRaises(LiveBlocked):c.check(ACCOUNT)
    def test_preflight_blocks_without_permission_or_zero_credit(self):
        transport=Mock();r=CliRuntime('/fake',metadata_fn=lambda _:{**data(),'quota_policy':{}},execute_fn=transport)
        with self.assertRaises(LiveBlocked):r.run(ACCOUNT,consent(),MODEL,'low','','task')
        transport.assert_not_called()
    def test_provider_denial_even_below_percent(self):
        meta=observed(False,primary={'usedPercent':99,'resetsAt':1900000000});r=CliRuntime('/fake',metadata_fn=lambda _:meta,execute_fn=Mock())
        with self.assertRaises(LiveQuota) as cm:r.run(ACCOUNT,consent(),MODEL,'low','','task')
        self.assertTrue(cm.exception.diagnostics['auto_eligible']);self.assertNotIn('reset_at',cm.exception.diagnostics);r.execute.assert_not_called()
    def test_after_dispatch_quota_is_uncertain(self):
        r=CliRuntime('/fake',metadata_fn=lambda _:observed(),execute_fn=Mock(return_value=(b'bad',1,'cli_quota_or_rate_error')))
        c=consent()
        with self.assertRaises(LiveQuotaUncertain):r.run(ACCOUNT,c,MODEL,'low','','task')
        self.assertEqual(c.calls,5)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'live.sqlite';self.o=LiveOffice(self.path)
        self.a=agent();self.a.update(model=MODEL,effort='low');self.j=self.o.create('p',ACCOUNT,'task',[self.a]);self.c=consent();self.transport=Mock(return_value=(encode(trace()),0));self.meta=Mock(return_value=observed(False));self.events=[];self.r=CliRuntime('/fake',metadata_fn=self.meta,execute_fn=self.transport,progress=self.events.append)
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def pause(self):
        self.assertEqual(self.o.step(self.j,self.r,self.c),'paused');self.assertEqual(self.c.calls,6);self.transport.assert_not_called();self.assertEqual(self.o.quota_status(ACCOUNT)['eligible'],1)
    def test_auto_safe_resume_with_fresh_preflight(self):
        self.meta.side_effect=[observed(False),observed(),observed(),observed()]
        self.assertEqual(self.o.run(self.j,self.r,self.c),'completed');self.assertEqual(self.transport.call_count,1);self.assertEqual(self.c.calls,5);self.assertEqual(self.meta.call_count,4);self.assertFalse(self.o.pool_paused(ACCOUNT));self.assertEqual(len(self.o.steps(self.j)),1)
    def test_manual_default_never_polls(self):
        self.assertEqual(self.o.run(self.j,self.r,consent(False)),'paused');self.assertEqual(self.meta.call_count,1);self.transport.assert_not_called()
    def test_unknown_authority_after_reset_no_dispatch(self):
        self.pause();self.meta.return_value={**data(limits={'primary':{'usedPercent':0,'resetsAt':1}}),'quota_policy':{}}
        self.assertFalse(self.o.wait_quota(self.j,self.r,self.c,sleep=lambda _:None));self.assertTrue(self.o.pool_paused(ACCOUNT));self.transport.assert_not_called()
    def test_account_change_no_dispatch(self):
        self.pause();self.meta.return_value={**observed(),'account':'cli:other'}
        self.assertFalse(self.o.wait_quota(self.j,self.r,self.c,sleep=lambda _:None));self.transport.assert_not_called()
    def test_poll_then_resume(self):
        self.pause();self.meta.side_effect=[observed(False),observed()];sleeps=[]
        self.assertTrue(self.o.wait_quota(self.j,self.r,self.c,sleep=sleeps.append));self.assertEqual(sleeps,[1]*60);self.transport.assert_not_called();self.assertEqual(self.o.get(self.j)['state'],'ready');self.assertTrue(any(e['phase']=='quota_waiting' for e in self.events))
    def test_stop_while_waiting_preserves_checkpoint(self):
        self.pause();flag=[]
        self.assertFalse(self.o.wait_quota(self.j,self.r,self.c,stop=lambda:bool(flag),sleep=flag.append));self.assertEqual(flag,[1]);self.assertEqual(self.o.get(self.j)['state'],'paused');self.transport.assert_not_called()
    def test_expiry_while_waiting_preserves_checkpoint(self):
        self.pause()
        def expire(_):self.c.expires=0
        self.assertFalse(self.o.wait_quota(self.j,self.r,self.c,sleep=expire));self.assertTrue(self.o.pool_paused(ACCOUNT));self.transport.assert_not_called()
    def test_metadata_failure_preserves_checkpoint(self):
        self.pause();self.meta.side_effect=OSError('fixture')
        self.assertFalse(self.o.wait_quota(self.j,self.r,self.c,sleep=lambda _:None));self.assertTrue(self.o.pool_paused(ACCOUNT));self.transport.assert_not_called()
    def test_stale_generation_cannot_release(self):
        self.pause();old=self.o.quota_status(ACCOUNT)['generation'];self.o.db.execute("UPDATE live_quota_wait SET generation='new' WHERE account=?",(ACCOUNT,))
        self.assertFalse(self.o._auto_release(self.j,ACCOUNT,old,self.c,observed(),lambda:False));self.assertTrue(self.o.pool_paused(ACCOUNT));self.transport.assert_not_called()
    def test_restart_preserves_wait_but_not_authorization(self):
        self.pause();q=self.o.quota_status(ACCOUNT);self.o.close();self.o=LiveOffice(self.path);self.assertEqual(q,self.o.quota_status(ACCOUNT));self.meta.reset_mock();self.meta.return_value=observed()
        self.assertEqual(self.o.run(self.j,self.r,consent(False)),'paused');self.meta.assert_not_called();self.transport.assert_not_called()
        self.assertEqual(self.o.run(self.j,self.r,consent()),'completed');self.assertEqual(self.transport.call_count,1)
    def test_recovery_checks_provider_again_before_send(self):
        self.meta.side_effect=[observed(False),observed(),observed(False)]
        self.assertEqual(self.o.run(self.j,self.r,self.c),'paused');self.assertEqual(self.meta.call_count,3);self.transport.assert_not_called();self.assertTrue(self.o.pool_paused(ACCOUNT))
    def test_postdispatch_quota_never_replayed(self):
        self.meta.return_value=observed();self.transport.return_value=(b'bad',1,'cli_quota_or_rate_error')
        self.assertEqual(self.o.run(self.j,self.r,self.c),'uncertain');self.assertEqual(self.o.quota_status(ACCOUNT)['eligible'],0);self.assertEqual(self.o.run(self.j,self.r,consent()),'uncertain');self.assertEqual(self.transport.call_count,1)
    def test_old_pool_without_evidence_manual_only(self):
        self.o.db.execute('INSERT INTO live_pool VALUES(?,?,?)',(ACCOUNT,1,'old'));self.o.db.execute("UPDATE live_job SET state='paused' WHERE id=?",(self.j,));self.assertIsNone(self.o.quota_status(ACCOUNT)['eligible']);self.assertEqual(self.o.run(self.j,self.r,self.c),'paused');self.meta.assert_not_called()
    def test_completed_manager_not_repeated_on_resume(self):
        manager=dict(self.a,role='Manager');dev=dict(self.a,id='dev',name='Dev',role='Developer');j=self.o.create('p',ACCOUNT,'task',[manager,dev]);m=trace(json.dumps({'tasks':[{'agent':'dev','task':'do'}]}));sid=m[0]['thread_id']
        self.transport.side_effect=[(encode(m),0),(encode(trace('work')),0),(encode(trace('summary',sid=sid)),0)]
        self.meta.side_effect=[observed(),observed(),observed(False),observed(),observed(),observed(),observed(),observed()]
        self.assertEqual(self.o.run(j,self.r,self.c),'completed');self.assertEqual(self.transport.call_count,3);self.assertIn(sid,self.transport.call_args_list[-1].args[0]);self.assertEqual([s['state'] for s in self.o.steps(j)],['completed']*3)

class MetadataTests(unittest.TestCase):
    def test_sanitized_rpc_snapshot_and_account_recheck(self):
        from contextlib import nullcontext
        from polyoffice.cli_runtime import metadata
        client=Mock();account={'account':{'type':'chatgpt','email':'test@example.invalid'}}
        client.call.side_effect=[account,snapshot(),{'data':[{'id':MODEL,'supportedReasoningEfforts':[{'reasoningEffort':'low'}]}]},account]
        with patch('polyoffice.cli_runtime.server',return_value=nullcontext(client)):
            info=metadata('/fake')
        self.assertEqual(info['account'],ACCOUNT);self.assertTrue(can_dispatch(info));self.assertEqual(info['catalog'],{MODEL:['low']});self.assertNotIn('fixture-provider-account',json.dumps(info));self.assertNotIn('test@example.invalid',json.dumps(info));self.assertEqual([x.args[0] for x in client.call.call_args_list],['account/read','account/rateLimits/read','model/list','account/read'])
    def test_account_changes_during_metadata(self):
        from contextlib import nullcontext
        from polyoffice.cli_runtime import metadata
        client=Mock();client.call.side_effect=[{'account':{'type':'chatgpt','email':'test@example.invalid'}},snapshot(),{'data':[]},{'account':{'type':'chatgpt','email':'other@example.invalid'}}]
        with patch('polyoffice.cli_runtime.server',return_value=nullcontext(client)):
            with self.assertRaises(LiveBlocked):metadata('/fake')
    def test_unknown_rpc_is_not_permission(self):
        from contextlib import nullcontext
        from polyoffice.cli_runtime import metadata
        from polyoffice.codex_probe import RpcFault
        client=Mock();account={'account':{'type':'chatgpt','email':'test@example.invalid'}};client.call.side_effect=[account,RpcFault('-32600'),{'data':[]},account]
        with patch('polyoffice.cli_runtime.server',return_value=nullcontext(client)):
            info=metadata('/fake')
        self.assertEqual(info['limits'],{});self.assertFalse(can_dispatch(info))
    def test_manual_mode_cannot_ignore_known_credit_conflict(self):
        t=Mock();r=CliRuntime('/fake',metadata_fn=lambda _:observed(credits={'hasCredits':True,'unlimited':False,'balance':'1'}),execute_fn=t)
        with self.assertRaises(LiveBlocked):r.run(ACCOUNT,consent(False),MODEL,'low','','task')
        t.assert_not_called()
    def test_same_email_different_provider_id_blocks_auto(self):
        raw=snapshot();raw['accountId']='other-provider-account';meta={**observed(),'quota_policy':provider_policy(raw)};t=Mock();r=CliRuntime('/fake',metadata_fn=lambda _:meta,execute_fn=t)
        with self.assertRaises(LiveBlocked):r.run(ACCOUNT,consent(),MODEL,'low','','task')
        t.assert_not_called()
    def test_missing_provider_id_not_authoritative(self):
        raw=snapshot();del raw['accountId']
        self.assertFalse(can_dispatch({**observed(),'quota_policy':provider_policy(raw)}))
