"""Offline tests for v1.5.0:
- Unlimited Skill attachment per chat (no 6-skill cap)
- 29 bundled Superpowers & domain SKILL.md modules passing static security lab & categorization
- Multi-account quota auto-failover (Gemini #1 -> Gemini #2) + toggle OFF + zero silent free->paid escalation
- Agent execution depth up to 60 ops & policy auto_failover persistence
"""
import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.request

from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.providers.base import ProviderQuotaError, TurnRequest
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.web_server import StudioServer


class TestV150FailoverSkillsAndDepth(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name) / "studio_data"
        self.server = StudioServer(self.root, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.base = self.server.base_url
        self.tok = self.server.backend.token
        self._json("/api/projects", method="POST", body={"name": "StudioProj", "autonomy": 2})

    def tearDown(self):
        self.server.stop()
        self._td.cleanup()

    def _json(self, path: str, *, method: str = "GET", body: dict | None = None):
        headers = {"X-PolyOffice-Token": self.tok}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Origin"] = self.base
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_29_superpowers_skills_and_unlimited_chat_attachment(self):
        res = self._json("/api/skills/load-samples", method="POST", body={"project": "StudioProj"})
        approved = [s for s in res["skills"] if s["state"] == "approved" and not s["archived"]]
        self.assertGreaterEqual(len(approved), 29)

        by_name = {s["name"]: s["category"] for s in approved}
        self.assertEqual(by_name["superpowers-tdd"], "coding")
        self.assertEqual(by_name["superpowers-systematic-debugging"], "coding")
        self.assertEqual(by_name["unity-csharp-gameplay"], "coding")
        self.assertEqual(by_name["superpowers-brainstorming"], "management")
        self.assertEqual(by_name["superpowers-writing-plans"], "management")
        self.assertEqual(by_name["superpowers-verification-before-completion"], "qa_security")
        self.assertEqual(by_name["security-hardening-audit"], "qa_security")
        self.assertEqual(by_name["deep-comparative-research"], "research")
        self.assertEqual(by_name["friendly-daily-assistant"], "design_ux")

        # Attach 12 skills to a single chat — MUST NOT cap at 6!
        chat = self._json("/api/chats", method="POST", body={"project": "StudioProj", "title": "Many Skills", "mode": "chat"})["chat"]
        twelve = [s["name"] for s in approved[:12]]
        upd = self._json(
            f"/api/chats/{chat['id']}/update",
            method="POST",
            body={"project": "StudioProj", "skills": twelve},
        )
        self.assertEqual(len(upd["chat"]["skills"]), 12)

    def test_multi_account_quota_failover_and_security_boundary(self):
        b = self.server.backend
        g1 = b.vault.add_account(
            "Gemini #1",
            ProviderKind.GEMINI_API,
            billing_mode=BillingMode.FREE_TIER,
            secret="AIzaSyFakeKeyOne1234567890123456789",
            default_model="gemini-2.5-pro",
        )
        g2 = b.vault.add_account(
            "Gemini #2",
            ProviderKind.GEMINI_API,
            billing_mode=BillingMode.FREE_TIER,
            secret="AIzaSyFakeKeyTwo1234567890123456789",
            default_model="gemini-2.5-pro",
        )

        def responder(profile, req):
            if profile.id == g1.id:
                raise ProviderQuotaError("Quota exhausted on Gemini #1", reason="quota")
            return f"Handled cleanly by {profile.label}"

        orig = b.registry._adapters[ProviderKind.GEMINI_API]
        b.registry._adapters[ProviderKind.GEMINI_API] = MockProviderAdapter(responder=responder)
        try:
            consent = ExecutionConsent(
                allowed_accounts=frozenset({g1.id}),
                allow_paid_api=False,
                max_calls=5,
                expires_at=time.time() + 120,
                confirmed_by_user=True,
            )
            req = TurnRequest(account_id=g1.id, model="gemini-2.5-pro", instruction="Hi", prompt="Hello")

            # 1) Policy auto_failover=True (default) -> seamlessly fails over Gemini #1 -> Gemini #2!
            res = b.registry.execute_turn(req, consent, job_id="fo1", step_id="s1")
            self.assertIn("Gemini #2", res.text)
            self.assertEqual(res.diagnostics.get("failover_from"), "Gemini #1")
            self.assertEqual(res.diagnostics.get("failover_to"), "Gemini #2")

            # 2) Toggle auto_failover=False via /api/policy -> raises quota error instead of switching
            pol = self._json("/api/policy", method="POST", body={"auto_failover": False})["policy"]
            self.assertFalse(pol["auto_failover"])
            b.budget.clear_quota_pause(g1.id)
            with self.assertRaises(ProviderQuotaError):
                b.registry.execute_turn(req, consent, job_id="fo2", step_id="s1")

            # 3) Security invariant: FREE_TIER account MUST NEVER silently fail over into PAID API account!
            b.vault.delete_account(g2.id)
            b.vault.add_account(
                "Gemini Paid",
                ProviderKind.GEMINI_API,
                billing_mode=BillingMode.API_BUDGETED,
                max_daily_usd=5.0,
                secret="AIzaSyFakeKeyPaid123456789012345678",
                default_model="gemini-2.5-pro",
            )
            self._json("/api/policy", method="POST", body={"auto_failover": True})
            b.budget.clear_quota_pause(g1.id)
            with self.assertRaises(ProviderQuotaError):
                b.registry.execute_turn(req, consent, job_id="fo3", step_id="s1")
        finally:
            b.registry._adapters[ProviderKind.GEMINI_API] = orig

    def test_agent_depth_ceiling_60(self):
        chat = self._json("/api/chats", method="POST", body={"project": "StudioProj", "title": "Deep Agent", "mode": "agent"})["chat"]
        res = self._json(
            f"/api/chats/{chat['id']}/agent",
            method="POST",
            body={
                "project": "StudioProj",
                "content": "Quick test at depth 60",
                "account_id": "mock-local",
                "model": "mock-coder",
                "max_steps": 60,
                "confirmed": True,
            },
        )
        self.assertTrue(res["run_id"])

    def test_oauth_multi_account_profile_isolation(self):
        from polyoffice.providers.process_guard import profile_env_for_account
        import polyoffice.web_server as ws_mod

        pdir = Path(self._td.name) / "p1"
        acc_c = AccountProfile(id="c1", label="GPT #2", kind=ProviderKind.CODEX_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, profile_dir=str(pdir))
        acc_g = AccountProfile(id="g1", label="Gemini #2", kind=ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, profile_dir=str(pdir))
        acc_cl = AccountProfile(id="cl1", label="Claude #2", kind=ProviderKind.CLAUDE_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, profile_dir=str(pdir))

        self.assertEqual(profile_env_for_account(acc_c), {"CODEX_HOME": str(pdir.resolve())})
        self.assertEqual(profile_env_for_account(acc_g), {"GEMINI_CLI_HOME": str(pdir.resolve())})
        self.assertEqual(profile_env_for_account(acc_cl), {"CLAUDE_CONFIG_DIR": str(pdir.resolve())})

        orig_login_cmd = ws_mod.cli_login_command
        try:
            # 1) When CLI is present -> creates zero-API-key isolated account with profile_dir
            ws_mod.cli_login_command = lambda kind, override_path="": ["codex", "login"]
            res = self._json(
                "/api/providers/oauth-connect",
                method="POST",
                body={"kind": "codex_cli", "label": "GPT Hesap #2", "isolated": True},
            )
            self.assertTrue(res["installed"])
            acc = res["account"]
            self.assertEqual(acc["label"], "GPT Hesap #2")
            self.assertEqual(acc["billing_mode"], "subscription_cli")
            self.assertFalse(acc["has_secret"])
            self.assertTrue(Path(acc["profile_dir"]).is_dir())

            # 2) When CLI is missing -> cleanly reports can_auto_install=True
            ws_mod.cli_login_command = lambda kind, override_path="": None
            res_miss = self._json(
                "/api/providers/oauth-connect",
                method="POST",
                body={"kind": "gemini_cli", "label": "Gemini #2", "isolated": True},
            )
            self.assertFalse(res_miss["installed"])
            self.assertTrue(res_miss["can_auto_install"])

            # 3) Rename account via /update endpoint
            renamed = self._json(
                f"/api/providers/accounts/{acc['id']}/update",
                method="POST",
                body={"label": "İş GPT Aboneliğim"},
            )
            self.assertEqual(renamed["account"]["label"], "İş GPT Aboneliğim")
            self.assertTrue(any(a["label"] == "İş GPT Aboneliğim" for a in renamed["accounts"]))

            # 4) Deleting isolated account cleans up its cli_profiles/<slug> directory
            p_created = Path(acc["profile_dir"])
            self.assertTrue(p_created.is_dir())
            self._json(f"/api/providers/accounts/{acc['id']}", method="DELETE")
            self.assertFalse(p_created.exists())
        finally:
            ws_mod.cli_login_command = orig_login_cmd

    def test_model_family_aware_failover_and_isolated_oauth_health(self):
        import time as _time
        from polyoffice.budget_guard import ExecutionConsent
        from polyoffice.providers.gemini_cli import GeminiCliAdapter
        import polyoffice.providers.gemini_cli as gem_mod
        from polyoffice.providers.registry import ProviderRegistry
        from polyoffice.vault_v2 import ProviderVault

        vault = ProviderVault(Path(self._td.name) / "v_fam")
        agy = vault.add_account("Antigravity Ana", ProviderKind.ANTIGRAVITY_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
        gem2 = vault.add_account("Okul Gemini", ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-2.5-pro")
        cl2 = vault.add_account("Yedek Claude", ProviderKind.CLAUDE_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="sonnet")

        reg = ProviderRegistry(vault=vault)
        consent = ExecutionConsent(
            allowed_accounts=frozenset({agy.id}),
            allow_paid_api=False,
            max_calls=5,
            expires_at=_time.time() + 300,
        )

        # Antigravity running a Claude model MUST fail over to Claude CLI, NOT Gemini CLI!
        cands_claude = reg._find_failover_candidates(agy, consent, {agy.id}, model="claude-opus-5-5-high")
        self.assertEqual([c.id for c in cands_claude], [cl2.id])

        # Antigravity running a Gemini model fails over to Gemini CLI with safe model mapping!
        cands_gem = reg._find_failover_candidates(agy, consent, {agy.id}, model="gemini-4-neon-xhigh")
        self.assertEqual([c.id for c in cands_gem], [gem2.id])
        self.assertEqual(reg._resolve_failover_model(agy, gem2, "gemini-4-neon-xhigh"), "gemini-2.5-pro")

        # Isolated Gemini CLI health_check accurately detects OAuth creds file
        iso_dir = Path(self._td.name) / "iso_gem"
        iso_dir.mkdir(parents=True, exist_ok=True)
        prof = AccountProfile(id="g_iso", label="Gemini #2", kind=ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, profile_dir=str(iso_dir))
        orig_res = gem_mod.resolve_cli_command
        orig_ver = gem_mod.probe_cli_version
        try:
            gem_mod.resolve_cli_command = lambda kind, p="": ["gemini"]
            gem_mod.probe_cli_version = lambda cmd: "0.3.0"
            h_before = GeminiCliAdapter().health_check(prof)
            self.assertTrue(h_before.ok)
            self.assertFalse(h_before.authenticated)

            (iso_dir / ".gemini").mkdir(exist_ok=True)
            (iso_dir / ".gemini" / "oauth_creds.json").write_text('{"access_token":"ok"}', encoding="utf-8")
            h_after = GeminiCliAdapter().health_check(prof)
            self.assertTrue(h_after.ok)
            self.assertTrue(h_after.authenticated)
        finally:
            gem_mod.resolve_cli_command = orig_res
            gem_mod.probe_cli_version = orig_ver


if __name__ == "__main__":
    unittest.main()
