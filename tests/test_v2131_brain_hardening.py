"""Regression & Mock-model end-to-end tests for v2.13.1-dev.1 Second Brain audit findings:
1. Harvester chronological conflict protection, idempotency & >600 keyset pagination (tied timestamps)
2. Explicit project vs. global scope precedence for taste/preferences + opposing per-project isolation
3. Reactivation consistency across UI, search, Roadmap, Mock model & Profile ZIP export/restore (+ legacy ZIP)
4. AvenoxBeyin JSON frontmatter import (id, project, rejected validity, private visibility, unknown-field warnings)
5. Deep-section sentence windowing inside long sections (Turkish UTF-8, tight budgets, short notes)
6. Automatic one-time FTS5 reindex on upgraded legacy vaults (no reindex on 2nd open, note preservation)
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
import urllib.request
import zipfile

from polyoffice import __version__
from polyoffice.budget_guard import ProviderKind
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.second_brain import FTS_INDEX_VERSION, SecondBrain, parse_obsidian_markdown
from polyoffice.web_server import (
    STUDIO_PROFILE_BACKUP_FORMAT,
    STUDIO_PROFILE_SCHEMA_VERSION,
    StudioBackend,
    StudioServer,
    restore_safe_profile_zip,
)


def _mk_proj(backend: StudioBackend, name: str) -> None:
    backend.office_actor.call(lambda o: (o.create_project(name, 2), o.seed_base(name))[0])


def _send_and_capture_mock_prompt(backend: StudioBackend, project: str, prompt_text: str) -> str:
    """Send a real chat turn through StudioBackend and return ONLY the injected context prefix delivered to Mock
    (everything before `### KULLANICI MESAJI`), proving what Second Brain notes actually reached the model.
    """
    seen: list[str] = []
    orig = backend.registry._adapters[ProviderKind.MOCK]
    backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(
        responder=lambda profile, req: (seen.append(req.prompt), "Anlaşıldı.")[1]
    )
    try:
        chat = backend.create_chat({"project": project, "title": "Mock Spy", "mode": "chat"})
        backend.send_chat_message(
            chat["id"],
            {
                "project": project,
                "content": prompt_text,
                "account_id": "mock-local",
                "model": "mock-coder",
                "use_brain": True,
                "confirmed": True,
            },
        )
        deadline = time.monotonic() + 8.0
        while not seen and time.monotonic() < deadline:
            time.sleep(0.03)
        if not seen:
            raise AssertionError("Mock adapter did not receive turn within timeout")
        full = seen[0]
        return full.split("### KULLANICI MESAJI")[0] if "### KULLANICI MESAJI" in full else ""
    finally:
        backend.registry._adapters[ProviderKind.MOCK] = orig


class TestV2131BrainAuditFixes(unittest.TestCase):
    def test_version_v2131(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 13, 1), msg=__version__)

    # ------------------------------------------------------------------
    # 1. Harvester chronology, idempotency & >600 keyset pagination
    # ------------------------------------------------------------------
    def test_01_harvester_chronology_idempotency_and_600_plus_keyset_pagination(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof", enabled=False)
            try:
                _mk_proj(backend, "ChronoProj")
                chat = backend.create_chat({"project": "ChronoProj", "title": "DB Decisions", "mode": "chat"})
                cid = chat["id"]

                t_old = int(time.mktime((2026, 2, 10, 9, 0, 0, 0, 0, -1)))
                t_cur = int(time.mktime((2026, 6, 20, 14, 0, 0, 0, 0, -1)))
                t_newer = int(time.mktime((2026, 8, 5, 16, 30, 0, 0, 0, -1)))

                # Current active decision is PostgreSQL (June 20)
                backend.brain.auto_capture_from_turn(
                    "Projemde PostgreSQL kullanacağım.",
                    project="ChronoProj",
                    timestamp=t_cur,
                )

                # Historical older SQLite message (Feb 10) sits in chat history
                m_old = backend.memory.add_message(
                    cid, project="ChronoProj", role="user", content="Projemde SQLite kullanacağım."
                )
                # Also add a same-day earlier SQLite message (June 20, 09:00 vs Postgres June 20, 14:00)
                t_sameday_old = int(time.mktime((2026, 6, 20, 9, 0, 0, 0, 0, -1)))
                m_same_old = backend.memory.add_message(
                    cid, project="ChronoProj", role="user", content="Projemde DuckDB kullanacağım."
                )
                with backend.memory._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t_old, m_old["id"]))
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t_sameday_old, m_same_old["id"]))

                # Harvest both older messages (cross-day AND same-day earlier) -> MUST NOT overwrite newer PostgreSQL!
                h1 = backend.brain_harvest_chats(project="ChronoProj")
                self.assertEqual(h1["scanned_messages"], 2)

                prompt_pg = _send_and_capture_mock_prompt(backend, "ChronoProj", "Veritabanı kararımız neydi?")
                self.assertIn("PostgreSQL", prompt_pg)
                self.assertNotIn("Projemde SQLite kullanacağım", prompt_pg)
                self.assertNotIn("Projemde DuckDB kullanacağım", prompt_pg)

                # Now add a genuinely NEWER SQLite decision (Aug 5) -> MUST transition PostgreSQL -> SQLite!
                m_new = backend.memory.add_message(
                    cid, project="ChronoProj", role="user", content="PostgreSQL yerine artık SQLite kullanacağım."
                )
                with backend.memory._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t_newer, m_new["id"]))

                h2 = backend.brain_harvest_chats(project="ChronoProj")
                # Scans m_new + the spy question sent above (2 new messages since cursor advanced past m_old)
                self.assertEqual(h2["scanned_messages"], 2)
                self.assertGreaterEqual(h2["superseded"], 1)

                prompt_sq = _send_and_capture_mock_prompt(backend, "ChronoProj", "Veritabanı kararımız neydi?")
                self.assertIn("SQLite", prompt_sq)
                self.assertNotIn("Projemde PostgreSQL kullanacağım", prompt_sq)

                # Re-running harvest (even with reset_cursor=True) MUST be idempotent (no content/hits/updated_at churn!)
                # First drain any spy message added above, then confirm repeated scans make zero changes.
                backend.brain_harvest_chats(project="ChronoProj")
                before = backend.brain.get_note("chronoproj-kararlar", project="ChronoProj")
                h_repeat_1 = backend.brain_harvest_chats(project="ChronoProj")
                self.assertEqual(h_repeat_1["scanned_messages"], 0)
                h_repeat_2 = backend.brain_harvest_chats(project="ChronoProj", reset_cursor=True)
                self.assertEqual(h_repeat_2["captured"], 0)
                self.assertEqual(h_repeat_2["updated"], 0)
                after = backend.brain.get_note("chronoproj-kararlar", project="ChronoProj")
                self.assertEqual(before["content"], after["content"])
                self.assertEqual(before["hits"], after["hits"])
                self.assertEqual(before["updated_at"], after["updated_at"])
            finally:
                backend.close()

        # >600 messages + tied timestamps across page boundary
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_big", enabled=False)
            try:
                _mk_proj(backend, "BigChatProj")
                chat = backend.create_chat({"project": "BigChatProj", "title": "Huge History", "mode": "chat"})
                cid = chat["id"]

                tied_ts = int(time.mktime((2026, 7, 1, 12, 0, 0, 0, 0, -1)))
                with backend.memory._tx() as conn:
                    for i in range(1, 616):
                        # Messages 590..615 ALL share the EXACT same timestamp to test keyset tie-breaking!
                        ts = tied_ts if i >= 590 else (tied_ts - 1000 + i)
                        if i == 605:
                            content = "Bu projede her zaman katmanlı Rust stilini tercih ediyorum CANARY_MSG_605."
                        elif i == 600:
                            content = "Bu projede sınır noktası mesajı CANARY_BOUNDARY_600 tercih ediyorum."
                        elif i == 601:
                            content = "Bu projede hemen sonraki mesaj CANARY_BOUNDARY_601 tercih ediyorum."
                        else:
                            content = f"Merhaba soru numarası {i} nedir?"
                        conn.execute(
                            "INSERT INTO chat_message(id, chat_id, project, role, content, created_at) VALUES(?,?,?,?,?,?)",
                            (f"m-{i:04d}", cid, "BigChatProj", "user", content, ts),
                        )

                # Page 1: scans first 600 messages, reports has_more=True, gets #600 but NOT #601/#605
                p1 = backend.brain_harvest_chats(project="BigChatProj", limit=600)
                self.assertEqual(p1["scanned_messages"], 600)
                self.assertTrue(p1["has_more"])
                note_p1 = backend.brain.get_note("bigchatproj-tercihler", project="BigChatProj")
                self.assertIn("CANARY_BOUNDARY_600", note_p1["content"])
                self.assertNotIn("CANARY_BOUNDARY_601", note_p1["content"])
                self.assertNotIn("CANARY_MSG_605", note_p1["content"])

                # Page 2: advances cleanly from (tied_ts, rowid_of_600) -> gets #601 and #605 with ZERO skips/dups!
                p2 = backend.brain_harvest_chats(project="BigChatProj", limit=600)
                self.assertEqual(p2["scanned_messages"], 15)
                self.assertFalse(p2["has_more"])
                note_p2 = backend.brain.get_note("bigchatproj-tercihler", project="BigChatProj")
                self.assertEqual(note_p2["content"].count("CANARY_BOUNDARY_600"), 1)
                self.assertEqual(note_p2["content"].count("CANARY_BOUNDARY_601"), 1)
                self.assertEqual(note_p2["content"].count("CANARY_MSG_605"), 1)

                # Page 3: 0 remaining
                p3 = backend.brain_harvest_chats(project="BigChatProj", limit=600)
                self.assertEqual(p3["scanned_messages"], 0)
                self.assertFalse(p3["has_more"])

                # Verify Mock model receives the post-600 preference!
                mock_prompt = _send_and_capture_mock_prompt(backend, "BigChatProj", "Rust stil tercihimiz neydi?")
                self.assertIn("CANARY_MSG_605", mock_prompt)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 2. Explicit project vs. global scope for taste & preferences
    # ------------------------------------------------------------------
    def test_02_project_specific_taste_and_opposing_project_preferences(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_scope", enabled=False)
            try:
                _mk_proj(backend, "ProjA")
                _mk_proj(backend, "ProjB")

                # 1) Explicit project-scoped taste in ProjA
                cap_a = backend.brain.auto_capture_from_turn(
                    "Bu projede pastel arayüzü sevmiyorum.",
                    project="ProjA",
                )
                self.assertEqual(cap_a["captured"], 1)
                self.assertEqual(cap_a["notes"][0]["scope"], "project")
                self.assertEqual(cap_a["notes"][0]["slug"], "proja-zevk-ve-tarz")

                # Must NOT appear in Global roadmap or ProjB Mock prompt; MUST appear in ProjA Mock prompt!
                global_rm_slugs = [r["slug"] for r in backend.brain.roadmap_entries(project=None)]
                self.assertNotIn("proja-zevk-ve-tarz", global_rm_slugs)
                prompt_a = _send_and_capture_mock_prompt(backend, "ProjA", "Pastel arayüz tasarımı nasıl olsun?")
                prompt_b = _send_and_capture_mock_prompt(backend, "ProjB", "Pastel arayüz tasarımı nasıl olsun?")
                self.assertIn("pastel arayüzü sevmiyorum", prompt_a)
                self.assertNotIn("pastel arayüzü sevmiyorum", prompt_b)

                # 2) Explicit global preference applies across BOTH projects
                cap_g = backend.brain.auto_capture_from_turn(
                    "Tüm projelerde koyu tema ve sade tipografi tercih ediyorum GLOBAL_TYPO_77.",
                    project="ProjA",
                )
                self.assertEqual(cap_g["notes"][0]["scope"], "global")
                self.assertIn("GLOBAL_TYPO_77", _send_and_capture_mock_prompt(backend, "ProjA", "Tipografi nasıl olsun?"))
                self.assertIn("GLOBAL_TYPO_77", _send_and_capture_mock_prompt(backend, "ProjB", "Tipografi nasıl olsun?"))

                # 3) Opposing project-specific preferences in ProjA vs ProjB MUST NOT supersede each other!
                backend.brain.auto_capture_from_turn(
                    "Bu projede her zaman kısa özet yanıt tercih ediyorum PROJA_SHORT_11.",
                    project="ProjA",
                )
                backend.brain.auto_capture_from_turn(
                    "Bu projede her zaman detaylı uzun yanıt tercih ediyorum PROJB_LONG_22.",
                    project="ProjB",
                )
                pa_pref = backend.brain.get_note("proja-tercihler", project="ProjA")
                pb_pref = backend.brain.get_note("projb-tercihler", project="ProjB")
                self.assertNotIn("~~", pa_pref["content"])
                self.assertNotIn("~~", pb_pref["content"])

                mp_a = _send_and_capture_mock_prompt(backend, "ProjA", "Yanıt uzunluğu nasıl olsun?")
                mp_b = _send_and_capture_mock_prompt(backend, "ProjB", "Yanıt uzunluğu nasıl olsun?")
                self.assertIn("PROJA_SHORT_11", mp_a)
                self.assertNotIn("PROJB_LONG_22", mp_a)
                self.assertIn("PROJB_LONG_22", mp_b)
                self.assertNotIn("PROJA_SHORT_11", mp_b)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 3. Reactivation consistency + Profile ZIP export/restore (+ legacy ZIP)
    # ------------------------------------------------------------------
    def test_03_reactivation_consistency_and_zip_restore_fidelity(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src_prof"
            dst_dir = root / "restored_prof"
            backend = StudioBackend(src_dir, enabled=False)
            try:
                _mk_proj(backend, "ZipProj")
                n_act = backend.brain.create_note(
                    title="Aktif Pusula", content="ZIP_ACTIVE_CANARY_1 aktif yönerge.", para="areas", scope="global", slug="aktif-pusula"
                )
                n_stale = backend.brain.create_note(
                    title="Eski Pusula", content="ZIP_STALE_CANARY_2 eskimiş yönerge.", para="areas", scope="global", slug="eski-pusula"
                )
                n_rej = backend.brain.create_note(
                    title="Reddedilen Pusula", content="ZIP_REJECTED_CANARY_3 yanlış yönerge.", para="areas", scope="global", slug="reddedilen-pusula"
                )
                n_react = backend.brain.create_note(
                    title="Geri Gelen Pusula", content="ZIP_REACTIVATED_CANARY_4 kurtarılan yönerge.", para="areas", scope="global", slug="geri-gelen-pusula"
                )

                backend.brain.record_feedback(n_stale["id"], "stale")
                backend.brain.record_feedback(n_rej["id"], "wrong")
                # Two negative feedbacks on n_react, then explicit reactivation!
                backend.brain.record_feedback(n_react["id"], "wrong")
                backend.brain.record_feedback(n_react["id"], "wrong")
                self.assertNotIn("geri-gelen-pusula", [x["slug"] for x in backend.brain.list_notes(active_only=True)])
                self.assertNotIn("ZIP_REACTIVATED_CANARY_4", _send_and_capture_mock_prompt(backend, "ZipProj", "ZIP_REACTIVATED_CANARY_4"))

                react_after = backend.brain.record_feedback(n_react["id"], "ok")
                self.assertEqual(react_after["status"], "active")
                self.assertEqual(react_after["feedback_wrong"], 0)
                self.assertGreaterEqual(react_after["feedback_ok"], 1)

                # Before export: UI list(active_only), Roadmap, Hygiene & Mock model ALL agree!
                active_slugs_before = {x["slug"] for x in backend.brain.list_notes(active_only=True)}
                rm_slugs_before = {x["slug"] for x in backend.brain.roadmap_entries(project="ZipProj")}
                self.assertEqual(active_slugs_before, {"aktif-pusula", "geri-gelen-pusula"})
                self.assertEqual(rm_slugs_before, {"aktif-pusula", "geri-gelen-pusula"})

                prompt_before = _send_and_capture_mock_prompt(
                    backend, "ZipProj", "ZIP_ACTIVE_CANARY_1 ZIP_STALE_CANARY_2 ZIP_REJECTED_CANARY_3 ZIP_REACTIVATED_CANARY_4"
                )
                self.assertIn("ZIP_ACTIVE_CANARY_1", prompt_before)
                self.assertIn("ZIP_REACTIVATED_CANARY_4", prompt_before)
                self.assertNotIn("ZIP_STALE_CANARY_2", prompt_before)
                self.assertNotIn("ZIP_REJECTED_CANARY_3", prompt_before)

                # Also verify a note with feedback_wrong=2 written into frontmatter stays suppressed across ZIP!
                n_fb = backend.brain.create_note(
                    title="Sayaçlı Not", content="ZIP_FBSUP_CANARY_5 sayaçla bastırılmış.", para="areas", scope="global", slug="sayacli-not"
                )
                backend.brain.update_note(n_fb["id"], feedback_wrong=2, feedback_ok=0)
                self.assertNotIn("ZIP_FBSUP_CANARY_5", _send_and_capture_mock_prompt(backend, "ZipProj", "ZIP_FBSUP_CANARY_5"))

                zip_bytes, _ = backend.export_safe_profile_zip()
            finally:
                backend.close()

            # Restore into fresh profile and verify 100% parity (status, feedback counters, search, roadmap, Mock model!)
            restore_safe_profile_zip(zip_bytes, dst_dir)
            restored = StudioBackend(dst_dir, enabled=False)
            try:
                self.assertEqual(restored.brain.get_note("aktif-pusula")["status"], "active")
                self.assertEqual(restored.brain.get_note("eski-pusula")["status"], "stale")
                self.assertEqual(restored.brain.get_note("reddedilen-pusula")["status"], "rejected")
                self.assertEqual(restored.brain.get_note("geri-gelen-pusula")["status"], "active")
                self.assertEqual(restored.brain.get_note("sayacli-not")["feedback_wrong"], 2)

                active_slugs_after = {x["slug"] for x in restored.brain.list_notes(active_only=True)}
                rm_slugs_after = {x["slug"] for x in restored.brain.roadmap_entries(project="ZipProj")}
                self.assertEqual(active_slugs_after, active_slugs_before)
                self.assertEqual(rm_slugs_after, rm_slugs_before)

                prompt_after = _send_and_capture_mock_prompt(
                    restored,
                    "ZipProj",
                    "ZIP_ACTIVE_CANARY_1 ZIP_STALE_CANARY_2 ZIP_REJECTED_CANARY_3 ZIP_REACTIVATED_CANARY_4 ZIP_FBSUP_CANARY_5",
                )
                self.assertIn("ZIP_ACTIVE_CANARY_1", prompt_after)
                self.assertIn("ZIP_REACTIVATED_CANARY_4", prompt_after)
                self.assertNotIn("ZIP_STALE_CANARY_2", prompt_after)
                self.assertNotIn("ZIP_REJECTED_CANARY_3", prompt_after)
                self.assertNotIn("ZIP_FBSUP_CANARY_5", prompt_after)
            finally:
                restored.close()

            # Legacy ZIP without status / visibility / feedback_* fields opens cleanly!
            legacy_dst = root / "legacy_restored"
            with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as z_in:
                legacy_buf = io.BytesIO()
                manifest = json.loads(z_in.read("manifest.json").decode("utf-8"))
                legacy_md = (
                    "---\n"
                    "id: legacy-note-1\n"
                    "slug: legacy-note\n"
                    'title: "Eski Sürüm Notu"\n'
                    "para: areas\n"
                    "scope: global\n"
                    'project: ""\n'
                    "tags: [eski]\n"
                    "pinned: false\n"
                    "created_at: 1700000000\n"
                    "updated_at: 1700000000\n"
                    "---\n\n"
                    "LEGACY_ZIP_CONTENT_OK_99\n"
                ).encode("utf-8")
                new_files = []
                with zipfile.ZipFile(legacy_buf, "w", compression=zipfile.ZIP_DEFLATED) as z_out:
                    for item in manifest["files"]:
                        if item["path"].startswith("second_brain/"):
                            continue
                        data = z_in.read(item["path"])
                        z_out.writestr(item["path"], data)
                        new_files.append(item)
                    arc = "second_brain/20_Areas/legacy-note.md"
                    z_out.writestr(arc, legacy_md)
                    new_files.append({"path": arc, "bytes": len(legacy_md), "sha256": hashlib.sha256(legacy_md).hexdigest()})
                    manifest["files"] = new_files
                    z_out.writestr("manifest.json", json.dumps(manifest).encode("utf-8"))
            restore_safe_profile_zip(legacy_buf.getvalue(), legacy_dst)
            leg_backend = StudioBackend(legacy_dst, enabled=False)
            try:
                ln = leg_backend.brain.get_note("legacy-note-1")
                self.assertEqual(ln["status"], "active")
                self.assertEqual(ln["visibility"], "internal")
                self.assertEqual(ln["feedback_wrong"], 0)
                self.assertIn("LEGACY_ZIP_CONTENT_OK_99", _send_and_capture_mock_prompt(leg_backend, "ZipProj", "LEGACY_ZIP_CONTENT_OK_99"))
            finally:
                leg_backend.close()

    # ------------------------------------------------------------------
    # 4. AvenoxBeyin JSON frontmatter import & fail-closed warnings
    # ------------------------------------------------------------------
    def test_04_avenox_json_frontmatter_import_and_obsidian_sync_compat(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_av", enabled=False)
            try:
                _mk_proj(backend, "DemoA")
                _mk_proj(backend, "DemoB")
                areas = backend.brain.vault_dir / "20_Areas"

                def _write_av(fname: str, meta: dict, body: str) -> None:
                    raw = "---\n" + json.dumps(meta, ensure_ascii=False, indent=2) + "\n---\n\n" + body + "\n"
                    (areas / fname).write_text(raw, encoding="utf-8", newline="\n")

                # 1) Active project-scoped Avenox note with explicit ID
                _write_av(
                    "av-proj.md",
                    {"id": "avenox-proj-77", "kind": "task", "project": "DemoA", "status": "active", "visibility": "internal"},
                    "# DemoA Görev Notu\nAVENOX_PROJA_VISIBLE_77 sadece DemoA için geçerlidir.",
                )
                # 2) Rejected preference via Avenox `validity: "rejected"` (even with status: active!)
                _write_av(
                    "av-rej.md",
                    {
                        "id": "avenox-rej-88",
                        "kind": "preference",
                        "status": "active",
                        "validity": "rejected",
                        "rejected_reason": "Artık istemiyorum",
                        "rejected_at": "2026-09-24",
                        "visibility": "internal",
                    },
                    "# Reddedilen Tercih\nAVENOX_REJECTED_SECRET_88 asla modele gitmemeli.",
                )
                # 3) Private visibility note
                _write_av(
                    "av-priv.md",
                    {"id": "avenox-priv-99", "kind": "note", "status": "active", "visibility": "private"},
                    "# Kişisel Özel Not\nAVENOX_PRIVATE_SECRET_99 modele otomatik enjekte edilmemeli.",
                )
                # 4) Unknown status & visibility -> MUST fail closed and emit warnings!
                _write_av(
                    "av-unknown.md",
                    {"id": "avenox-unk-10", "status": "mystery_state", "visibility": "top_secret_tier"},
                    "# Bilinmeyen Üstbilgi\nAVENOX_UNKNOWN_META_10 fail-closed olmalı.",
                )
                # 4b) Malformed JSON frontmatter -> MUST fail closed (skipped + warning), NEVER imported as active/global!
                (areas / "av-broken-json.md").write_text(
                    '---\n{"id": "av-bad", "status": "rejected", BROKEN}\n---\n\nAVENOX_BROKEN_JSON_MUST_SKIP\n',
                    encoding="utf-8",
                    newline="\n",
                )
                # 5) Standard PolyOffice Obsidian YAML note edited externally
                (areas / "obsidian-normal.md").write_text(
                    '---\ntitle: "Obsidian Normal Not"\nscope: global\npara: areas\ntags: [obs]\n---\n\nOBSIDIAN_YAML_OK_55\n',
                    encoding="utf-8",
                    newline="\n",
                )

                sync_res = backend.brain.sync_from_vault()
                self.assertEqual(sync_res["imported"], 5)
                self.assertEqual(sync_res["skipped"], 1)
                self.assertTrue(sync_res["warnings"], msg="Expected warnings for unrecognized/malformed metadata")
                warn_text = " ".join(w["warning"] for w in sync_res["warnings"])
                self.assertIn("mystery_state", warn_text)
                self.assertIn("top_secret_tier", warn_text)
                self.assertIn("JSON", warn_text)

                # Verify exact IDs, scopes, statuses & visibilities preserved
                n_proj = backend.brain.get_note("avenox-proj-77", project="DemoA")
                self.assertEqual(n_proj["id"], "avenox-proj-77")
                self.assertEqual(n_proj["scope"], "project")
                self.assertEqual(n_proj["project"], "DemoA")
                self.assertEqual(n_proj["status"], "active")

                n_rej = backend.brain.get_note("avenox-rej-88")
                self.assertEqual(n_rej["id"], "avenox-rej-88")
                self.assertEqual(n_rej["status"], "rejected")

                n_priv = backend.brain.get_note("avenox-priv-99")
                self.assertEqual(n_priv["id"], "avenox-priv-99")
                self.assertEqual(n_priv["visibility"], "private")

                n_unk = backend.brain.get_note("avenox-unk-10")
                self.assertEqual(n_unk["id"], "avenox-unk-10")
                self.assertEqual(n_unk["status"], "stale")
                self.assertEqual(n_unk["visibility"], "private")

                # Verify Mock model receives ONLY allowed notes (and respects project boundary!)
                q_all = "AVENOX_PROJA_VISIBLE_77 AVENOX_REJECTED_SECRET_88 AVENOX_PRIVATE_SECRET_99 AVENOX_UNKNOWN_META_10 OBSIDIAN_YAML_OK_55"
                mp_a = _send_and_capture_mock_prompt(backend, "DemoA", q_all)
                mp_b = _send_and_capture_mock_prompt(backend, "DemoB", q_all)
                self.assertIn("AVENOX_PROJA_VISIBLE_77", mp_a)
                self.assertIn("OBSIDIAN_YAML_OK_55", mp_a)
                self.assertNotIn("AVENOX_REJECTED_SECRET_88", mp_a)
                self.assertNotIn("AVENOX_PRIVATE_SECRET_99", mp_a)
                self.assertNotIn("AVENOX_UNKNOWN_META_10", mp_a)
                self.assertNotIn("AVENOX_PROJA_VISIBLE_77", mp_b)
                self.assertIn("OBSIDIAN_YAML_OK_55", mp_b)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 5. Deep-section sentence windowing inside long sections
    # ------------------------------------------------------------------
    def test_05_deep_section_sentence_windowing_and_utf8_bounds(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_win", enabled=False)
            try:
                _mk_proj(backend, "WinProj")
                filler_tr = "Uygulama genel mimarisi modüler ve güvenilir biçimde tasarlanmıştır, günlük geliştirme akışı temizdir. " * 18
                doc = (
                    "## Giriş\nKısa özet paragrafı.\n\n"
                    "## Güvenlik ve Şifreleme\n"
                    + filler_tr
                    + "Özel kural: Yedekleme öncesi Türkçe şifreleme doğrulaması DEEP_SENTENCE_884 mutlaka çalışmalı.\n"
                )
                backend.brain.create_note(
                    title="Mimari Kılavuz",
                    content=doc,
                    para="areas",
                    scope="global",
                    slug="mimari-kilavuz",
                )
                backend.brain.create_note(
                    title="Kısa Not",
                    content="Kısa Türkçe özet SHORT_NOTE_42.",
                    para="resources",
                    scope="global",
                    slug="kisa-not",
                )

                # Long section end-sentence MUST reach Mock model along with heading & slug!
                mp = _send_and_capture_mock_prompt(backend, "WinProj", "Türkçe şifreleme doğrulaması DEEP_SENTENCE_884 nedir?")
                self.assertIn("DEEP_SENTENCE_884", mp)
                self.assertIn("Güvenlik ve Şifreleme", mp)
                self.assertIn("[[mimari-kilavuz]]", mp)

                # Tight byte budget MUST still deliver the matched sentence & never exceed max_bytes!
                blk_tight, st_tight = backend.brain.retrieve_context(
                    "DEEP_SENTENCE_884 şifreleme doğrulaması",
                    project="WinProj",
                    max_notes=1,
                    max_bytes=520,
                )
                self.assertLessEqual(len(blk_tight.encode("utf-8")), 520)
                self.assertIn("DEEP_SENTENCE_884", blk_tight)
                self.assertIn("[[mimari-kilavuz]]", blk_tight)

                # Short note MUST NOT be clipped
                blk_short, st_short = backend.brain.retrieve_context("SHORT_NOTE_42", project="WinProj", max_notes=1)
                self.assertIn("SHORT_NOTE_42", blk_short)
                self.assertFalse(st_short["notes"][0]["clipped"])
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 6. Automatic one-time FTS5 reindex on upgraded legacy vaults
    # ------------------------------------------------------------------
    def test_06_legacy_vault_auto_fts_reindex_once_and_mock_delivery(self):
        with tempfile.TemporaryDirectory() as td:
            prof_dir = Path(td) / "legacy_vault_prof"
            vault_dir = prof_dir / "second_brain"

            # Create a vault, then downgrade its SQLite FTS & drop brain_meta version to simulate v2.12!
            b_old = SecondBrain(vault_dir)
            n = b_old.create_note(
                title="Okuma Notu",
                content="Temiz Mimari kitabı kesinlikle okunmalı LEGACY_STEM_CANARY_66.",
                para="resources",
                scope="project",
                project="StemProj",
                slug="okuma-notu",
            )
            orig_id = n["id"]
            orig_updated = n["updated_at"]
            with b_old._tx() as conn:
                # Overwrite FTS entry with unstemmed v2.12 content (only 'kitabi', no 'kitap')
                conn.execute("UPDATE brain_fts SET norm_content=? WHERE note_id=?", ("temiz mimari kitabi kesinlikle okunmali legacy_stem_canary_66.", orig_id))
                conn.execute("DELETE FROM brain_meta WHERE key='fts_index_version'")
            b_old.close()

            # 1st open in v2.13.1 (via StudioBackend, NO manual sync_from_vault!)
            backend1 = StudioBackend(prof_dir, enabled=False)
            try:
                _mk_proj(backend1, "StemProj")
                self.assertTrue(backend1.brain.fts_rebuilt_on_init)
                self.assertEqual(backend1.brain.get_meta("fts_index_version"), str(FTS_INDEX_VERSION))

                # Note identity, content, scope & updated_at preserved untouched!
                n_after = backend1.brain.get_note(orig_id, project="StemProj")
                self.assertEqual(n_after["id"], orig_id)
                self.assertEqual(n_after["scope"], "project")
                self.assertEqual(n_after["project"], "StemProj")
                self.assertEqual(n_after["updated_at"], orig_updated)

                # Base query 'kitap' IMMEDIATELY finds 'kitabı' and delivers it to Mock model!
                mp = _send_and_capture_mock_prompt(backend1, "StemProj", "Hangi kitap okunmalı?")
                self.assertIn("LEGACY_STEM_CANARY_66", mp)
                self.assertIn("Temiz Mimari kitabı", mp)
            finally:
                backend1.close()

            # 2nd open MUST NOT redundantly reindex!
            b_reopen = SecondBrain(vault_dir)
            try:
                self.assertFalse(b_reopen.fts_rebuilt_on_init)
                blk2, _ = b_reopen.retrieve_context("kitap önerisi", project="StemProj")
                self.assertIn("LEGACY_STEM_CANARY_66", blk2)
            finally:
                b_reopen.close()

            # Simulate an interrupted/rolled-back upgrade (FTS empty & fts_index_version cleared) -> next open recovers!
            conn_raw = sqlite3.connect(vault_dir / "index.sqlite")
            try:
                conn_raw.execute("DELETE FROM brain_fts")
                conn_raw.execute("DELETE FROM brain_meta WHERE key='fts_index_version'")
                conn_raw.commit()
            finally:
                conn_raw.close()
            b_recover = SecondBrain(vault_dir)
            try:
                self.assertTrue(b_recover.fts_rebuilt_on_init)
                blk_rec, _ = b_recover.retrieve_context("kitap önerisi", project="StemProj")
                self.assertIn("LEGACY_STEM_CANARY_66", blk_rec)
            finally:
                b_recover.close()


if __name__ == "__main__":
    unittest.main()
