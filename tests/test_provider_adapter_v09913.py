import io
import socket
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import Mock, patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from polyoffice import ollama_protocol as wire
from polyoffice.cli_runtime import CliRuntime
from polyoffice.live_runtime import LiveBlocked, LiveUncertain, PlanRuntime, Reply
from polyoffice.live_office import LiveOffice
from polyoffice.provider_adapter import (Route, TurnRequest, LegacyTurnAdapter, OllamaAdapter,
                                         adapter_for, capability_status)
from tests.test_live_office import agent, consent
from tests.test_live_office import FixtureRuntime

NAME = 'fixture:latest'
DIGEST = 'a' * 64
MODEL = wire.LocalModel(NAME, DIGEST, 123)


def entry(name=NAME, **kwargs):
    return dict({'name': name, 'model': name, 'digest': DIGEST, 'size': 123,
                 'details': {'format': 'gguf'}}, **kwargs)


def catalog(*items):
    return json.dumps({'models': list(items)}).encode()


def chunk(text='OK', done=True, **kwargs):
    return dict({'model': NAME, 'message': {'role': 'assistant', 'content': text},
                 'done': done, 'done_reason': 'stop' if done else ''}, **kwargs)


def ndjson(*events):
    return b''.join(json.dumps(e, ensure_ascii=False).encode() + b'\n' for e in events)


class AdapterContract(unittest.TestCase):
    def test_capability_status_is_static_and_not_authorization(self):
        rows = capability_status()
        self.assertEqual({row['route'] for row in rows}, {r.value for r in Route})
        self.assertEqual({row['turn_state'] for row in rows}, {'blocked', 'test_only', 'protocol_preview'})

    def test_route_selection_is_explicit(self):
        self.assertIs(adapter_for(CliRuntime('/fixture')).route, Route.CLI)
        self.assertIs(adapter_for(PlanRuntime(None)).route, Route.SIWC)
        self.assertIs(adapter_for(OllamaAdapter()).route, Route.OLLAMA)
        self.assertIs(adapter_for(FixtureRuntime()).route, Route.FIXTURE)

    def test_cross_route_rejected_before_delegate(self):
        for route, account in ((Route.CLI, 'legacy'), (Route.SIWC, 'cli:fixture'),
                               (Route.FIXTURE, 'ollama:fixture')):
            delegate = Mock()
            a = LegacyTurnAdapter(route, delegate)
            with self.subTest(route=route):
                with self.assertRaises(LiveBlocked):
                    a.prepare(account, None, {NAME})
                with self.assertRaises(LiveBlocked):
                    a.run_turn(TurnRequest(account, NAME, 'default', '', 'test'), None)
                delegate.verify.assert_not_called()
                delegate.run.assert_not_called()

    def test_legacy_adapter_delegates_exactly_once(self):
        delegate = Mock()
        delegate.run.return_value = Reply('fixture', {}, 'r')
        a = LegacyTurnAdapter(Route.CLI, delegate)
        c = object()
        req = TurnRequest('cli:fixture', NAME, 'default', 'instruction', 'prompt')
        a.prepare(req.account, c, {NAME})
        self.assertIs(a.run_turn(req, c), delegate.run.return_value)
        delegate.verify.assert_called_once_with(req.account, c, {NAME})
        delegate.run.assert_called_once_with(req.account, c, NAME, 'default', 'instruction', 'prompt')
        self.assertNotIn('instruction', repr(req)); self.assertNotIn('prompt', repr(req))

    def test_real_siwc_runtime_blocks_before_credentials_even_with_policy(self):
        cred = Mock(); policy = Mock(); catalog_fn = Mock()
        runtime = PlanRuntime(None, credential_fn=cred, catalog_fn=catalog_fn, policies=policy)
        with self.assertRaises(LiveBlocked) as cm:
            runtime.run('account', None, NAME, 'default', '', 'fixture')
        self.assertEqual(cm.exception.reason, 'siwc_dispatch_disabled')
        cred.assert_not_called(); catalog_fn.assert_not_called(); policy.read.assert_not_called()

    def test_no_fallback_after_uncertain(self):
        delegate = Mock()
        delegate.run.side_effect = LiveUncertain('fixture')
        with self.assertRaises(LiveUncertain):
            LegacyTurnAdapter(Route.SIWC, delegate).run_turn(TurnRequest('account', NAME, 'default', '', 'fixture'), None)
        self.assertEqual(delegate.run.call_count, 1)

    def test_ollama_gate_no_network_even_with_consent(self):
        with patch.object(wire, '_LoopbackWire') as transport:
            a = OllamaAdapter()
            with self.assertRaises(LiveBlocked):
                a.prepare('ollama:fixture', True, {NAME})
            with self.assertRaises(LiveBlocked):
                a.run_turn(TurnRequest('ollama:fixture', NAME, 'default', '', 'fixture'), True)
            transport.assert_not_called()

    def test_ledger_does_not_create_unverified_local_job(self):
        with TemporaryDirectory() as directory:
            office = LiveOffice(Path(directory) / 'ledger.sqlite')
            try:
                with self.assertRaises(LiveBlocked):
                    office.create('p', 'ollama:fixture', 'goal', [agent()])
                self.assertEqual(office.jobs('p'), [])
            finally:
                office.close()

    def test_ledger_no_replay_via_adapter(self):
        with TemporaryDirectory() as directory:
            office = LiveOffice(Path(directory) / 'ledger.sqlite')
            runtime = FixtureRuntime()
            runtime.run.side_effect = LiveUncertain('fixture')
            try:
                job = office.create('p', 'fixture', 'goal', [agent()])
                self.assertEqual(office.run(job, runtime, consent()), 'uncertain')
                self.assertEqual(office.run(job, runtime, consent()), 'uncertain')
                self.assertEqual(runtime.run.call_count, 1)
            finally:
                office.close()


