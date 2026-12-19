"""Regression suite for v2.22.0-dev.1:
1. WSH-free consoleless Windows launcher (`_find_python.bat`, `BASLAT.bat`, `MASAUSTU_KISAYOL_OLUSTUR.bat`,
   `StudioBackend.create_desktop_shortcut()` targeting `pythonw.exe` directly — never `wscript.exe`).
2. Dynamic live model catalog lifecycle:
   - Auto-adds newly released models (e.g. `gpt-6.3-astra`) and atomically prunes retired models (`gpt-5.4`).
   - Persists live catalogs in `live_model_cache.json` across restarts without regressing to stale defaults.
   - Auto-heals retired Vault `default_model` values to the top live model.
   - Protects live caches from being overwritten by offline fallback catalogs.
   - Prunes deleted accounts from `live_model_cache.json`.
3. Future-proof generation scoring (`dynamic_model_score` / `score_candidate`) so newer models win automatically.
4. Live `gemini --list-models` parser & `GeminiCliAdapter` dynamic discovery, future-proof `agy` slugs,
   and `'ultra'` reasoning effort validation + `ModelPolicy` handling.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from polyoffice import __version__
from polyoffice.auto_planner import ModelCandidate, dynamic_model_score, score_candidate
from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.model_policy import ModelPolicy
from polyoffice.providers.antigravity_cli import parse_agy_models_output, resolve_agy_model_flag
from polyoffice.providers.base import HealthStatus, ModelSpec, TurnRequest, validate_turn_request
from polyoffice.providers.gemini_cli import GeminiCliAdapter, parse_gemini_models_output
from polyoffice.providers.process_guard import silent_windows_popen_kwargs
from polyoffice.web_server import StudioBackend

REPO_ROOT = Path(__file__).resolve().parent.parent


class _MutableLiveCodexAdapter:
    """Deterministic fake live adapter whose server-side model list evolves over time."""

    kind = ProviderKind.CODEX_CLI

    def __init__(self, initial_models: list[tuple[str, tuple[str, ...]]]):
        self.live_models = list(initial_models)
        self.live_source = "codex_app_server"
        self.online = True
        self.invalidate_calls = 0

    def invalidate_cache(self, profile=None):
        self.invalidate_calls += 1

    def health_check(self, profile: AccountProfile, secret: str | None = None) -> HealthStatus:
        if not self.online:
            return HealthStatus(True, self.kind, "Offline fallback", authenticated=False, models_count=0)
        return HealthStatus(
            True,
            self.kind,
            f"Codex CLI hazır · {len(self.live_models)} canlı model",
            version="0.177.4",
            authenticated=True,
            models_count=len(self.live_models),
        )

    def list_models(self, profile: AccountProfile, secret: str | None = None, *, force: bool = False) -> list[ModelSpec]:
        if not self.online:
            return [
                ModelSpec(
                    id="gpt-5.4",
                    provider=self.kind,
                    display_name="gpt-5.4 (Offline Fallback)",
                    efforts=("high", "medium"),
                    source="fallback_catalog",
                )
            ]
        return [
            ModelSpec(
                id=mid,
                provider=self.kind,
                display_name=f"{mid} (Codex CLI)",
                efforts=effs,
                supports_streaming=True,
                supports_thinking=True,
                source=self.live_source,
            )
            for mid, effs in self.live_models
        ]


class TestDynamicModelsAndWshFreeLauncherV2220(unittest.TestCase):
    def test_version_at_least_2_22_0(self) -> None:
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 22, 0), msg=__version__)

    def test_wsh_free_launchers_never_require_wscript(self) -> None:
        find_py = (REPO_ROOT / "_find_python.bat").read_text(encoding="utf-8")
        bat = (REPO_ROOT / "BASLAT.bat").read_text(encoding="utf-8")
        sc_bat = (REPO_ROOT / "MASAUSTU_KISAYOL_OLUSTUR.bat").read_text(encoding="utf-8")

        self.assertIn("PO_PYW_EXE", find_py)
        self.assertIn("pythonw.exe", find_py)

        self.assertIn("PO_PYW_EXE", bat)
        self.assertIn("--console", bat)
        self.assertNotIn("wscript.exe", bat.lower())
        self.assertNotIn("baslat.vbs", bat.lower())

        self.assertIn("PO_PYW_EXE", sc_bat)
        self.assertIn("-B -m polyoffice.web_server", sc_bat)
        self.assertNotIn("TargetPath = 'wscript.exe'", sc_bat)
        self.assertNotIn("cmd.exe /c", sc_bat.lower())

    @unittest.skipUnless(os.name == "nt", "Windows _find_python.bat & shortcut test")
    def test_windows_find_python_resolves_real_pythonw_and_shortcut_is_wsh_free(self) -> None:
        out = subprocess.run(
            [
                "cmd.exe",
                "/v:on",
                "/c",
                "call _find_python.bat && echo PYW=!PO_PYW_EXE!",
            ],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            **silent_windows_popen_kwargs(),
        )
        self.assertEqual(out.returncode, 0, (out.stderr or "") + (out.stdout or ""))
        pyw_line = [ln for ln in out.stdout.splitlines() if ln.startswith("PYW=")]
        self.assertTrue(pyw_line, out.stdout)
        pyw_path = pyw_line[-1].split("=", 1)[1].strip()
        self.assertTrue(pyw_path.lower().endswith(("pythonw.exe", "pyw.exe")), pyw_path)
        self.assertTrue(Path(pyw_path).is_file(), pyw_path)

        with tempfile.TemporaryDirectory(prefix="po wsh free ") as td:
            root = Path(td)
            desk = root / "Desktop Space"
            desk.mkdir()
            backend = StudioBackend(root / "data", enabled=False)
            try:
                res = backend.create_desktop_shortcut(desktop_dir=desk, repo_dir=REPO_ROOT)
                self.assertTrue(res["created"])
                self.assertTrue(res["wsh_free"])
                self.assertTrue(res["launcher"].lower().endswith(("pythonw.exe", "pyw.exe")), res)
                self.assertIn("-B -m polyoffice.web_server", res["arguments"])
                self.assertTrue((desk / "PolyOffice Studio.lnk").is_file())
            finally:
                backend.close()

    def test_live_model_sync_adds_new_prunes_retired_heals_default_and_persists(self) -> None:
        with tempfile.TemporaryDirectory(prefix="po-live-models-") as td:
            data_dir = Path(td) / "data"
            iso_vault = data_dir / "vault_isolated"
            adapter = _MutableLiveCodexAdapter(
                [
                    ("gpt-5.4", ("high", "medium", "low")),
                    ("gpt-6.2-sol", ("high", "medium", "low", "xhigh")),
                ]
            )
            backend = StudioBackend(data_dir, enabled=True, vault_dir=iso_vault)
            try:
                backend.registry._adapters[ProviderKind.CODEX_CLI] = adapter
                acc = backend.vault.add_account(
                    label="Codex Main",
                    kind=ProviderKind.CODEX_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    default_model="gpt-5.4",
                )

                # Initial live sync picks up gpt-5.4 + gpt-6.2-sol
                r1 = backend.check_account_health(acc.id, publish=False)
                self.assertTrue(r1["health"]["ok"])
                pool1 = [c["model"] for c in backend.serialize_model_pool() if c["account_id"] == acc.id]
                self.assertEqual(pool1, ["gpt-6.2-sol", "gpt-5.4"])
                self.assertTrue((data_dir / "live_model_cache.json").is_file())

                # Provider releases gpt-6.3-astra (with ultra effort) and retires gpt-5.4!
                adapter.live_models = [
                    ("gpt-6.2-sol", ("high", "medium", "xhigh", "low")),
                    ("gpt-6.3-astra", ("high", "medium", "xhigh", "low", "max", "ultra")),
                ]
                r2 = backend.check_account_health(acc.id, publish=False, force_models=True)
                self.assertGreaterEqual(adapter.invalidate_calls, 1)
                self.assertEqual(r2["catalog_diff"]["added"], ["gpt-6.3-astra"])
                self.assertEqual(r2["catalog_diff"]["removed"], ["gpt-5.4"])
                self.assertEqual(r2["healed_default_model"], "gpt-6.3-astra")

                # Retired gpt-5.4 is GONE and brand-new gpt-6.3-astra ranks #1 at the top!
                pool2 = [c["model"] for c in backend.serialize_model_pool() if c["account_id"] == acc.id]
                self.assertEqual(pool2, ["gpt-6.3-astra", "gpt-6.2-sol"])
                self.assertNotIn("gpt-5.4", pool2)

                # Vault default_model was automatically healed from retired gpt-5.4 -> gpt-6.3-astra
                refreshed_acc = backend.vault.get_account(acc.id)
                self.assertEqual(refreshed_acc.default_model, "gpt-6.3-astra")

                # Offline fallback MUST NOT clobber the already-synced live catalog!
                adapter.online = False
                backend.check_account_health(acc.id, publish=False)
                pool_offline = [c["model"] for c in backend.serialize_model_pool() if c["account_id"] == acc.id]
                self.assertEqual(pool_offline, ["gpt-6.3-astra", "gpt-6.2-sol"])
            finally:
                backend.close()

            # Restarting StudioBackend IMMEDIATELY loads persisted live_model_cache.json (zero stale regression!)
            backend2 = StudioBackend(data_dir, enabled=True, vault_dir=iso_vault)
            try:
                pool_restarted = [c["model"] for c in backend2.serialize_model_pool() if c["account_id"] == acc.id]
                self.assertEqual(pool_restarted, ["gpt-6.3-astra", "gpt-6.2-sol"])
                self.assertNotIn("gpt-5.4", pool_restarted)
                acc_ser = next(a for a in backend2.all_accounts() if a.id == acc.id)
                ser = backend2.serialize_account(acc_ser)
                self.assertTrue(ser["models_live"])
                self.assertGreater(ser["models_synced_at"], 0)
            finally:
                backend2.close()

    def test_dynamic_model_scoring_ranks_future_releases_automatically(self) -> None:
        self.assertGreater(dynamic_model_score("gpt-6.3-astra", "Manager"), dynamic_model_score("gpt-6.2-astra", "Manager"))
        self.assertGreater(dynamic_model_score("gpt-7.0-sol", "Developer"), dynamic_model_score("gpt-6.3-astra", "Developer"))
        self.assertGreater(dynamic_model_score("gemini-5-neon-high", "Manager"), dynamic_model_score("gemini-4-neon-high", "Manager"))
        self.assertGreater(dynamic_model_score("claude-opus-6-0-high", "Critic"), dynamic_model_score("claude-opus-5-5-high", "Critic"))
        self.assertGreater(dynamic_model_score("gpt-6.3-astra", "Manager"), dynamic_model_score("gpt-6.3-luna", "Manager"))

        c_old = ModelCandidate("a1", "Codex", ProviderKind.CODEX_CLI, "openai", BillingMode.SUBSCRIPTION_CLI, "gpt-6.2-sol", "high", "GPT-6.2 Sol")
        c_new = ModelCandidate("a1", "Codex", ProviderKind.CODEX_CLI, "openai", BillingMode.SUBSCRIPTION_CLI, "gpt-6.3-astra", "high", "GPT-6.3 Astra")
        self.assertGreater(score_candidate(c_new, "Manager"), score_candidate(c_old, "Manager"))

    def test_gemini_cli_live_model_parser_and_adapter_sync(self) -> None:
        sample_out = """Available Gemini Models:

