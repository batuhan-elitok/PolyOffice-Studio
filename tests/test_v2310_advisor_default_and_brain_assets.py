"""Tests for v2.31.0: Default-open Advisor, clutter-free handoff arrows & 2nd Brain Revision Rules + Reusable Asset Library."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from polyoffice.second_brain import (
    BRAIN_LEARN_END,
    BRAIN_LEARN_START,
    SecondBrain,
    build_brain_learn_instruction,
    extract_brain_learn_blocks,
)


class TestV2310AdvisorAndBrainAssets(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.brain = SecondBrain(Path(self._tmp.name) / "second_brain")

    def tearDown(self):
        self.brain.close()
        self._tmp.cleanup()

    def test_revision_rules_carry_over_to_brand_new_project_and_deduplicate(self):
        raw_reply = (
            "Tamamdır, ikon ve ayarları güncelledim."
            f"{BRAIN_LEARN_START}"
            '[{"kind":"revision_rule","domain":"dst","content":"DST mod item ikonları Klei el çizimi tarzında olmalı ve 64x64 atlas kullanmalı.","use_when":"DST modu veya yeni item geliştirirken"},'
            '{"kind":"revision_rule","domain":"dst","content":"DST modinfo.lua ayar etiketleri sade Türkçe yazılmalı.","use_when":"DST mod yapılandırması yazarken"}]'
            f"{BRAIN_LEARN_END}"
        )
        clean, items = extract_brain_learn_blocks(raw_reply)
        self.assertEqual(clean.strip(), "Tamamdır, ikon ve ayarları güncelledim.")
        self.assertEqual(len(items), 2)

        res = self.brain.apply_distilled_learnings(
            items,
            user_prompt="DST item ikonlarını Klei el çizimi yap ve modinfo ayarlarını Türkçe tut",
            project="DST_Mod_1",
            model="gemini-4-neon",
        )
        self.assertEqual(res["captured"], 1)
        self.assertEqual(res["updated"], 1)

        # Duplicate revision should NOT bloat the note
        res2 = self.brain.apply_distilled_learnings(
            [items[0]],
            user_prompt="DST item ikonları yine el çizimi olsun",
            project="DST_Mod_1",
        )
        self.assertEqual(res2["captured"], 0)

        # Brand-new DST project started from scratch automatically receives all prior DST revisions!
        ctx, meta = self.brain.retrieve_context("Sıfırdan yeni DST modu ve item yapalım", project="DST_Mod_2_Yeni")
        self.assertIn("Klei el çizimi", ctx)
        self.assertIn("modinfo.lua", ctx)
        self.assertGreaterEqual(int(meta.get("notes_used") or meta.get("selected") or len(meta.get("notes") or [])), 1)

    def test_reusable_asset_catalog_persists_source_path_and_blocks_secrets(self):
        items = [
            {
                "kind": "reusable_asset",
                "title": "DST Ateş Kılıcı Prefab",
                "domain": "dst",
                "source_path": "DST_Mod_1/scripts/prefabs/fire_sword.lua",
                "content": "Saldırıda hedefi yakan, özel Klei el çizimi ikonlu ve dengeli dayanıklılığa sahip yeniden kullanılabilir silah prefab'ı.",
                "use_when": "DST modlarında ateş tabanlı silah veya örnek prefab gerektiğinde",
                "tags": ["item", "prefab", "weapon"],
            },
            {
                "kind": "reusable_asset",
                "title": "Sızdırılan Anahtar",
                "domain": "dst",
                "content": "api_key=sk-1234567890abcdef1234567890abcdef gizli anahtar",
            },
        ]
        res = self.brain.apply_distilled_learnings(
            items,
            user_prompt="Ateş kılıcı item'ini oluşturduk, ileride tekrar kullanalım",
            project="DST_Mod_1",
            model="gpt-6.2-sol",
        )
        self.assertEqual(res["captured"], 1)
        self.assertEqual(len(res["notes"]), 1)
        note = self.brain.get_note(res["notes"][0]["id"])
        self.assertEqual(note["scope"], "global")
        self.assertEqual(note["para"], "resources")
        self.assertIn("reusable-asset", note["tags"])
        self.assertIn("DST_Mod_1/scripts/prefabs/fire_sword.lua", note["content"])

        # Discoverable from a completely new project via both Roadmap and Search/Retrieve!
        roadmap = self.brain.roadmap_entries(project="Yeni_DST_Modu_2027")
        self.assertTrue(any("Ateş Kılıcı" in r["title"] for r in roadmap))
        ctx, _ = self.brain.retrieve_context("ateş kılıcı prefab itemi tekrar çekip kullan", project="Yeni_DST_Modu_2027")
        self.assertIn("scripts/prefabs/fire_sword.lua", ctx)
        self.assertNotIn("sk-1234567890", ctx)

    def test_brain_learn_prompt_includes_revision_rule_and_reusable_asset(self):
        tr_hint = build_brain_learn_instruction("tr")
        en_hint = build_brain_learn_instruction("en")
        self.assertIn("revision_rule", tr_hint)
        self.assertIn("reusable_asset", tr_hint)
        self.assertIn("source_path", tr_hint)
        self.assertIn("revision_rule", en_hint)
        self.assertIn("reusable_asset", en_hint)

    def test_advisor_open_by_default_and_clean_arrows_without_t1_t3_pills(self):
        ui_dir = Path(__file__).resolve().parents[1] / "polyoffice" / "web_ui"
        html = (ui_dir / "index.html").read_text(encoding="utf-8")
        js = (ui_dir / "app.js").read_text(encoding="utf-8")

        self.assertIn('<aside id="observerPane" class="sidebar-right">', html)
        self.assertIn('id="btnToggleObserver" class="tmm-item active"', html)
        self.assertNotIn('class="arch-wire-tag-g"', js)


if __name__ == "__main__":
    unittest.main()
