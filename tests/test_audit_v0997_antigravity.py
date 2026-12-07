"""Independent audit regression fixtures. All model responses are local scripts."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from tests.test_live_office import FixtureRuntime
from polyoffice.agent_tools import parse_action, sha
from polyoffice.cli_runtime import CliRuntime, require_dispatch
from polyoffice.dispatch_context import digest
from polyoffice.live_management import actions_from
from polyoffice.live_office import LiveOffice, parse_plan, compact_admission
from polyoffice.live_runtime import LiveBlocked, Reply
from polyoffice.workspace import Workspace
from polyoffice.demo import DemoOffice
from polyoffice.desktop import Desktop
from polyoffice.skill_panel import SkillPanel
from tests.test_agent_tools import action, write, finish, qa_review, review_plan, review_team
from tests.test_cli_runtime import ACCOUNT, MODEL, consent, data, trace, encode
from tests.test_compact_live import combined
from tests import test_live_office


class SliceTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);self.path=self.root/'live.sqlite'
        self.o=LiveOffice(self.path);self.addCleanup(lambda:self.o.close())
        self.ws=Workspace(self.root/'ws',lambda p:p=='p')
    def scripted(self,outputs):
        ids={a:str(uuid4()) for a in ('m','dev','qa')}
        t=Mock(side_effect=[(encode(trace(text,ids[a])),0) for a,text in outputs])
        meta=Mock(return_value=data())
        return CliRuntime('/fake',metadata_fn=meta,execute_fn=t),t,meta
    def candidate(self,limit=18):
        return self.o.create('p',ACCOUNT,'create two files',review_team(),tool_files={},max_turns=limit)
    def outputs(self):
        return [('m',review_plan()),('dev',write('a.py','x=1')),('dev',combined('b.py','y=2')),
                ('qa',action('read',path='a.py')),('qa',action('read',path='b.py')),
                ('qa',qa_review()),('m','Final. No runtime test.')]
    def test_two_file_candidate_pause_reopen_resume_and_export(self):
        j=self.candidate();r,t,meta=self.scripted(self.outputs());c=consent(6)
        self.assertEqual(self.o.run(j,r,c),'paused');self.assertEqual(t.call_count,6)
        self.assertEqual(meta.call_count,12);self.assertEqual(c.calls,0)
        self.assertEqual(self.o.turn_limit(j),18);self.assertTrue(self.o.stage.qa_status(j)['approved'])
        self.assertFalse(self.o.pool_paused(ACCOUNT));self.assertEqual(len(self.o.steps(j)),7)
        self.assertEqual(self.o.steps(j)[-1]['state'],'ready')
        self.assertEqual(self.o.run(j,r,c),'paused');self.assertEqual(t.call_count,6)
        with self.assertRaises(ValueError):self.o.stage.export_candidate(j,'p',self.ws)
        self.o.close();self.o=LiveOffice(self.path);self.o.resume(j)
        self.assertEqual(self.o.run(j,r,consent(1)),'completed');self.assertEqual(t.call_count,7)
        self.assertIn('resume',t.call_args_list[-1].args[0]);self.assertTrue(self.o.stage.qa_status(j)['approved'])
        with zipfile.ZipFile(io.BytesIO(self.o.stage.export_candidate(j,'p',self.ws))) as z:
            self.assertIn('candidate/a.py',z.namelist());self.assertIn('candidate/b.py',z.namelist())
        self.assertFalse(self.ws.path('p','a.py').exists());self.assertFalse(self.ws.path('p','b.py').exists())
    def test_hard_limit_not_extended_by_new_consent(self):
        j=self.candidate(6);r,t,_=self.scripted(self.outputs())
        self.assertEqual(self.o.run(j,r,consent(6)),'failed');self.assertEqual(t.call_count,6)
        with self.assertRaises(LiveBlocked):self.o.resume(j)
    def test_empty_consent_never_claims_or_preflights(self):
        j=self.candidate();r,t,meta=self.scripted(self.outputs());c=consent();c.calls=0
        self.assertEqual(self.o.run(j,r,c),'paused');t.assert_not_called();meta.assert_not_called()
        self.assertIsNone(self.o.steps(j)[0]['input']);self.assertEqual(self.o.steps(j)[0]['state'],'ready')
        self.assertEqual(self.o.db.execute('SELECT count(*) FROM live_claim').fetchone()[0],0)
    def test_real_transport_still_closed(self):
        with self.assertRaises(LiveBlocked):require_dispatch()
        j=self.candidate();r=CliRuntime('/fake',metadata_fn=Mock(side_effect=AssertionError('must not read metadata')))
        self.assertEqual(self.o.run(j,r,consent()),'paused');r.meta.assert_not_called()
    def test_alternating_read_only_cycle_stops(self):
        j=self.o.create('p','account','cycle',[review_team()[1]],tool_files={'a.py':'x=1'},max_turns=18)
        r=FixtureRuntime();r.run.side_effect=[Reply(x,{},str(i)) for i,x in enumerate([action('list'),action('read',path='a.py')]*3+[finish()])]
        self.assertEqual(self.o.run(j,r,test_live_office.consent()),'failed');self.assertEqual(r.run.call_count,6)
        self.assertIn('ilerleme yok',self.o.get(j)['detail']);self.assertEqual(self.o.stage.files(j)[0]['content'],'x=1')
    def test_large_skill_scope_rejected_before_manager(self):
        a=review_team();a[1]['skills']=[{'name':f's{i}','content':'x'*5500,'digest':digest('x'*5500)} for i in range(3)]
        j=self.o.create('p',ACCOUNT,'g'*8192,a,tool_files={},max_turns=18)
        r,t,meta=self.scripted(self.outputs());self.assertEqual(self.o.run(j,r,consent()),'failed');t.assert_not_called();meta.assert_not_called()
        with self.assertRaises(LiveBlocked):compact_admission('g'*8192,'',a)
    def test_optional_history_pruned_but_current_read_and_skill_preserved(self):
        a=review_team()[1];a['skills']=[{'name':'required','content':'important','digest':digest('important')}]
        content='\\'*6000;j=self.o.create('p',ACCOUNT,'goal',[a],tool_files={'a.py':content},max_turns=18)
        with self.o.tx():
            for i in range(8):self.o.stage.perform(j,i,'previous','Developer',{'action':'finish','summary':'é'*2500})
            self.o.stage.perform(j,8,'dev','Developer',{'action':'read','path':'a.py'})
        job=self.o.get(j);_,instruction,prompt=self.o._context(job,self.o.steps(j)[0],json.loads(job['agents']));packet=json.loads(prompt)
        self.assertGreater(packet['expert_summaries_omitted'],0)
        self.assertEqual(packet['goal'],'goal');self.assertEqual(packet['skills'][0]['content'],'important')
        self.assertEqual(packet['last_tool_result']['text'],content);self.assertEqual(packet['tool_manifest'][0]['sha256'],sha(content))
        self.assertLessEqual(len((instruction+prompt).encode()),30000)


class ParserAndProposalTests(unittest.TestCase):
    def snapshot(self,experts=1,assigned=()):
        agents=[{'id':'m','role':'Manager','mutable':False,'skills':[]}]+[{'id':f'd{i}','role':'Developer','mutable':True,'skills':list(assigned) if i==0 else []} for i in range(experts)]
        return json.dumps({'agents':agents,'skills':[{'id':f's{i}','name':f'name{i}'} for i in range(4)],'baseline':'fixture','roles':['Developer','QA']})
    def test_single_line_and_multiline_fences(self):
        for text in ('```{"action":"list"}```','```json {"action":"list"}```','```json\n{"action":"list"}\n```'):
            self.assertEqual(parse_action(text),{'action':'list'})
        self.assertEqual(parse_plan('```'+review_plan()+'```',review_team()),json.loads(review_plan())['tasks'])
        self.assertEqual(actions_from('```json\n{"actions":[]}\n```',self.snapshot()),[])
    def test_fenced_prose_or_duplicate_keys_still_rejected(self):
        for text in ('explanation\n```{"action":"list"}```','```{"action":"list","action":"read"}```','```python\n{"action":"list"}\n```'):
            with self.subTest(text=text),self.assertRaises(ValueError):parse_action(text)
    def test_archive_then_assign_rejected(self):
        actions=[{'op':'archive_agent','agent':'d0'},{'op':'assign_skill','agent':'d0','skill':'s0'}]
        with self.assertRaises(ValueError):actions_from(json.dumps({'actions':actions}),self.snapshot())
    def test_fourth_skill_rejected_and_remove_then_assign_valid(self):
        add={'op':'assign_skill','agent':'d0','skill':'s3'};ref=self.snapshot(assigned=('s0','s1','s2'))
        with self.assertRaises(ValueError):actions_from(json.dumps({'actions':[add]}),ref)
        valid=[{'op':'remove_skill','agent':'d0','skill':'s0'},add]
        self.assertEqual(actions_from(json.dumps({'actions':valid}),ref),valid)
    def test_same_skill_family_rejected(self):
        ref=json.loads(self.snapshot(assigned=('s0',)));ref['skills'][1]['name']=ref['skills'][0]['name']
        with self.assertRaises(ValueError):actions_from('{"actions":[{"op":"assign_skill","agent":"d0","skill":"s1"}]}',json.dumps(ref))
    def test_specialist_cap_and_archive_then_create(self):
        create={'op':'create_specialist','role':'QA','skill':''};ref=self.snapshot(experts=4)
        with self.assertRaises(ValueError):actions_from(json.dumps({'actions':[create]}),ref)
        valid=[{'op':'archive_agent','agent':'d0'},create];self.assertEqual(actions_from(json.dumps({'actions':valid}),ref),valid)


class LocalSafetyTests(unittest.TestCase):
    def test_ui_precheck_uncertain_matches_backend(self):
        self_obj=SimpleNamespace(project=SimpleNamespace(get=lambda:'p'),live_panel=SimpleNamespace(ledger=SimpleNamespace(jobs=lambda p:[{'state':'uncertain','agents':'[{"id":"a"}]'}])))
        with self.assertRaises(LiveBlocked):Desktop.ensure_live_idle(self_obj,'a')
    def test_memory_db_does_not_look_in_cwd(self):
        db=Mock();db.execute.return_value.fetchone.return_value=(0,'main','')
        with patch('polyoffice.demo.Path') as path:DemoOffice._live_idle(SimpleNamespace(db=db),'p','a');path.assert_not_called()
    def test_benchmark_export_never_overwrites(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'existing.json';p.write_text('original')
            panel=SimpleNamespace(app=SimpleNamespace(selected=lambda w:'report',root=None),bench_tree=None,lab=SimpleNamespace(result=lambda r:{'fixture':1}))
            with patch('polyoffice.skill_panel.filedialog.asksaveasfilename',return_value=str(p)):
                with self.assertRaises(FileExistsError):SkillPanel.export(panel)
            self.assertEqual(p.read_text(),'original')
            with patch('polyoffice.skill_panel.filedialog.asksaveasfilename',return_value=str(Path(t)/'new.json')):SkillPanel.export(panel)
            self.assertEqual(json.loads((Path(t)/'new.json').read_text()),{'fixture':1})
