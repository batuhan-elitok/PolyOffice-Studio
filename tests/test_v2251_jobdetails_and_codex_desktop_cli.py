"""v2.25.1-dev.1 regression tests:
1. Newest Codex CLI binary selection (preferring Codex Desktop 0.177.4 over older npm 0.173.0,
   or whichever installed binary has the higher semver) + `persistent` reasoning effort support.
2. Frontend `app.js` static safety audit: every `state.<prop>` referenced in `app.js` is
   declared in `const state = { ... }` (prevents `Cannot read properties of undefined` crashes
   like `state.jobDetails[m.job_id]`), and zero broken `loadChat(...)` / `state.clientIsRemote` calls.
"""
from __future__ import annotations

from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch

from polyoffice.budget_guard import AccountProfile, BillingMode, EFFORT_LEVELS, ProviderKind
from polyoffice.model_policy import effective_effort_for_model
from polyoffice.providers.codex_cli import CodexCliAdapter
from polyoffice.providers.process_guard import (
    _CODEX_BEST_CACHE,
    _discover_codex_desktop_binaries,
    _parse_semver_tuple,
    _pick_newest_codex_binary,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCodexDesktopDiscoveryAndEfforts(unittest.TestCase):
    def test_semver_parser_and_newest_binary_picker(self):
        self.assertEqual(_parse_semver_tuple("codex-cli 0.177.4"), (0, 177, 4))
        self.assertEqual(_parse_semver_tuple("codex-cli 0.173.0"), (0, 173, 0))
        self.assertGreater(_parse_semver_tuple("codex-cli 0.177.4"), _parse_semver_tuple("codex-cli 0.173.0"))

        with tempfile.TemporaryDirectory() as td:
            old_exe = Path(td) / "npm" / "codex.exe"
            new_exe = Path(td) / "desktop" / "codex.exe"
            old_exe.parent.mkdir(parents=True)
            new_exe.parent.mkdir(parents=True)
            old_exe.write_bytes(b"old")
            new_exe.write_bytes(b"new")

            _CODEX_BEST_CACHE.clear()
            versions = {
                str(old_exe): "codex-cli 0.173.0",
                str(new_exe): "codex-cli 0.177.4",
            }
            with patch(
                "polyoffice.providers.process_guard.probe_cli_version",
                side_effect=lambda cmd, timeout=5.0: versions.get(cmd[0], ""),
            ):
                picked = _pick_newest_codex_binary([str(old_exe), str(new_exe)])
                self.assertEqual(picked, str(new_exe))

            # If npm later becomes newer than Desktop, npm wins automatically!
            _CODEX_BEST_CACHE.clear()
            versions[str(old_exe)] = "codex-cli 0.180.1"
            with patch(
                "polyoffice.providers.process_guard.probe_cli_version",
                side_effect=lambda cmd, timeout=5.0: versions.get(cmd[0], ""),
            ):
                picked2 = _pick_newest_codex_binary([str(old_exe), str(new_exe)])
                self.assertEqual(picked2, str(old_exe))

    def test_persistent_effort_and_gpt63_astra_catalog(self):
        self.assertIn("persistent", EFFORT_LEVELS)
        self.assertEqual(effective_effort_for_model("gpt-6.3-astra", "persistent"), "persistent")

        fake_meta = lambda exe, **kw: {
            "catalog": {
                "gpt-6.3-astra": ["low", "medium", "high", "xhigh", "max", "ultra", "persistent"],
                "gpt-6.2-sol": ["low", "medium", "high"],
            },
            "limits": {},
        }
        adapter = CodexCliAdapter(metadata_fn=fake_meta)
        prof = AccountProfile(
            id="codex-test",
            kind=ProviderKind.CODEX_CLI,
            label="Codex Test",
            billing_mode=BillingMode.SUBSCRIPTION_CLI,
        )
        with patch("polyoffice.providers.codex_cli.resolve_cli_command", return_value=["codex.exe"]):
            models = adapter.list_models(prof, force=True)
        by_id = {m.id: m for m in models}
        self.assertIn("gpt-6.3-astra", by_id)
        self.assertIn("persistent", by_id["gpt-6.3-astra"].efforts)
        self.assertIn("ultra", by_id["gpt-6.3-astra"].efforts)


class TestAppJsStateSafety(unittest.TestCase):
    def test_all_state_properties_declared_and_no_broken_helpers(self):
        app_js = (REPO_ROOT / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        lines = app_js.splitlines()
        declared: set[str] = set()
        in_state = False
        for ln in lines:
            if "const state = {" in ln:
                in_state = True
                continue
            if in_state:
                if ln.strip() == "};":
                    break
                m = re.match(r"\s*([A-Za-z0-9_]+)\s*:", ln)
                if m:
                    declared.add(m.group(1))
        self.assertIn("jobDetails", declared)
        self.assertIn("policy", declared)

        undeclared: set[str] = set()
        for ln in lines:
            for m in re.finditer(r"\bstate\.([A-Za-z0-9_]+)", ln):
                if m.group(1) not in declared:
                    undeclared.add(m.group(1))
        self.assertEqual(undeclared, set(), f"Undeclared state.* properties found: {sorted(undeclared)}")
        self.assertNotIn("loadChat(", app_js)
        self.assertNotIn("state.clientIsRemote", app_js)


if __name__ == "__main__":
    unittest.main()
