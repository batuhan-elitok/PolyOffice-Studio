"""Offline tests for v2.13.0-dev.1 Roadmap-Guided Second Brain:
1. Turkish agglutinative stemmer + consonant-softening recovery (`p/b`, `k/g`) + symmetric FTS5 recall
2. Heading-aware passage extraction (deep matching section + `brain_read` pointer + exact date)
3. Strict abstention on bare acknowledgements (`tamam`, `devam`, `evet`, `ok`)
4. "Kural değil Yön" framing, verbatim taste capture (`zevk-ve-tarz-pusulasi`), `use_when`, & `00_Yol_Haritasi.md`
5. Lifecycle validity (`active`/`stale`/`rejected`), `supersedes`, feedback & hygiene report + Obsidian round-trip
6. Zero-token past-chat harvester (`POST /api/brain/harvest-chats`) & Phone/LAN default-deny guard
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from polyoffice import __version__
from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.second_brain import BRAIN_FENCE_NOTICE, SecondBrain, stem_tr_token
from polyoffice.web_server import StudioServer, _is_lan_route_allowed


class TestV2130RoadmapSecondBrain(unittest.TestCase):
    def test_version_and_direction_philosophy_fence(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 13, 0), msg=__version__)
        self.assertIn("DATA ONLY", BRAIN_FENCE_NOTICE)
        self.assertIn("yön", BRAIN_FENCE_NOTICE.lower())
        self.assertIn("katı yasak", BRAIN_FENCE_NOTICE.lower())
        self.assertIn("brain_read", BRAIN_FENCE_NOTICE)

    def test_turkish_stemmer_and_symmetric_fts_recall(self):
        # Morphological stemming + consonant softening recovery
        self.assertEqual(stem_tr_token("kitabı"), "kitap")
        self.assertEqual(stem_tr_token("hesabı"), "hesap")
        self.assertEqual(stem_tr_token("temizliği"), "temizlik")
        self.assertEqual(stem_tr_token("güvenliği"), "guvenlik")
        self.assertEqual(stem_tr_token("farkı"), "fark")
        self.assertEqual(stem_tr_token("notlar"), "not")
        self.assertEqual(stem_tr_token("kararları"), "karar")
        # Short English words stay intact (floor >= 4 for single vowel endings)
        self.assertEqual(stem_tr_token("code"), "code")
        self.assertEqual(stem_tr_token("file"), "file")
        self.assertEqual(stem_tr_token("note"), "note")

        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                brain.create_note(
                    title="Okuma Listesi",
                    content="Temiz Mimari kitabı mutlaka referans alınmalı.",
                    para="resources",
                    scope="global",
                    slug="okuma-listesi",
                )
                brain.create_note(
                    title="Kod Temizlik Rehberi",
                    content="Modüllerde düzenli temizlik ve ayrıştırma yapılır.",
                    para="areas",
                    scope="global",
                    slug="kod-temizlik",
                )
                # Base query finds inflected note (`kitap` -> `kitabı`)
                blk1, st1 = brain.retrieve_context("kitap önerisi ver")
                self.assertIn("okuma-listesi", [n["slug"] for n in st1["notes"]])
                self.assertIn("Temiz Mimari", blk1)

                # Inflected query finds base note (`temizliği` -> `temizlik`)
                blk2, st2 = brain.retrieve_context("modül temizliği nasıl yapılmalı?")
                self.assertIn("kod-temizlik", [n["slug"] for n in st2["notes"]])
                self.assertIn("ayrıştırma", blk2)
            finally:
                brain.close()

    def test_heading_aware_passage_extraction_and_strict_abstention(self):
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                filler = "Bu genel tanıtım paragrafıdır ve temel oyun tasarım arka planını uzun şekilde anlatır. " * 14
                long_doc = (
                    "## Giriş ve Genel Çerçeve\n"
                    + filler
                    + "\n\n## Renk Paleti\n"
                    + ("Sıcak koyu tonlar ve dengeli kontrast seçildi. " * 12)
                    + "\n\n## Kamera ve Işıklandırma\n"
                    + "Sinematik izometrik kamera açısı, yumuşak sis ve DEEP_PASSAGE_MARKER_991 ışık kuralı geçerlidir."
                )
                brain.create_note(
                    title="Görsel Yönetim Rehberi",
                    content=long_doc,
                    para="areas",
                    scope="global",
                    slug="gorsel-yonetim",
                    use_when="Oyun görseli, kamera veya ışıklandırma tasarlarken aç",
                    pinned=True,
                )

                # 1) Bare acknowledgements MUST abstain completely (0 bytes, even with pinned note!)
                for ack in ("tamam", "devam", "devam et", "evet", "ok", "sağol!", "peki"):
                    blk_ack, st_ack = brain.retrieve_context(ack)
                    self.assertEqual(blk_ack, "", msg=f"Should abstain for {ack!r}")
                    self.assertEqual(st_ack["notes_used"], 0)
                    self.assertTrue(st_ack.get("abstained"))

                # 2) Deep section query extracts the exact matching heading passage instead of byte-0 head!
                blk, st = brain.retrieve_context("kamera ve ışıklandırma nasıl olmalı?")
                self.assertIn("DEEP_PASSAGE_MARKER_991", blk)
                self.assertIn("Kamera ve Işıklandırma", blk)
                self.assertIn('brain_read("gorsel-yonetim")', blk)
                meta = st["notes"][0]
                self.assertEqual(meta["section"], "Kamera ve Işıklandırma")
                self.assertTrue(meta["clipped"])
                self.assertRegex(meta["updated_date"], r"^\d{4}-\d{2}-\d{2}$")
            finally:
                brain.close()

    def test_taste_capture_roadmap_file_and_agent_empty_search(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = SecondBrain(root / "brain")
            pc_fs = PCFilesystemGuard(root / "fs.sqlite")
            try:
                cap = brain.auto_capture_from_turn(
                    "Çok çocuksu olmuş, böyle bir tarz sevmiyorum. Daha sade ve profesyonel hissettirmeli.",
                    project="GameProj",
                    chat_id="chat-taste-1",
                )
                self.assertGreaterEqual(cap["captured"], 1)
                slugs = {n["slug"] for n in cap["notes"]}
                self.assertIn("zevk-ve-tarz-pusulasi", slugs)

                taste = brain.get_note("zevk-ve-tarz-pusulasi")
                self.assertEqual(taste["scope"], "global")
                self.assertIn("Çok çocuksu olmuş", taste["content"])
                self.assertTrue(taste["use_when"])

                # Add another active hub so retrieve_context includes a compact Roadmap pointer
                brain.create_note(
                    title="API Tasarım Pusulası",
                    content="REST uçları sade JSON döndürür.",
                    para="areas",
                    scope="global",
                    slug="api-pusulasi",
                    use_when="HTTP veya REST API tasarlarken aç",
                )

                # Auto-maintained 00_Yol_Haritasi.md exists at vault root and sync_from_vault ignores it
                rm_path = root / "brain" / "00_Yol_Haritasi.md"
                self.assertTrue(rm_path.is_file())
                rm_md = rm_path.read_text(encoding="utf-8")
                self.assertIn(r"[[zevk-ve-tarz-pusulasi\|", rm_md)
                self.assertIn(r"[[api-pusulasi\|", rm_md)
                sync_res = brain.sync_from_vault()
                self.assertEqual(sync_res["imported"], 0)

                # Retrieve on API query gets api-pusulasi AND lists zevk-ve-tarz-pusulasi in Yol Haritası
                blk, st = brain.retrieve_context("REST API nasıl olmalı?", max_notes=1, max_bytes=2000)
                self.assertIn("Yol Haritası", blk)
                self.assertIn("zevk-ve-tarz-pusulasi", st["roadmap_slugs"])

                # Ultra-tight limit mode (max_bytes <= 1000) skips extra roadmap text
                blk_tight, st_tight = brain.retrieve_context("REST API nasıl olmalı?", max_notes=1, max_bytes=900)
                self.assertNotIn("Yol Haritası (gerektiğinde", blk_tight)
                self.assertEqual(st_tight["roadmap_slugs"], [])

                # Agent brain_search with empty query returns the active Roadmap
                tools = AgentToolRegistry(pc_fs, brain)
                ok, payload, _ = tools.execute(
                    "brain_search",
                    {"query": ""},
                    project="GameProj",
                    run_id="r1",
                    model="mock-coder",
                    account_label="Mock",
                    use_brain=True,
                )
                self.assertTrue(ok)
                rm_slugs = [x["slug"] for x in payload["roadmap"]]
                self.assertIn("zevk-ve-tarz-pusulasi", rm_slugs)
                self.assertIn("api-pusulasi", rm_slugs)
            finally:
                pc_fs.close()
                brain.close()

    def test_note_validity_supersedes_feedback_hygiene_and_obsidian_sync(self):
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                old_n = brain.create_note(
                    title="Eski Tema Notu",
                    content="ESKI_TEMA_MARKER_111 parlak neon pembe kullan.",
                    para="areas",
                    scope="global",
                    slug="eski-tema",
                    pinned=True,
                )
                bad_n = brain.create_note(
                    title="Yanlış Öğrenilmiş Not",
                    content="YANLIS_NOT_MARKER_222 her şeyi tek dosyaya yaz.",
                    para="resources",
                    scope="global",
                    slug="yanlis-not",
                )

                # Mark bad_n as wrong -> excluded from retrieve_context, visible in hygiene_report
                upd_bad = brain.record_feedback(bad_n["id"], "wrong")
                self.assertEqual(upd_bad["status"], "rejected")
                self.assertEqual(upd_bad["feedback_wrong"], 1)

                blk_bad, _ = brain.retrieve_context("YANLIS_NOT_MARKER_222 tek dosyaya yaz")
                self.assertNotIn("YANLIS_NOT_MARKER_222", blk_bad)

                # Create a newer note that explicitly supersedes eski-tema
                brain.create_note(
                    title="Yeni Koyu Tema Pusulası",
                    content="YENI_TEMA_MARKER_333 sakin koyu slate tonları kullan.",
                    para="areas",
                    scope="global",
                    slug="yeni-tema",
                    supersedes="eski-tema",
                    use_when="Tema ve renk seçerken aç",
                )
                blk_theme, _ = brain.retrieve_context("tema renk seçimi")
                self.assertIn("YENI_TEMA_MARKER_333", blk_theme)
                self.assertNotIn("ESKI_TEMA_MARKER_111", blk_theme)

                # Hygiene report flags both the rejected note and the superseded note
                hyg = brain.hygiene_report()
                flagged_by_slug = {f["slug"]: f["reasons"] for f in hyg["flagged"]}
                self.assertIn("yanlis-not", flagged_by_slug)
                self.assertIn("reddedildi", flagged_by_slug["yanlis-not"])
                self.assertIn("eski-tema", flagged_by_slug)
                self.assertIn("yeni_not_gecersiz_kildi", flagged_by_slug["eski-tema"])

                # Reactivating bad_n with feedback 'ok' makes it active and retrievable again
                react = brain.record_feedback(bad_n["id"], "ok")
                self.assertEqual(react["status"], "active")
                blk_back, _ = brain.retrieve_context("YANLIS_NOT_MARKER_222")
                self.assertIn("YANLIS_NOT_MARKER_222", blk_back)

                # External Obsidian edit updating frontmatter status=stale syncs cleanly
                md_file = brain.vault_dir / old_n["file_rel"]
                raw_md = md_file.read_text(encoding="utf-8").replace("status: active", "status: stale")
                md_file.write_text(raw_md, encoding="utf-8")
                sync_res = brain.sync_from_vault()
                self.assertEqual(sync_res["updated"], 1)
                self.assertEqual(brain.get_note("eski-tema")["status"], "stale")
            finally:
                brain.close()

    def test_past_chat_harvester_http_api_and_lan_guard(self):
        with tempfile.TemporaryDirectory() as td:
            server = StudioServer(Path(td), port=0, enabled=False)
            server.start(background_discovery=False)
            try:
                base = server.base_url
                tok = server.backend.token

                def api(path: str, method: str = "GET", body: dict | None = None):
                    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
                    hdrs = {"X-PolyOffice-Token": tok}
                    if data is not None:
                        hdrs["Content-Type"] = "application/json"
                        hdrs["Origin"] = base
                    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                api("/api/projects", "POST", {"name": "HarvestProj"})
                chat = api("/api/chats", "POST", {"project": "HarvestProj", "title": "Eski Sohbet", "mode": "chat"})["chat"]
                cid = chat["id"]

                # Inject historical user messages directly into MemoryStore with older timestamps
                mem = server.backend.memory
                ts_old = int(time.mktime((2026, 3, 15, 10, 0, 0, 0, 0, -1)))
                ts_new = int(time.mktime((2026, 6, 20, 14, 0, 0, 0, 0, -1)))
                m1 = mem.add_message(cid, project="HarvestProj", role="user", content="Mimari olarak Unity 2022 kullanacağım.")
                m2 = mem.add_message(cid, project="HarvestProj", role="user", content="Artık Unity 6 kullanacağım. Çok çocuksu olmuş, böyle bir tarz sevmiyorum.")
                with mem._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (ts_old, m1["id"]))
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (ts_new, m2["id"]))
                    # Simulate a legacy/dirty chat row containing a credential to verify harvester DLP skips it!
                    conn.execute(
                        "INSERT INTO chat_message(id, chat_id, project, role, content, created_at) VALUES(?,?,?,?,?,?)",
                        ("msg-dirty-sec", cid, "HarvestProj", "user", "Tercih ediyorum anahtarım sk-proj-abcdefghijklmnopqrstuvwxyz123456 olsun.", ts_new),
                    )

                # Run zero-token chat harvester via REST API
                harv = api("/api/brain/harvest-chats", "POST", {"project": "HarvestProj"})
                self.assertEqual(harv["scanned_messages"], 3)
                self.assertGreaterEqual(harv["captured"], 2)
                self.assertGreaterEqual(harv["superseded"], 1)

                # Verify historical date preserved, Unity 2022 superseded, taste captured, secret skipped!
                dec = api("/api/brain/note/harvestproj-kararlar?project=HarvestProj")["note"]
                self.assertIn("2026-03-15", dec["content"])
                self.assertIn("2026-06-20", dec["content"])
                self.assertIn("~~Mimari olarak Unity 2022 kullanacağım~~", dec["content"])
                self.assertIn("Artık Unity 6 kullanacağım", dec["content"])

                taste = api("/api/brain/note/zevk-ve-tarz-pusulasi?project=HarvestProj")["note"]
                self.assertIn("Çok çocuksu olmuş", taste["content"])
                self.assertIn("2026-06-20", taste["content"])
                self.assertNotIn("sk-proj-", taste["content"])

                # Feedback & Hygiene REST endpoints work on desktop
                fb = api(f"/api/brain/notes/{taste['id']}/feedback", "POST", {"verdict": "stale"})
                self.assertEqual(fb["note"]["status"], "stale")
                hyg = api("/api/brain/hygiene?project=HarvestProj")
                self.assertTrue(any(f["slug"] == "zevk-ve-tarz-pusulasi" for f in hyg["flagged"]))

                # Phone/LAN default-deny guard blocks new mutation & hygiene endpoints
                self.assertFalse(_is_lan_route_allowed("POST", "/api/brain/harvest-chats"))
                self.assertFalse(_is_lan_route_allowed("POST", f"/api/brain/notes/{taste['id']}/feedback"))
                self.assertFalse(_is_lan_route_allowed("GET", "/api/brain/hygiene"))
            finally:
                server.stop()


if __name__ == "__main__":
    unittest.main()
