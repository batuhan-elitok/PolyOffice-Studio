import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from contextlib import contextmanager
from urllib.error import HTTPError,URLError
from polyoffice.live_runtime import (Consent,PlanRuntime,Reply,LiveBlocked,LiveUncertain,LiveRejected,LiveQuota,collect,payload,safe_usage,send_http,sse_events)
from polyoffice.live_office import LiveOffice,parse_plan,validated_agents,MAX_TURNS
from polyoffice.oauth import DIRECT,RESOURCE
from polyoffice.dispatch_context import digest
from polyoffice.spending import PlanPolicy
from polyoffice.provider import Availability

from polyoffice.provider_adapter import FixtureTurnAdapter

class FixtureRuntime(FixtureTurnAdapter):
    def __init__(self):
        super().__init__(Mock())

    def __getattr__(self, name):
        return getattr(self.runtime, name)


class FixturePolicy:
    def read(self,account,client):return PlanPolicy(account,client,time.time()+300,True,Availability(True))


def agent(id='a',role='Developer',model='gpt-example',**kw):return dict(id=id,name=id,role=role,department=role,model=model,effort='low',**kw)
def consent(account='account',client='client',cap=20,credits_off=True,expires=None):return Consent(account,client,cap,credits_off,time.time()+900 if expires is None else expires)
def stream(*events):return io.BytesIO(b''.join(b'data: '+json.dumps(e).encode()+b'\n\n' for e in events))
def done(text='blue',model='gpt-example',usage=None):return {'type':'response.completed','response':{'id':'resp-1','status':'completed','model':model,'output':[{'type':'message','role':'assistant','content':[{'type':'output_text','text':text}]}],'usage':usage}}