class WireContract(unittest.TestCase):
    def test_catalog_allows_only_local_gguf_pinned_models(self):
        result = wire.parse_catalog(catalog(entry(), entry('fixture-cloud'), entry('fixture:cloud'),
            entry('remote', remote_host='example'), entry('empty', size=0), entry('bad', digest='x'),
            entry('alias', model='different'), entry('other', details={'format': 'unknown'})))
        self.assertEqual(result, {NAME: MODEL})

    def test_bad_catalog_rejected(self):
        for raw in (b'null', b'{}', b'{"models":{}}', b'{"models":[],"models":[]}',
                    b'{"models":[null]}', catalog(entry(), entry()), b'x' * (wire.MAX_CATALOG + 1)):
            with self.subTest(raw=raw[:30]), self.assertRaises(LiveBlocked):
                wire.parse_catalog(raw)

    def test_request_is_text_only_and_bounded(self):
        result = wire.request_body(NAME, 'default', 'system', 'user')
        self.assertEqual(result['messages'], [{'role': 'system', 'content': 'system'}, {'role': 'user', 'content': 'user'}])
        self.assertTrue(result['stream']); self.assertEqual(result['keep_alive'], 0)
        self.assertNotIn('tools', result); self.assertIs(result['think'], False)
        for args in ((NAME,'high','','x'), ('fixture-cloud','default','','x'),
                     (NAME,'default','','x'*33000), (NAME,'default','','sk-'+'a'*32)):
            with self.subTest(model=args[0], effort=args[1]), self.assertRaises(LiveBlocked):
                wire.request_body(*args)

    def test_stream_accumulates_utf8_and_usage(self):
        reply = wire.collect_ndjson(io.BytesIO(ndjson(chunk('Türk', False), chunk('çe', prompt_eval_count=13, eval_count=2))), NAME)
        self.assertEqual(reply.text, 'Türkçe'); self.assertEqual(reply.model, NAME)
        self.assertEqual(reply.usage, {'input_tokens': 13, 'output_tokens': 2, 'total_tokens': 15})
        self.assertTrue(reply.response_id.startswith('local-turn:'))
        self.assertEqual(reply.diagnostics['id_source'], 'local')

    def test_unknown_usage_not_fabricated(self):
        for kwargs in ({}, {'prompt_eval_count': True, 'eval_count': -1}, {'prompt_eval_count': 5, 'eval_count': 2**40}):
            reply = wire.collect_ndjson(io.BytesIO(ndjson(chunk(**kwargs))), NAME)
            self.assertNotIn('total_tokens', reply.usage)
            self.assertNotIn('cached_tokens', reply.usage)

    def test_malformed_stream_never_success(self):
        for raw in (b'', b'{}\n', b'{bad}\n', b'null\n', b'\xff\n',
                    ndjson(chunk('part', False)), ndjson(chunk(done_reason='length')),
                    ndjson(chunk(model='other')), ndjson(chunk(done=1)),
                    ndjson(chunk(message={'role':'assistant','content':'','tool_calls':[{}]})),
                    ndjson(chunk('')), ndjson(chunk(error='private provider body')),
                    ndjson(chunk())[:-1], b'{"done":true,"done":false}\n'):
            with self.subTest(raw=raw[:60]), self.assertRaises(LiveUncertain) as cm:
                wire.collect_ndjson(io.BytesIO(raw), NAME)
            self.assertNotIn('private provider body', str(cm.exception))

    def test_size_and_event_limits(self):
        with patch.object(wire, 'MAX_LINE', 16), self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk())), NAME)
        with patch.object(wire, 'MAX_STREAM', 160), self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk('a',False),chunk('b'))), NAME)
        with patch.object(wire, 'MAX_TEXT', 2), self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk('üx'))), NAME)
        with patch.object(wire, 'MAX_EVENTS', 1), self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk('a',False),chunk('b'))), NAME)

    def test_deadline_and_cancellation(self):
        with self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk())), NAME, deadline=time.monotonic()-1)
        with self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk())), NAME, stop=lambda: True)
        stop = Mock(side_effect=[False, True])
        with self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk())), NAME, stop=stop)

    def test_hidden_thinking_not_returned_and_secret_rejected(self):
        event = chunk(message={'role': 'assistant', 'content': 'OK', 'thinking': 'private trace'})
        reply = wire.collect_ndjson(io.BytesIO(ndjson(event)), NAME)
        self.assertEqual(reply.text, 'OK'); self.assertNotIn('private trace', repr(reply))
        with self.assertRaises(LiveUncertain):
            wire.collect_ndjson(io.BytesIO(ndjson(chunk('sk-'+'a'*32))), NAME)


