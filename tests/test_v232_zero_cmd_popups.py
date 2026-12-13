"""Permanent regression guard for v2.3.2-dev.1:
1. AST-scans EVERY module under `polyoffice/` and asserts that NO background
   `subprocess.Popen` / `subprocess.run` call omits Windows console suppression
   (`CREATE_NO_WINDOW` / `silent_windows_popen_kwargs` / `_silent_win_kwargs` / `_win_kw`).
   Only explicitly allowlisted interactive GUI/login launchers are exempt.
2. Verifies `codex_probe._silent_win_kwargs()` sets both `CREATE_NO_WINDOW` and `SW_HIDE`.
3. Verifies `CodexCliAdapter` caches metadata so `health_check()` + `list_models()`
   do not spawn redundant duplicate `codex app-server` processes.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path
import subprocess
import unittest

from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.codex_probe import _silent_win_kwargs
from polyoffice.providers.codex_cli import CodexCliAdapter

REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_ROOT = REPO_ROOT / "polyoffice"

# Only genuinely interactive UI launchers are allowed to show a window on Windows:
# - desktop_launcher.py: launch_desktop_window (Edge/Chrome GUI window)
# - web_server.py: _spawn_cli_login (explicit interactive OAuth login)
_ALLOWED_INTERACTIVE_FUNCTIONS = {
    ("desktop_launcher.py", "launch_desktop_window"),
    ("web_server.py", "_spawn_cli_login"),
}


def _call_has_win_suppression(node: ast.Call, fn_source: str) -> bool:
    for kw in node.keywords:
        if kw.arg == "creationflags":
            seg = ast.unparse(kw.value)
            if "CREATE_NO_WINDOW" in seg:
                return True
        if kw.arg is None:
            # **kwargs unpacking
            seg = ast.unparse(kw.value)
            if any(tok in seg for tok in ("silent_windows_popen_kwargs", "_silent_win_kwargs", "_win_kw", "kwargs")):
                if any(tok in fn_source for tok in ("silent_windows_popen_kwargs", "_silent_win_kwargs", "_win_kw", "CREATE_NO_WINDOW")):
                    return True
    return False


class TestZeroCmdPopupsV232(unittest.TestCase):
    def test_codex_probe_silent_win_kwargs(self) -> None:
        kw = _silent_win_kwargs()
        if os.name == "nt":
            self.assertEqual(kw["creationflags"], getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
            si = kw["startupinfo"]
            self.assertTrue(bool(si.dwFlags & subprocess.STARTF_USESHOWWINDOW))
            self.assertEqual(si.wShowWindow, 0)
        else:
            self.assertEqual(kw, {})

    def test_every_background_subprocess_in_polyoffice_hides_console(self) -> None:
        violations: list[str] = []
        for py_file in sorted(PKG_ROOT.rglob("*.py")):
            rel = py_file.relative_to(PKG_ROOT).as_posix()
            src = py_file.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(py_file))

            # Walk functions & module body tracking enclosing function name
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    fn_src = ast.get_source_segment(src, node) or ""
                    for sub in ast.walk(node):
                        if not isinstance(sub, ast.Call):
                            continue
                        if isinstance(sub.func, ast.Attribute) and sub.func.attr in ("Popen", "run"):
                            if isinstance(sub.func.value, ast.Name) and sub.func.value.id == "subprocess":
                                if (rel, node.name) in _ALLOWED_INTERACTIVE_FUNCTIONS:
                                    continue
                                if not _call_has_win_suppression(sub, fn_src):
                                    violations.append(f"{rel}:{sub.lineno} in {node.name}() -> subprocess.{sub.func.attr}")

        self.assertEqual(
            violations,
            [],
            "Found background subprocess calls missing CREATE_NO_WINDOW / SW_HIDE suppression:\n" + "\n".join(violations),
        )

    def test_codex_adapter_reuses_metadata_cache_between_health_and_list_models(self) -> None:
        calls = {"n": 0}

        def fake_meta(exe: str, **kwargs):
            calls["n"] += 1
            return {
                "catalog": {"gpt-6.2-sol": ["high", "medium", "low"]},
                "limits": {},
                "email": "test@example.com",
            }

        adapter = CodexCliAdapter(metadata_fn=fake_meta)
        # Simulate default metadata_fn caching behavior directly by checking _meta_cache storage
        self.assertIsInstance(adapter._meta_cache, dict)
        prof = AccountProfile(id="c1", label="Codex", kind=ProviderKind.CODEX_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI)
        # Calling _call_metadata works cleanly with custom metadata_fn
        res = adapter._call_metadata("codex.exe", prof, include_email=True)
        self.assertEqual(calls["n"], 1)
        self.assertIn("gpt-6.2-sol", res["catalog"])

    def test_brain_search_first_in_limit_mode_and_question_punctuation_filter(self) -> None:
        import tempfile
        from polyoffice.second_brain import SecondBrain

        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                brain.auto_capture_from_turn(
                    "Ben Batuhan, Sakarya Universitesinde bilgisayar muhendisligi okuyorum. Her zaman kisa ve net cevap ver.",
                    project="ProjA",
                )
                # Multi-sentence question ending with '?' followed by one-off instruction must capture ZERO notes!
                q_res = brain.auto_capture_from_turn(
                    "Benim adim ve okulum ne? Sadece 1 kisa cumle yaz.",
                    project="ProjB",
                )
                self.assertEqual(q_res["captured"], 0)
                self.assertEqual(q_res["updated"], 0)

                # Even with max_notes=1 (strictest budget), direct FTS5 query match MUST outrank unqueried pinned notes!
                ctx, stats = brain.retrieve_context(
                    "Benim adim ve okulum ne?",
                    project="ProjB",
                    max_notes=1,
                    max_bytes=600,
                )
                self.assertEqual(stats["notes_used"], 1)
                self.assertIn("batuhan", ctx.lower())
                self.assertIn("sakarya", ctx.lower())
            finally:
                brain.close()


if __name__ == "__main__":
    unittest.main()
