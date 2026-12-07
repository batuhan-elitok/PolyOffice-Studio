"""Regression probes for the v0.9.9.6 independent audit. No provider calls."""
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock
from polyoffice.agent_tools import sha
from polyoffice.demo import DemoOffice
from polyoffice.live_office import LiveOffice
from polyoffice.live_bridge import profiles
from polyoffice.conversations import Blocked
from polyoffice.live_runtime import Reply
from polyoffice.workspace import Workspace
from tests.test_agent_tools import review_team, review_plan, write, finish, action, qa_review
from tests.test_live_office import consent
from tests.test_live_office import FixtureRuntime
from tests.test_cli_runtime import ACCOUNT, data, trace, encode, consent as cli_consent
from polyoffice.cli_runtime import CliRuntime


class PublicationAudit(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.base=Path(self.tmp.name);self.o=LiveOffice(self.base/'ledger.sqlite');self.addCleanup(self.o.close)
        self.ws=Workspace(self.base/'ws',lambda p:p=='p')
        self.ws.create('p','ref.py').write_bytes(b'CONST=1\n')
    def candidate(self,multi=False):
        j=self.o.create('p','account','test',review_team(),tool_files={'ref.py':'CONST=1\n'},max_turns=18)
        outputs=[review_plan(),write('a.py','x=1')]
        if multi:outputs.append(write('b.py','y=2'))
        outputs.extend([finish(),action('read',path='a.py')])
        if multi:outputs.append(action('read',path='b.py'))
        outputs.extend([qa_review(),'final'])
        r=FixtureRuntime();r.run.side_effect=[Reply(x,{},str(i)) for i,x in enumerate(outputs)]
        self.assertEqual(self.o.run(j,r,consent()),'completed');return j
    def publish(self,j):return self.o.stage.publish(j,'p','a.py',sha('x=1'),self.ws)
    def test_reference_mutation_blocks_publish(self):
        j=self.candidate();self.ws.save('p','ref.py','CONST=2\n',sha('CONST=1\n'))
        with self.assertRaisesRegex(ValueError,'referansı'):self.publish(j)
        self.assertFalse(self.ws.path('p','a.py').exists());self.assertTrue(self.o.stage.qa_status(j)['approved'])
        self.assertEqual(self.o.db.execute('SELECT count(*) FROM live_tool_publish').fetchone()[0],0)
    def test_missing_reference_blocks_publish(self):
        j=self.candidate();self.ws.path('p','ref.py').unlink()
        with self.assertRaises(ValueError):self.publish(j)
        self.assertFalse(self.ws.path('p','a.py').exists())
    def test_same_reference_allows_single_publish(self):
        j=self.candidate();self.assertEqual(self.publish(j),sha('x=1'));self.assertEqual(self.ws.read('p','a.py')[0],'x=1')
    def test_multi_conflict_cannot_partially_publish(self):
        j=self.candidate(True);self.ws.create('p','b.py').write_text('outside')
        with self.assertRaisesRegex(ValueError,'Çok dosyalı'):self.publish(j)
        self.assertFalse(self.ws.path('p','a.py').exists());self.assertEqual(self.ws.read('p','b.py')[0],'outside')
        self.assertTrue(all(not f['published'] for f in self.o.stage.files(j)))
    def test_identical_unrelated_target_not_adopted(self):
        j=self.candidate();self.ws.create('p','a.py').write_text('x=1')
        for _ in range(2):
            with self.assertRaises(ValueError):self.publish(j)
        self.assertFalse(next(f for f in self.o.stage.files(j) if f['path']=='a.py')['published'])
    def test_zip_has_changes_and_reference_hash_not_content(self):
        j=self.candidate(True);data=self.o.stage.export_candidate(j,'p',self.ws)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(set(z.namelist()),{'manifest.json','candidate/a.py','candidate/b.py'})
            manifest=json.loads(z.read('manifest.json'));self.assertFalse(manifest['published']);self.assertEqual(manifest['scope'],'selected_files_only')
            self.assertEqual(next(f for f in manifest['files'] if f['path']=='ref.py')['original_sha256'],sha('CONST=1\n'))
            self.assertEqual(z.read('candidate/a.py'),b'x=1');self.assertIsNone(z.testzip())
        self.assertFalse(self.ws.path('p','a.py').exists());self.assertFalse(self.ws.path('p','b.py').exists())
    def test_zip_blocks_changed_reference_and_conflicting_target(self):
        j=self.candidate(True);self.ws.create('p','b.py').write_text('outside')
        with self.assertRaises(ValueError):self.o.stage.export_candidate(j,'p',self.ws)
        self.ws.path('p','b.py').unlink();self.ws.save('p','ref.py','CONST=3\n',sha('CONST=1\n'))
        with self.assertRaises(ValueError):self.o.stage.export_candidate(j,'p',self.ws)
    def test_zip_requires_project_and_qa(self):
        j=self.candidate(True)
        with self.assertRaises(ValueError):self.o.stage.export_candidate(j,'wrong',self.ws)
        self.o.db.execute("DELETE FROM live_tool_receipt WHERE job=? AND action='qa_review'",(j,))
        with self.assertRaises(ValueError):self.o.stage.export_candidate(j,'p',self.ws)


class RegistryAudit(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);base=Path(self.tmp.name)
        self.d=DemoOffice(base/'demo.sqlite');self.addCleanup(self.d.close);self.d.create_project('P');self.d.seed_base('P')
        self.d.db.execute('CREATE TABLE ui_live_profile(agent TEXT PRIMARY KEY, model TEXT NOT NULL, effort TEXT NOT NULL)')
        self.dev=self.d.add_role('P','Developer');self.manager=next(a['id'] for a in self.d.agents('P') if a['role']=='Manager')
        self.o=LiveOffice(base/'live-office.sqlite',registry_path=base/'demo.sqlite');self.addCleanup(self.o.close)
    def skill(self,i):
        sid=self.d.import_text(f'---\nname: fixture-{i}\ndescription: fixture\n---\nReview the task.','test');self.d.inspect_skill(sid);self.d.decide_skill(sid,True,confirmed=True);self.d.activate_skill('P',sid);return sid
    def test_fourth_skill_blocked_no_partial_change(self):
        ids=[self.skill(i) for i in range(4)]
        for sid in ids[:3]:self.d.assign_skill('P',self.dev,sid)
        self.d.assign_skill('P',self.dev,ids[0]) # idempotent
        with self.assertRaises(Blocked):self.d.assign_skill('P',self.dev,ids[3])
        self.assertEqual(len(profiles(self.d,'P',[self.dev])[0]['skills']),3)
        self.d.assign_skill('P',self.dev,ids[0],remove=True);self.d.assign_skill('P',self.dev,ids[3]);self.assertEqual(len(self.d.assigned(self.dev)),3)
    def test_manager_fourth_skill_preview_fails(self):
        ids=[self.skill(i) for i in range(4)]
        for sid in ids[:3]:self.d.assign_skill('P',self.dev,sid)
        with self.assertRaises(Blocked):self.d.manager.preview('P',self.manager,[{'op':'assign_skill','agent':self.dev,'skill':ids[3]}])
        self.assertEqual(len(self.d.assigned(self.dev)),3)
    def job(self):return self.o.create('P',ACCOUNT,'task',profiles(self.d,'P',[self.dev]))
    def test_direct_archive_blocks_all_open_states(self):
        j=self.job()
        for state in ('ready','running','paused','uncertain'):
            self.o.db.execute('UPDATE live_job SET state=? WHERE id=?',(state,j))
            with self.subTest(state=state),self.assertRaises(Blocked):self.d.archive('P',self.dev)
        self.o.db.execute("UPDATE live_job SET state='completed' WHERE id=?",(j,));self.d.archive('P',self.dev)
    def test_manager_archive_blocked_when_pending(self):
        self.job()
        with self.assertRaises(Blocked):self.d.manager.preview('P',self.manager,[{'op':'archive_agent','agent':self.dev}])
    def test_legacy_archived_profile_fails_before_transport(self):
        j=self.job();self.d.db.execute('UPDATE demo_employee SET archived=1 WHERE id=?',(self.dev,))
        transport=Mock();r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=transport)
        self.assertEqual(self.o.step(j,r,cli_consent()),'failed');transport.assert_not_called()
    def test_active_profile_reaches_fixture_transport(self):
        j=self.job();transport=Mock(return_value=(encode(trace('ok')),0))
        r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=transport)
        self.assertEqual(self.o.step(j,r,cli_consent()),'completed');transport.assert_called_once()