class LoopbackContract(unittest.TestCase):
    """Actual local HTTP socket, fixture bytes only. No Ollama executable/model."""
    def setUp(self):
        self.calls = []
        self.catalogs = [catalog(entry())]
        self.chat_status = 200
        self.chat_type = 'application/x-ndjson'
        self.chat_data = ndjson(chunk('synthetic', prompt_eval_count=7, eval_count=2))
        case = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args): pass
            def send(self, status, kind, data):
                self.send_response(status)
                self.send_header('Content-Type', kind)
                self.send_header('Content-Length', str(len(data)))
                if status == 302: self.send_header('Location', 'http://127.0.0.1:1/forbidden')
                self.end_headers(); self.wfile.write(data)
            def do_GET(self):
                case.calls.append(('GET', self.path, dict(self.headers)))
                raw = case.catalogs.pop(0) if len(case.catalogs)>1 else case.catalogs[0]
                self.send(200, 'application/json', raw)
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                case.calls.append(('POST', self.path, dict(self.headers), body))
                self.send(case.chat_status, case.chat_type, case.chat_data)
        try:
            self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        except OSError as exc:
            self.skipTest('Loopback bind unavailable: '+type(exc).__name__)
        self.addCleanup(self.server.server_close)
        try:
            with socket.create_connection(('127.0.0.1', self.server.server_port), timeout=2):
                pass
        except OSError as exc:
            self.skipTest('Loopback connect unavailable: '+type(exc).__name__)
        self.server.daemon_threads = True
        self.thread = Thread(target=self.server.serve_forever, kwargs={'poll_interval':0.01}, daemon=True)
        self.thread.start()
        self.wire = wire._LoopbackWire(self.server.server_port)

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=2)

    def test_actual_loopback_success_no_auth_or_proxy(self):
        with patch.dict('os.environ', {'HTTP_PROXY':'http://127.0.0.1:1','ALL_PROXY':'http://127.0.0.1:1','OLLAMA_HOST':'https://invalid.example'}):
            reply = self.wire.chat(MODEL, 'default', '', 'synthetic prompt')
        self.assertEqual(reply.text, 'synthetic')
        self.assertEqual([(c[0],c[1]) for c in self.calls], [('GET','/api/tags'),('POST','/api/chat'),('GET','/api/tags')])
        headers = {k.lower():v for k,v in self.calls[1][2].items()}
        self.assertNotIn('authorization', headers); self.assertNotIn('proxy-authorization', headers)
        self.assertEqual(self.calls[1][3]['model'], NAME)

    def test_pinned_digest_change_blocks_before_post(self):
        self.catalogs = [catalog(entry(digest='b'*64))]
        with self.assertRaises(LiveBlocked):
            self.wire.chat(MODEL, 'default', '', 'fixture')
        self.assertEqual([c[0] for c in self.calls], ['GET'])

    def test_model_drift_after_post_is_uncertain(self):
        self.catalogs = [catalog(entry()), catalog(entry(digest='b'*64))]
        with self.assertRaises(LiveUncertain) as cm:
            self.wire.chat(MODEL, 'default', '', 'fixture')
        self.assertEqual(cm.exception.reason, 'local_postflight')
        self.assertEqual([c[0] for c in self.calls], ['GET','POST','GET'])

    def test_redirect_and_mime_rejected_no_retry(self):
        for status, kind in ((302,'text/plain'), (200,'application/json'), (500,'text/plain')):
            self.calls.clear(); self.chat_status=status; self.chat_type=kind
            with self.subTest(status=status,kind=kind), self.assertRaises(LiveUncertain):
                self.wire.chat(MODEL, 'default', '', 'fixture')
            self.assertEqual([c[0] for c in self.calls], ['GET','POST'])

    def test_cancelled_before_post_sends_nothing(self):
        with self.assertRaises(LiveBlocked):
            self.wire.chat(MODEL, 'default', '', 'fixture', stop=lambda:True)
        self.assertEqual(self.calls, [])
