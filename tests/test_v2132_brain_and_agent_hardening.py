"""End-to-end & Mock-model verification tests for v2.13.2-dev.1 audit findings:
1. Slug-colliding project names (`AI Lab` vs `AI-Lab`) stay strictly isolated across search, Roadmap, Mock model & ZIP restore
2. Transient write failure recovery (cursor + seen safety, partial multi-sentence retry) & concurrent thread capture safety
3. Past-chat harvest decision reversion (`SQLite -> PostgreSQL -> SQLite`, verbatim & paraphrased) + replay idempotency
4. Agent `brain_read` enforces identical model-visibility rules (blocks private/rejected/stale/archived/superseded; UI still reads)
5. Avenox `supersedes` resolution by vault-relative POSIX path & ID (even when ID != filename) + fail-closed ambiguous basename warning
6. Agent mixed valid `final` + truncated/malformed sibling tool call NEVER silently completes with 0 tools
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from polyoffice import __version__
from polyoffice.agent_runtime import AgentToolRegistry, UniversalAgentRunner
from polyoffice.budget_guard import ExecutionConsent, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioBackend, restore_safe_profile_zip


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


class TestV2132BrainAndAgentHardening(unittest.TestCase):
    def test_version_v2132(self):
        ver = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(ver, (2, 13, 2), msg=__version__)

    # ------------------------------------------------------------------
    # 1. Slug-colliding project names stay isolated (+ ZIP restore + legacy hygiene)
    # ------------------------------------------------------------------
    def test_01_slug_colliding_projects_isolated_across_search_roadmap_mock_and_zip(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "src"
            dst_dir = root / "restored"
            backend = StudioBackend(src_dir, enabled=False)
            try:
                # Both "AI Lab" and "AI-Lab" normalize to identical slug base "ai-lab"!
                _mk_proj(backend, "AI Lab")
                _mk_proj(backend, "AI-Lab")

                c1 = backend.brain.auto_capture_from_turn(
                    "Bu projede her zaman katı tip koruması COLLIDE_A_111 tercih ediyorum.",
                    project="AI Lab",
                )
                c2 = backend.brain.auto_capture_from_turn(
                    "Bu projede her zaman dinamik prototipleme COLLIDE_B_222 tercih ediyorum.",
                    project="AI-Lab",
                )
                self.assertEqual(c1["captured"], 1)
                self.assertEqual(c2["captured"], 1)
                self.assertNotEqual(c1["notes"][0]["id"], c2["notes"][0]["id"])
                self.assertNotEqual(c1["notes"][0]["slug"], c2["notes"][0]["slug"])

                # Search & Roadmap isolation
                s_a = " ".join(n["content"] for n in backend.brain.list_notes(project="AI Lab", active_only=True))
                s_b = " ".join(n["content"] for n in backend.brain.list_notes(project="AI-Lab", active_only=True))
                self.assertIn("COLLIDE_A_111", s_a)
                self.assertNotIn("COLLIDE_B_222", s_a)
                self.assertIn("COLLIDE_B_222", s_b)
                self.assertNotIn("COLLIDE_A_111", s_b)

                rm_a = {r["slug"] for r in backend.brain.roadmap_entries(project="AI Lab")}
                rm_b = {r["slug"] for r in backend.brain.roadmap_entries(project="AI-Lab")}
                self.assertIn(c1["notes"][0]["slug"], rm_a)
                self.assertNotIn(c2["notes"][0]["slug"], rm_a)
                self.assertIn(c2["notes"][0]["slug"], rm_b)
                self.assertNotIn(c1["notes"][0]["slug"], rm_b)

                # Mock model context isolation
                mp_a = _send_and_capture_mock_brain_prefix(backend, "AI Lab", "Tip koruması tercihimiz neydi?")
                mp_b = _send_and_capture_mock_brain_prefix(backend, "AI-Lab", "Prototipleme tercihimiz neydi?")
                self.assertIn("COLLIDE_A_111", mp_a)
                self.assertNotIn("COLLIDE_B_222", mp_a)
                self.assertIn("COLLIDE_B_222", mp_b)
                self.assertNotIn("COLLIDE_A_111", mp_b)

                # Legacy mixed-project note is flagged in hygiene_report for user review
                mixed = backend.brain.create_note(
                    title="Karışık Eski Not",
                    content="- Eski satır _(2026-01-01 · preference · proje:AI Lab)_\n- Sızan satır _(2026-01-02 · preference · proje:AI-Lab)_",
                    para="projects",
                    scope="project",
                    project="AI Lab",
                    slug="karisik-eski-not",
                )
                hyg = backend.brain.hygiene_report(project="AI Lab")
                flagged_map = {f["id"]: f["reasons"] for f in hyg["flagged"]}
                self.assertIn("karisik_proje_kaydi", flagged_map.get(mixed["id"], []))

                # Profile ZIP export -> restore preserves exact isolation & Mock model context!
                zip_bytes, _ = backend.export_safe_profile_zip()
            finally:
                backend.close()

            restore_safe_profile_zip(zip_bytes, dst_dir)
            restored = StudioBackend(dst_dir, enabled=False)
            try:
                mp_a2 = _send_and_capture_mock_brain_prefix(restored, "AI Lab", "Tip koruması tercihimiz neydi?")
                mp_b2 = _send_and_capture_mock_brain_prefix(restored, "AI-Lab", "Prototipleme tercihimiz neydi?")
                self.assertIn("COLLIDE_A_111", mp_a2)
                self.assertNotIn("COLLIDE_B_222", mp_a2)
                self.assertIn("COLLIDE_B_222", mp_b2)
                self.assertNotIn("COLLIDE_A_111", mp_b2)
            finally:
                restored.close()

    # ------------------------------------------------------------------
    # 2. Transient write failure recovery, partial retry & concurrent safety
    # ------------------------------------------------------------------
    def test_02_transient_write_failure_recovery_partial_retry_and_concurrency(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof", enabled=False)
            try:
                _mk_proj(backend, "RetryProj")
                chat = backend.create_chat({"project": "RetryProj", "title": "Transient", "mode": "chat"})
                cid = chat["id"]

                # Message with TWO distinct capture items (preference + decision) to test partial failure & retry!
                backend.memory.add_message(
                    cid,
                    project="RetryProj",
                    role="user",
                    content=(
                        "Bu projede her zaman kısa yanıtlar TRANSIENT_PREF_11 tercih ediyorum. "
                        "Projemde mimari olarak Rust TRANSIENT_DEC_22 kullanacağım."
                    ),
                )

                # Fail on 1st write completely -> cursor must NOT skip, message must NOT be marked seen!
                orig_create = backend.brain.create_note
                call_n = {"n": 0}

                def fail_first_only(*args, **kwargs):
                    call_n["n"] += 1
                    if call_n["n"] == 1:
                        raise OSError("Simulated transient disk error #1")
                    return orig_create(*args, **kwargs)

                with patch.object(backend.brain, "create_note", side_effect=fail_first_only):
                    r1 = backend.brain_harvest_chats(project="RetryProj")
                self.assertEqual(r1["failed_messages"], 1)
                self.assertTrue(r1["has_more"])
                # Second sentence (decision) succeeded while first (preference) failed -> partial state!
                self.assertEqual(r1["captured"], 1)

                # Retry harvest cleanly -> MUST complete the missing preference WITHOUT duplicating the already-saved decision!
                r2 = backend.brain_harvest_chats(project="RetryProj")
                self.assertEqual(r2["failed_messages"], 0)
                self.assertEqual(r2["captured"], 1)
                self.assertFalse(r2["has_more"])

                pref_note = backend.brain.get_note("retryproj-tercihler", project="RetryProj")
                dec_note = backend.brain.get_note("retryproj-kararlar", project="RetryProj")
                self.assertEqual(pref_note["content"].count("TRANSIENT_PREF_11"), 1)
                self.assertEqual(dec_note["content"].count("TRANSIENT_DEC_22"), 1)

                # Verify Mock model receives BOTH recovered items!
                mp = _send_and_capture_mock_brain_prefix(backend, "RetryProj", "Yanıt ve Rust mimari kararımız neydi?")
                self.assertIn("TRANSIENT_PREF_11", mp)
                self.assertIn("TRANSIENT_DEC_22", mp)

                # Concurrent captures targeting the SAME hub note MUST preserve BOTH preferences (zero lost updates)!
                orig_upd = backend.brain.update_note

                def slow_update(*args, **kwargs):
                    time.sleep(0.03)
                    return orig_upd(*args, **kwargs)

                barrier = threading.Barrier(2)
                results: list[dict] = []

                def worker(marker: str) -> None:
                    barrier.wait()
                    results.append(
                        backend.brain.auto_capture_from_turn(
                            f"Bu projede her zaman net testler {marker} tercih ediyorum.",
                            project="RetryProj",
                        )
                    )

                with patch.object(backend.brain, "update_note", side_effect=slow_update):
                    t1 = threading.Thread(target=worker, args=("CONC_ALPHA_33",))
                    t2 = threading.Thread(target=worker, args=("CONC_BETA_44",))
                    t1.start()
                    t2.start()
                    t1.join(timeout=10)
                    t2.join(timeout=10)

                merged = backend.brain.get_note("retryproj-tercihler", project="RetryProj")["content"]
                self.assertIn("CONC_ALPHA_33", merged)
                self.assertIn("CONC_BETA_44", merged)
                mp_conc = _send_and_capture_mock_brain_prefix(backend, "RetryProj", "Net test tercihlerimiz neler?")
                self.assertIn("CONC_ALPHA_33", mp_conc)
                self.assertIn("CONC_BETA_44", mp_conc)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 3. Past-chat harvest decision reversion (A -> B -> A)
    # ------------------------------------------------------------------
    def test_03_harvest_decision_reversion_a_b_a_exact_and_paraphrased(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_aba", enabled=False)
            try:
                _mk_proj(backend, "RevExact")
                _mk_proj(backend, "RevPara")
                c_ex = backend.create_chat({"project": "RevExact", "title": "Exact ABA", "mode": "chat"})["id"]
                c_pa = backend.create_chat({"project": "RevPara", "title": "Para ABA", "mode": "chat"})["id"]

                t1 = int(time.mktime((2026, 2, 1, 10, 0, 0, 0, 0, -1)))
                t2 = int(time.mktime((2026, 4, 1, 10, 0, 0, 0, 0, -1)))
                t3 = int(time.mktime((2026, 6, 1, 10, 0, 0, 0, 0, -1)))
                t0 = int(time.mktime((2026, 1, 1, 10, 0, 0, 0, 0, -1)))

                # Exact verbatim A -> B -> A
                m1 = backend.memory.add_message(c_ex, project="RevExact", role="user", content="Projemde SQLite kullanacağım.")
                m2 = backend.memory.add_message(c_ex, project="RevExact", role="user", content="Projemde PostgreSQL kullanacağım.")
                m3 = backend.memory.add_message(c_ex, project="RevExact", role="user", content="Projemde SQLite kullanacağım.")
                with backend.memory._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t1, m1["id"]))
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t2, m2["id"]))
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t3, m3["id"]))

                backend.brain_harvest_chats(project="RevExact")
                mp_ex = _send_and_capture_mock_brain_prefix(backend, "RevExact", "Veritabanı kararımız neydi?")
                self.assertIn("Projemde SQLite kullanacağım", mp_ex)
                self.assertNotIn("Projemde PostgreSQL kullanacağım", mp_ex)

                # Re-scanning & inserting an even OLDER PostgreSQL message (t0) MUST NOT overwrite active SQLite (t3)!
                backend.brain_harvest_chats(project="RevExact", reset_cursor=True)
                m0 = backend.memory.add_message(c_ex, project="RevExact", role="user", content="Projemde PostgreSQL kullanacağım.")
                with backend.memory._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t0, m0["id"]))
                backend.brain_harvest_chats(project="RevExact", reset_cursor=True)
                mp_ex2 = _send_and_capture_mock_brain_prefix(backend, "RevExact", "Veritabanı kararımız neydi?")
                self.assertIn("Projemde SQLite kullanacağım", mp_ex2)
                self.assertNotIn("Projemde PostgreSQL kullanacağım", mp_ex2)

                # Paraphrased A -> B -> A
                p1 = backend.memory.add_message(c_pa, project="RevPara", role="user", content="Projemde SQLite kullanacağım.")
                p2 = backend.memory.add_message(c_pa, project="RevPara", role="user", content="Artık PostgreSQL kullanacağım.")
                p3 = backend.memory.add_message(c_pa, project="RevPara", role="user", content="PostgreSQL yerine tekrar SQLite kullanacağım.")
                with backend.memory._tx() as conn:
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t1, p1["id"]))
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t2, p2["id"]))
                    conn.execute("UPDATE chat_message SET created_at=? WHERE id=?", (t3, p3["id"]))

                backend.brain_harvest_chats(project="RevPara")
                mp_pa = _send_and_capture_mock_brain_prefix(backend, "RevPara", "Veritabanı kararımız neydi?")
                self.assertIn("tekrar SQLite kullanacağım", mp_pa)
                self.assertNotIn("Artık PostgreSQL kullanacağım", mp_pa)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 4. Agent `brain_read` enforces identical model-visibility rules
    # ------------------------------------------------------------------
    def test_04_agent_brain_read_enforces_visibility_status_and_superseded_rules(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            brain = SecondBrain(root / "brain")
            pc_fs = PCFilesystemGuard(root / "fs.sqlite")
            try:
                n_ok = brain.create_note(title="Açık Not", content="AGENT_ALLOWED_OK_1", para="areas", scope="global", slug="acik-not")
                n_priv = brain.create_note(title="Özel Not", content="AGENT_PRIVATE_BLOCK_2", para="areas", scope="global", slug="ozel-not", visibility="private")
                n_rej = brain.create_note(title="Reddedilen", content="AGENT_REJECTED_BLOCK_3", para="areas", scope="global", slug="red-not", status="rejected")
                n_stale = brain.create_note(title="Eski Not", content="AGENT_STALE_BLOCK_4", para="areas", scope="global", slug="eski-not", status="stale")
                n_arch = brain.create_note(title="Arşiv Not", content="AGENT_ARCH_BLOCK_5", para="archives", scope="global", slug="arsiv-not")
                n_old = brain.create_note(title="Devre Dışı Not", content="AGENT_SUPERSEDED_BLOCK_6", para="areas", scope="global", slug="devre-disi")
                brain.create_note(title="Güncel Yerine Geçen", content="Yeni standart.", para="areas", scope="global", slug="guncel-not", supersedes="devre-disi")
                n_other = brain.create_note(title="Diğer Proje", content="AGENT_OTHER_PROJ_7", para="projects", scope="project", project="ProjB", slug="diger-proje")

                # Human user can STILL open private/rejected/stale/archived notes manually in UI (`model_visible_only=False`)
                self.assertEqual(brain.get_note("ozel-not")["id"], n_priv["id"])
                self.assertEqual(brain.get_note("red-not")["id"], n_rej["id"])

                # Agent tool `brain_read` MUST allow `acik-not` and BLOCK all non-eligible / out-of-scope notes!
                tools = AgentToolRegistry(pc_fs, brain)
                ok_allowed, res_ok, _ = tools.execute(
                    "brain_read", {"slug": n_ok["slug"]}, project="ProjA", run_id="r1", model="mock", account_label="Mock", use_brain=True
                )
                self.assertTrue(ok_allowed)
                self.assertIn("AGENT_ALLOWED_OK_1", res_ok["note"]["content"])

                for blocked_slug, forbidden_marker in (
                    (n_priv["slug"], "AGENT_PRIVATE_BLOCK_2"),
                    (n_rej["slug"], "AGENT_REJECTED_BLOCK_3"),
                    (n_stale["slug"], "AGENT_STALE_BLOCK_4"),
                    (n_arch["slug"], "AGENT_ARCH_BLOCK_5"),
                    (n_old["slug"], "AGENT_SUPERSEDED_BLOCK_6"),
                    (n_other["slug"], "AGENT_OTHER_PROJ_7"),
                ):
                    ok_b, res_b, _ = tools.execute(
                        "brain_read", {"slug": blocked_slug}, project="ProjA", run_id="r1", model="mock", account_label="Mock", use_brain=True
                    )
                    self.assertFalse(ok_b, msg=f"Agent brain_read should have blocked {blocked_slug!r}")
                    self.assertNotIn(forbidden_marker, json.dumps(res_b, ensure_ascii=False))
            finally:
                pc_fs.close()
                brain.close()

    # ------------------------------------------------------------------
    # 5. Avenox vault-relative path `supersedes` & ambiguous basename guard
    # ------------------------------------------------------------------
    def test_05_avenox_relative_path_supersedes_and_ambiguous_basename_warning(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_sup", enabled=False)
            try:
                _mk_proj(backend, "SupProj")
                areas = backend.brain.vault_dir / "20_Areas"
                projects_dir = backend.brain.vault_dir / "10_Projects"

                # Old Avenox note where explicit ID ("pref-alpha-01") != filename ("old-plan.md")!
                (areas / "old-plan.md").write_text(
                    '---\n{"id":"pref-alpha-01","status":"active","visibility":"internal"}\n---\n\n# Eski Plan\nOLD_PATH_SUP_MARKER_11 eski mimari.\n',
                    encoding="utf-8",
                    newline="\n",
                )
                # New note referencing old note strictly by vault-relative path `20_Areas/old-plan.md`!
                (areas / "new-plan.md").write_text(
                    '---\n{"id":"pref-alpha-02","status":"active","visibility":"internal","supersedes":["20_Areas/old-plan.md"]}\n---\n\n# Yeni Plan\nNEW_PATH_SUP_MARKER_22 güncel mimari.\n',
                    encoding="utf-8",
                    newline="\n",
                )

                # Two notes sharing identical basename `shared.md` in DIFFERENT folders!
                (projects_dir / "shared.md").write_text(
                    '---\n{"id":"shared-proj-1","status":"active","visibility":"internal"}\n---\n\n# Proj Shared\nSHARED_PROJ_MARKER_33\n',
                    encoding="utf-8",
                    newline="\n",
                )
                (areas / "shared.md").write_text(
                    '---\n{"id":"shared-area-2","status":"active","visibility":"internal"}\n---\n\n# Area Shared\nSHARED_AREA_MARKER_44\n',
                    encoding="utf-8",
                    newline="\n",
                )
                # Ambiguous bare basename reference `supersedes: ["shared.md"]` MUST retire NEITHER and emit warning!
                (areas / "ambig-ref.md").write_text(
                    '---\n{"id":"ambig-ref-1","status":"active","visibility":"internal","supersedes":["shared.md"]}\n---\n\n# Belirsiz Ref\nAMBIG_MARKER_55\n',
                    encoding="utf-8",
                    newline="\n",
                )

                sync_res = backend.brain.sync_from_vault()
                self.assertEqual(sync_res["imported"], 5)
                warn_blob = " ".join(w["warning"] for w in sync_res["warnings"])
                self.assertIn("shared.md", warn_blob)

                # Mock model MUST receive NEW_PATH_SUP_MARKER_22 and NEVER OLD_PATH_SUP_MARKER_11!
                mp_plan = _send_and_capture_mock_brain_prefix(backend, "SupProj", "OLD_PATH_SUP_MARKER_11 NEW_PATH_SUP_MARKER_22 plan mimari")
                self.assertIn("NEW_PATH_SUP_MARKER_22", mp_plan)
                self.assertNotIn("OLD_PATH_SUP_MARKER_11", mp_plan)

                # Neither `shared.md` was wrongly retired by ambiguous bare basename!
                mp_sh = _send_and_capture_mock_brain_prefix(backend, "SupProj", "SHARED_PROJ_MARKER_33 SHARED_AREA_MARKER_44")
                self.assertIn("SHARED_PROJ_MARKER_33", mp_sh)
                self.assertIn("SHARED_AREA_MARKER_44", mp_sh)
            finally:
                backend.close()

    # ------------------------------------------------------------------
    # 6. Agent mixed valid `final` + partial/malformed tool call
    # ------------------------------------------------------------------
    def test_06_agent_mixed_final_and_partial_tool_call_never_false_completes(self):
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td) / "prof_ag", enabled=False)
            try:
                _mk_proj(backend, "AgProj")
                app_fp = backend.workspace.path("AgProj", "app.py")
                app_fp.parent.mkdir(parents=True, exist_ok=True)
                app_fp.write_text("ANSWER = 42\n", encoding="utf-8")

                # Case A: Model emits valid `final` + unclosed `ws_read` twice -> MUST stop with `protocol_error`, 0 tools!
                calls_a = {"n": 0}

                def bad_mixed_responder(profile, req):
                    calls_a["n"] += 1
                    return (
                        '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"app.py dosyasını doğruladım, sorun yok."}}\n<<<END_TOOL_CALL>>>\n'
                        '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"app.py"'
                    )

                backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=bad_mixed_responder)
                acc = next(a for a in backend.all_accounts() if a.id == "mock-local")
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"mock-local"}),
                    confirmed_by_user=True,
                    expires_at=time.time() + 300,
                )
                res_a = backend.agent_runner.run(
                    account=acc,
                    model="mock-coder",
                    effort="low",
                    project="AgProj",
                    user_prompt="app.py dosyasını oku ve doğrula",
                    consent=consent,
                    max_steps=4,
                )
                self.assertEqual(res_a.stopped_reason, "protocol_error")
                self.assertEqual(len(res_a.steps), 0)
                self.assertEqual(calls_a["n"], 3)  # 1 initial + 2 bounded recovery attempts

                # Case B: Model recovers on retry by running valid `ws_read`, then emitting clean `final` -> succeeds cleanly!
                calls_b = {"n": 0}

                def recovering_responder(profile, req):
                    calls_b["n"] += 1
                    if calls_b["n"] == 1:
                        return (
                            '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{BROKEN_JSON}}\n<<<END_TOOL_CALL>>>\n'
                            '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"Prematüre doğrulama."}}\n<<<END_TOOL_CALL>>>'
                        )
                    if calls_b["n"] == 2:
                        return '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"app.py"}}\n<<<END_TOOL_CALL>>>'
                    return "app.py okundu: ANSWER = 42."

                backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=recovering_responder)
                res_b = backend.agent_runner.run(
                    account=acc,
                    model="mock-coder",
                    effort="low",
                    project="AgProj",
                    user_prompt="app.py dosyasını oku ve doğrula",
                    consent=consent,
                    max_steps=5,
                )
                self.assertEqual(res_b.stopped_reason, "completed")
                self.assertEqual(len(res_b.steps), 1)
                self.assertEqual(res_b.steps[0]["tool"], "ws_read")
                self.assertIn("ANSWER = 42", res_b.text)
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
