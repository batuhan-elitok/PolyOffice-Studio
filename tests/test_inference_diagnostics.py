"""Offline transport regressions. No OAuth vault or real endpoint is used."""
import io
import json
import http.client
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from polyoffice.live_runtime import (send_http, collect, LiveRejected, LiveUncertain,
    LiveQuota, LiveQuotaUncertain, LiveBlocked, Reply, PlanRuntime)
from polyoffice.live_pilot import SinglePilot, failure_result, PROMPT
from polyoffice.oauth import RESOURCE, DIRECT
from tests.test_live_office import done, stream, consent


class TransportDiagnostics(unittest.TestCase):
    def http_error(self,status,data,expected,*,raw=False):
        with patch('polyoffice.live_runtime.build_opener') as opener:
            body=data if raw else json.dumps(data).encode()
            opener.return_value.open.side_effect=HTTPError(RESOURCE,status,'private message',
                {'Content-Type':'application/json; charset=utf-8','x-request-id':'req_123456789abc'},io.BytesIO(body))
            with self.assertRaises(expected) as cm:
                send_http('secret-token',{'model':'gpt-example'})
            self.assertEqual(opener.return_value.open.call_count,1)
        d=failure_result(cm.exception,True)
        self.assertEqual(d['diagnostics']['http_status'],status)
        self.assertEqual(d['diagnostics']['request_id'],'req_123456789abc')
        self.assertFalse(d['office_unlocked']);self.assertEqual(d['retry'],'manual_only')
        self.assertNotIn('private message',json.dumps(d))
        self.assertNotIn('secret-token',json.dumps(d))
        return d

    def test_unsupported_parameter(self):
        d=self.http_error(400,{'error':{'code':'subscription_sharing_unsupported_capability','param':'reasoning.effort','message':'SECRET_BODY'}},LiveRejected)
        self.assertEqual(d['status'],'REJECTED');self.assertEqual(d['reason'],'http_rejected')
        self.assertEqual(d['diagnostics']['provider_param'],'reasoning.effort')
        self.assertEqual(d['diagnostics']['provider_code'],'subscription_sharing_unsupported_capability')
        self.assertNotIn('SECRET_BODY',json.dumps(d))

    def test_direct_admission_detail(self):
        d=self.http_error(403,{'detail':'SECRET_BODY'},LiveRejected)
        self.assertEqual(d['diagnostics']['body_shape'],'detail');self.assertNotIn('SECRET_BODY',json.dumps(d))

    def test_503_keeps_usage_unavailable_code(self):
        d=self.http_error(503,{'error':{'code':'subscription_sharing_usage_unavailable'}},LiveUncertain)
        self.assertEqual(d['reason'],'http_uncertain');self.assertEqual(d['diagnostics']['provider_code'],'subscription_sharing_usage_unavailable')

    def test_429_classified(self):
        d=self.http_error(429,{'error':{'code':'subscription_sharing_usage_limit_exceeded'}},LiveQuota)
        self.assertEqual(d['status'],'QUOTA')

    def test_unrecognized_code_and_param_redacted(self):
        d=self.http_error(400,{'error':{'code':'SECRET_BODY','param':'PRIVATE_PARAM'}},LiveRejected)
        self.assertEqual(d['diagnostics']['provider_code'],'unknown_code');self.assertEqual(d['diagnostics']['provider_param'],'unknown_param')
        self.assertNotIn('SECRET_BODY',json.dumps(d));self.assertNotIn('PRIVATE_PARAM',json.dumps(d))

    def test_unhashable_error_code(self):
        d=self.http_error(400,{'error':{'code':{},'param':[]}},LiveRejected)
        self.assertEqual(d['diagnostics']['provider_code'],'unknown_code')

    def test_non_json_body(self):
        d=self.http_error(502,b'<html>SECRET_BODY</html>',LiveUncertain,raw=True)
        self.assertEqual(d['diagnostics']['body_shape'],'non_json');self.assertNotIn('SECRET_BODY',json.dumps(d))

    def sse_failure(self,events,expected,reason,content_type='text/event-stream'):
        response=stream(*events);response.headers={'Content-Type':content_type,'x-request-id':'req_abcdefghijk'};response.status=200
        with patch('polyoffice.live_runtime.build_opener') as op:
            op.return_value.open.return_value=response
            with self.assertRaises(expected) as cm:send_http('secret-token',{'model':'gpt-example'})
            self.assertEqual(op.return_value.open.call_count,1)
        d=failure_result(cm.exception,True)
        self.assertEqual(d['reason'],reason);self.assertEqual(d['diagnostics']['http_status'],200)
        self.assertEqual(d['diagnostics']['request_id'],'req_abcdefghijk')
        return d

    def test_sse_failure_code(self):
        d=self.sse_failure([{'type':'response.failed','response':{'error':{'code':'server_error','message':'SECRET_BODY'}}}],LiveUncertain,'stream_terminal_failure')
        self.assertEqual(d['diagnostics']['terminal_event'],'response.failed');self.assertEqual(d['diagnostics']['provider_code'],'server_error')
        self.assertNotIn('SECRET_BODY',json.dumps(d))

    def test_sse_quota_uncertain(self):
        d=self.sse_failure([{'type':'response.failed','response':{'error':{'code':'subscription_sharing_usage_limit_exceeded'}}}],LiveQuotaUncertain,'stream_quota')
        self.assertEqual(d['status'],'INCOMPLETE')

    def test_eof_without_completed(self):
        self.sse_failure([{'type':'response.output_text.delta','delta':'BLUE'}],LiveUncertain,'missing_completed_event')

    def test_model_mismatch(self):
        self.sse_failure([done(model='other')],LiveUncertain,'response_model_mismatch')

    def test_wrong_content_type(self):
        self.sse_failure([],LiveUncertain,'unexpected_content_type','application/json')

    def test_transport_timeout_no_retry(self):
        with patch('polyoffice.live_runtime.build_opener') as op:
            op.return_value.open.side_effect=URLError(TimeoutError('secret'))
            with self.assertRaises(LiveUncertain) as cm:send_http('secret-token',{'model':'gpt-example'})
            self.assertEqual(cm.exception.reason,'transport_timeout');self.assertEqual(op.return_value.open.call_count,1)

    def test_http_incomplete_read(self):
        with patch('polyoffice.live_runtime.build_opener') as op:
            op.return_value.open.side_effect=http.client.IncompleteRead(b'SECRET_BODY')
            with self.assertRaises(LiveUncertain) as cm:send_http('secret-token',{'model':'gpt-example'})
            d=failure_result(cm.exception,True)
            self.assertEqual(d['reason'],'transport_interrupted');self.assertNotIn('SECRET_BODY',json.dumps(d))
            self.assertEqual(op.return_value.open.call_count,1)

    def test_success_http_metadata(self):
        response=stream(done('BLUE',usage={'total_tokens':3}));response.headers={'Content-Type':'text/event-stream','x-request-id':'req_abcdefghijk'};response.status=200
        with patch('polyoffice.live_runtime.build_opener') as op:
            op.return_value.open.return_value=response
            r=send_http('secret-token',{'model':'gpt-example'})
        self.assertEqual(r.text,'BLUE');self.assertEqual(r.diagnostics['http_status'],200)
        self.assertEqual(r.diagnostics['request_id'],'req_abcdefghijk')

    def test_bad_headers_never_leak(self):
        response=stream(done());response.headers={'Content-Type':'text/event-stream','x-request-id':'Bearer SECRET_TOKEN'};response.status=200
        with patch('polyoffice.live_runtime.build_opener') as op:
            op.return_value.open.return_value=response
            r=send_http('secret-token',{'model':'gpt-example'})
        self.assertNotIn('request_id',r.diagnostics)