auto (Auto)
  Description:   Let Gemini CLI decide the best model for the task: gemini-2.5-pro, gemini-3.5-flash
  Context limit: 1.048.576 input tokens / 65.536 output tokens

gemini-4.5-pro (Gemini 4.5 Pro)
  Context limit: 2,097,152 input tokens / 65,536 output tokens

gemini-3.5-flash (gemini-3.5-flash)
  Context limit: 1.048.576 input tokens / 65.536 output tokens

gemini-3.1-flash-lite (gemini-3.1-flash-lite)
  Context limit: 1.048.576 input tokens / 65.536 output tokens
"""
        specs = parse_gemini_models_output(sample_out)
        ids = [s.id for s in specs]
        self.assertEqual(ids, ["auto", "gemini-4.5-pro", "gemini-3.5-flash", "gemini-3.1-flash-lite"])
        self.assertEqual(specs[1].context_window, 2_097_152)
        self.assertTrue(specs[1].supports_thinking)
        self.assertFalse(specs[3].supports_thinking)
        self.assertTrue(all(s.source == "gemini_cli_live" for s in specs))

        # Adapter caches and refreshes when forced
        calls = {"n": 0, "out": sample_out}

        def fake_subcmd(cmd, *args, **kwargs):
            calls["n"] += 1
            return 0, calls["out"]

        adapter = GeminiCliAdapter(subcmd_runner=fake_subcmd)
        prof = AccountProfile(
            id="g1",
            label="Gemini CLI",
            kind=ProviderKind.GEMINI_CLI,
            billing_mode=BillingMode.SUBSCRIPTION_CLI,
            cli_path=str(Path(__file__).resolve()),  # any existing file won't pass resolve_cli_command, patch below
        )
        from unittest.mock import patch

        with patch("polyoffice.providers.gemini_cli.resolve_cli_command", return_value=["gemini"]):
            m1 = adapter.list_models(prof)
            self.assertEqual([m.id for m in m1], ["auto", "gemini-4.5-pro", "gemini-3.5-flash", "gemini-3.1-flash-lite"])
            # Cached call doesn't re-spawn CLI
            m2 = adapter.list_models(prof)
            self.assertEqual(calls["n"], 1)
            self.assertEqual(len(m2), 4)
            # Forced refresh picks up brand-new model and drops retired one!
            calls["out"] = "Available Gemini Models:\n\ngemini-5-pro (Gemini 5 Pro)\n  Context limit: 2.097.152 input tokens\n"
            m3 = adapter.list_models(prof, force=True)
            self.assertEqual(calls["n"], 2)
            self.assertEqual([m.id for m in m3], ["gemini-5-pro"])

    def test_future_agy_slugs_and_ultra_effort_policy_validation(self) -> None:
        self.assertEqual(resolve_agy_model_flag("gemini-5-neon-medium", "xhigh"), "gemini-5-neon-xhigh")
        self.assertEqual(resolve_agy_model_flag("claude-opus-6-0-medium", "xhigh"), "claude-opus-6-0-high")

        agy_txt = "gemini-5-neon-ultra\tGemini 5 Neon Ultra\ngemini-5-neon-high\tGemini 5 Neon High\nclaude-opus-6-0-high\tClaude Opus 6.0 High\n"
        agy_specs = parse_agy_models_output(agy_txt)
        self.assertEqual([s.id for s in agy_specs], ["gemini-5-neon-ultra", "gemini-5-neon-high", "claude-opus-6-0-high"])
        self.assertIn("ultra", agy_specs[0].efforts)

        req = TurnRequest(account_id="c1", model="gpt-6.3-astra", effort="ultra", instruction="sys", prompt="hi")
        validate_turn_request(req)

        default_pol = ModelPolicy()
        self.assertTrue(default_pol.allows(family="openai", model_id="gpt-6.3-astra", effort="ultra"))
        capped_pol = ModelPolicy(max_effort="high")
        self.assertFalse(capped_pol.allows(family="openai", model_id="gpt-6.3-astra", effort="ultra"))
        self.assertEqual(capped_pol.clamp_effort("ultra", family="openai", model_id="gpt-6.3-astra"), "high")

    @unittest.skipUnless(shutil.which("node"), "Node.js not available")
    def test_frontend_pretty_model_name_formats_future_slugs(self) -> None:
        app_js = (REPO_ROOT / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        # Quick syntax check + verify future-proof patterns are present
        proc = subprocess.run(
            ["node", "--check", str(REPO_ROOT / "polyoffice" / "web_ui" / "app.js")],
            capture_output=True,
            text=True,
            timeout=15,
            **silent_windows_popen_kwargs(),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("formatCatalogDiffText", app_js)
        prov_js = (REPO_ROOT / "polyoffice" / "web_ui" / "providers_view.js").read_text(encoding="utf-8")
        self.assertIn("acc-cli-upd-btn", app_js + "\n" + prov_js)
        self.assertIn("ultra: 'Ultra'", app_js)


if __name__ == "__main__":
    unittest.main()
