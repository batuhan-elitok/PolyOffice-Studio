"""Focused audit regressions; synthetic providers only, no inference."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from polyoffice.agent_tools import sha
from polyoffice.data_guard import reject_credentials
from polyoffice.demo import DemoOffice
from polyoffice.conversations import Blocked
from polyoffice.live_office import LiveOffice
from polyoffice.quota_wait import provider_policy
from tests import test_audit_v0996 as publication
from tests import test_skill_lab as lab
from tests.test_quota_wait import snapshot


class PublicationRegression(unittest.TestCase):
    def test_reference_changes_after_temp_creation(self):
        fx = publication.PublicationAudit()
        fx.setUp()
        self.addCleanup(fx.doCleanups)
        job = fx.candidate()
        original = fx.o.stage._check_publication_references
        def check(*args, **kwargs):
            if list(fx.ws.root('p').glob('.polyoffice-candidate-*')):
                fx.ws.path('p','ref.py').write_bytes(b'CONST=2\n')
            return original(*args, **kwargs)
        with patch.object(fx.o.stage,'_check_publication_references',side_effect=check):
            with self.assertRaisesRegex(ValueError,'referans'):
                fx.publish(job)
        self.assertFalse(list(fx.ws.root('p').glob('.polyoffice-candidate-*')))
        self.assertFalse(fx.ws.path('p','a.py').exists())
        fx.ws.path('p','ref.py').write_bytes(b'CONST=1\n')
        self.assertEqual(fx.publish(job),sha('x=1'))

    def test_unowned_temp_not_removed(self):
        fx = publication.PublicationAudit(); fx.setUp(); self.addCleanup(fx.doCleanups)
        job = fx.candidate()
        p = fx.ws.root('p')/('.polyoffice-candidate-'+sha(job+'\na.py')[:40])
        p.write_bytes(b'foreign')
        with self.assertRaises(ValueError):fx.publish(job)
        self.assertEqual(p.read_bytes(),b'foreign')


class SkillRegression(unittest.TestCase):
    def setUp(self):
        self.fx=lab.LabTests();self.fx.setUp();self.addCleanup(self.fx.doCleanups)
        self.d=self.fx.d
    def test_recommendations_respect_remaining_capacity(self):
        for name in ('fixture-one','fixture-two','fixture-three'):
            sid=self.fx.put(lab.skill(name=name),True); self.fx.attach(sid)
        self.fx.put(lab.skill(),True)
        self.assertEqual(self.d._recommended_skills('FPGA','Developer','Verilog',self.d.agent('FPGA',self.fx.a)),[])
    def test_remove_tampered_skill(self):
        sid=self.fx.put(approve=True);self.fx.attach(sid)
        self.d.db.execute('UPDATE demo_skill SET content=? WHERE id=?',('tampered',sid))
        self.d.assign_skill('FPGA',self.fx.a,sid,remove=True)
        self.assertEqual(self.d.assigned(self.fx.a),[])
    def test_seed_team_rolls_back(self):
        before=self.d.agents('FPGA');original=self.d._add_role
        def add(project,role):
            if role=='Critic':raise ValueError('fixture error')
            return original(project,role)
        with patch.object(self.d,'_add_role',side_effect=add),self.assertRaises(ValueError):self.d.seed_team('FPGA')
        self.assertEqual(self.d.agents('FPGA'),before)
    def test_seed_team_handles_name_collision(self):
        self.d.add_agent('FPGA','Kalite','Test Uzmanı','Critic')
        self.d.seed_team('FPGA')
        qa=next(a for a in self.d.agents('FPGA') if a['role']=='QA')
        self.assertEqual(qa['name'],'Test Uzmanı 2')
    def test_switch_checks_live_ledger(self):
        old,new=self.fx.versions();self.fx.attach(old)
        from tests.test_live_office import agent
        ledger=LiveOffice(self.fx.path.parent/'live-office.sqlite');self.addCleanup(ledger.close)
        ledger.create('FPGA','fixture-account','task',[agent(self.fx.a)])
        with self.assertRaises(Blocked):self.d.lab.switch('FPGA',new,confirmed=True)
        self.assertEqual(self.d.assigned(self.fx.a)[0]['id'],old)
    def test_import_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root);(path/'original').write_text(lab.skill())
            try:(path/'SKILL.md').symlink_to(path/'original')
            except OSError:self.skipTest('Symlink unavailable')
            with self.assertRaises(ValueError):self.d.import_skill(path/'SKILL.md')
    def test_import_hardlink_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            path=Path(root);(path/'original').write_text(lab.skill())
            try:os.link(path/'original',path/'SKILL.md')
            except OSError:self.skipTest('Hardlink unavailable')
            with self.assertRaises(ValueError):self.d.import_skill(path/'SKILL.md')


class PolicyRegression(unittest.TestCase):
    def test_numeric_credit_conflict_is_not_permission(self):
        for balance in (5,5.0,-1,float('nan'),float('inf')):
            p=provider_policy(snapshot(credits={'balance':balance,'hasCredits':False,'unlimited':False}))
            self.assertTrue(p['credit_conflict']);self.assertFalse(p['zero_credits'])
        for balance in (0,0.0,False):
            p=provider_policy(snapshot(credits={'balance':balance,'hasCredits':False,'unlimited':False}))
            self.assertFalse(p['zero_credits'])
    def test_credential_prefix_and_new_patterns(self):
        for text in ('KEY_'+'sk-'+'a'*24,'prefixghp_'+'A'*25,
                     '-----BEGIN PGP PRIVATE KEY BLOCK-----','AIza'+'a'*35,
                     'xoxb-'+'a'*24,'rk_live_'+'x'*20,
                     'Authorization: Basic '+'A'*16,'https://fixture:password@example.invalid'):
            with self.subTest(text=text[:8]),self.assertRaises(ValueError):reject_credentials(text)
        reject_credentials('Normal RTL testbench description. https://example.invalid/docs')


class DesktopValidation(unittest.TestCase):
    def test_invalid_or_duplicate_name_preserves_editors(self):
        from polyoffice.desktop import Desktop
        app=Mock();app.office.projects.return_value=[{'name':'one'}]
        for name in ('one',' '):
            with patch('polyoffice.desktop.simpledialog.askstring',return_value=name),self.assertRaises(ValueError):Desktop.new_project(app)
        app.close_editors.assert_not_called()


@unittest.skipUnless(os.environ.get('POLYOFFICE_UI_TEST')=='1','Opt-in Tk display')
class MaintenanceUX(unittest.TestCase):
    def test_existing_target_and_busy_close(self):
        import tkinter as tk
        from polyoffice.maintenance_ui import MaintenanceWindow
        root=tk.Tk();self.addCleanup(root.destroy);panel=MaintenanceWindow(root)
        with tempfile.TemporaryDirectory() as directory:
            target=Path(directory)/'existing.zip';target.write_bytes(b'keep')
            panel.source.set(directory);panel.closed.set(True)
            with patch('polyoffice.maintenance_ui.filedialog.asksaveasfilename',return_value=str(target)) as dialog,patch('polyoffice.maintenance_ui.messagebox.showwarning') as warning,patch.object(panel,'start') as start:
                panel.backup();warning.assert_called_once();start.assert_not_called();self.assertFalse(dialog.call_args.kwargs['confirmoverwrite'])
            self.assertEqual(target.read_bytes(),b'keep')
        panel.busy=True;panel.close();self.assertIn('sürüyor',panel.status.get());self.assertTrue(root.winfo_exists())