class MinimalPilot(unittest.TestCase):
    def make(self):
        record={'client':'client','scope':DIRECT+' resource.invoke','access':'token'}
        self.t=Mock(return_value=Reply('BLUE',{'total_tokens':3},'r','gpt-example'))
        return SinglePilot(None,'account',record,['gpt-example'],credential_fn=lambda *_:record,
            catalog_fn=lambda *_,**__:{'models':[{'slug':'gpt-example','visibility':'list'}]},transport=self.t)

    def test_minimal_exact_documented_payload(self):
        p=self.make();r=p.run('gpt-example',consent(),explicit=True,minimal=True)
        self.assertEqual(r['status'],'PASS');self.assertFalse(r['office_unlocked'])
        self.assertEqual(self.t.call_args.args[1],{'model':'gpt-example','store':False,'stream':True,'input':[{'role':'user','content':PROMPT}]})
        with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(),explicit=True,minimal=True)
        self.assertEqual(self.t.call_count,1)

    def test_minimal_rejects_effort_override(self):
        p=self.make()
        with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(),explicit=True,minimal=True,effort='low')
        self.t.assert_not_called()

    def test_minimal_requires_consent(self):
        p=self.make()
        with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(cap=100),explicit=True,minimal=True)
        self.t.assert_not_called()

    def test_minimal_uncertain_never_replays(self):
        p=self.make();self.t.side_effect=LiveUncertain('interrupted',reason='missing_completed_event')
        with self.assertRaises(LiveUncertain):p.run('gpt-example',consent(),explicit=True,minimal=True)
        with self.assertRaises(LiveBlocked):p.run('gpt-example',consent(),explicit=True,minimal=True)
        self.assertEqual(self.t.call_count,1)