class RuntimeTests(unittest.TestCase):
    def test_consent_valid_and_mismatch(self):
        consent().check('account','client')
        for c in [consent(account='other'),consent(client='other'),consent(cap=100),consent(cap=0),consent(cap=True),consent(credits_off=False),consent(expires=time.time()-1)]:
            with self.assertRaises(LiveBlocked):c.check('account','client')
    def test_payload_official_fields_only(self):
        p=payload('gpt-example','low','i','hello');self.assertEqual(p['input'],[{'role':'user','content':'hello'}]);self.assertFalse(p['store']);self.assertTrue(p['stream']);self.assertEqual(p['reasoning'],{'effort':'low'})
        for k in ('max_output_tokens','background','conversation','previous_response_id','tools','temperature'):self.assertNotIn(k,p)
        self.assertNotIn('reasoning',payload('gpt-example','default','',''))
    def test_payload_rejects_bad_model_effort_or_large_input(self):
        for m,e,p in [('bad model','low','x'),('good','bad','x'),('good','low','ş'*17000)]:
            with self.assertRaises(LiveBlocked):payload(m,e,'',p)
    def test_terminal_and_usage(self):
        r=collect(stream({'type':'response.output_text.delta','delta':'blue'},done(usage={'total_tokens':9,'input_tokens':4,'output_tokens':5,'input_tokens_details':{'cached_tokens':2},'output_tokens_details':{'reasoning_tokens':1}})),'gpt-example');self.assertEqual(r.text,'blue');self.assertEqual(r.usage,{'total_tokens':9,'input_tokens':4,'output_tokens':5,'cached_tokens':2,'reasoning_tokens':1})
    def test_missing_usage_not_zero(self):self.assertEqual(collect(stream(done()),'gpt-example').usage,{})
    def test_delta_without_terminal_not_success(self):
        with self.assertRaises(LiveUncertain):collect(stream({'type':'response.output_text.delta','delta':'blue'}),'gpt-example')
    def test_terminal_model_mismatch(self):
        with self.assertRaises(LiveUncertain):collect(stream(done(model='different')),'gpt-example')
        self.assertEqual(collect(stream(done(model='gpt-example-2026-12-01')),'gpt-example').text,'blue')
    def test_failed_stream_quota_never_safe_retry(self):
        with self.assertRaises(LiveUncertain):collect(stream({'type':'response.failed','response':{'error':{'code':'subscription_sharing_usage_limit_exceeded'}}}),'gpt-example')
    def test_incomplete_and_error(self):
        for kind in ('response.incomplete','error'):
            with self.assertRaises(LiveUncertain):collect(stream({'type':kind}),'gpt-example')
    def test_malformed_sse_and_truncation(self):
        for b in [b'data: broken\n\n',b'data: {}\n',b'data: []\n\n']:
            with self.assertRaises(LiveUncertain):list(sse_events(io.BytesIO(b)))
    def test_multiline_sse(self):self.assertEqual(list(sse_events(io.BytesIO(b': keepalive\r\ndata: {"type":\r\ndata: "x"}\r\n\r\n'))),[{'type':'x'}])
    def test_invalid_metrics_not_counted(self):self.assertEqual(safe_usage({'total_tokens':-1,'input_tokens':True,'output_tokens':'2'}),{})
    def test_id_mismatch(self):
        with self.assertRaises(LiveUncertain):collect(stream({'type':'response.created','response':{'id':'other'}},done()),'gpt-example')
    def test_http_fixed_endpoint_and_bearer(self):
        response=stream(done());response.headers={'Content-Type':'text/event-stream'};opener=Mock();opener.open.return_value=response
        with patch('polyoffice.live_runtime.build_opener',return_value=opener):r=send_http('test-token',payload('gpt-example','low','','test'))
        req=opener.open.call_args.args[0];self.assertEqual(req.full_url,RESOURCE+'/responses');self.assertEqual(req.get_header('Authorization'),'Bearer test-token');self.assertEqual(r.text,'blue');self.assertEqual(opener.open.call_count,1)
    def test_http_quota_and_ambiguous_failures(self):
        for status,code,exc in [(429,'subscription_sharing_usage_limit_exceeded',LiveQuota),(429,'unknown',LiveUncertain),(401,'x',LiveRejected),(500,'x',LiveUncertain),(302,'x',LiveUncertain)]:
            with self.subTest(status=status,code=code),patch('polyoffice.live_runtime.build_opener') as op:
                op.return_value.open.side_effect=HTTPError(RESOURCE,status,'x',{},io.BytesIO(json.dumps({'error':{'code':code}}).encode()))
                with self.assertRaises(exc):send_http('token',{'model':'gpt-example'})
                self.assertEqual(op.return_value.open.call_count,1)
    def test_transport_no_retry(self):
        with patch('polyoffice.live_runtime.build_opener') as op:
            op.return_value.open.side_effect=URLError('network')
            with self.assertRaises(LiveUncertain):send_http('token',{'model':'gpt-example'})
            self.assertEqual(op.return_value.open.call_count,1)
    def test_plan_runtime_model_visibility_and_scope(self):
        credential=Mock(return_value={'client':'client','scope':DIRECT+' resource.invoke','access':'token'});cat=Mock(return_value={'models':[{'slug':'gpt-example','visibility':'list'},{'slug':'hidden','visibility':'hidden'}]});transport=Mock(return_value=Reply('blue',{},'r'));r=PlanRuntime(None,credential_fn=credential,catalog_fn=cat,transport=transport,policies=FixturePolicy())
        r.verify('account',consent(),{'gpt-example'})
        with self.assertRaises(LiveBlocked):r.verify('account',consent(),{'hidden'})
        r.run('account',consent(),'gpt-example','low','','hi');self.assertEqual(transport.call_count,1)
        credential.return_value['scope']='openid'
        with self.assertRaises(LiveBlocked):r.run('account',consent(),'gpt-example','low','','hi')
        self.assertEqual(transport.call_count,1)
    def test_manual_policy_not_an_auth_bypass(self):
        credential=Mock(return_value={'client':'other','scope':DIRECT+' resource.invoke','access':'token'});transport=Mock();r=PlanRuntime(None,credential_fn=credential,transport=transport)
        with self.assertRaises(LiveBlocked):r.run('account',consent(),'gpt-example','low','','hi')
        transport.assert_not_called()

class OfficeTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'live.sqlite';self.o=LiveOffice(self.path);self.r=FixtureRuntime();self.c=consent()
    def tearDown(self):self.o.close();self.tmp.cleanup()
    def single(self,project='p',agents=None):return self.o.create(project,'account','goal',agents or [agent()])
    def test_single_turn_and_real_ledger(self):
        j=self.single();self.r.run.return_value=Reply('generated',{'total_tokens':23},'r1');self.assertEqual(self.o.run(j,self.r,self.c),'completed');self.assertEqual(self.o.steps(j)[0]['answer'],'generated');self.assertEqual(self.o.usage('p')[('agent','a')]['reported'],23);self.assertEqual(self.r.run.call_count,1)
    def test_team_manager_selects_and_handoff(self):
        agents=[agent('m','Manager'),agent('d'),agent('q','QA'),agent('x','UX')];j=self.single(agents=agents)
        self.r.run.side_effect=[Reply(json.dumps({'tasks':[{'agent':'d','task':'implement'},{'agent':'q','task':'review'}]}),{'total_tokens':3},'r1'),Reply('code',{'total_tokens':7},'r2'),Reply('review',{'total_tokens':4},'r3'),Reply('final',{'total_tokens':2},'r4')]
        self.assertEqual(self.o.run(j,self.r,self.c),'completed');self.assertEqual([s['agent'] for s in self.o.steps(j)],['m','d','q','m']);self.assertEqual(self.r.run.call_count,4)
        data=json.loads(self.r.run.call_args_list[2].args[-1]);self.assertEqual(data['previous'][0]['answer'],'code');self.assertEqual(data['task'],'review');self.assertEqual(self.o.usage('p')[('agent','m')]['reported'],5)
    def test_invalid_plan_stops_no_more_calls(self):
        for bad in ['bad',json.dumps({'tasks':[{'agent':'outside','task':'run'}]}),json.dumps({'tasks':[{'agent':'d','task':'x'},{'agent':'d','task':'y'}]})]:
            j=self.single(agents=[agent('m','Manager'),agent('d')]);self.r.reset_mock();self.r.run.return_value=Reply(bad,{},'r');self.assertEqual(self.o.run(j,self.r,self.c),'failed');self.assertEqual(self.r.run.call_count,1)
    def test_observer_independent(self):
        j=self.single(agents=[agent('o','Observer')]);self.r.run.return_value=Reply('advice',{},'r');self.o.run(j,self.r,self.c);self.assertEqual(len(self.o.steps(j)),1);self.assertIn('danışman',self.r.run.call_args.args[-2])
        with self.assertRaises(ValueError):self.single(agents=[agent('m','Manager'),agent('o','Observer')])
    def test_quota_pause_and_manual_resume(self):
        j=self.single();self.r.run.side_effect=LiveQuota('quota');self.assertEqual(self.o.run(j,self.r,self.c),'paused');self.assertEqual(self.o.steps(j)[0]['state'],'ready');self.assertEqual(self.o.run(j,self.r,self.c),'paused');self.assertEqual(self.r.run.call_count,1)
        self.o.resume(j,quota_checked=True);self.r.run.side_effect=None;self.r.run.return_value=Reply('done',{},'r');self.assertEqual(self.o.run(j,self.r,self.c),'completed')
    def test_ambiguous_never_replayed(self):
        j=self.single();self.r.run.side_effect=LiveUncertain('timeout');self.assertEqual(self.o.run(j,self.r,self.c),'uncertain');self.assertEqual(self.o.run(j,self.r,self.c),'uncertain');self.assertEqual(self.r.run.call_count,1)
        with self.assertRaises(LiveBlocked):self.o.resume(j)
    def test_rejected_is_terminal(self):
        j=self.single();self.r.run.side_effect=LiveRejected('403');self.assertEqual(self.o.run(j,self.r,self.c),'failed');self.assertEqual(self.o.usage('p')[('agent','a')]['unknown'],1)
    def test_no_duplicate_after_restart(self):
        j=self.single();self.r.run.return_value=Reply('done',{},'r');self.o.run(j,self.r,self.c);self.o.close();self.o=LiveOffice(self.path);self.assertEqual(self.o.run(j,self.r,self.c),'completed');self.assertEqual(self.r.run.call_count,1)
    def test_running_job_blocks_other_process_and_abandon(self):
        a=self.single();b=self.single('p2');self.o.db.execute("UPDATE live_job SET state='running' WHERE id=?",(a,));self.o.db.execute("UPDATE live_step SET state='running' WHERE job=?",(a,));other=LiveOffice(self.path)
        try:self.assertEqual(other.step(b,self.r,self.c),'busy');self.assertEqual(other.step(a,self.r,self.c),'running');self.r.run.assert_not_called()
        finally:other.close()
        self.o.abandon(a);self.assertEqual(self.o.get(a)['state'],'uncertain')
    def test_stop_boundary_and_resume(self):
        j=self.single(agents=[agent('m','Manager'),agent('d')]);self.r.run.return_value=Reply('{"tasks":[{"agent":"d","task":"x"}]}',{},'r');self.assertEqual(self.o.run(j,self.r,self.c,stop=lambda:self.r.run.call_count>0),'ready');self.assertEqual(self.r.run.call_count,1);self.assertEqual(self.o.steps(j)[1]['state'],'ready')
    def test_project_isolation(self):
        a=self.single('a');b=self.single('b');self.r.run.return_value=Reply('secret',{'total_tokens':5},'r');self.o.run(a,self.r,self.c);self.assertEqual([j['id'] for j in self.o.jobs('b')],[b]);self.assertEqual(self.o.usage('b'),{})
    def test_snapshot_skill_reference_and_bound(self):
        text='skill data';a=agent(skills=[{'name':'skill','content':text,'digest':digest(text)}]);j=self.o.create('p','account','goal',[a],5,'reference');self.r.run.return_value=Reply('done',{},'r');self.o.run(j,self.r,self.c);p=json.loads(self.r.run.call_args.args[-1]);self.assertEqual(p['autonomy'],5);self.assertEqual(p['reference'],'reference');self.assertEqual(p['skills'][0]['content'],text)
        a['skills'][0]['digest']='bad'
        with self.assertRaises(ValueError):self.single(agents=[a])
    def test_bad_team_structure_and_task_limit(self):
        for team in [[agent('a'),agent('b')],[agent('m','Manager'),agent('m')],[agent(str(i)) for i in range(6)]]:
            with self.assertRaises(ValueError):self.single(agents=team)
        with self.assertRaises(ValueError):self.o.create('p','account','x'*8193,[agent()])
    def test_catalog_failure_leaves_ready(self):
        j=self.single();self.r.verify.side_effect=LiveBlocked('model');
        with self.assertRaises(LiveBlocked):self.o.run(j,self.r,self.c)
        self.assertEqual(self.o.get(j)['state'],'ready');self.r.run.assert_not_called()
    def test_real_model_per_agent(self):
        j=self.single(agents=[agent('m','Manager',model='m1'),agent('d',model='m2')]);self.r.run.side_effect=[Reply('{"tasks":[{"agent":"d","task":"x"}]}',{},'r1'),Reply('d',{},'r2'),Reply('final',{},'r3')];self.o.run(j,self.r,self.c);self.assertEqual([c.args[2] for c in self.r.run.call_args_list],['m1','m2','m1'])

    def test_quota_blocks_other_jobs_and_persists(self):
        j=self.single();other=self.single('other');self.r.run.side_effect=LiveQuota('quota');self.o.run(j,self.r,self.c);self.o.close();self.o=LiveOffice(self.path)
        self.assertTrue(self.o.pool_paused('account'));self.assertEqual(self.o.run(other,self.r,self.c),'paused');self.assertEqual(self.r.run.call_count,1)
        with self.assertRaises(LiveBlocked):self.o.resume(j)
        self.o.resume(j,quota_checked=True);self.assertFalse(self.o.pool_paused('account'))
    def test_end_to_end_transport_parser_and_manager(self):
        manager=agent('m','Manager');worker=agent('d');j=self.single(agents=[manager,worker])
        credential=Mock(return_value={'client':'client','scope':DIRECT+' resource.invoke','access':'token'})
        cat=Mock(return_value={'models':[{'slug':'gpt-example','visibility':'list'}]})
        outputs=['{"tasks":[{"agent":"d","task":"x"}]}','artifact','reviewed']
        bodies=[]
        def transport(token,body):
            self.assertEqual(token,'token');bodies.append(body)
            return collect(stream(done(outputs.pop(0),usage={'total_tokens':10})),body['model'])
        provider=PlanRuntime(None,credential_fn=credential,catalog_fn=cat,transport=transport,policies=FixturePolicy())
        self.assertEqual(self.o.run(j,provider,self.c),'completed');self.assertEqual(len(bodies),3);self.assertIn('artifact',bodies[-1]['input'][0]['content']);self.assertEqual(self.o.usage('p')[('department','Manager')]['reported'],20)

