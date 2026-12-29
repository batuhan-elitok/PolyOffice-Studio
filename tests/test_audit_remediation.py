"""v0.9.8 regressions; no external model or paid requests."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from polyoffice.spending import PlanPolicy, PublishedPolicy, require_policy
from polyoffice.provider import Availability
from polyoffice.live_runtime import PlanRuntime, Consent, Reply, LiveBlocked, LiveUncertain, payload
from polyoffice.live_office import LiveOffice
from polyoffice.live_lock import dispatch_lock
from polyoffice.live_pilot import SinglePilot, PROMPT
from polyoffice.oauth import DIRECT
from polyoffice.functional_check import run_cases
from polyoffice.dispatch_context import digest
from tests.test_live_office import agent,consent,FixturePolicy
from tests.test_live_office import FixtureRuntime


RECORD={'client':'client','scope':DIRECT+' resource.invoke','access':'fixture'}
CAT={'models':[{'slug':'gpt-example','visibility':'list'}]}

class SpendingTests(unittest.TestCase):
    def test_default_source_no_proof(self):
        self.assertIsNone(PublishedPolicy().read('account','client'))
        with self.assertRaises(PermissionError):require_policy(PublishedPolicy(),'account','client')
    def test_manual_consent_cannot_unlock_normal_rest(self):
        t=Mock();r=PlanRuntime(None,credential_fn=lambda *_:RECORD,catalog_fn=Mock(return_value=CAT),transport=t)
        with self.assertRaisesRegex(LiveBlocked,'credit_policy_unverified'):r.run('account',consent(),'gpt-example','low','','test')
        t.assert_not_called()
    def test_wrong_account_or_client_proof(self):
        for a,c in [('wrong','client'),('account','wrong')]:
            with self.subTest(a=a,c=c):
                p=Mock();p.read.return_value=PlanPolicy(a,c,time.time()+60,True,Availability(True))
                with self.assertRaises(PermissionError):require_policy(p,'account','client',capacity=True)
    def test_expired_nonfinite_and_wrong_type_proof(self):
        for expiry in [time.time()-1,float('inf'),float('nan'),True,'tomorrow']:
            p=Mock();p.read.return_value=PlanPolicy('account','client',expiry,True,Availability(True))
            with self.subTest(expiry=expiry),self.assertRaises(PermissionError):require_policy(p,'account','client')
    def test_credits_enabled_unknown_capacity(self):
        for credits,available in [(False,True),(None,True),(True,None),(True,False),(True,1)]:
            p=Mock();p.read.return_value=PlanPolicy('account','client',time.time()+60,credits,Availability(available))
            with self.subTest(credits=credits,available=available),self.assertRaises(PermissionError):require_policy(p,'account','client',capacity=True)
    def test_policy_revocation_before_dispatch(self):
        p=Mock();p.read.side_effect=[PlanPolicy('account','client',time.time()+60,True,Availability(True)),None]
        t=Mock();r=PlanRuntime(None,credential_fn=lambda *_:RECORD,catalog_fn=lambda *_,**__:CAT,transport=t,policies=p)
        with self.assertRaises(LiveBlocked):r.run('account',consent(),'gpt-example','low','','test')
        t.assert_not_called()
    def test_model_removed_at_dispatch(self):
        t=Mock();r=PlanRuntime(None,credential_fn=lambda *_:RECORD,catalog_fn=lambda *_,**__:{'models':[]},transport=t,policies=FixturePolicy())
        with self.assertRaises(LiveBlocked):r.run('account',consent(),'gpt-example','low','','test')
        t.assert_not_called()
    def test_account_token_changes_after_catalog(self):
        t=Mock();cred=Mock(side_effect=[RECORD,dict(RECORD,access='other')]);r=PlanRuntime(None,credential_fn=cred,catalog_fn=lambda *_,**__:CAT,transport=t,policies=FixturePolicy())
        with self.assertRaises(LiveBlocked):r.run('account',consent(),'gpt-example','low','','test')
        t.assert_not_called()
    def test_consent_nonfinite(self):
        for expiry in (float('nan'),float('inf'),True):
            with self.assertRaises(LiveBlocked):Consent('account','client',20,True,expiry).check('account','client')

class PilotTests(unittest.TestCase):
    def make(self,cred=None,cat=None,transport=None):
        self.t=transport or Mock(return_value=Reply('BLUE',{'total_tokens':3,'extra':'secret'},'r'))
        return SinglePilot(None,'account',RECORD,['gpt-example'],credential_fn=cred or (lambda *_:RECORD),catalog_fn=cat or (lambda *_,**__:CAT),transport=self.t)
    def test_only_fixed_synthetic_input_and_one_call(self):
        p=self.make();result=p.run('gpt-example',consent(),explicit=True)
        self.assertEqual(result['status'],'PASS');self.assertFalse(result['office_unlocked']);self.assertEqual(result['usage'],{'total_tokens':3})
        self.assertEqual(self.t.call_args.args[1]['input'],[{'role':'user','content':PROMPT}]);self.assertEqual(self.t.call_args.args[1]['instructions'],'')
        with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(),explicit=True)
        self.assertEqual(self.t.call_count,1)
    def test_approval_and_cap_required(self):
        for c,explicit in [(consent(),False),(consent(cap=100),True),(consent(credits_off=False),True),(consent(account='wrong'),True),(consent(expires=time.time()-1),True)]:
            p=self.make()
            with self.subTest(c=c,explicit=explicit),self.assertRaises(LiveBlocked):p.run('gpt-example',c,explicit=explicit)
            self.t.assert_not_called()
    def test_no_retry_even_after_uncertain(self):
        p=self.make(transport=Mock(side_effect=LiveUncertain('network')))
        with self.assertRaises(LiveUncertain):p.run('gpt-example',consent(),explicit=True)
        with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(),explicit=True)
        self.assertEqual(self.t.call_count,1)
    def test_missing_model_or_scope(self):
        for kw in [{'cat':lambda *_,**__:{'models':[]}},{'cred':lambda *_:dict(RECORD,scope='openid')}]:
            p=self.make(**kw)
            with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(),explicit=True)
            self.t.assert_not_called()
    def test_concurrent_pilot_permit_only_one_transport(self):
        from concurrent.futures import ThreadPoolExecutor
        p=self.make()
        def attempt():
            try:return p.run('gpt-example',consent(),explicit=True)['status']
            except LiveBlocked:return 'BLOCKED'
        with ThreadPoolExecutor(2) as ex:results=list(ex.map(lambda _:attempt(),range(2)))
        self.assertCountEqual(results,['PASS','BLOCKED']);self.assertEqual(self.t.call_count,1)
    def test_response_mismatch_no_raw_output(self):
        p=self.make(transport=Mock(return_value=Reply('NOT BLUE sensitive text',{},'r')));r=p.run('gpt-example',consent(),explicit=True)
        self.assertEqual(r['status'],'FAIL_EXPECTED_TEXT');self.assertNotIn('sensitive',json.dumps(r))

class RecoveryAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'live.sqlite';self.o=LiveOffice(self.path)
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def job(self,a=None):return self.o.create('p','account','goal',a or [agent()])
    def test_os_lock_blocks_recovery_and_other_worker(self):
        j=self.job();other=LiveOffice(self.path);r=FixtureRuntime()
        try:
            with dispatch_lock(self.o.lock_path) as held:
                self.assertTrue(held);self.assertEqual(other.recover(),0);self.assertEqual(other.step(j,r,consent()),'busy');r.run.assert_not_called()
                with self.assertRaises(LiveBlocked):other.abandon(j)
        finally:other.close()
    def test_dead_worker_reconciled_without_replay_and_other_job_runs(self):
        j=self.job();second=self.job();script='''import os,sys\nfrom unittest.mock import Mock\nfrom polyoffice.live_office import LiveOffice\nfrom tests.test_live_office import consent, FixtureRuntime\no=LiveOffice(sys.argv[1]);r=FixtureRuntime();r.run.side_effect=lambda *a:os._exit(72);o.step(sys.argv[2],r,consent())'''
        proc=subprocess.run([sys.executable,'-B','-c',script,str(self.path),j],timeout=15,capture_output=True)
        self.assertEqual(proc.returncode,72,proc.stderr.decode(errors='replace'));self.assertEqual(self.o.get(j)['state'],'running')
        r=FixtureRuntime();r.run.return_value=Reply('done',{'total_tokens':3},'r');self.assertEqual(self.o.run(second,r,consent()),'completed')
        self.assertEqual(self.o.get(j)['state'],'uncertain');self.assertEqual(self.o.run(j,r,consent()),'uncertain');self.assertEqual(r.run.call_count,1)
        self.assertEqual(self.o.db.execute('SELECT count(*) FROM live_claim').fetchone()[0],0)
    def test_recover_idempotent_and_legacy_job_requires_manual(self):
        a=self.job();b=self.job();self.o.db.execute("UPDATE live_job SET state='running' WHERE id IN (?,?)",(a,b));self.o.db.execute("UPDATE live_step SET state='running' WHERE job IN (?,?)",(a,b));self.o.db.execute('INSERT INTO live_claim VALUES(?,0)',(a,))
        self.assertEqual(self.o.recover(),1);self.assertEqual(self.o.recover(),0);self.assertEqual(self.o.get(a)['state'],'uncertain');self.assertEqual(self.o.get(b)['state'],'running');self.o.abandon(b)
    def test_input_ledger_does_not_duplicate_plain_context(self):
        j=self.o.create('p','account','private project example',[agent()]);r=FixtureRuntime();r.run.return_value=Reply('done',{},'r');self.o.run(j,r,consent())
        stored=json.loads(self.o.steps(j)[0]['input']);self.assertEqual(set(stored),{'instruction_sha256','prompt_sha256','bytes'});self.assertNotIn('private project example',json.dumps(stored))
    def test_same_name_agents_separated_and_missing_fields(self):
        a=agent('uuid-a');b=agent('uuid-b');a['name']=b['name']='Same'
        for profile,usage in [(a,{'total_tokens':5,'input_tokens':4,'output_tokens':1}),(b,{'total_tokens':7,'input_tokens':6,'cached_tokens':0})]:
            j=self.job([profile]);r=FixtureRuntime();r.run.return_value=Reply('done',usage,'r');self.o.run(j,r,consent())
        u=self.o.usage('p');self.assertEqual(u['agent','uuid-a']['reported'],5);self.assertEqual(u['agent','uuid-b']['reported'],7);self.assertNotIn(('agent','Same'),u)
        self.assertEqual(u['agent','uuid-a']['fields']['cached_tokens'],{'reported':0,'known':0,'unknown':1});self.assertEqual(u['agent','uuid-b']['fields']['cached_tokens'],{'reported':0,'known':1,'unknown':0})
    def test_guard_rejects_literal_credentials_before_persistence(self):
        fake='sk-proj-'+'X'*30
        for goal,ref,skills,files in [(fake,'',[],None),('goal',fake,[],None),('goal','',[{'name':'x','content':fake,'digest':digest(fake)}],None),('goal','',[],{'a.py':fake})]:
            with self.subTest(kind=(bool(ref),bool(skills),bool(files))),self.assertRaises(ValueError):self.o.create('p','account',goal,[agent(skills=skills)],reference=ref,tool_files=files)
        self.assertEqual(self.o.jobs('p'),[])
    def test_guard_transport_context(self):
        with self.assertRaises(LiveBlocked):payload('gpt-example','low','test','-----BEGIN PRIVATE KEY-----')
    def test_stage_functional_hash_and_fail(self):
        j=self.o.create('p','account','goal',[agent()],tool_files={'a.py':'def add(a,b): return a-b'})
        report=self.o.stage.functional_cases(j,'a.py','add',[{'args':[2,3],'expected':5}]);self.assertFalse(report['ok']);self.assertEqual(report['sha256'],digest('def add(a,b): return a-b'))

class FunctionalTests(unittest.TestCase):
    def run_add(self,text):return run_cases(text,'add',[{'args':[2,3],'expected':5},{'args':[-2,2],'expected':0}])
    def test_valid_and_wrong_function(self):
        self.assertTrue(self.run_add('def add(a,b): return a+b')['ok']);self.assertFalse(self.run_add('def add(a,b): return a-b')['ok'])
    def test_unsafe_expressions_rejected(self):
        for text in ['import os\ndef add(a,b): return a+b','def add(a,b): return __import__("os")','def add(a,b): return a.__class__','@print\ndef add(a,b): return a+b','def add(a,b=3): return a+b','def add(a,b):\n a=5\n return a+b','def add(a,b): return a**b','def add(a,b): return 0 if a==0 else open("x")']:
            with self.subTest(text=text),self.assertRaises(ValueError):self.run_add(text)
    def test_arithmetic_error_and_bounds(self):
        self.assertFalse(run_cases('def f(a,b): return a//b','f',[{'args':[1,0],'expected':0}])['ok']);self.assertFalse(run_cases('def f(a,b): return a*b','f',[{'args':[2**62,3],'expected':0}])['ok'])
    def test_conditional_allowed(self):
        self.assertTrue(run_cases('def f(a,b): return a if a>b else b','f',[{'args':[2,3],'expected':3},{'args':[4,3],'expected':4}])['ok'])
    def test_invalid_cases(self):
        for cases in [[],[{'args':[True,1],'expected':2}],[{'args':[1],'expected':2}],[{'args':[1,1],'expected':True}]]:
            with self.assertRaises(ValueError):run_cases('def add(a,b): return a+b','add',cases)

@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in display')
class AuditUITests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        self.tmp=tempfile.TemporaryDirectory();self.root=tk.Tk();self.app=Desktop(self.root,DemoOffice(Path(self.tmp.name)/'demo.sqlite'));self.app.open_page('live');self.root.update();self.panel=self.app.live_panel
    def tearDown(self):self.app.close();self.tmp.cleanup()
    def test_locked_live_profile_cannot_change(self):
        a=next(x for x in self.panel.agent_map.values() if x['role']=='Manager');self.panel.agent_tree.selection_set(a['id']);self.app.office.configure(self.panel.project,a['id'],a['effort'],True)
        with patch.object(self.app,'form') as form:
            with self.assertRaises(LiveBlocked):self.panel.configure()
            form.assert_not_called()
    def test_lock_changed_during_dialog_rechecked(self):
        a=next(x for x in self.panel.agent_map.values() if x['role']=='Manager');self.panel.agent_tree.selection_set(a['id'])
        def dialog(*args,**kw):
            self.app.office.configure(self.panel.project,a['id'],a['effort'],True);return {'model':'gpt-example','effort':'low'}
        with patch.object(self.app,'form',side_effect=dialog),self.assertRaises(LiveBlocked):self.panel.configure()
        self.assertIsNone(self.app.office.db.execute('SELECT 1 FROM ui_live_profile WHERE agent=?',(a['id'],)).fetchone())
    def test_long_tabs_multiple_widths_selected_visible(self):
        a=self.app;p=a.project.get()
        for i in range(15):
            name=f'very-long-document-{i:02d}-tab-audit.txt';a.workspace.create(p,name);a.open_file(name)
        for width in (1050,1280,1500):
            self.root.geometry(f'{width}x720+0+0');self.root.update()
            for key in ('live','settings','tasks'):
                a.open_page(key);self.root.update();_,l,r,_=next(x for x in a.tabs._regions if x[0]==a.tabs.select());left=a.tabs.canvas.canvasx(0)
                if r-l<=a.tabs.canvas.winfo_width():self.assertGreaterEqual(l,left-1);self.assertLessEqual(r,left+a.tabs.canvas.winfo_width()+1)

if __name__=='__main__':unittest.main()
