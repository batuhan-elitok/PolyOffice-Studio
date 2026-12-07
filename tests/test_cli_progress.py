"""Local process/fixture only: no model or account requests."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from polyoffice.cli_runtime import execute,CliRuntime,console_progress
from polyoffice.live_runtime import LiveUncertain
from polyoffice.live_office import LiveOffice
from polyoffice.cli_team_pilot import team_run
from tests.test_cli_runtime import ACCOUNT,MODEL,data,consent

class ProgressTests(unittest.TestCase):
    def test_real_local_process_heartbeat_no_raw_data(self):
        with tempfile.TemporaryDirectory() as d:
            script=Path(d)/'fixture.py'
            script.write_text('import sys,time\nprint("private_fixture",flush=True)\nprint("private_error",file=sys.stderr,flush=True)\ntime.sleep(.25)\n',encoding='utf-8')
            events=[]
            raw,code,_=execute([sys.executable,str(script)],'test',progress=events.append,heartbeat=.04,timeout=3)
            self.assertEqual(code,0);self.assertIn(b'private_fixture',raw)
            self.assertEqual(events[0]['phase'],'cli_process_start');self.assertEqual(events[-1]['phase'],'cli_process_exit')
            self.assertTrue(any(x['phase']=='cli_waiting' and x['stdout_bytes']>0 for x in events))
            self.assertNotIn('private_fixture',json.dumps(events));self.assertNotIn('private_error',json.dumps(events))
    def test_real_local_process_timeout(self):
        with tempfile.TemporaryDirectory() as d:
            script=Path(d)/'fixture.py';script.write_text('import time\ntime.sleep(4)\n')
            events=[]
            with self.assertRaises(LiveUncertain) as cm:execute([sys.executable,str(script)],'test',timeout=.2,heartbeat=.04,progress=events.append)
            self.assertEqual(cm.exception.diagnostics['cli_diagnostic'],'cli_timeout')
            self.assertTrue(any(x['phase']=='cli_waiting' for x in events))
    def test_keyboard_interrupt_safe_and_no_retry(self):
        with patch('polyoffice.cli_runtime.subprocess.run',side_effect=KeyboardInterrupt) as run:
            with self.assertRaises(LiveUncertain) as cm:execute(['codex','exec','-'],'test',progress=lambda _:None)
        self.assertEqual(run.call_count,1);self.assertEqual(cm.exception.diagnostics['cli_diagnostic'],'user_interrupted')
    def test_runtime_interrupted_consumes_one_consent(self):
        t=Mock(side_effect=KeyboardInterrupt);c=consent();r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t)
        with self.assertRaises(LiveUncertain):r.run(ACCOUNT,c,MODEL,'low','','hello')
        self.assertEqual(c.calls,5);self.assertEqual(t.call_count,1)
    def test_interrupted_team_returns_uncertain_no_replay(self):
        t=Mock(side_effect=KeyboardInterrupt);events=[];c=consent();r=CliRuntime('/fake',metadata_fn=lambda _:data(),execute_fn=t,progress=events.append)
        report=team_run(r,c,MODEL,'low')
        self.assertEqual(report['job_state'],'uncertain');self.assertEqual(report['status'],'NOT_VERIFIED');self.assertEqual(report['remaining_calls'],5);self.assertEqual(t.call_count,1)
        self.assertIn('user_interrupted',report['detail']);self.assertEqual(events[0]['agent'],'manager')
    def test_interrupt_from_metadata_releases_claim(self):
        with tempfile.TemporaryDirectory() as d:
            o=LiveOffice(Path(d)/'live.sqlite')
            try:
                from tests.test_live_office import agent
                a=agent();a['model']=MODEL;a['effort']='low'
                j=o.create('p',ACCOUNT,'task',[a]);r=CliRuntime('/fake',metadata_fn=Mock(side_effect=KeyboardInterrupt),execute_fn=Mock())
                self.assertEqual(o.run(j,r,consent()),'uncertain');self.assertEqual(o.recover(),0)
                r.execute.assert_not_called()
            finally:o.close()
    def test_team_progress_all_six_turns(self):
        from tests.test_cli_runtime import TeamPilotTests
        r,t=TeamPilotTests().make();events=[];r.progress=events.append
        report=team_run(r,consent(),MODEL,'low')
        self.assertEqual(report['status'],'PASS');self.assertEqual([e['agent'] for e in events if e['phase']=='team_step'],['manager','dev','dev','qa','qa','manager']);self.assertEqual(t.call_count,6)
        self.assertEqual(report['remaining_calls'],0)
    def test_console_flush(self):
        with patch('builtins.print') as p:console_progress({'phase':'test'})
        self.assertTrue(p.call_args.kwargs['flush'])
