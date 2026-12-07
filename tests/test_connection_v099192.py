"""No network, no genuine OAuth records and no model calls."""
import json
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from polyoffice import provider_center as pc
from polyoffice import cli_runtime as cli
from polyoffice.codex_probe import RpcFault
from polyoffice.live_runtime import LiveBlocked, PlanRuntime
from tests.test_provider_center import FakeVault


class ConnectionDiagnostics(unittest.TestCase):
    def setUp(self):
        self.v = FakeVault()
        self.record = self.v.state['accounts'][self.v.a]
        self.record['client'] = 'SYNTHETIC_CLIENT'

    def direct(self, response):
        with patch.object(pc, 'credentials', return_value=self.record), patch.object(pc, 'request_json', return_value=response) as get:
            factory = Mock()
            result = pc.perform(self.v, Path('unused'), 'direct-catalog', self.v.a, provider_factory=factory)
            get.assert_called_once_with(pc.RESOURCE+'/models', bearer=self.record['access'])
            factory.assert_not_called()
            return result

    def test_direct_catalog_independent_of_cli(self):
        result = self.direct({'models':[{'slug':'gpt-fixture','visibility':'list'}, {'slug':'hidden','visibility':'hidden'}, {'slug':'gpt-fixture','visibility':'list'}]})
        self.assertEqual(result['models'], ['gpt-fixture'])
        self.assertEqual(result['inference'], 'blocked')
        self.assertEqual(result['credit_policy'], 'unverified')
        for secret in ('DO_NOT_EXPOSE','SECRET','PRIVATE','SYNTHETIC_CLIENT'):
            self.assertNotIn(secret, json.dumps(result))

    def test_malformed_direct_catalog_rejected(self):
        for bad in ({}, {'models':{}}, {'models':[None]}, {'models':[{'visibility':'list','slug':'bad\nname'}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):self.direct(bad)

    def test_missing_scope_never_queries(self):
        self.record['scope'] = 'openid'
        with patch.object(pc,'credentials',return_value=self.record), patch.object(pc,'request_json') as get:
            with self.assertRaisesRegex(pc.AuthError,'plan_permission_missing'):pc.direct_catalog(self.v,self.v.a)
            get.assert_not_called()

    def test_mid_query_binding_rotation_is_rejected(self):
        for key,value in [('access','rotated'),('client','changed'),('subject','changed')]:
            with self.subTest(key=key):
                before=self.record[key]
                def change(*args,**kwargs):
                    self.record[key]=value
                    return {'models':[]}
                with patch.object(pc,'credentials',return_value=self.record), patch.object(pc,'request_json',side_effect=change):
                    with self.assertRaisesRegex(ValueError,'registration_changed'):pc.direct_catalog(self.v,self.v.a)
                self.record[key]=before

    def test_codex_error_is_visible_without_identity(self):
        account={'account':{'type':'chatgpt','email':'private@example.invalid'}}
        rpc=Mock();rpc.call.side_effect=[account,RpcFault('-32600'),{'data':[{'id':'gpt-fixture'}]},account]
        with patch.object(cli,'executable',return_value='/fixture'), patch.object(cli,'server',return_value=nullcontext(rpc)):
            result=pc.perform(None,None,'codex-check')
        self.assertEqual(result['stages']['quota'],'rpc_-32600')
        self.assertEqual(result['stages']['account_recheck'],'ok')
        self.assertFalse(result['policy']['metadata_gate_satisfied'])
        self.assertIsNone(result['limits']['primary']['usedPercent'])
        self.assertEqual(result['inference'],'blocked')
        self.assertNotIn('private@example.invalid',json.dumps(result))
        self.assertNotIn(cli.fingerprint(account['account']),json.dumps(result))
        self.assertEqual([x.args[0] for x in rpc.call.call_args_list],['account/read','account/rateLimits/read','model/list','account/read'])

    def test_codex_missing_and_init_failure(self):
        with patch.object(cli,'executable',side_effect=LiveBlocked('private path')):
            self.assertEqual(pc.codex_check()['stages'],{'executable':'missing'})
        with patch.object(cli,'executable',return_value='/fixture'),patch.object(cli,'server',side_effect=RpcFault('-32600')):
            self.assertEqual(pc.codex_check()['stages']['initialize'],'rpc_-32600')

    def test_codex_mismatched_account_no_catalog_or_policy(self):
        rpc=Mock();rpc.call.side_effect=[{'account':{'type':'chatgpt','email':'first@example.invalid'}},{},{'data':[{'id':'gpt-fixture'}]},{'account':{'type':'chatgpt','email':'second@example.invalid'}}]
        with patch.object(cli,'executable',return_value='/fixture'),patch.object(cli,'server',return_value=nullcontext(rpc)):
            result=pc.codex_check()
        self.assertEqual(result['stages']['account_recheck'],'blocked')
        self.assertEqual(result['catalog'],{})
        self.assertEqual(result['policy'],{})

    def test_safe_error_allowlist(self):
        self.assertEqual(pc.safe_error(pc.AuthError('http_401')),'http_401')
        self.assertEqual(pc.safe_error(pc.AuthError('Bearer private-token')),'AuthError')
        self.assertEqual(pc.safe_error(RpcFault('-32600')),'rpc_-32600')
        self.assertEqual(pc.safe_error(RpcFault('private')),'RpcFault')

    def test_real_runtime_gates_remain_closed(self):
        with self.assertRaises(LiveBlocked):cli.require_dispatch()
        with self.assertRaises(LiveBlocked):PlanRuntime(None)._record('unused',None)


if __name__=='__main__':unittest.main()
