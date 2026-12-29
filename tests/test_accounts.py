import base64
import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

try:
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    jwt = None

from polyoffice import oauth
from polyoffice.vault import Vault


def token_reply(**changes):
    result = dict(token_type="Bearer", access_token="access-test-A", refresh_token="refresh-test-A",
                  id_token="id-test-A", expires_in=3600, scope=oauth.SCOPES)
    result.update(changes)
    return result


@unittest.skipUnless(jwt, "Install requirements.txt for signature tests")
class Signatures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(cls.key.public_key()))
        cls.jwk["kid"] = "test-key"

    def verify(self, **overrides):
        claims = dict(iss=oauth.ISSUER, aud="app", sub="test", iat=int(time.time()),
                      exp=int(time.time()) + 60, nonce="one")
        claims.update(overrides)
        token = jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": "test-key"})
        with patch.object(oauth, "request_json", return_value={"keys": [self.jwk]}):
            return oauth.identity(token, "app", "one")

    def test_signed_id_and_binding(self):
        self.assertEqual(self.verify(), "test")
        for changes in ({"iss": "other"}, {"aud": "wrong"}, {"exp": 1}, {"nonce": "two"},
                        {"aud": ["app", "other"]}, {"azp": "other"}):
            with self.subTest(changes=changes), self.assertRaises(oauth.AuthError):
                self.verify(**changes)

    def test_wrong_signature(self):
        wrong_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with patch.object(self, "key", wrong_key), self.assertRaises(oauth.AuthError):
            self.verify()


class OAuth(unittest.TestCase):
    def setUp(self):
        self.flow = oauth.Attempt("urn:uuid:test", "http://127.0.0.1:1234/auth/callback")

    def test_pkce_state_and_issued_client(self):
        q = parse_qs(urlsplit(self.flow.url()).query)
        expected = base64.urlsafe_b64encode(hashlib.sha256(self.flow.verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(q["code_challenge"], [expected])
        self.assertEqual(q["client_id"], [oauth.DYNAMIC])
        self.assertNotEqual(self.flow.state, oauth.Attempt("host", "uri").state)
        with patch.object(oauth, "request_json", return_value=token_reply()) as exchange, \
             patch.object(oauth, "identity", return_value="subject") as verify:
            record = self.flow.exchange({"state": [self.flow.state], "code": ["abc"], "client_id": ["issued"]})
        self.assertEqual(record["client"], "issued")
        self.assertEqual(exchange.call_args.kwargs["form"]["redirect_uri"], self.flow.redirect)
        verify.assert_called_once_with("id-test-A", "issued", self.flow.nonce)

    def test_callback_rejections_before_exchange(self):
        q = {"state": [self.flow.state], "code": ["test"], "client_id": ["issued"]}
        with patch.object(oauth, "request_json", side_effect=AssertionError):
            for change in ({"state": ["wrong"]}, {"error": ["access_denied"]}, {"client_id": []},
                           {"client_id": [oauth.DYNAMIC]}, {"code": ["one", "two"]}):
                with self.subTest(change=change), self.assertRaises(oauth.AuthError):
                    self.flow.exchange({**q, **change})
            self.flow.client = "old"
            with self.assertRaises(oauth.AuthError):
                self.flow.exchange(q)


@unittest.skipUnless(os.name == "nt", "Windows DPAPI")
class Accounts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.vault = Vault(self.root)
        with self.vault.locked() as state:
            state["active"] = "a"
            state["accounts"]["a"] = dict(client="issued-a", subject="sub-a", scope=oauth.SCOPES,
                expires=0, earliest=0, refresh="refresh-secret", access="access-secret", id_token="id-a")

    def test_dpapi_and_atomic_abort(self):
        self.assertNotIn(b"refresh-secret", (self.root / "accounts.dpapi").read_bytes())
        with self.assertRaises(RuntimeError), self.vault.locked() as state:
            state["active"] = "b"
            raise RuntimeError()
        with Vault(self.root).locked() as state:
            self.assertEqual(state["active"], "a")
        with self.assertRaises(oauth.AuthError):
            oauth.credentials(self.vault, "other")

    @patch.object(oauth, "require_verifier", return_value=None)
    def test_rotated_token_saved_and_reused(self, _verifier):
        reply = token_reply(refresh_token="rotated")
        with patch.object(oauth, "request_json", return_value=reply) as post, \
             patch.object(oauth, "identity", return_value="sub-a"):
            self.assertEqual(oauth.credentials(self.vault, "a")["refresh"], "rotated")
            oauth.credentials(self.vault, "a")
        self.assertEqual(post.call_count, 1)
        self.assertNotIn("scope", post.call_args.kwargs["form"])

    @patch.object(oauth, "require_verifier", return_value=None)
    def test_competing_refreshes_rotate_once(self, _verifier):
        def exchange(*args, **kwargs):
            time.sleep(0.1)
            return token_reply(refresh_token="rotated")
        with patch.object(oauth, "request_json", side_effect=exchange) as post, \
             patch.object(oauth, "identity", return_value="sub-a"), ThreadPoolExecutor(2) as pool:
            tokens = list(pool.map(lambda _: oauth.credentials(Vault(self.root), "a")["refresh"], range(2)))
        self.assertEqual(tokens, ["rotated", "rotated"])
        self.assertEqual(post.call_count, 1)

    @patch.object(oauth, "require_verifier", return_value=None)
    def test_terminal_refresh_invalidates_transient_preserves(self, _verifier):
        for error in ("http_503", "invalid_grant"):
            with patch.object(oauth, "request_json", side_effect=oauth.AuthError(error)), \
                 self.assertRaises(oauth.AuthError):
                oauth.credentials(self.vault, "a")
            with self.vault.locked() as state:
                self.assertEqual("access" in state["accounts"]["a"], error == "http_503")
                self.assertEqual(state["accounts"]["a"]["client"], "issued-a")

    @patch.object(oauth, "require_verifier", return_value=None)
    def test_refresh_subject_change_rejected(self, _verifier):
        with patch.object(oauth, "request_json", return_value=token_reply()), \
             patch.object(oauth, "identity", return_value="sub-other"), self.assertRaisesRegex(oauth.AuthError, "^identity_mismatch$"):
            oauth.credentials(self.vault, "a")
        with self.vault.locked() as state:
            self.assertEqual(state["accounts"]["a"]["subject"], "sub-a")

    def test_missing_verifier_does_not_rotate_refresh_token(self):
        with patch.object(oauth, "require_verifier", side_effect=oauth.AuthError("oauth_dependency_missing")), \
             patch.object(oauth, "request_json") as post:
            with self.assertRaisesRegex(oauth.AuthError, "^oauth_dependency_missing$"):
                oauth.credentials(self.vault, "a")
        post.assert_not_called()
        with self.vault.locked() as state:
            self.assertEqual(state["accounts"]["a"]["refresh"], "refresh-secret")

    @patch.object(oauth, "require_verifier", return_value=None)
    def test_terminal_reason_persists_without_replaying_refresh(self, _verifier):
        with patch.object(oauth, "request_json", side_effect=oauth.AuthError("invalid_refresh_token")) as post:
            for vault in (self.vault, Vault(self.root)):
                with self.assertRaises(oauth.RenewalRequired) as diagnostic:
                    oauth.credentials(vault, "a")
                self.assertEqual(diagnostic.exception.provider_code, "invalid_refresh_token")
        post.assert_called_once()
        with self.vault.locked() as state:
            self.assertEqual(state["active"], "a")
            self.assertEqual(state["accounts"]["a"]["client"], "issued-a")
            self.assertNotIn("refresh", state["accounts"]["a"])
