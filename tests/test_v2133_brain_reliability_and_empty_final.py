"""End-to-end reliability & Mock-model tests for v2.13.3-dev.1:
1. Legacy mixed-project note quarantined on upgrade AND ZIP restore (never leaks Project B into Project A Mock model)
2. Broken external Obsidian edit quarantines stale indexed content until repaired (warning + Mock model check + recovery)
3. Legacy shortened Avenox `supersedes` repaired automatically on upgrade (no redundant work on 2nd open) + chain/ambiguous/cycle tests
4. Honest chat-harvest counters (`attempted`, `succeeded`, `failed`, `pending`, `stopped_on_error`) & retry recovery + UI warning wiring
5. Empty & whitespace-only `final` tool calls rejected/recovered (never falsely completed); valid `final` still completes cleanly
"""
from __future__ import annotations

from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from polyoffice import __version__
from polyoffice.budget_guard import ExecutionConsent, ProviderKind
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.second_brain import METADATA_PARSER_VERSION, SecondBrain
from polyoffice.web_server import StudioBackend, restore_safe_profile_zip


REPO_ROOT = Path(__file__).resolve().parent.parent


def _mk_proj(backend: StudioBackend, name: str) -> None:
    backend.office_actor.call(lambda o: (o.create_project(name, 2), o.seed_base(name))[0])


def _send_and_capture_mock_brain_prefix(backend: StudioBackend, project: str, prompt_text: str) -> str:
    """Send a real chat message and return ONLY the injected Second Brain context delivered to Mock."""
    seen: list[str] = []
    orig = backend.registry._adapters[ProviderKind.MOCK]
    backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(
        responder=lambda profile, req: (seen.append(req.prompt), "Tamam.")[1]
    )
    try:
        chat = backend.create_chat({"project": project, "title": "Spy", "mode": "chat"})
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
            raise AssertionError("Mock adapter did not receive turn")
        full = seen[0]
        return full.split("### KULLANICI MESAJI")[0] if "### KULLANICI MESAJI" in full else ""
    finally:
        backend.registry._adapters[ProviderKind.MOCK] = orig


