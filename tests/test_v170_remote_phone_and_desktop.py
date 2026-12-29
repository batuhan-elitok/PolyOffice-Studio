"""Tests for v1.7.0-dev.1:
- Pure-Python ISO/IEC 18004 QR SVG encoder & RFC1918 LAN host guard
- Opt-in LAN Remote Access lifecycle, token isolation, rotation, and phone privilege limits
- Gemini CLI deprecated-individual error classification & non-empty `-p` / `--skip-trust` argv
- Edge Compose suppression preferences
"""
import json
from pathlib import Path
import tempfile
import unittest
import urllib.error
import urllib.request

from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.providers.base import ProviderAuthError, TurnRequest
from polyoffice.providers.gemini_cli import GeminiCliAdapter, _classify_gemini_stderr
from polyoffice.remote_access import is_private_lan_host, qr_matrix, qr_svg
from polyoffice.web_server import StudioServer, _suppress_edge_compose_prefs


class TestV170RemotePhoneAndDesktop(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="po-v170-")
        self.root = Path(self._td.name)
        self.server = StudioServer(self.root / "data", port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.token = self.server.backend.token
        self.base = self.server.base_url
        self.server.backend.office_actor.call(lambda o: o.create_project("MobileProj", 2))

    def tearDown(self):
        self.server.stop()
        self._td.cleanup()

    def _req(self, base_url: str, path: str, *, token: str, method: str = "GET", body: dict | None = None, origin: str | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "X-PolyOffice-Token": token,
            "Origin": origin or base_url,
            "Content-Type": "application/json",
        }
        req = urllib.request.Request(f"{base_url}{path}", data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            raw = err.read().decode("utf-8", "replace")
            try:
                return err.code, json.loads(raw)
            except Exception:
                return err.code, {"error": raw}

    def test_private_lan_host_validation_and_pure_python_qr(self):
        self.assertTrue(is_private_lan_host("127.0.0.1"))
        self.assertTrue(is_private_lan_host("localhost"))
        self.assertTrue(is_private_lan_host("192.168.1.42"))
        self.assertTrue(is_private_lan_host("10.0.0.15"))
        self.assertTrue(is_private_lan_host("172.16.5.9"))
        self.assertFalse(is_private_lan_host("8.8.8.8"))
        self.assertFalse(is_private_lan_host("1.1.1.1"))
        self.assertFalse(is_private_lan_host("evil.example.com"))
        self.assertFalse(is_private_lan_host("0.0.0.0"))

        url = "http://192.168.1.42:18766/?token=AbCdEfGhIjKlMnOpQrStUvWxYz123456"
        mat = qr_matrix(url)
        n = len(mat)
        self.assertGreaterEqual(n, 29)
        # Verify 7x7 finder cores at top-left, top-right, bottom-left
        for r0, c0 in ((0, 0), (0, n - 7), (n - 7, 0)):
            self.assertTrue(mat[r0][c0])
            self.assertTrue(mat[r0 + 3][c0 + 3])
            self.assertFalse(mat[r0 + 1][c0 + 1])
        svg = qr_svg(url)
        self.assertTrue(svg.startswith("<svg ") and svg.endswith("</svg>"))

    def test_opt_in_lan_remote_lifecycle_token_isolation_and_phone_restrictions(self):
        # 1) Disabled by default
        st0, status0 = self._req(self.base, "/api/remote/status", token=self.token)
        self.assertEqual(st0, 200)
        self.assertFalse(status0["enabled"])
        self.assertFalse(status0["client_is_remote"])

        # 2) Enable on ephemeral LAN port via desktop server (explicit plaintext HTTP for localhost HTTP test)
        st1, rem = self._req(self.base, "/api/remote/enable", token=self.token, method="POST", body={"port": 0, "tls": False})
        self.assertEqual(st1, 200)
        self.assertTrue(rem["enabled"])
        self.assertGreater(rem["port"], 0)
        self.assertIn("<svg ", rem["qr_svg"])
        remote_tok = self.server.backend.remote_token
        self.assertTrue(remote_tok and remote_tok != self.token)

        lan_base = f"http://127.0.0.1:{rem['port']}"

        # 3) Desktop token MUST NOT authenticate against the LAN server
        st_wrong, _ = self._req(lan_base, "/api/bootstrap", token=self.token)
        self.assertEqual(st_wrong, 401)

        # 4) Public external Origin MUST be rejected by LAN server
        st_csrf, _ = self._req(lan_base, "/api/bootstrap", token=remote_tok, origin="https://evil.example.com")
        self.assertEqual(st_csrf, 401)

        # 5) Valid remote token succeeds on bootstrap and marks client_is_remote=True
        st_ok, boot = self._req(lan_base, "/api/bootstrap?project=MobileProj", token=remote_tok)
        self.assertEqual(st_ok, 200)
        self.assertTrue(boot["remote"]["client_is_remote"])

        # 6) Phone session CAN create/send chats, CANNOT modify PC folder permissions or disable LAN server
        st_chat, ch = self._req(lan_base, "/api/chats", token=remote_tok, method="POST", body={"project": "MobileProj", "title": "Telefondan Sohbet"})
        self.assertEqual(st_chat, 200)
        self.assertEqual(ch["chat"]["title"], "Telefondan Sohbet")

        st_root, _ = self._req(lan_base, "/api/agent/roots", token=remote_tok, method="POST", body={"path": str(self.root)})
        self.assertEqual(st_root, 403)
        st_dis_mob, _ = self._req(lan_base, "/api/remote/disable", token=remote_tok, method="POST", body={})
        self.assertEqual(st_dis_mob, 403)
        st_sc_mob, _ = self._req(lan_base, "/api/desktop/shortcut", token=remote_tok, method="POST", body={})
        self.assertEqual(st_sc_mob, 403)

        # 7) Rotate token from desktop -> old phone token immediately rejected (401), new token works
        st_rot, _ = self._req(self.base, "/api/remote/rotate", token=self.token, method="POST", body={})
        self.assertEqual(st_rot, 200)
        new_tok = self.server.backend.remote_token
        self.assertNotEqual(new_tok, remote_tok)
        st_old, _ = self._req(lan_base, "/api/remote/status", token=remote_tok)
        self.assertEqual(st_old, 401)
        st_new, _ = self._req(lan_base, "/api/remote/status", token=new_tok)
        self.assertEqual(st_new, 200)

        # 8) Disable from desktop shuts down LAN listener
        st_off, off_data = self._req(self.base, "/api/remote/disable", token=self.token, method="POST", body={})
        self.assertEqual(st_off, 200)
        self.assertFalse(off_data["enabled"])
        self.assertEqual(self.server.backend.remote_token, "")

    def test_gemini_cli_deprecation_diagnosis_and_edge_compose_prefs(self):
        stderr = (
            "An unexpected critical error occurred: This client is no longer supported for Gemini Code Assist "
            "for individuals. To continue using Gemini, please migrate to the Antigravity suite of products"
        )
        self.assertEqual(_classify_gemini_stderr(stderr), "gemini_cli_deprecated_individual")

        adapter = GeminiCliAdapter(runner=lambda argv, stdin_text, **kw: (1, stderr, False))
        prof = AccountProfile(id="g1", label="Gemini CLI", kind=ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
        argv = adapter.build_argv(["node", "gemini.js"], TurnRequest("g1", "gemini-3.5-flash", "default", "sys", "hi"))
        self.assertIn("--skip-trust", argv)
        p_idx = argv.index("-p")
        self.assertTrue(len(argv[p_idx + 1]) > 0)

        import polyoffice.providers.gemini_cli as gmod
        orig_res = gmod.resolve_cli_command
        try:
            gmod.resolve_cli_command = lambda kind, p="": ["node", "gemini.js"]
            with self.assertRaises(ProviderAuthError) as ctx:
                adapter.run_turn(prof, TurnRequest("g1", "auto", "default", "sys", "hi"))
            self.assertIn("Antigravity", str(ctx.exception))
        finally:
            gmod.resolve_cli_command = orig_res

        # Edge Compose preference suppression
        pdir = self.root / "edge_prof"
        _suppress_edge_compose_prefs(pdir)
        prefs = json.loads((pdir / "Default" / "Preferences").read_text(encoding="utf-8"))
        self.assertFalse(prefs["edge_compose"]["enabled"])
        self.assertFalse(prefs["compose"]["proactive_nudge_enabled"])


if __name__ == "__main__":
    unittest.main()
