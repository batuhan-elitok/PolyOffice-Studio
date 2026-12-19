"""Offline seam and NTFS tests for the integrated security changes."""
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from polyoffice import oauth, selfdev, vault, codex_probe
from polyoffice.agent_tools import sha
from polyoffice.workspace import Workspace
from tests import test_agent_tools as candidate_fixture
from tests.test_accounts import token_reply


class OAuthHardening(unittest.TestCase):
    def test_duplicate_token_fields_rejected_without_echo(self):
        response = io.BytesIO(b'{"access_token":"first-fixture","access_token":"second-fixture"}')
        opener = Mock()
        opener.open.return_value = response
        with patch.object(oauth, "build_opener", return_value=opener):
            with self.assertRaisesRegex(oauth.AuthError, "^invalid_oauth_response$"):
                oauth.request_json(oauth.TOKEN)

    def test_malformed_jwks_is_structured(self):
        jwt = Mock(PyJWTError=type("FixtureJWTError", (Exception,), {}))
        jwt.get_unverified_header.return_value = {"alg": "RS256", "kid": "fixture-key"}
        for reply in ({}, {"keys": [None]}, {"keys": "not-a-list"}):
            with self.subTest(reply=reply), patch.object(oauth, "require_verifier", return_value=jwt), \
                 patch.object(oauth, "request_json", return_value=reply):
                with self.assertRaisesRegex(oauth.AuthError, "^invalid_signing_keys$"):
                    oauth.identity("fixture", "fixture-client")
        jwt.decode.assert_not_called()

    def test_malformed_tokens_and_state_rejected(self):
        for response in (None, token_reply(access_token="fake\nheader"),
                         token_reply(id_token=42), token_reply(refresh_token={}),
                         token_reply(expires_in=10**100), token_reply(earliest_refresh_at=-1)):
            with self.subTest(response_type=type(response)), self.assertRaises(oauth.AuthError):
                with patch.object(oauth, "identity", return_value="synthetic"):
                    oauth.token_record(response, "fixture-client")
        with self.assertRaisesRegex(oauth.AuthError, "^state_mismatch$"):
            oauth.Attempt("host", "http://127.0.0.1").exchange({"state": ["é"]})


class ProfileAndTrustRoot(unittest.TestCase):
    def test_private_profile_does_not_inherit_paths_or_keys(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
            "USERPROFILE": "synthetic-host", "APPDATA": "synthetic-roaming",
            "TMP": "synthetic-temp", "OPENAI_API_KEY": "fixture-never-forward",
            "CODEX_SQLITE_HOME": "synthetic-db",
        }):
            home = Path(directory) / 'codex'
            env = codex_probe.child_environment(home)
            self.assertNotIn("OPENAI_API_KEY", env)
            for key in ("CODEX_HOME", "CODEX_SQLITE_HOME", "USERPROFILE", "HOME", "APPDATA",
                        "LOCALAPPDATA", "TMP", "TEMP", "XDG_CONFIG_HOME"):
                self.assertTrue(Path(env[key]).is_relative_to(home))
                self.assertTrue(Path(env[key]).is_dir())

    def test_inventory_covers_all_shipped_runtime_modules(self):
        packaged = {p.name for p in Path(selfdev.__file__).parent.glob('*.py')}
        self.assertEqual(packaged - selfdev.TRUST_ROOT, set())

    @unittest.skipUnless(os.name == 'nt', 'NTFS junction')
    def test_workspace_and_profile_reject_junction_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root/'target'; target.mkdir()
            alias = root/'junction'
            cmd = Path(os.environ["SystemRoot"])/'System32'/'cmd.exe'
            result = subprocess.run([str(cmd),'/d','/c','mklink','/J',str(alias),str(target)],
                                    capture_output=True,timeout=10)
            if result.returncode:
                self.skipTest('junction unavailable')
            try:
                is_junc = (
                    os.path.isjunction(alias)
                    if hasattr(os.path, 'isjunction')
                    else bool(getattr(os.lstat(alias), 'st_file_attributes', 0) & 0x400)
                )
                self.assertTrue(is_junc)
                with self.assertRaises(ValueError):
                    Workspace(alias/'project', lambda _: True)
                with self.assertRaises(ValueError):
                    codex_probe.child_environment(alias/'profile')
                self.assertFalse(list(target.iterdir()))
            finally:
                alias.rmdir()