if __name__=='__main__':unittest.main()

@unittest.skipUnless(__import__('os').environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in: desktop display required')
class LiveUITests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        self.tmp=tempfile.TemporaryDirectory();self.root=tk.Tk();self.app=Desktop(self.root,DemoOffice(Path(self.tmp.name)/'demo.sqlite'));self.app.open_page('live');self.root.update();self.panel=self.app.live_panel
    def tearDown(self):self.app.close();self.tmp.cleanup()
    def test_live_page_and_test_mode_cannot_dispatch(self):
        self.assertFalse(self.panel.enabled);self.assertIn('kapalı',self.panel.state.get());self.assertIn(str(self.app.pages['live']),self.app.tabs.tabs())
        with patch('polyoffice.live_panel.PlanRuntime') as r:
            with self.assertRaises(LiveBlocked):self.panel.submit()
            r.assert_not_called()
    def test_per_agent_model_config_persists_and_project_isolated(self):
        a=next(x for x in self.panel.agent_map.values() if x['role']=='Manager');self.panel.agent_tree.selection_set(a['id'])
        with patch.object(self.app,'form',return_value={'model':'gpt-example','effort':'low'}):self.panel.configure()
        self.assertEqual(self.panel.snapshot()[0]['model'],'gpt-example');self.assertEqual(self.panel.snapshot()[0]['effort'],'low')
        self.app.office.create_project('other');self.app.office.seed_base('other');self.app.project.set('other');self.app.refresh();self.assertFalse(self.panel.agent_tree.selection());self.assertNotIn(a['id'],self.panel.agent_map)
        self.app.project.set('SUBÜ ASIC');self.app.refresh();self.panel.agent_tree.selection_set(a['id']);self.assertEqual(self.panel.snapshot()[0]['model'],'gpt-example')
    def test_invalid_model_effort_catalog_rejected(self):
        a=next(iter(self.panel.agent_map));self.panel.agent_tree.selection_set(a);self.app.provider_panel.catalog={'gpt-example':['low']}
        with patch.object(self.app,'form',return_value={'model':'gpt-example','effort':'high'}):
            with self.assertRaises(ValueError):self.panel.configure()
    def test_ledger_is_separate_from_demo(self):
        self.assertNotEqual(self.panel.path.name,'demo.sqlite');self.assertIsNone(self.app.office.db.execute("SELECT name FROM sqlite_master WHERE name='live_job'").fetchone())
    def test_live_page_resizes(self):
        for w,h in [(1500,900),(1280,720),(1050,620)]:
            self.root.geometry(f'{w}x{h}+0+0');self.root.update();self.assertGreaterEqual(self.panel.log.winfo_height(),25);self.assertTrue(self.panel.send.winfo_ismapped());self.assertTrue(self.app.nav_buttons['settings'].winfo_ismapped())

    def test_observer_bridge_does_not_send(self):
        self.panel.observer('explain');sel=self.panel.agent_tree.selection();self.assertEqual(len(sel),1);self.assertEqual(self.panel.agent_map[sel[0]]['role'],'Observer');self.assertEqual(self.panel.goal.get('1.0','end-1c'),'explain');self.assertEqual(self.panel.ledger.jobs(self.panel.project),[])
    def test_export_new_file_and_no_overwrite(self):
        a=agent();j=self.panel.ledger.create(self.panel.project,'account','task',[a]);self.panel.render(True,j)
        with patch('polyoffice.live_panel.simpledialog.askstring',return_value='report.md'):self.panel.export()
        self.assertIn('task',self.app.workspace.read(self.panel.project,'report.md')[0])
        with patch('polyoffice.live_panel.simpledialog.askstring',return_value='report.md'):
            with self.assertRaises(FileExistsError):self.panel.export()
