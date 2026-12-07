import unittest
from unittest.mock import patch
from urllib.error import URLError

from polyoffice import oauth
from polyoffice.live_pilot import PilotAuthBlocked, catalog_for, record_for


class PilotDiagnostics(unittest.TestCase):
    def test_rejected_catalog_bearer_requires_verification(self):
        def reject(url, *, bearer):
            raise oauth.AuthError("http_401")
        with self.assertRaisesRegex(PilotAuthBlocked, "^oauth_access_rejected$") as failure:
            catalog_for({"access": "fixture"}, reject)
        self.assertEqual(failure.exception.provider_code, "http_401")

    def test_network_error_never_includes_transport_detail(self):
        with patch.object(oauth, "build_opener") as opener:
            opener.return_value.open.side_effect = URLError("private transport detail")
            with self.assertRaisesRegex(oauth.AuthError, "^oauth_network_unavailable$"):
                oauth.request_json(oauth.TOKEN, form={"grant_type": "refresh_token"})

    def test_unknown_oauth_error_is_sanitized(self):
        def reject(vault, account):
            raise oauth.AuthError("private provider response")
        with self.assertRaisesRegex(PilotAuthBlocked, "^oauth_response_unverified$") as failure:
            record_for(None, "fixture", reject)
        self.assertIsNone(failure.exception.provider_code)
