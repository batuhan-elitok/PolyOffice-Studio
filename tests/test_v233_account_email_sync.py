"""Tests for v2.3.3-dev.1 live active account email detection & automatic label sync.

Verifies:
1. `parse_agy_login_status_email` extracts email cleanly from `agy login --status`.
2. `AntigravityCliAdapter.health_check` reports `active_email` in diagnostics.
3. `StudioBackend._sync_account_label_to_active_email` automatically updates stale email
   or generic default labels when the signed-in account changes, disambiguates cleanly
   when two different CLI providers share the same email, and preserves custom non-email nicknames.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter, parse_agy_login_status_email
from polyoffice.web_server import StudioBackend


class TestAccountEmailSyncV233(unittest.TestCase):
    def test_parse_agy_login_status_email(self) -> None:
        self.assertEqual(
            parse_agy_login_status_email("Signed in as batuhanelitok25@gmail.com (Google OAuth).\n"),
            "batuhanelitok25@gmail.com",
        )
        self.assertEqual(parse_agy_login_status_email("Not signed in."), "")

    def test_antigravity_health_check_extracts_active_email(self) -> None:
        def stub_subcmd(cmd, *args):
            if args == ("models",):
                return 0, "gemini-4-neon-high  Gemini 4 Neon High\n"
            if args == ("usage",):
                return 0, "Gemini Models\tWeekly Limit Remaining\t66%\t2026-12-16T17:26:36Z\n"
            if args == ("login", "--status"):
                return 0, "Signed in as batuhanelitok25@gmail.com (Google OAuth).\n"
            return 1, ""

        adapter = AntigravityCliAdapter(subcmd_runner=stub_subcmd)
        prof = AccountProfile(
            id="agy-1",
            label="16avatar2525@gmail.com",
            kind=ProviderKind.ANTIGRAVITY_CLI,
            billing_mode=BillingMode.SUBSCRIPTION_CLI,
            cli_path=__file__,
        )
        # Monkey-patch resolve_cli_command via cli_path? Instead verify adapter directly by patching resolve_cli_command
        from unittest.mock import patch

        with (
            patch("polyoffice.providers.antigravity_cli.resolve_cli_command", return_value=["agy.exe"]),
            patch("polyoffice.providers.antigravity_cli.probe_cli_version", return_value="1.5.28"),
        ):
            st = adapter.health_check(prof)
        self.assertTrue(st.ok)
        self.assertEqual((st.diagnostics or {}).get("active_email"), "batuhanelitok25@gmail.com")

    def test_auto_sync_label_on_switch_disambiguates_and_preserves_custom_nickname(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            b = StudioBackend(Path(td), enabled=False, vault_dir=Path(td) / "vault_test")
            try:
                agy = b.vault.add_account(
                    label="16avatar2525@gmail.com",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                gcli = b.vault.add_account(
                    label="batuhanelitok25@gmail.com",
                    kind=ProviderKind.GEMINI_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                custom = b.vault.add_account(
                    label="Okul Yedek Hesabım",
                    kind=ProviderKind.CODEX_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )

                # 1) Antigravity switched from 16avatar2525@gmail.com -> batuhanelitok25@gmail.com
                # Because Gemini CLI already owns exact "batuhanelitok25@gmail.com", Antigravity cleanly
                # updates to "batuhanelitok25@gmail.com (Antigravity)" without raising a duplicate error!
                synced = b._sync_account_label_to_active_email(agy, "batuhanelitok25@gmail.com")
                self.assertEqual(synced, "batuhanelitok25@gmail.com (Antigravity)")
                self.assertEqual(b.vault.get_account(agy.id).label, "batuhanelitok25@gmail.com (Antigravity)")

                # 2) Same email already present -> stays stable (idempotent)
                agy_reloaded = b.vault.get_account(agy.id)
                self.assertEqual(
                    b._sync_account_label_to_active_email(agy_reloaded, "batuhanelitok25@gmail.com"),
                    "batuhanelitok25@gmail.com (Antigravity)",
                )

                # 3) Gemini CLI already matches its email -> untouched
                self.assertEqual(
                    b._sync_account_label_to_active_email(gcli, "batuhanelitok25@gmail.com"),
                    "batuhanelitok25@gmail.com",
                )

                # 4) Custom non-email nickname is preserved (not overwritten)
                self.assertEqual(
                    b._sync_account_label_to_active_email(custom, "someone@example.com"),
                    "Okul Yedek Hesabım",
                )
            finally:
                b.close()


if __name__ == "__main__":
    unittest.main()