class TestV2133BrainReliabilityAndEmptyFinal(unittest.TestCase):
    def test_version_v2133(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 13, 3), msg=__version__)

    # ------------------------------------------------------------------
    # 1. Legacy mixed-project note quarantined on upgrade & ZIP restore
    # ------------------------------------------------------------------
    def test_01_legacy_mixed_project_note_quarantined_on_upgrade_and_zip_restore(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            prof_dir = root / "legacy_mixed_prof"
            dst_dir = root / "restored_mixed_prof"

            # Create a legacy mixed-project note simulating v2.13.1 slug collision (`Proj A` holding `Proj-A` bullet)
            b0 = StudioBackend(prof_dir, enabled=False)
            try:
                _mk_proj(b0, "Proj A")
                _mk_proj(b0, "Proj-A")
                mixed = b0.brain.create_note(
                    title="Proj A — Proje Tercihleri",
                    content=(
                        "Otomatik 2. Beyin düğümü.\n\n"
                        "- Bu projede her zaman katı tip LEGACY_PROJA_PREF_11 tercih ediyorum _(2026-06-01 · preference · proje:Proj A)_\n"
                        "- Bu projede her zaman gevşek tip LEGACY_PROJB_LEAK_22 tercih ediyorum _(2026-06-02 · preference · proje:Proj-A)_"
                    ),
                    para="projects",
                    scope="project",
                    project="Proj A",
                    slug="proj-a-tercihler",
                    pinned=True,
                )
                # Force legacy DB state: status='active', metadata_parser_version absent (pre-v2.13.3)
                with b0.brain._tx() as conn:
                    conn.execute("UPDATE brain_note SET status='active' WHERE id=?", (mixed["id"],))
                    conn.execute("DELETE FROM brain_meta WHERE key='metadata_parser_version'")
                zip_bytes, _ = b0.export_safe_profile_zip()
            finally:
                b0.close()

            # A) Direct upgrade open in v2.13.3 -> mixed note stays readable in UI, flagged in hygiene,
            #    and NEVER leaks Project B (or mixed content) to EITHER project's Mock model!
            b1 = StudioBackend(prof_dir, enabled=False)
            try:
                inspected = b1.brain.get_note("proj-a-tercihler", project="Proj A")
                self.assertEqual(inspected["status"], "stale")
                self.assertIn("LEGACY_PROJB_LEAK_22", inspected["content"])  # preserved for user inspection!

                hyg = b1.brain.hygiene_report(project="Proj A")
                flagged = {f["slug"]: f["reasons"] for f in hyg["flagged"]}
                self.assertIn("karisik_proje_kaydi", flagged.get("proj-a-tercihler", []))

                mp_a = _send_and_capture_mock_brain_prefix(b1, "Proj A", "LEGACY_PROJA_PREF_11 LEGACY_PROJB_LEAK_22 tip tercihi")
                mp_b = _send_and_capture_mock_brain_prefix(b1, "Proj-A", "LEGACY_PROJA_PREF_11 LEGACY_PROJB_LEAK_22 tip tercihi")
                self.assertNotIn("LEGACY_PROJB_LEAK_22", mp_a)
                self.assertNotIn("LEGACY_PROJA_PREF_11", mp_b)
                self.assertNotIn("LEGACY_PROJB_LEAK_22", mp_b)
            finally:
                b1.close()

            # B) Profile ZIP restore -> ALSO quarantines mixed note automatically, ZERO leak to Mock models!
            restore_safe_profile_zip(zip_bytes, dst_dir)
            b2 = StudioBackend(dst_dir, enabled=False)
            try:
                inspected2 = b2.brain.get_note("proj-a-tercihler", project="Proj A")
                self.assertEqual(inspected2["status"], "stale")
                mp_a2 = _send_and_capture_mock_brain_prefix(b2, "Proj A", "LEGACY_PROJB_LEAK_22 tip tercihi")
                mp_b2 = _send_and_capture_mock_brain_prefix(b2, "Proj-A", "LEGACY_PROJA_PREF_11 tip tercihi")
                self.assertNotIn("LEGACY_PROJB_LEAK_22", mp_a2)
                self.assertNotIn("LEGACY_PROJA_PREF_11", mp_b2)
            finally:
                b2.close()

    # ------------------------------------------------------------------
    # 2. Broken external Obsidian edit quarantines stale text until fixed
    # ------------------------------------------------------------------
    def test_02_broken_obsidian_sync_quarantines_stale_content_and_recovers_on_repair(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_sync", enabled=False)
            try:
                _mk_proj(backend, "SyncProj")
                note = backend.brain.create_note(
                    title="Mimari Rehber",
                    content="STALE_CONTENT_V1_CANARY eski geçerli içerik.",
                    para="areas",
                    scope="global",
                    slug="mimari-rehber",
                )
                md_file = backend.brain.vault_dir / note["file_rel"]

                # Initially Mock model receives v1
                mp1 = _send_and_capture_mock_brain_prefix(backend, "SyncProj", "Mimari rehber STALE_CONTENT_V1_CANARY nedir?")
                self.assertIn("STALE_CONTENT_V1_CANARY", mp1)

                # Corrupt frontmatter externally (broken JSON frontmatter)
                md_file.write_text(
                    '---\n{"id": "mimari-rehber", BROKEN_JSON\n---\n\nTamamen bozuk düzenleme.\n',
                    encoding="utf-8",
                    newline="\n",
                )
                sync_bad = backend.brain.sync_from_vault()
                self.assertEqual(sync_bad["skipped"], 1)
                self.assertTrue(sync_bad["warnings"], msg="Expected sync warning for broken file")

                # Last valid copy stays inspectable in UI, flagged in hygiene, and EXCLUDED from Mock model!
                ui_copy = backend.brain.get_note("mimari-rehber")
                self.assertIn("STALE_CONTENT_V1_CANARY", ui_copy["content"])
                self.assertEqual(ui_copy["status"], "stale")
                hyg = backend.brain.hygiene_report()
                self.assertIn("kaynak_dosya_bozuk", {f["slug"]: f["reasons"] for f in hyg["flagged"]}.get("mimari-rehber", []))

                mp_broken = _send_and_capture_mock_brain_prefix(backend, "SyncProj", "Mimari rehber STALE_CONTENT_V1_CANARY nedir?")
                self.assertNotIn("STALE_CONTENT_V1_CANARY", mp_broken)

                # Repair the Markdown file externally with fresh v2 content -> sync restores active & delivers ONLY v2!
                md_file.write_text(
                    f'---\nid: {note["id"]}\nslug: mimari-rehber\ntitle: "Mimari Rehber"\npara: areas\nscope: global\nstatus: active\n---\n\n'
                    "FRESH_CONTENT_V2_CANARY onarılmış güncel içerik.\n",
                    encoding="utf-8",
                    newline="\n",
                )
                sync_ok = backend.brain.sync_from_vault()
                self.assertEqual(sync_ok["updated"], 1)
                self.assertEqual(backend.brain.get_note("mimari-rehber")["status"], "active")

                mp_fixed = _send_and_capture_mock_brain_prefix(
                    backend, "SyncProj", "Mimari rehber STALE_CONTENT_V1_CANARY FRESH_CONTENT_V2_CANARY"
                )
                self.assertIn("FRESH_CONTENT_V2_CANARY", mp_fixed)
                self.assertNotIn("STALE_CONTENT_V1_CANARY", mp_fixed)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 3. Legacy Avenox supersedes upgrade migration + chain / ambiguous / cycle
    # ------------------------------------------------------------------
    def test_03_legacy_avenox_supersedes_upgrade_chain_ambiguous_and_cycle(self):
        with tempfile.TemporaryDirectory() as td:
            prof_dir = Path(td) / "prof_mig"
            areas = prof_dir / "second_brain" / "20_Areas"
            projs = prof_dir / "second_brain" / "10_Projects"

            # Seed an upgraded vault simulating v2.13.1 where SQLite stored shortened `supersedes='old-plan'`
            # while `.md` on disk holds `supersedes: ["20_Areas/old-plan.md"]` and matching sha256!
            b0 = SecondBrain(prof_dir / "second_brain")
            (areas / "old-plan.md").write_text(
                '---\n{"id":"pref-v1","status":"active","visibility":"internal"}\n---\n\n# Plan v1\nCHAIN_V1_OBSOLETE\n',
                encoding="utf-8",
                newline="\n",
            )
            (areas / "mid-plan.md").write_text(
                '---\n{"id":"pref-v2","status":"active","visibility":"internal","supersedes":["20_Areas/old-plan.md"]}\n---\n\n# Plan v2\nCHAIN_V2_OBSOLETE\n',
                encoding="utf-8",
                newline="\n",
            )
            (areas / "new-plan.md").write_text(
                '---\n{"id":"pref-v3","status":"active","visibility":"internal","supersedes":["20_Areas/mid-plan.md"]}\n---\n\n# Plan v3\nCHAIN_V3_CURRENT\n',
                encoding="utf-8",
                newline="\n",
            )
            b0.sync_from_vault()
            # Simulate legacy v2.13.1 broken DB projection (shortened supersedes + no metadata_parser_version)
            with b0._tx() as conn:
                conn.execute("UPDATE brain_note SET supersedes='old-plan' WHERE id='pref-v2'")
                conn.execute("UPDATE brain_note SET supersedes='mid-plan' WHERE id='pref-v3'")
                conn.execute("DELETE FROM brain_meta WHERE key='metadata_parser_version'")
            b0.close()

            # 1st open in v2.13.3 WITHOUT touching `.md` files -> auto-migrates metadata ONCE!
            backend = StudioBackend(prof_dir, enabled=False)
            try:
                _mk_proj(backend, "MigProj")
                self.assertTrue(backend.brain.metadata_migrated_on_init)
                self.assertEqual(backend.brain.get_meta("metadata_parser_version"), str(METADATA_PARSER_VERSION))

                # Linear chain v3 -> v2 -> v1: ONLY v3 reaches Mock model!
                mp_chain = _send_and_capture_mock_brain_prefix(
                    backend, "MigProj", "CHAIN_V1_OBSOLETE CHAIN_V2_OBSOLETE CHAIN_V3_CURRENT"
                )
                self.assertIn("CHAIN_V3_CURRENT", mp_chain)
                self.assertNotIn("CHAIN_V2_OBSOLETE", mp_chain)
                self.assertNotIn("CHAIN_V1_OBSOLETE", mp_chain)

                # Add mutual cycle (A <-> B) and ambiguous basename (dup.md in two folders)
                (areas / "cyc-a.md").write_text(
                    '---\n{"id":"cyc-a","status":"active","visibility":"internal","supersedes":["cyc-b"]}\n---\n\n# Cyc A\nCYCLE_NOTE_A_77\n',
                    encoding="utf-8",
                    newline="\n",
                )
                (areas / "cyc-b.md").write_text(
                    '---\n{"id":"cyc-b","status":"active","visibility":"internal","supersedes":["cyc-a"]}\n---\n\n# Cyc B\nCYCLE_NOTE_B_88\n',
                    encoding="utf-8",
                    newline="\n",
                )
                (areas / "dup.md").write_text(
                    '---\n{"id":"dup-1","status":"active","visibility":"internal"}\n---\n\n# Dup 1\nAMBIG_DUP_1\n',
                    encoding="utf-8",
                    newline="\n",
                )
                (projs / "dup.md").write_text(
                    '---\n{"id":"dup-2","status":"active","visibility":"internal"}\n---\n\n# Dup 2\nAMBIG_DUP_2\n',
                    encoding="utf-8",
                    newline="\n",
                )
                (areas / "dup-ref.md").write_text(
                    '---\n{"id":"dup-ref","status":"active","visibility":"internal","supersedes":["dup.md"]}\n---\n\n# Dup Ref\nAMBIG_REF\n',
                    encoding="utf-8",
                    newline="\n",
                )
                sync_res = backend.brain.sync_from_vault()
                hyg = backend.brain.hygiene_report(project="MigProj")
                issue_reasons = {i["reason"] for i in hyg["supersedes_issues"]}
                self.assertIn("dongusel_supersedes", issue_reasons)
                self.assertIn("belirsiz_supersedes_referansi", issue_reasons)
                self.assertTrue(any("Döngüsel" in w["warning"] for w in sync_res["warnings"]))

                # Cycle members MUST NOT silently vanish — both stay visible until user resolves the cycle!
                mp_cyc = _send_and_capture_mock_brain_prefix(backend, "MigProj", "CYCLE_NOTE_A_77 CYCLE_NOTE_B_88")
                self.assertIn("CYCLE_NOTE_A_77", mp_cyc)
                self.assertIn("CYCLE_NOTE_B_88", mp_cyc)
            finally:
                backend.close()

            # 2nd open MUST NOT redundantly re-migrate!
            b_reopen = SecondBrain(prof_dir / "second_brain")
            try:
                self.assertFalse(b_reopen.metadata_migrated_on_init)
            finally:
                b_reopen.close()

    # ------------------------------------------------------------------
    # 4. Honest harvest counters on partial failure & UI error handling
    # ------------------------------------------------------------------
    def test_04_harvest_stopped_counts_retry_and_ui_warning_wiring(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_harv", enabled=False)
            try:
                _mk_proj(backend, "HarvProj")
                cid = backend.create_chat({"project": "HarvProj", "title": "3 Msgs", "mode": "chat"})["id"]
                backend.memory.add_message(cid, project="HarvProj", role="user", content="Bu projede her zaman kısa yanıt HARV_M1 tercih ediyorum.")
                backend.memory.add_message(cid, project="HarvProj", role="user", content="Projemde mimari olarak Rust HARV_M2 kullanacağım.")
                backend.memory.add_message(cid, project="HarvProj", role="user", content="Bu projede sade tasarım HARV_M3 hoşuma gitti.")

                # Fail on 1st write -> stops at message 1: attempted=1, succeeded=0, failed=1, pending=3!
                orig_create = backend.brain.create_note
                hit = {"n": 0}

                def fail_first(*a, **kw):
                    hit["n"] += 1
                    if hit["n"] == 1:
                        raise OSError("Simulated write error on msg #1")
                    return orig_create(*a, **kw)

                with patch.object(backend.brain, "create_note", side_effect=fail_first):
                    r1 = backend.brain_harvest_chats(project="HarvProj")

                self.assertTrue(r1["stopped_on_error"])
                self.assertEqual(r1["attempted_messages"], 1)
                self.assertEqual(r1["succeeded_messages"], 0)
                self.assertEqual(r1["scanned_messages"], 0)
                self.assertEqual(r1["failed_messages"], 1)
                self.assertEqual(r1["pending_messages"], 3)
                self.assertTrue(r1["has_more"])
                self.assertTrue(r1["errors"])

                # Retry completes all 3 messages exactly once!
                r2 = backend.brain_harvest_chats(project="HarvProj")
                self.assertFalse(r2["stopped_on_error"])
                self.assertEqual(r2["attempted_messages"], 3)
                self.assertEqual(r2["succeeded_messages"], 3)
                self.assertEqual(r2["failed_messages"], 0)
                self.assertEqual(r2["pending_messages"], 0)
                self.assertFalse(r2["has_more"])

                mp = _send_and_capture_mock_brain_prefix(backend, "HarvProj", "HARV_M1 HARV_M2 HARV_M3 tercih mimari tasarım")
                self.assertIn("HARV_M1", mp)
                self.assertIn("HARV_M2", mp)
                self.assertIn("HARV_M3", mp)
            finally:
                backend.close()

        # Verify app.js harvest handler surfaces stopped_on_error / failed_messages as 'warn' instead of 'ok'
        app_js = (REPO_ROOT / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8")
        self.assertIn("res.stopped_on_error || failCnt > 0", app_js)
        self.assertIn("res.pending_messages", app_js)

    # ------------------------------------------------------------------
    # 5. Empty & whitespace-only `final` tool calls rejected/recovered
    # ------------------------------------------------------------------
    def test_05_empty_and_whitespace_final_never_falsely_complete(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_fin", enabled=False)
            try:
                _mk_proj(backend, "FinProj")
                acc = next(a for a in backend.all_accounts() if a.id == "mock-local")
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"mock-local"}),
                    confirmed_by_user=True,
                    expires_at=time.time() + 300,
                )

                # A) Empty args `{"tool":"final","args":{}}` repeatedly -> MUST stop with protocol_error, NOT completed!
                calls_empty = {"n": 0}

                def empty_final_resp(profile, req):
                    calls_empty["n"] += 1
                    return '<<<TOOL_CALL>>>\n{"tool":"final","args":{}}\n<<<END_TOOL_CALL>>>'

                backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=empty_final_resp)
                res_empty = backend.agent_runner.run(
                    account=acc,
                    model="mock-coder",
                    effort="low",
                    project="FinProj",
                    user_prompt="Proje durumunu kontrol et",
                    consent=consent,
                    max_steps=4,
                )
                self.assertEqual(res_empty.stopped_reason, "protocol_error")
                self.assertEqual(len(res_empty.steps), 0)
                self.assertIn("empty_final", res_empty.text)
                self.assertEqual(calls_empty["n"], 3)  # 1 initial + 2 bounded recovery attempts

                # B) Whitespace-only `final.args.answer` on turn 1, recovers with valid answer on turn 2!
                calls_ws = {"n": 0}

                def ws_then_valid_resp(profile, req):
                    calls_ws["n"] += 1
                    if calls_ws["n"] == 1:
                        return '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"   \\n\\t  "}}\n<<<END_TOOL_CALL>>>'
                    return '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"Doğrulama tamamlandı: temiz."}}\n<<<END_TOOL_CALL>>>'

                backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=ws_then_valid_resp)
                res_ws = backend.agent_runner.run(
                    account=acc,
                    model="mock-coder",
                    effort="low",
                    project="FinProj",
                    user_prompt="Özet ver",
                    consent=consent,
                    max_steps=4,
                )
                self.assertEqual(res_ws.stopped_reason, "completed")
                self.assertEqual(calls_ws["n"], 2)
                self.assertIn("Doğrulama tamamlandı", res_ws.text)

                # C) Valid `final` works on first turn cleanly
                backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(
                    responder=lambda profile, req: '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"Hazır yanıt."}}\n<<<END_TOOL_CALL>>>'
                )
                res_ok = backend.agent_runner.run(
                    account=acc,
                    model="mock-coder",
                    effort="low",
                    project="FinProj",
                    user_prompt="Kısa yanıt ver",
                    consent=consent,
                    max_steps=4,
                )
                self.assertEqual(res_ok.stopped_reason, "completed")
                self.assertEqual(res_ok.text, "Hazır yanıt.")
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
