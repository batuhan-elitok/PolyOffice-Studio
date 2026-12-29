"""Audit regression tests. Fixtures only, no inference."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from polyoffice.cli_runtime import CliRuntime
from polyoffice.live_office import LiveOffice
from polyoffice.live_runtime import LiveBlocked, LiveUncertain
from polyoffice.quota_wait import can_dispatch
from tests.test_cli_runtime import ACCOUNT, MODEL, data, consent, encode, trace
from tests.test_quota_wait import observed, consent as auto_consent
from tests.test_live_office import agent

class GateTests(unittest.TestCase):
    def blocked(self,d,c=None):
        t=Mock();c=c or consent()
        with self.assertRaises(LiveBlocked):CliRuntime('/fake',metadata_fn=lambda _:d,execute_fn=t).run(ACCOUNT,c,MODEL,'low','','task')
        t.assert_not_called();self.assertEqual(c.calls,6)
    def test_manual_missing_policy_blocks_before_dispatch(self):
        self.blocked({**data(),'quota_policy':{}})
    def test_manual_missing_ordinary_permission_blocks(self):
        d=observed();d['quota_policy']['ordinary']=None;self.blocked(d)
    def test_manual_unknown_credit_blocks(self):self.blocked(observed(credits=None))
    def test_manual_missing_tag_blocks(self):
        c=consent();c.quota_account_tag=None;self.blocked(observed(),c)
    def test_manual_changed_tag_blocks(self):
        d=observed();d['quota_policy']['account_tag']='a'*64;self.blocked(d)
    def test_bad_secondary_not_hidden_by_primary(self):
        self.assertFalse(can_dispatch(observed(secondary={'usedPercent':None})))
        self.assertFalse(can_dispatch(observed(secondary='bad')))
    def test_postflight_changed_account_no_answer_no_retry(self):
        d=observed();d['quota_policy']['account_tag']='a'*64
        r=CliRuntime('/fake',metadata_fn=Mock(side_effect=[observed(),d]),execute_fn=Mock(return_value=(encode(trace()),0)))
        c=consent()
        with self.assertRaises(LiveUncertain):r.run(ACCOUNT,c,MODEL,'low','','task')
        self.assertEqual(c.calls,5);self.assertEqual(r.execute.call_count,1)
    def test_postflight_missing_metadata_no_answer(self):
        r=CliRuntime('/fake',metadata_fn=Mock(side_effect=[observed(),OSError()]),execute_fn=Mock(return_value=(encode(trace()),0)))
        with self.assertRaises(LiveUncertain):r.run(ACCOUNT,consent(),MODEL,'low','','task')
        self.assertEqual(r.execute.call_count,1)
    def test_postflight_exhaustion_does_not_discard_identity_verified_turn(self):
        r=CliRuntime('/fake',metadata_fn=Mock(side_effect=[observed(),observed(False)]),execute_fn=Mock(return_value=(encode(trace()),0)))
        self.assertEqual(r.run(ACCOUNT,consent(),MODEL,'low','','task').text,'BLUE')

class LedgerAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'live.sqlite';self.o=LiveOffice(self.path)
        a=agent();a.update(model=MODEL,effort='low');self.j=self.o.create('p',ACCOUNT,'task',[a]);self.c=auto_consent();self.meta=Mock(return_value=observed(False));self.transport=Mock(return_value=(encode(trace()),0));self.r=CliRuntime('/fake',metadata_fn=self.meta,execute_fn=self.transport)
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def test_auto_recovery_limit_survives_restart(self):
        self.assertEqual(self.o.step(self.j,self.r,self.c),'paused')
        self.meta.return_value=observed();self.assertTrue(self.o.wait_quota(self.j,self.r,self.c))
        self.meta.return_value=observed(False);self.assertEqual(self.o.step(self.j,self.r,self.c),'paused')
        self.o.close();self.o=LiveOffice(self.path);self.meta.reset_mock();self.meta.return_value=observed()
        self.assertEqual(self.o.run(self.j,self.r,auto_consent()),'paused');self.meta.assert_not_called();self.transport.assert_not_called()
    def test_job_tag_cannot_be_changed_with_new_consent(self):
        self.assertEqual(self.o.step(self.j,self.r,self.c),'paused')
        self.o.resume(self.j,quota_checked=True)
        c=consent();c.quota_account_tag='a'*64;d=observed();d['quota_policy']['account_tag']=c.quota_account_tag;self.meta.return_value=d
        self.assertEqual(self.o.step(self.j,self.r,c),'paused');self.transport.assert_not_called()
    def test_postflight_mismatch_persists_uncertain(self):
        self.meta.side_effect=[observed(),{**observed(),'account':'cli:other'}]
        self.assertEqual(self.o.run(self.j,self.r,self.c),'uncertain')
        self.assertEqual(self.o.run(self.j,self.r,auto_consent()),'uncertain');self.assertEqual(self.transport.call_count,1)
        self.assertIsNone(self.o.steps(self.j)[0]['answer'])
