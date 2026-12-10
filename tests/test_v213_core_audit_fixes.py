"""Regression tests for v2.1.3 core pillar audit fixes.

Locks in fixes for:
1. Second Brain Turkish vowel-drop bypass ('2. beyni kullanma kendi ozgun cevabini ver').
2. Second Brain mid-sentence question noise ('bu projede ne yaptik su ana kadar').
3. Second Brain Global Personal Profile pinning + cross-project recall ('benim adim ve okulum ne?').
4. Zero-Internet mode (network_mode='limit') filtering cloud accounts out of Team Planner (plan_local).
5. Complexity assessment + Turkish->English bundled skill routing (Unity game dev vs research, UX vs security).
6. Portable ZIP build script bundling samples/skills + fresh install auto-seeding of 29 bundled skills.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from polyoffice.auto_planner import assess_task_complexity
from polyoffice.budget_guard import BillingMode, ProviderKind
from polyoffice.second_brain import SecondBrain, should_bypass_brain
from polyoffice.web_server import StudioBackend


class CoreAuditV213Tests(unittest.TestCase):
    def test_brain_turkish_vowel_drop_bypass_and_question_noise(self) -> None:
        self.assertTrue(should_bypass_brain("2. beyni kullanma kendi ozgun cevabini ver"))
        self.assertTrue(should_bypass_brain("İkinci beyni kapat, kendi özgün yanıtını yaz"))

        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                r1 = brain.auto_capture_from_turn(
                    "2. beyni kullanma kendi ozgun cevabini ver",
                    "Tamam, kendi özgün yanıtımı veriyorum.",
                    project="TestProj",
                    chat_id="c1",
                    model="mock-coder",
                )
                self.assertEqual(r1["captured"], 0)
                self.assertEqual(r1["updated"], 0)

                r2 = brain.auto_capture_from_turn(
                    "bu projede ne yaptik su ana kadar",
                    "Şimdiye kadar veritabanı kuruldu.",
                    project="TestProj",
                    chat_id="c1",
                    model="mock-coder",
                )
                self.assertEqual(r2["captured"], 0)
                self.assertEqual(r2["updated"], 0)
            finally:
                brain.close()

    def test_brain_global_profile_pinned_and_cross_project_recalled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                r1 = brain.auto_capture_from_turn(
                    "ben batuhan sakarya universitesinde bilgisayar muhendisligi okuyorum",
                    "Memnun oldum Batuhan.",
                    project="SUBÜ ASIC",
                    chat_id="c1",
                    model="mock-coder",
                )
                self.assertEqual(r1["captured"], 1)
                self.assertEqual(r1["notes"][0]["slug"], "kisisel-profil")

                r2 = brain.auto_capture_from_turn(
                    "ben 2209B projesine basvurdum ve rapor gonderdim",
                    "Başarılar dilerim.",
                    project="SUBÜ ASIC",
                    chat_id="c1",
                    model="mock-coder",
                )
                self.assertEqual(r2["updated"], 1)
                self.assertEqual(r2["notes"][0]["slug"], "kisisel-profil")

                # Retrieve from a completely different project
                ctx_text, used_notes = brain.retrieve_context(
                    "benim adim ve okulum ne?",
                    project="TotallyDifferentProject",
                    max_notes=4,
                    max_bytes=2400,
                )
                self.assertGreaterEqual(len(used_notes), 1)
                txt = ctx_text.lower()
                self.assertIn("batuhan", txt)
                self.assertIn("sakarya", txt)
                self.assertIn("2209b", txt)
            finally:
                brain.close()

    def test_complexity_and_turkish_skill_routing(self) -> None:
        # Implementation prompt with Unity must NOT be misclassified as QA/Research-only
        cx_dev = assess_task_complexity("Unity 6 ile 2D platformer hareket ve hasar sistemi yaz")
        self.assertFalse(cx_dev.get("is_qa_research"))

        # Pure research prompt must remain QA/Research-only
        cx_res = assess_task_complexity("Unity oyun gelistirme icin hangi skill setlerini kullanmaliyim bul")
        self.assertTrue(cx_res.get("is_qa_research"))

        with tempfile.TemporaryDirectory() as td:
            b = StudioBackend(Path(td), enabled=False)
            try:
                res = b.load_sample_skills("TestProj")
                self.assertGreaterEqual(res["approved_count"], 29)

                p_unity = b.plan_local({
                    "project": "TestProj",
                    "goal": "Unity 6 ile 2D platformer hareket ve hasar sistemi yaz",
                })
                roles_unity = [m["role"] for m in p_unity["members"]]
                self.assertIn("Developer", roles_unity)
                self.assertIn("QA", roles_unity)
                dev_skills = next(m["skills"] for m in p_unity["members"] if m["role"] == "Developer")
                self.assertIn("unity-csharp-gameplay", dev_skills)

                p_ux = b.plan_local({
                    "project": "TestProj",
                    "goal": "Karanlik tema mobil arayuz tasarla ve UX denetimi yap",
                })
                ux_skills = next(m["skills"] for m in p_ux["members"] if m["role"] == "UX")
                self.assertIn("ui-polish-designer", ux_skills)
                self.assertNotIn("security-hardening-audit", ux_skills)

                p_sec = b.plan_local({
                    "project": "TestProj",
                    "goal": "Sistemi guvenlik acisindan denetle ve buglari bul",
                })
                sec_skills = [s for m in p_sec["members"] for s in m.get("skills", [])]
                self.assertIn("security-hardening-audit", sec_skills)
                self.assertIn("qa-bug-hunter", sec_skills)
            finally:
                b.close()

    def test_plan_local_enforces_zero_internet_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            b = StudioBackend(Path(td), enabled=False)
            try:
                cloud_acc = b.vault.add_account(
                    label="Cloud Gemini",
                    kind=ProviderKind.GEMINI_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                b.policy_store.save({"network_mode": "offline"})

                plan = b.plan_local({
                    "project": "TestProj",
                    "goal": "Python ile SQLite gorev yoneticisi yap",
                })
                self.assertEqual(plan["manager"]["account_id"], "mock-local")
                for m in plan["members"]:
                    self.assertNotEqual(m["account_id"], cloud_acc.id)
            finally:
                b.close()

    def test_portable_zip_script_bundles_samples_dir(self) -> None:
        script_path = Path(__file__).resolve().parent.parent / "scripts" / "build_portable_zip.ps1"
        content = script_path.read_text(encoding="utf-8")
        self.assertIn("samples", content)


if __name__ == "__main__":
    unittest.main()
