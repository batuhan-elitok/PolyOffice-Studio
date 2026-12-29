import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4
from polyoffice.provider_center import snapshot, perform, clean_catalog, clean_limits
from polyoffice.provider_panel import command
from polyoffice.oauth import DIRECT

class FakeVault:
    def __init__(self):
        self.a,self.b=str(uuid4()),str(uuid4())
        self.state={'active':self.a,'accounts':{self.a:{'scope':DIRECT+' resource.invoke','access':'DO_NOT_EXPOSE','refresh':'SECRET','subject':'PRIVATE','expires':4102444800},self.b:{'scope':'openid'}}}
    @contextmanager
    def locked(self):yield self.state

class ProviderCenterTests(unittest.TestCase):
    def setUp(self):
        self.v=FakeVault();self.root=Path('not-used');self.factory=Mock();self.provider=self.factory.return_value
    def run_action(self,action,account=None):
        return perform(self.v,self.root,action,account,provider_factory=self.factory)
    def test_snapshot_is_local_and_redacted(self):
        data=self.run_action('status');self.assertEqual(data['active'],self.v.a);self.assertTrue(data['accounts'][0]['plan_scope']);self.assertEqual(data['inference'],'blocked')
        for secret in ('DO_NOT_EXPOSE','SECRET','PRIVATE'):self.assertNotIn(secret,str(data))
        self.factory.assert_not_called()
    def test_manual_switch_and_inactive_catalog(self):
        self.run_action('select',self.v.b)
        self.assertEqual(self.v.state['active'],self.v.b)
        with self.assertRaises(ValueError):self.run_action('catalog',self.v.a)
        self.factory.assert_not_called()
    def test_unknown_or_invalid_account(self):
        for account in ('../other',str(uuid4()),None):
            with self.assertRaises(ValueError):self.run_action('select',account)
        self.assertEqual(self.v.state['active'],self.v.a)
    def test_catalog_allowlisted_and_no_inference(self):
        self.provider.metadata.return_value={'gpt-example':['low','medium','low','bad\ntext'],'bad model':['low']}
        data=self.run_action('catalog',self.v.a);self.assertEqual(data['data'],{'gpt-example':['low','medium']});self.assertEqual(data['inference'],'blocked')
        self.provider.metadata.assert_called_once_with(self.v.a,limits=False);self.provider.run.assert_not_called()
    def test_limits_unknown_and_invalid_not_zero(self):
        self.provider.metadata.return_value={'primary':{'usedPercent':0,'windowDurationMins':300,'resetsAt':None},'secondary':{'usedPercent':float('nan'),'windowDurationMins':False,'resetsAt':-1}}
        data=self.run_action('limits',self.v.a)['data'];self.assertEqual(data['primary']['usedPercent'],0);self.assertIsNone(data['primary']['resetsAt']);self.assertTrue(all(v is None for v in data['secondary'].values()));self.provider.run.assert_not_called()
    def test_account_changes_mid_request(self):
        def change(*a,**kw):self.v.state['active']=self.v.b;return {'x':['medium']}
        self.provider.metadata.side_effect=change
        with self.assertRaises(ValueError):self.run_action('catalog',self.v.a)
    def test_error_is_not_success(self):
        self.provider.metadata.side_effect=RuntimeError('unavailable')
        with self.assertRaises(RuntimeError):self.run_action('limits',self.v.a)
    def test_commands_cannot_start_turn(self):
        for action in ('turn/start','run','api','--help'):
            with self.assertRaises(ValueError):command(action,self.v.a)
        self.assertEqual(command('catalog',self.v.a)[-2:],['--account',self.v.a]);self.assertNotIn('DO_NOT_EXPOSE',str(command('catalog',self.v.a)))
    def test_connect_and_renew_explicit(self):
        fn=Mock();perform(self.v,self.root,'renew',self.v.a,connect_fn=fn);fn.assert_called_once_with(self.v,self.v.a)
        fn.reset_mock();perform(self.v,self.root,'connect',connect_fn=fn);fn.assert_called_once_with(self.v)
        self.factory.assert_not_called()

@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in: desktop display required')
class ProviderPanelTests(unittest.TestCase):
    def test_tab_and_unknown_quota(self):
        import tkinter as tk
        import tempfile
        from polyoffice.desktop import Desktop
        from polyoffice.demo import DemoOffice
        with tempfile.TemporaryDirectory() as tmp:
            root=tk.Tk();app=Desktop(root,DemoOffice(Path(tmp)/'test.sqlite'))
            try:
                app.open_page('providers');root.update();panel=app.provider_panel
                self.assertIn(str(app.pages['providers']),app.tabs.tabs());self.assertFalse(panel.enabled)
                with patch('polyoffice.provider_panel.subprocess.Popen') as launch:panel.run('status');launch.assert_not_called()
                fake=FakeVault();panel.render('status',snapshot(fake));self.assertIn(fake.a[-8:],panel.binding.get());self.assertNotIn('DO_NOT_EXPOSE',panel.details.get('1.0','end'))
                panel.render('limits',{'account':fake.a,'observed_at':0,'data':clean_limits({})});self.assertIn('Bilinmiyor',panel.details.get('1.0','end'));self.assertNotIn('%0',panel.details.get('1.0','end'))
                with self.assertRaises(ValueError):panel.render('catalog',{'account':fake.b,'observed_at':0,'data':{}})
                for width,height in [(1500,900),(1050,620)]:
                    root.geometry(f'{width}x{height}+0+0');root.update();self.assertGreater(panel.details.winfo_height(),40)
            finally:app.close()

class AdapterCleanupTests(unittest.TestCase):
    def test_wrong_model_and_effort_release_server(self):
        from polyoffice.plan import SubscriptionProvider
        from polyoffice.conversations import Blocked
        from contextlib import contextmanager
        for effort in ('unsupported','medium'):
            rpc=Mock();rpc.call.return_value={'modelProvider':'wrong','model':'example','thread':{'id':'t'}}
            closed=[]
            @contextmanager
            def server(*args, **kwargs):
                try:yield rpc
                finally:closed.append(True)
            provider=SubscriptionProvider(None,Path('unused'))
            with patch('polyoffice.plan.RESOURCE','http://127.0.0.1:5000/v1'),patch.object(provider,'_policy',return_value=({'access':'fake','subject':'fixture','client':'fixture'},None)),patch.object(provider,'models',return_value={'example'}),patch('polyoffice.plan.subscription_server',server),patch('polyoffice.plan.effort_catalog',return_value={'example':{'medium'}}):
                with self.assertRaises(Blocked):provider.open_thread({'id':'s','account':'a','model':'example','effort':effort},False)
            self.assertEqual(closed,[True]);self.assertIsNone(provider.rpc)
