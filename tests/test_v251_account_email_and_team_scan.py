"""Tests for v2.5.1-dev.1:
1. Instant local `bound_email` detection in `serialize_account` (even before health checks or after custom renaming)
2. Team mode (`⚡ Ekip`) read-only codebase digest from workspace + allowlisted PC folders (credential-screened)
3. 0-Token Preflight Guard preventing Team from wasting cloud tokens when asked to scan an unattached codebase
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import tempfile
import unittest

from polyoffice import __version__
from polyoffice.budget_guard import BillingMode, ProviderKind
from polyoffice.web_server import StudioBackend


REPO_ROOT = Path(__file__).resolve().parent.parent


def _fake_jwt_with_email(email: str) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"none"}').decode("ascii").rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"email": email}).encode("utf-8")).decode("ascii").rstrip("=")
    return f"{hdr}.{body}.sig"


class TestV251AccountEmailAndTeamScan(unittest.TestCase):
    def test_version_v251(self):
        parts = __version__.split("-")[0].split(".")
        self.assertGreaterEqual((int(parts[0]), int(parts[1]), int(parts[2])), (2, 5, 1), msg=__version__)

    def test_01_serialize_account_exposes_bound_email_without_health_check(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            codex_prof = root / "prof_codex"
            (codex_prof / ".codex").mkdir(parents=True)
            (codex_prof / ".codex" / "auth.json").write_text(
                json.dumps({"tokens": {"id_token": _fake_jwt_with_email("work-codex@example.com")}}),
                encoding="utf-8",
            )

            gem_prof = root / "prof_gemini"
            (gem_prof / ".gemini").mkdir(parents=True)
            (gem_prof / ".gemini" / "google_accounts.json").write_text(
                json.dumps({"active": "school-gemini@example.com"}),
                encoding="utf-8",
            )

            cl_prof = root / "prof_claude"
            cl_prof.mkdir(parents=True)
            (cl_prof / ".claude.json").write_text(
                json.dumps({"oauthAccount": {"emailAddress": "pro-claude@example.com"}}),
                encoding="utf-8",
            )

            backend = StudioBackend(root / "data", enabled=False)
            try:
                acc_c = backend.vault.add_account(
                    label="Benim İş Hesabım",
                    kind=ProviderKind.CODEX_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    profile_dir=str(codex_prof),
                )
                acc_g = backend.vault.add_account(
                    label="Okul Gemini",
                    kind=ProviderKind.GEMINI_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    profile_dir=str(gem_prof),
                )
                acc_cl = backend.vault.add_account(
                    label="Claude Hesabı",
                    kind=ProviderKind.CLAUDE_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    profile_dir=str(cl_prof),
                )

                # WITHOUT running check_account_health() (health is None), bound_email is immediately populated!
                sc = backend.serialize_account(acc_c)
                sg = backend.serialize_account(acc_g)
                scl = backend.serialize_account(acc_cl)

                self.assertIsNone(sc["health"])
                self.assertEqual(sc["bound_email"], "work-codex@example.com")
                self.assertEqual(sg["bound_email"], "school-gemini@example.com")
                self.assertEqual(scl["bound_email"], "pro-claude@example.com")
            finally:
                backend.close()

    def test_02_team_preflight_zero_token_guard_and_pc_root_codebase_scan(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            code_dir = root / "PolyOfficeSample"
            (code_dir / "src").mkdir(parents=True)
            (code_dir / "README.md").write_text("# PolyOffice Sample\nDemo project for audit.", encoding="utf-8")
            (code_dir / "src" / "main.py").write_text("def handle_request():\n    return 'OK_MAIN_PY'\n", encoding="utf-8")
            (code_dir / ".env").write_text("SECRET_KEY=DO_NOT_LEAK_TO_TEAM", encoding="utf-8")

            backend = StudioBackend(root / "data", enabled=False)
            try:
                chat = backend.create_chat({"project": "Workspace", "title": "Code Audit Test"})
                goal = "Poly ofis uygulamasını tamamen tara ve bana ne gibi eksiklikler olduğunun kısa bi özetini çıkart"
                draft = backend.plan_local({"project": "Workspace", "goal": goal, "include_files": False})

                # 1) Zero files & zero PC roots -> 0-token preflight blocks start_job cleanly without polluting chat!
                with self.assertRaises(ValueError) as err1:
                    backend.start_job({"project": "Workspace", "chat_id": chat["id"], "draft": draft, "confirmed": True})
                self.assertIn("İzinli PC Klasörü", str(err1.exception))
                self.assertEqual(backend.get_chat(chat["id"], "Workspace")["messages"], [])
                self.assertEqual(backend.job_cancels, {})

                # 2) Register read-only PC folder, but keep include_files=False -> asks user to tick 'Dosyalar' (zero leak!)
                backend.pc_fs.add_root(str(code_dir), label="PolyOfficeSample", read_only=True)
                with self.assertRaises(ValueError) as err2:
                    backend.start_job(
                        {"project": "Workspace", "chat_id": chat["id"], "draft": draft, "include_files": False, "confirmed": True}
                    )
                self.assertIn("Dosyalar", str(err2.exception))

                # 3) Tick include_files=True -> collect_reference_context includes tree + main.py and EXCLUDES .env!
                ref = backend.collect_reference_context("Workspace", True, include_pc_roots=True)
                self.assertIn("PolyOfficeSample", ref)
                self.assertIn("src/main.py", ref)
                self.assertIn("OK_MAIN_PY", ref)
                self.assertNotIn("DO_NOT_LEAK_TO_TEAM", ref)

                draft_with_files = backend.plan_local({"project": "Workspace", "goal": goal, "include_files": True})
                self.assertIn("OK_MAIN_PY", draft_with_files.get("reference") or "")
                started = backend.start_job(
                    {
                        "project": "Workspace",
                        "chat_id": chat["id"],
                        "draft": draft_with_files,
                        "include_files": True,
                        "confirmed": True,
                    }
                )
                job_id = started.get("job_id")
                self.assertTrue(job_id)
                import time as _time

                deadline = _time.monotonic() + 8.0
                while _time.monotonic() < deadline:
                    j = backend.orchestrator.get_job(job_id)
                    if j["state"] in ("completed", "failed", "needs_review", "cancelled") and job_id not in backend.job_cancels:
                        break
                    _time.sleep(0.1)
            finally:
                backend.close()

    def test_03_app_js_displays_bound_email_and_passes_include_files_on_team_start(self):
        js = (
            (REPO_ROOT / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
            + "\n"
            + (REPO_ROOT / "polyoffice" / "web_ui" / "providers_view.js").read_text(encoding="utf-8")
        )
        self.assertIn("a.bound_email", js)
        self.assertIn("📧 ${esc(boundEmail)}", js)
        self.assertIn("include_files: Boolean($('chkIncludeFiles')?.checked)", js)


if __name__ == "__main__":
    unittest.main()
