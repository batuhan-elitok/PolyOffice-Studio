"""Office handoff completeness and durable boundaries; no real model calls."""
import json
import tempfile
import unittest
from pathlib import Path
from polyoffice.live_office import LiveOffice
from polyoffice.dispatch_context import digest
from polyoffice.live_runtime import Reply
from tests.test_live_office import agent, consent, FixtureRuntime


def skills(text):
    return [{'name': f's{i}', 'content': text, 'digest': digest(text)} for i in range(3)]


class OfficeHandoff(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'live.sqlite'
        self.office = LiveOffice(self.path)
        self.addCleanup(lambda: self.office.close())
        self.runtime = FixtureRuntime()
        self.consent = consent()

    def test_oversized_required_skills_no_dispatch(self):
        # Escaped JSON chars expand wire size despite valid input byte limits.
        job = self.office.create('p','account','goal',[agent(skills=skills('"'*5500))])
        self.assertEqual(self.office.run(job,self.runtime,self.consent),'failed')
        self.runtime.run.assert_not_called()
        self.assertEqual(self.office.db.execute('SELECT count(*) FROM live_claim').fetchone()[0],0)
        self.assertEqual(self.office.steps(job)[0]['state'],'ready')

    def test_required_skills_preserved_and_history_loss_counted(self):
        team=[agent('m','Manager'),agent('a'),agent('b'),agent('q','QA',skills=skills('s'*5500))]
        job=self.office.create('p','account','g'*8192,team,reference='r'*1000)
        self.runtime.run.side_effect=[Reply(json.dumps({'tasks':[{'agent':a,'task':'work'} for a in ('a','b','q')]}),{},'p'),
                                      Reply('"'*3500,{},'a'),Reply('b'*3500,{},'b'),Reply('review',{},'q'),Reply('final',{},'f')]
        self.assertEqual(self.office.run(job,self.runtime,self.consent),'completed')
        packet=json.loads(self.runtime.run.call_args_list[3].args[-1])
        self.assertEqual(packet['skills'],team[3]['skills'])
        self.assertGreater(packet['previous_omitted'],0)
        self.assertEqual(packet['previous_omitted']+len(packet['previous']),2)
        self.assertEqual(packet['goal'],'g'*8192)
        self.assertEqual(packet['reference'],'r'*1000)
        self.assertEqual(packet['previous'][-1]['agent'],'b')
        self.assertTrue(packet['previous'][-1]['truncated'])
        self.assertLessEqual(len((''.join(self.runtime.run.call_args_list[3].args[-2:])).encode()),30000)

    def test_same_role_agents_distinct_handoff_and_resume(self):
        team=[agent('m','Manager',model='m1'),agent('a',model='m2'),agent('b',model='m3'),agent('q','QA',model='m4')]
        job=self.office.create('p','account','goal',team)
        self.runtime.run.side_effect=[Reply(json.dumps({'tasks':[{'agent':a,'task':'work'} for a in ('a','b','q')]}),{},'p'),Reply('first',{},'a')]
        self.assertEqual(self.office.run(job,self.runtime,self.consent,stop=lambda:self.runtime.run.call_count>=2),'ready')
        self.office.close(); self.office=LiveOffice(self.path)
        second=FixtureRuntime();second.run.side_effect=[Reply('second',{},'b'),Reply('review',{},'q'),Reply('final',{},'f')]
        self.assertEqual(self.office.run(job,second,self.consent),'completed')
        self.assertEqual([x.args[2] for x in second.run.call_args_list],['m3','m4','m1'])
        packet=json.loads(second.run.call_args_list[1].args[-1])
        self.assertEqual([(x['agent'],x['ordinal'],x['answer']) for x in packet['previous']],[('a',1,'first'),('b',2,'second')])
        self.assertEqual(packet['previous_omitted'],0)
        self.assertEqual(len(self.office.steps(job)),5)
        self.assertEqual(self.office.run(job,second,self.consent),'completed')
        self.assertEqual(second.run.call_count,3)