@unittest.skipUnless(os.name == 'nt', 'Windows DPAPI')
class VaultContention(unittest.TestCase):
    def test_timeout_does_not_touch_holder_state(self):
        with tempfile.TemporaryDirectory() as directory:
            v = vault.Vault(Path(directory))
            def blocked():
                with vault.Vault(v.root).locked():
                    raise AssertionError("lock holder was bypassed")
            with ThreadPoolExecutor(max_workers=1) as pool:
                with v.locked() as state:
                    state["active"] = "fixture"
                    with patch.object(vault, "LOCK_TIMEOUT", 0.15):
                        with self.assertRaisesRegex(TimeoutError, "^account_vault_busy$"):
                            pool.submit(blocked).result(timeout=3)
            with v.locked() as state:
                self.assertEqual(state["active"], "fixture")


class PublicationRecovery(unittest.TestCase):
    def setUp(self):
        self.fx = candidate_fixture.AgentToolTests()
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    @unittest.skipUnless(os.name == 'nt', 'Windows no-hardlink publish')
    def test_native_publication_succeeds_if_hardlinks_are_unavailable(self):
        job = self.fx.candidate()
        with patch('polyoffice.fs_atomic.os.link', side_effect=AssertionError("hardlink used")):
            self.fx.o.stage.publish(job,'p','a.py',sha('x=2\n'),self.fx.ws)
        self.assertEqual(self.fx.ws.path('p','a.py').stat().st_nlink, 1)

    def test_same_bytes_after_intent_without_file_identity_are_not_adopted(self):
        fx = self.fx
        job = fx.candidate()
        wanted = sha('x=2\n')
        fx.o.db.execute('INSERT INTO live_tool_publish VALUES(?,?,?,?,?)',(job,'a.py',wanted,'intent',0))
        fx.ws.create('p','a.py').write_bytes(b'x=2\n')
        with self.assertRaisesRegex(ValueError, 'kanıtı yok'):
            fx.o.stage.publish(job,'p','a.py',wanted,fx.ws)
        self.assertFalse(fx.o.stage.files(job)[0]['published'])
        self.assertEqual(fx.ws.read('p','a.py')[0], 'x=2\n')

    @unittest.skipUnless(os.name == 'nt', 'Windows no-hardlink recovery')
    def test_interruption_before_rename_reuses_the_prepared_file(self):
        fx = self.fx
        job = fx.candidate()
        script = """import os,sys
from polyoffice import agent_tools
from polyoffice.live_office import LiveOffice
from polyoffice.workspace import Workspace
agent_tools._place_candidate=lambda *a: os._exit(26)
o=LiveOffice(sys.argv[1]); w=Workspace(sys.argv[2],lambda _:True)
o.stage.publish(sys.argv[3],'p','a.py',agent_tools.sha('x=2\\n'),w)
"""
        result = subprocess.run([sys.executable,'-B','-c',script,str(fx.path),str(fx.root/'workspaces'),job],
                                capture_output=True,timeout=15)
        self.assertEqual(result.returncode,26,result.stderr.decode(errors='replace'))
        fx.reopen()
        self.assertFalse(fx.ws.path('p','a.py').exists())
        prepared = [path for path in fx.ws.root('p').iterdir() if path.name.startswith('.polyoffice-candidate-')]
        self.assertEqual(len(prepared),1)
        ino = prepared[0].stat().st_ino
        fx.o.stage.publish(job,'p','a.py',sha('x=2\n'),fx.ws)
        self.assertEqual(fx.ws.path('p','a.py').stat().st_ino,ino)

