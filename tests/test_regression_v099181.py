"""Office-to-test handoff: real SQLite and ZIP, synthetic model replies only."""
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from polyoffice import test_execution as te
from polyoffice.agent_tools import parse_action, sha
from polyoffice.live_office import LiveOffice
from polyoffice.live_runtime import Reply
from tests.test_agent_tools import action, finish, qa_review, review_team, review_plan, write
from tests.test_live_office import consent, agent
from tests.test_live_office import FixtureRuntime
from tests.test_execution_v09916 import IMAGE

TEST = 'import unittest\nclass AddTest(unittest.TestCase):\n    def test_add(self):\n        from add import add\n        self.assertEqual(add(2,3),5)\n'
CODE = 'def add(a,b):\n    return a+b\n'


class CandidateTestBridge(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.office = LiveOffice(self.root/'office.sqlite')
        self.addCleanup(self.office.close)
        self.runtime = FixtureRuntime()

    def job(self, reject=False):
        job = self.office.create('project','account','build and review',review_team(),
                                 tool_files={'test_add.py': TEST}, max_turns=18)
        replies = [review_plan(), write('add.py', CODE), finish(), action('read',path='add.py'),
                   qa_review('reviewed','reject' if reject else 'approve')]
        if not reject: replies.append('Final report: runtime tests pending')
        self.runtime.run.side_effect = [Reply(x,{'total_tokens':10},str(i)) for i,x in enumerate(replies)]
        self.assertEqual(self.office.run(job,self.runtime,consent()),'failed' if reject else 'completed')
        return job

    def export(self, job, *, scope=None, paths=None, confirmed=True, destination=None, project='project', kind='python'):
        if scope is None: scope = te.stage_test_scope(self.office,project,job)[0]
        return te.export_stage_test(self.office,project,job,['add.py','test_add.py'] if paths is None else paths,
                                    kind,IMAGE,destination or self.root/'test.zip',expected_scope=scope,confirmed=confirmed)

    def test_manager_developer_qa_handoff_is_exact_and_inert(self):
        job = self.job()
        before = list(self.office.db.iterdump())
        with patch.object(te,'_bounded_command') as process:
            result = self.export(job)
        process.assert_not_called()
        self.assertEqual(self.runtime.run.call_count,6)
        self.assertTrue(self.office.stage.qa_status(job)['approved'])
        self.assertEqual(list(self.office.db.iterdump()),before)
        self.assertEqual(result['execution'],'blocked')
        self.assertFalse(result['release_approved'])
        verified = te.inspect_file(self.root/'test.zip')
        self.assertEqual(verified['files']['add.py'],sha(CODE))
        self.assertEqual(verified['files']['test_add.py'],sha(TEST))
        self.assertEqual(verified['status'],'not_run')
        self.assertFalse(verified['isolation_verified'])
        self.assertEqual(result['archive_sha256'],verified['archive_sha256'])
        with zipfile.ZipFile(self.root/'test.zip') as z:
            self.assertEqual(z.read('src/add.py'),CODE.encode())
        self.assertFalse((self.root/'add.py').exists())

    def test_rejected_candidate_can_be_packaged_for_diagnosis_not_approved(self):
        job = self.job(reject=True)
        self.assertEqual(self.office.stage.qa_status(job)['state'],'rejected')
        result = self.export(job)
        self.assertEqual(result['status'],'not_run')
        self.assertFalse(result['release_approved'])
        self.assertEqual(self.office.stage.qa_status(job)['state'],'rejected')
        self.assertEqual(self.office.get(job)['state'],'failed')

    def test_cross_project_and_pending_jobs_rejected(self):
        job = self.job()
        with self.assertRaises(ValueError):te.stage_test_scope(self.office,'other',job)
        job2 = self.office.create('project','account','pending',[agent()],tool_files={'test_add.py':TEST})
        with self.assertRaises(ValueError):te.stage_test_scope(self.office,'project',job2)
        plain = self.office.create('project','account','plain',[agent()])
        with self.assertRaises(ValueError):te.stage_test_scope(self.office,'project',plain)

    def test_stale_scope_even_if_content_restored(self):
        job = self.job()
        scope = te.stage_test_scope(self.office,'project',job)[0]
        with self.office.tx():
            self.office.stage.perform(job,20,'dev','Developer',parse_action(write('add.py',CODE,sha(CODE))))
        with self.assertRaisesRegex(ValueError,'kapsamı değişti'): self.export(job,scope=scope)
        self.assertFalse((self.root/'test.zip').exists())

    def test_claim_blocks_snapshot(self):
        job = self.job()
        with self.office.tx():self.office.db.execute('INSERT INTO live_claim VALUES(?,?)',(job,0))
        with self.assertRaises(ValueError):te.stage_test_scope(self.office,'project',job)

    def test_confirmation_and_missing_path(self):
        job = self.job()
        with self.assertRaises(ValueError): self.export(job,confirmed=False)
        with self.assertRaises(ValueError): self.export(job,paths=['test_add.py','unselected.py'])
        self.assertFalse((self.root/'test.zip').exists())

    def test_no_overwrite_and_restart(self):
        job = self.job()
        scope = te.stage_test_scope(self.office,'project',job)[0]
        # A second connection sees the same immutable candidate after commit.
        second = LiveOffice(self.root/'office.sqlite')
        try:self.assertEqual(te.stage_test_scope(second,'project',job)[0],scope)
        finally:second.close()
        output=self.root/'test.zip';output.write_bytes(b'keep')
        with self.assertRaises((ValueError,FileExistsError)):self.export(job,scope=scope)
        self.assertEqual(output.read_bytes(),b'keep')

    def test_verilog_staged_sources_include_uppercase(self):
        job=self.office.create('project','account','rtl',[agent()],tool_files={'tb.v':'module tb; endmodule','ALU.V':'module ALU; endmodule'})
        self.runtime.run.side_effect=[Reply(finish(),{},'r')]
        self.assertEqual(self.office.run(job,self.runtime,consent()),'completed')
        r=self.export(job,paths=['tb.v','ALU.V'],kind='verilog')
        self.assertIn('/src/ALU.V',r['commands'][0])
        self.assertEqual(te.inspect_file(self.root/'test.zip')['commands'],r['commands'])

    def test_secret_content_rejected_at_export(self):
        job=self.job()
        with self.office.tx():self.office.db.execute('UPDATE live_tool_file SET content=? WHERE job=? AND path=?',('Authorization: Basic dTpw',job,'add.py'))
        with self.assertRaises(ValueError):self.export(job)
        self.assertFalse((self.root/'test.zip').exists())


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','opt-in Tk UI')
class CandidatePicker(unittest.TestCase):
    def test_candidate_selection_never_reads_workspace(self):
        import tkinter as tk
        from tkinter import ttk
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        with tempfile.TemporaryDirectory() as t:
            a=Desktop(tk.Tk(),DemoOffice(Path(t)/'demo.sqlite'))
            try:
                a.test_images['python']=[IMAGE]
                def descendants(w):
                    for child in w.winfo_children():
                        yield child;yield from descendants(child)
                def choose(dialog,listing):
                    self.assertEqual(listing.get(0,'end'),('add.py','test_add.py'))
                    listing.selection_set(0,1)
                    next(w for w in descendants(dialog) if isinstance(w,ttk.Button) and w.cget('text')=='Devam').invoke()
                with patch.object(a.workspace,'entries',side_effect=AssertionError('workspace read')),patch.object(a,'show_dialog',side_effect=choose):
                    r=a.test_bundle_selection(a.project.get(),candidate_paths=['add.py','test_add.py','ALU.V'])
                self.assertEqual(r['paths'],['add.py','test_add.py'])
            finally:a.close()
