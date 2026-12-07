"""Local protocol and explicit provider routing; no real provider or models."""
import io
import json
import socket
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import Mock, patch

from polyoffice import ollama_protocol as wire
from polyoffice.provider_adapter import adapter_for, FixtureTurnAdapter, OllamaAdapter, TurnRequest
from polyoffice.cli_runtime import CliRuntime
from polyoffice.live_runtime import LiveBlocked, LiveUncertain, PlanRuntime, Reply
from polyoffice.live_office import LiveOffice
from tests.test_provider_adapter_v09913 import MODEL, NAME, catalog, entry, chunk, ndjson
from tests.test_live_office import agent, consent, FixtureRuntime


class ProfileAndRoute(unittest.TestCase):
    def test_profile_bounds_and_options(self):
        profile = wire.TurnProfile(seconds=180, num_predict=4096, num_ctx=16384,
                                   keep_alive_seconds=60, think=None)
        body = wire.request_body(NAME, 'default', '', 'fixture', profile=profile)
        self.assertEqual(body['options'], {'num_predict': 4096, 'num_ctx': 16384})
        self.assertEqual(body['keep_alive'], 60)
        self.assertIsNone(body['think'])
        for kwargs in ({'seconds': 0}, {'seconds': 601}, {'seconds': True}, {'seconds': float('nan')},
                       {'num_predict': 8193}, {'num_predict': 255}, {'num_ctx': 32769},
                       {'num_ctx': 2048}, {'keep_alive_seconds': -1}, {'keep_alive_seconds': 301},
                       {'think': 'high'}, {'think': 1}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                wire.TurnProfile(**kwargs)
        with self.assertRaises(LiveBlocked):
            wire.request_body(NAME, 'default', '', 'fixture', profile={'seconds': 100})

    def test_thinking_only_chunks_not_forwarded(self):
        hidden = chunk('', False, message={'role':'assistant', 'content':'', 'thinking':'internal trace'})
        reply = wire.collect_ndjson(io.BytesIO(ndjson(hidden, chunk('visible'))), NAME)
        self.assertEqual(reply.text, 'visible')
        self.assertNotIn('internal trace', repr(reply))

    def test_thinking_shape_and_cumulative_bound(self):
        for thinking in (None, {}, ['x'], 1):
            with self.subTest(thinking=thinking), self.assertRaises(LiveUncertain):
                wire.collect_ndjson(io.BytesIO(ndjson(chunk(message={'role':'assistant','content':'ok','thinking':thinking}))), NAME)
        hidden = chunk('', False, message={'role':'assistant', 'content':'', 'thinking':'ü'*4})
        with patch.object(wire, 'MAX_THINKING', 15), self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(hidden, hidden, chunk('ok'))), NAME)

    def test_unknown_runtime_and_spoofed_spec_fail_closed(self):
        for obj in (object(), Mock(), Mock(spec=CliRuntime), Mock(spec=FixtureTurnAdapter)):
            with self.subTest(obj=type(obj)), self.assertRaises(LiveBlocked) as cm:
                adapter_for(obj)
            self.assertEqual(cm.exception.reason, 'unknown_runtime')

    def test_real_runtime_cannot_be_reclassified_as_fixture(self):
        for runtime in (CliRuntime('/fake'), PlanRuntime(None), OllamaAdapter()):
            with self.assertRaises(LiveBlocked):
                adapter_for(FixtureTurnAdapter(runtime))
        fixture = FixtureRuntime()
        with self.assertRaises(LiveBlocked):
            adapter_for(fixture).run_turn(TurnRequest('cli:fake', NAME, 'default', '', 'fixture'), None)
        fixture.run.assert_not_called()

    def test_office_rejects_unregistered_runtime_without_dispatch(self):
        with TemporaryDirectory() as d:
            office = LiveOffice(Path(d)/'live.sqlite')
            try:
                job = office.create('p', 'account', 'goal', [agent()])
                unknown = Mock()
                with self.assertRaises(LiveBlocked):
                    office.run(job, unknown, consent())
                self.assertEqual(office.get(job)['state'], 'ready')
                self.assertEqual(office.step(job, unknown, consent()), 'paused')
                self.assertEqual(office.steps(job)[0]['state'], 'ready')
                unknown.verify.assert_not_called(); unknown.run.assert_not_called()
                self.assertEqual(office.db.execute('select count(*) from live_claim').fetchone()[0], 0)
            finally:
                office.close()

    def test_three_model_office_handoff_and_usage_from_wire_fixtures(self):
        # Actual ledger with synthetic local wire messages: no Ollama executable.
        with TemporaryDirectory() as d:
            office = LiveOffice(Path(d)/'live.sqlite')
            try:
                team = [agent('m','Manager',model='manager:latest'),
                        agent('d','Developer',model='developer:latest'),
                        agent('q','QA',model='reviewer:latest')]
                for profile in team: profile['effort']='default'
                job=office.create('p','account','produce and review',team)
                replies=[json.dumps({'tasks':[{'agent':'d','task':'implement'}, {'agent':'q','task':'review'}]}),
                         'candidate code', 'review: runtime verification pending', 'final: runtime verification pending']
                fixture=FixtureRuntime()
                seen=[]
                def run(account, consent, model, effort, instruction, prompt):
                    seen.append((model, effort, json.loads(prompt)))
                    hidden=chunk('',False,model=model,message={'role':'assistant','content':'','thinking':'not shared'})
                    final=chunk(replies[len(seen)-1], model=model,prompt_eval_count=10,eval_count=5)
                    return wire.collect_ndjson(io.BytesIO(ndjson(hidden,final)),model)
                fixture.run.side_effect=run
                self.assertEqual(office.run(job,fixture,consent()),'completed')
                self.assertEqual([s['agent'] for s in office.steps(job)],['m','d','q','m'])
                self.assertEqual([x[:2] for x in seen],[('manager:latest','default'),('developer:latest','default'),('reviewer:latest','default'),('manager:latest','default')])
                self.assertIn('candidate code', json.dumps(seen[2][2]))
                self.assertIn('runtime verification pending', json.dumps(seen[3][2]))
                self.assertNotIn('not shared',json.dumps(seen))
                self.assertEqual(office.usage('p')[('agent','m')]['reported'],30)
                self.assertEqual(office.usage('p')[('agent','q')]['reported'],15)
            finally: office.close()


