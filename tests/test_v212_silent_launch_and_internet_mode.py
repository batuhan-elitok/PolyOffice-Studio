"""Tests for v2.1.2-dev.1:
1. Silent Windows launch (`BASLAT.vbs` + `BASLAT.bat` delegation + `silent_windows_popen_kwargs` SW_HIDE + CREATE_NO_WINDOW)
2. Server-enforced 3-level Internet Mode (`default`, `saver`, `limit` / 0-internet) persisted in `ModelPolicy`
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest

from polyoffice.budget_guard import BillingMode, ProviderKind
from polyoffice.model_policy import ModelPolicy
from polyoffice.providers.process_guard import silent_windows_popen_kwargs
from polyoffice.web_server import StudioBackend


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSilentLaunchAndInternetMode(unittest.TestCase):
    def test_silent_launchers_and_subprocess_hide_flags(self):
        vbs = REPO_ROOT / "BASLAT.vbs"
        bat = REPO_ROOT / "BASLAT.bat"
        self.assertTrue(vbs.is_file(), "Missing silent BASLAT.vbs launcher")
        self.assertIn("pythonw", vbs.read_text(encoding="utf-8").lower())
        bat_txt = bat.read_text(encoding="utf-8")
        self.assertIn("PO_PYW_EXE", bat_txt)
        self.assertNotIn("wscript.exe", bat_txt.lower())

        kw = silent_windows_popen_kwargs()
        if os.name == "nt":
            self.assertIn("creationflags", kw)
            self.assertIn("startupinfo", kw)
            self.assertEqual(kw["startupinfo"].wShowWindow, 0)

    def test_model_policy_network_mode_persistence_and_normalization(self):
        p = ModelPolicy.from_dict({"network_mode": "limit"})
        self.assertEqual(p.network_mode, "limit")
        self.assertEqual(p.to_dict()["network_mode"], "limit")
        self.assertEqual(ModelPolicy.from_dict({"network_mode": "bogus"}).network_mode, "default")

    def test_internet_limit_mode_blocks_cloud_and_allows_local_only(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                cloud_acc = backend.vault.add_account(
                    label="Cloud Gemini",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                ollama_acc = backend.vault.add_account(
                    label="Local Ollama",
                    kind=ProviderKind.OLLAMA_LOCAL,
                    billing_mode=BillingMode.LOCAL_ZERO_COST,
                    base_url="http://127.0.0.1:11434",
                )
                lmstudio_acc = backend.vault.add_account(
                    label="LM Studio",
                    kind=ProviderKind.OPENAI_COMPAT,
                    billing_mode=BillingMode.LOCAL_ZERO_COST,
                    base_url="http://127.0.0.1:1234/v1",
                )
                remote_compat = backend.vault.add_account(
                    label="DeepSeek Cloud",
                    kind=ProviderKind.OPENAI_COMPAT,
                    billing_mode=BillingMode.API_BUDGETED,
                    base_url="https://api.deepseek.com/v1",
                    secret="dummy-key",
                )

                # Enable strict 0-internet Offline mode
                backend.policy_store.save({"network_mode": "offline"})

                # Local-only providers PASS
                self.assertEqual(backend._enforce_network_mode(ollama_acc), "offline")
                self.assertEqual(backend._enforce_network_mode(lmstudio_acc), "offline")

                # Cloud CLI & remote API providers are HARD-BLOCKED before any network call
                with self.assertRaises(ValueError) as e1:
                    backend._enforce_network_mode(cloud_acc)
                self.assertIn("0 İnternet", str(e1.exception))

                with self.assertRaises(ValueError) as e2:
                    backend._enforce_network_mode(remote_compat)
                self.assertIn("0 İnternet", str(e2.exception))

                # Health check in offline & limit modes skips cloud probe without erroring
                backend.enabled = True
                h_off = backend.check_account_health(cloud_acc.id, publish=False)
                self.assertFalse(h_off["health"]["ok"])
                self.assertIn("Çevrimdışı", h_off["health"]["detail"])

                # Limit mode allows cloud chat (minimal data, 0 downloads) while skipping background probes
                backend.policy_store.save({"network_mode": "limit"})
                self.assertEqual(backend._enforce_network_mode(cloud_acc), "limit")
                h_lim = backend.check_account_health(cloud_acc.id, publish=False)
                self.assertFalse(h_lim["health"]["ok"])
                self.assertIn("Limit Modu", h_lim["health"]["detail"])

                # UI includes networkModeSelect with all 4 options
                html = (REPO_ROOT / "polyoffice" / "web_ui" / "index.html").read_text(encoding="utf-8")
                self.assertIn('id="networkModeSelect"', html)
                self.assertIn('value="limit"', html)
                self.assertIn('value="offline"', html)
                self.assertIn('value="saver"', html)
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