class LocalHTTPDeadline(unittest.TestCase):
    def setUp(self):
        self.mode = 'normal'; self.delay = 0.0; self.calls = []
        self.chat_body = None
        case = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def reply(self, kind, data, mode='normal'):
                try:
                    if mode == 'header': time.sleep(case.delay)
                    self.send_response(200)
                    self.send_header('Content-Type', kind)
                    self.send_header('Content-Length', str(len(data)))
                    self.end_headers()
                    if mode == 'delay': time.sleep(case.delay)
                    if mode == 'drip':
                        for b in data:
                            self.wfile.write(bytes([b])); self.wfile.flush(); time.sleep(.06)
                    else: self.wfile.write(data)
                except (BrokenPipeError, ConnectionResetError, OSError): pass
            def do_GET(self):
                case.calls.append('GET')
                self.reply('application/json', catalog(entry()), 'drip' if case.mode == 'catalog_drip' else 'normal')
            def do_POST(self):
                case.calls.append('POST')
                case.chat_body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                self.reply('application/x-ndjson', ndjson(chunk('synthetic')), case.mode)
        try:
            self.server = ThreadingHTTPServer(('127.0.0.1',0),Handler)
        except OSError as exc:
            self.skipTest('Loopback bind unavailable: '+type(exc).__name__)
        self.addCleanup(self.server.server_close)
        try:
            with socket.create_connection(('127.0.0.1',self.server.server_port),timeout=2): pass
        except OSError as exc:
            self.skipTest('Loopback connect unavailable: '+type(exc).__name__)
        self.server.daemon_threads=True
        self.thread=Thread(target=self.server.serve_forever, kwargs={'poll_interval':.01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join,2); self.addCleanup(self.server.shutdown)
        self.client=wire._LoopbackWire(self.server.server_port)

    def test_cold_first_token_over_old_five_second_timeout(self):
        self.mode='delay'; self.delay=5.2
        start=time.monotonic()
        reply=self.client.chat(MODEL,'default','','fixture',profile=wire.TurnProfile(seconds=9,keep_alive_seconds=60))
        elapsed=time.monotonic()-start
        self.assertGreaterEqual(elapsed,5.0); self.assertLess(elapsed,10)
        self.assertEqual(reply.text,'synthetic'); self.assertEqual(self.calls,['GET','POST','GET'])
        self.assertEqual(self.chat_body['keep_alive'],60)

    def test_slow_drip_is_bounded_without_retry(self):
        self.mode='drip'; start=time.monotonic()
        with self.assertRaises(LiveUncertain):
            self.client.chat(MODEL,'default','','fixture',profile=wire.TurnProfile(seconds=1))
        self.assertLess(time.monotonic()-start,3)
        self.assertEqual(self.calls,['GET','POST'])

    def test_delayed_header_is_bounded_without_retry(self):
        self.mode='header'; self.delay=2.0; start=time.monotonic()
        with self.assertRaises(LiveUncertain):
            self.client.chat(MODEL,'default','','fixture',profile=wire.TurnProfile(seconds=1))
        self.assertLess(time.monotonic()-start,3)
        self.assertEqual(self.calls,['GET','POST'])

    def test_catalog_drip_is_bounded_before_post(self):
        self.mode='catalog_drip'; start=time.monotonic()
        with patch.object(wire,'CATALOG_SECONDS',.35), self.assertRaises(LiveBlocked):
            self.client.chat(MODEL,'default','','fixture')
        self.assertLess(time.monotonic()-start,2)
        self.assertEqual(self.calls,['GET'])

    def test_cancel_after_terminal_never_returns_success(self):
        # cancel in postflight: 2 checks preflight + 2 for the single event
        stop=Mock(side_effect=[False,False,False,False,True])
        with self.assertRaises(LiveUncertain):
            self.client.chat(MODEL,'default','','fixture',stop=stop)
        self.assertEqual(self.calls,['GET','POST'])
