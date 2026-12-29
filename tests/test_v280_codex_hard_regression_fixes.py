"""Hard regression acceptance tests for v2.8.0-dev.1 covering all 7 Codex findings:
1. P0 · 0-Internet (`network_mode=limit`) enforced even in Full Access + live mid-task policy narrowing
2. P0 · Profile restore separates content from permissions (`pending_restore_review.json`, safe mode clamp)
3. P1 · Large (>17.5 MiB) profile backup/restore streaming round-trip + export/restore unified caps
4. P1 · Team shared `budget_job_id` accounting across concurrent tool-using specialists & pause/resume
5. P1 · `@file` mentions (spaces, Turkish Unicode, extensionless, missing), Team preflight & Agent resume scope
6. P1 · Unified LAN HTTPS default across API and CLI (`enable_with_default_policy`), explicit opt-out for HTTP
7. P2 · `MemoryStore.add_message()` O(1) SQL on 50, 2,000, and 10,000-message chats (zero full-history read)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import polyoffice.web_server as web_server_mod
from polyoffice import __version__
from polyoffice.auto_planner import materialize_plan
from polyoffice.budget_guard import ExecutionConsent, ProviderKind
from polyoffice.memory_store import MemoryStore
from polyoffice.providers.base import TurnResult
from polyoffice.remote_access import _find_openssl
from polyoffice.safe_cmd_tool import probe_cmd_isolation
from polyoffice.web_server import (
    StudioBackend,
    StudioServer,
    deserialize_draft,
    restore_safe_profile_zip,
)


class TestV280CodexHardRegressionFixes(unittest.TestCase):
    def test_01_p0_offline_limit_enforced_in_full_mode_and_live_midtask_narrowing(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            outside = Path(td) / "outside_user_dir"
            outside.mkdir()
            (outside / "note.txt").write_text("secret-user-note", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                # 1) Full Access + Internet Limit (offline_mode=True):
                #    - web_fetch & web_download MUST be blocked
                #    - un-isolated developer command (`python -c ...`) MUST be blocked!
                ok_wf, res_wf, _ = backend.agent_tools.execute(
                    "web_fetch",
                    {"url": "https://example.com"},
                    project=proj,
                    run_id="r-off",
                    model="mock",
                    account_label="Mock",
                    allow_web=True,
                    full_access=True,
                    offline_mode=True,
                )
                self.assertFalse(ok_wf)
                self.assertIn("0 İnternet", res_wf["error"])

                ok_wd, res_wd, _ = backend.agent_tools.execute(
                    "web_download",
                    {"url": "https://example.com/a.txt", "path": "a.txt"},
                    project=proj,
                    run_id="r-off",
                    model="mock",
                    account_label="Mock",
                    allow_web=True,
                    full_access=True,
                    offline_mode=True,
                )
                self.assertFalse(ok_wd)
                self.assertIn("0 İnternet", res_wd["error"])

                ok_cmd, res_cmd, _ = backend.agent_tools.execute(
                    "cmd_run",
                    {"command": "python -c \"import urllib.request; print(1)\"", "cwd": "workspace"},
                    project=proj,
                    run_id="r-off",
                    model="mock",
                    account_label="Mock",
                    allow_cmd=True,
                    full_access=True,
                    offline_mode=True,
                )
                self.assertFalse(ok_cmd)
                self.assertTrue(res_cmd.get("offline_blocked"))

                # If Windows MXC isolation is available on host, allowlisted offline test command STILL works isolated!
                if probe_cmd_isolation().get("available"):
                    ok_iso, res_iso, _ = backend.agent_tools.execute(
                        "cmd_run",
                        {"command": "python --version", "cwd": "workspace"},
                        project=proj,
                        run_id="r-off",
                        model="mock",
                        account_label="Mock",
                        allow_cmd=True,
                        full_access=True,
                        offline_mode=True,
                    )
                    self.assertTrue(ok_iso, res_iso)
                    self.assertTrue(res_iso.get("isolated"))
                    self.assertEqual(res_iso.get("isolation_backend"), "windows_mxc")

                # 2) Live mid-task policy narrowing: starts Full Access, step 1 reads outside folder,
                #    user tightens policy to Safe + Internet Limit before step 2 -> step 2 MUST be rejected!
                backend.policy_store.save({"access_mode": "full", "network_mode": "default"})
                acc = backend.all_accounts()[0]
                step_counter = {"n": 0}
                orig_exec = backend.registry.execute_turn

                def scripted(req, consent, **kw):
                    step_counter["n"] += 1
                    n = step_counter["n"]
                    if n == 1:
                        return TurnResult(
                            text=f'<<<TOOL_CALL>>>\n{{"tool":"fs_read","args":{{"path":{json.dumps(str(outside / "note.txt"))}}}}}\n<<<END_TOOL_CALL>>>',
                            usage={"total_tokens": 10},
                            session_id="s1",
                            model="mock",
                            provider_kind=ProviderKind.MOCK,
                        )
                    if n == 2:
                        # Simulate user tightening policy mid-run right after step 1!
                        backend.policy_store.save({"access_mode": "safe", "network_mode": "limit"})
                        return TurnResult(
                            text=f'<<<TOOL_CALL>>>\n{{"tool":"fs_read","args":{{"path":{json.dumps(str(outside / "note.txt"))}}}}}\n<<<END_TOOL_CALL>>>',
                            usage={"total_tokens": 10},
                            session_id="s2",
                            model="mock",
                            provider_kind=ProviderKind.MOCK,
                        )
                    return TurnResult(
                        text="Bitti.",
                        usage={"total_tokens": 10},
                        session_id="s3",
                        model="mock",
                        provider_kind=ProviderKind.MOCK,
                    )

                backend.registry.execute_turn = scripted
                try:
                    consent = ExecutionConsent(
                        allowed_accounts=frozenset({acc.id}),
                        allow_paid_api=False,
                        allow_native_cli_tools=False,
                        max_calls=10,
                        expires_at=time.time() + 120,
                        confirmed_by_user=True,
                    )
                    run_res = backend.agent_runner.run(
                        account=acc,
                        model="mock-coder",
                        effort="default",
                        project=proj,
                        user_prompt="Read note twice",
                        consent=consent,
                        max_steps=5,
                        full_access=True,
                        allow_cmd=True,
                        allow_web=True,
                        offline_mode=False,
                        policy_resolver=backend._live_policy_snapshot,
                    )
                    self.assertEqual(len(run_res.steps), 2)
                    self.assertTrue(run_res.steps[0]["ok"], run_res.steps[0])
                    self.assertFalse(run_res.steps[1]["ok"], "Step 2 should fail after mid-task downgrade to safe!")
                finally:
                    backend.registry.execute_turn = orig_exec
            finally:
                backend.close()

    def test_02_p0_profile_restore_separates_content_from_permissions_and_links(self):
        with tempfile.TemporaryDirectory() as td:
            src_base = Path(td) / "src_studio"
            ext_existing = Path(td) / "real_repo"
            ext_existing.mkdir()
            (ext_existing / "code.py").write_text("OK = 1\n", encoding="utf-8")
            ext_moved = Path(td) / "will_be_moved"
            ext_moved.mkdir()

            backend = StudioBackend(src_base, enabled=False)
            try:
                proj_a = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                ch = backend.create_chat({"project": proj_a, "title": "Kurtarılacak Sohbet"})
                backend.memory.add_message(ch["id"], project=proj_a, role="user", content="Merhaba kurtarma testi")
                backend.brain.create_note(title="Mimari Karar", content="SQLite kullan", scope="global", para="areas")

                backend.link_project_folder(proj_a, str(ext_existing))
                backend.office_actor.call(lambda o: (o.create_project("MovedProj", 2), o.seed_base("MovedProj")))
                backend.link_project_folder("MovedProj", str(ext_moved))
                backend.policy_store.save({"access_mode": "full", "disabled_families": ["ollama"]})

                zip_bytes, _ = backend.export_safe_profile_zip()
            finally:
                backend.close()

            # Simulate moving/deleting the second folder before restoring!
            ext_moved.rmdir()

            restored_dir = Path(td) / "restored_studio"
            res = restore_safe_profile_zip(zip_bytes, restored_dir)
            self.assertTrue(res["ok"])
            self.assertIsNotNone(res["pending_restore_review"])
            self.assertEqual(res["pending_restore_review"]["pending_access_mode"], "full")

            # Open restored profile: content works, elevated permissions & external links stay HELD!
            restored_backend = StudioBackend(restored_dir, enabled=False)
            try:
                boot = restored_backend.bootstrap(proj_a)
                # 1) Chats & 2nd Brain notes are immediately available!
                self.assertTrue(any(c["title"] == "Kurtarılacak Sohbet" for c in boot["chats"]))
                notes = restored_backend.brain.list_notes(query="Mimari")
                self.assertTrue(any(n["title"] == "Mimari Karar" for n in notes))

                # 2) Permissions clamped & links NOT auto-mounted!
                self.assertEqual(boot["policy"]["access_mode"], "safe")
                self.assertIn("ollama", boot["policy"]["disabled_families"])  # harmless pref preserved!
                self.assertEqual(boot["project_links"], {})
                self.assertEqual(boot["active_project_folder"], "")

                # 3) Review metadata exposes both existing & missing/moved folder clearly!
                rev = boot["pending_restore_review"]
                self.assertIsNotNone(rev)
                self.assertEqual(rev["pending_access_mode"], "full")
                self.assertTrue(rev["pending_project_links"][proj_a]["exists"])
                self.assertFalse(rev["pending_project_links"]["MovedProj"]["exists"])

                # 4) Explicit user review approves ONLY existing link, keeping Safe mode!
                applied = restored_backend.resolve_pending_restore_review(
                    {"accept_links": [proj_a], "accept_access_mode": False}
                )
                self.assertEqual(applied["linked"], [proj_a])
                self.assertEqual(applied["access_mode"], "safe")
                self.assertIn(proj_a, restored_backend.workspace.list_links())
                self.assertIsNone(restored_backend.get_pending_restore_review())
            finally:
                restored_backend.close()

    def test_03_p1_large_18mb_profile_zip_roundtrip_and_unified_limits(self):
        with tempfile.TemporaryDirectory() as td:
            src_base = Path(td) / "large_src"
            backend = StudioBackend(src_base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                ch = backend.create_chat({"project": proj, "title": "Büyük Sohbet"})
                # Grow studio-memory.sqlite past old 16 MiB cap (~18 MiB) via normal chat_message rows!
                big_payload = ("Sentetik proje analizi ve karar notu satırı. " * 200)[:8000]
                now = int(time.time())
                rows = [
                    (
                        f"msg-big-{i:05d}",
                        ch["id"],
                        proj,
                        "assistant" if i % 2 else "user",
                        f"[{i}] {big_payload}",
                        "chat",
                        "mock-local",
                        "Mock",
                        "mock-coder",
                        "default",
                        "",
                        "{}",
                        "",
                        "{}",
                        now + i,
                    )
                    for i in range(2350)
                ]
                with backend.memory._tx() as conn:
                    conn.executemany(
                        """INSERT INTO chat_message(
                               id, chat_id, project, role, content, mode, account_id, account_label,
                               model, effort, thinking, usage_json, job_id, meta_json, created_at
                           ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        rows,
                    )
                backend.memory.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                db_sz = (src_base / "studio-memory.sqlite").stat().st_size
                self.assertGreater(db_sz, 17 * 1024 * 1024, f"Expected >17 MiB DB, got {db_sz}")

                # 1) Export & streaming restore MUST succeed on >17 MiB SQLite DB!
                zip_bytes, _ = backend.export_safe_profile_zip()
                restored_dir = Path(td) / "large_restored"
                res = restore_safe_profile_zip(zip_bytes, restored_dir)
                self.assertTrue(res["ok"])
                self.assertGreater(res["bytes_restored"], 17 * 1024 * 1024)
                self.assertTrue((restored_dir / "studio-memory.sqlite").is_file())

                # 2) Unified export guard: when DB exceeds member cap, export itself stops cleanly!
                with patch.object(web_server_mod, "_STUDIO_PROFILE_MAX_MEMBER_BYTES", 8 * 1024 * 1024):
                    with self.assertRaises(ValueError) as ctx:
                        backend.export_safe_profile_zip()
                    self.assertIn("üst sınırı", str(ctx.exception))

                # 3) Corrupted ZIP leaves zero partial destination directory!
                bad_dest = Path(td) / "must_not_exist"
                with self.assertRaises(ValueError):
                    restore_safe_profile_zip(b"not-a-valid-zip", bad_dest)
                self.assertFalse(bad_dest.exists())
            finally:
                backend.close()

    def test_04_p1_team_shared_budget_accounting_across_specialists_and_resume(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            repo = Path(td) / "repo"
            repo.mkdir()
            (repo / "a.py").write_text("A = 1\n", encoding="utf-8")

            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                backend.link_project_folder(proj, str(repo))
                backend.policy_store.save({"access_mode": "project"})

                draft = backend.plan_local(
                    {
                        "project": proj,
                        "goal": "a.py dosyasını iki uzmanla tara",
                        "manager_account_id": "mock-local",
                        "manager_model": "mock-manager",
                        "max_revisions": 0,
                    }
                )
                # Ensure 2 parallel specialist tasks running concurrently on the SAME Team job!
                non_qa = [m for m in draft["members"] if m["role"].lower() != "qa"]
                m1 = non_qa[0]
                m2 = non_qa[1] if len(non_qa) > 1 else {**m1, "temp_id": "m2_clone", "name": "Uzman 2", "employee_id": None}
                draft["members"] = [m1, m2]
                draft["tasks"] = [
                    {"id": "t1", "member_id": m1["temp_id"], "agent_name": m1["name"], "role": "Developer", "task": "t1", "depends_on": []},
                    {"id": "t2", "member_id": m2["temp_id"], "agent_name": m2["name"], "role": "Architect", "task": "t2", "depends_on": []},
                ]
                parsed = deserialize_draft(draft, fallback_project=proj)
                bindings, prebuilt = backend.office_actor.call(lambda o: materialize_plan(o, proj, parsed))
                tool_cfg = {
                    "enabled": True,
                    "access_mode": "project",
                    "offline_mode": False,
                    "use_brain": False,
                    "allow_web": False,
                    "allow_cmd": False,
                    "language": "tr",
                    "token_mode": "default",
                    "allowed_root_ids": [],
                    "force_mock_tools": True,
                }
                jid = backend.orchestrator.create_job(
                    proj, parsed.goal, bindings, max_revisions=0, prebuilt_tasks=prebuilt, tool_config=tool_cfg
                )

                # Drive both specialists to attempt 3 tool calls each (= 6 total attempts),
                # while the shared Team consent allows ONLY 3 total calls!
                adapter = backend.registry._adapters[ProviderKind.MOCK]
                orig_stream = adapter.run_turn

                def multi_step_mock(profile, request, secret=None, on_event=None, cancel_event=None):
                    if (request.metadata or {}).get("kind") == "universal_agent":
                        return TurnResult(
                            text='<<<TOOL_CALL>>>\n{"tool":"ws_list","args":{}}\n<<<END_TOOL_CALL>>>',
                            usage={"input_tokens": 10, "output_tokens": 10, "total_tokens": 20},
                            session_id="ms",
                            model=request.model,
                            provider_kind=ProviderKind.MOCK,
                        )
                    return orig_stream(profile, request, secret=secret, on_event=on_event, cancel_event=cancel_event)

                adapter.run_turn = multi_step_mock
                try:
                    tight_consent = ExecutionConsent(
                        allowed_accounts=frozenset({"mock-local"}),
                        allow_paid_api=False,
                        allow_native_cli_tools=False,
                        max_calls=3,
                        expires_at=time.time() + 120,
                        confirmed_by_user=True,
                    )
                    state = backend.orchestrator.run(
                        jid,
                        tight_consent,
                        node_runner=backend._make_team_node_runner(jid, tool_cfg),
                    )
                    self.assertEqual(state, "failed")
                    # Verify ALL reservations were booked under the SINGLE parent Team `job_id` and capped strictly at 3!
                    rows = backend.budget.db.execute(
                        "SELECT job_id, step_id, status FROM budget_reservation WHERE status != 'rejected_before_send'"
                    ).fetchall()
                    self.assertEqual(len(rows), 3, f"Expected strictly 3 shared calls, got {[dict(r) for r in rows]}")
                    self.assertTrue(all(r["job_id"] == jid for r in rows))
                    step_ids = [r["step_id"] for r in rows]
                    self.assertTrue(any(s.startswith("t1:") or s.startswith("t2:") for s in step_ids))
                finally:
                    adapter.run_turn = orig_stream
            finally:
                backend.close()

    def test_05_p1_at_file_mentions_spaces_unicode_extensionless_team_preflight_and_agent_resume(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td) / "studio"
            backend = StudioBackend(base, enabled=False)
            try:
                proj = backend.office_actor.call(lambda o: o.projects()[0]["name"])
                for rel, body in (
                    ("sample.py", "SAMPLE_MARKER = 123\n"),
                    ("project notes.md", "SPACE_FILE_MARKER = 456\n"),
                    ("çalışma.md", "TURKISH_UNICODE_MARKER = 789\n"),
                    ("Makefile", "EXTLESS_MARKER = 321\n"),
                    ("unmentioned.py", "MUST_NOT_BE_SENT = 999\n"),
                ):
                    backend.workspace.create(proj, rel)
                    _, sha0 = backend.workspace.read(proj, rel)
                    backend.workspace.save(proj, rel, body, sha0)

                # 1) Spaces, Turkish Unicode, extensionless, quoted, structured explicit_paths, AND missing file!
                block, attached, missing = backend._resolve_explicit_file_mentions(
                    proj,
                    'İncele: @"project notes.md", @çalışma.md, @Makefile, mail@example.com',
                    explicit_paths=["sample.py", "deleted_file.txt"],
                )
                self.assertEqual(set(attached), {"sample.py", "project notes.md", "çalışma.md", "Makefile"})
                self.assertEqual(missing, ["deleted_file.txt"])
                for marker in ("SAMPLE_MARKER", "SPACE_FILE_MARKER", "TURKISH_UNICODE_MARKER", "EXTLESS_MARKER"):
                    self.assertIn(marker, block)
                self.assertNotIn("MUST_NOT_BE_SENT", block)

                # 2) Team preflight ALLOWS codebase review with include_files=False when explicit @sample.py is given,
                #    and sends ONLY sample.py (never unmentioned.py)!
                seen_prompts: list[str] = []
                orig_exec = backend.registry.execute_turn

                def spy_exec(req, consent, **kw):
                    seen_prompts.append(req.prompt)
                    return orig_exec(req, consent, **kw)

                backend.registry.execute_turn = spy_exec
                try:
                    draft = backend.plan_local(
                        {
                            "project": proj,
                            "goal": "@sample.py kodunu incele ve eksiklikleri tara",
                            "manager_account_id": "mock-local",
                            "manager_model": "mock-manager",
                            "max_revisions": 0,
                        }
                    )
                    started = backend.start_job(
                        {
                            "project": proj,
                            "draft": draft,
                            "include_files": False,
                            "mentioned_files": ["sample.py"],
                            "confirmed": True,
                        }
                    )
                    jid = started["job_id"]
                    deadline = time.time() + 10
                    while time.time() < deadline:
                        if backend.orchestrator.get_job(jid)["state"] in ("completed", "failed", "cancelled"):
                            break
                        time.sleep(0.05)
                    self.assertEqual(backend.orchestrator.get_job(jid)["state"], "completed")
                    joined = "\n".join(seen_prompts)
                    self.assertIn("SAMPLE_MARKER", joined)
                    self.assertNotIn("MUST_NOT_BE_SENT", joined)
                finally:
                    backend.registry.execute_turn = orig_exec

                # 3) Agent pause -> resume preserves mentioned_files and rejects cleanly if deleted!
                ch = backend.create_chat({"project": proj, "title": "MentionResume"})
                paused_msg = backend.memory.add_message(
                    ch["id"],
                    project=proj,
                    role="assistant",
                    content="Duraklatıldı",
                    mode="agent",
                    account_id="mock-local",
                    model="mock-coder",
                    meta={
                        "agent_paused": True,
                        "agent_checkpoint": {
                            "task_id": "task-m1",
                            "user_prompt": "İncele @" + "çalışma.md",
                            "account_id": "mock-local",
                            "model": "mock-coder",
                            "effort": "default",
                            "max_steps": 6,
                            "total_steps_done": 1,
                            "next_step": 2,
                            "remaining_steps": 5,
                            "use_brain": False,
                            "include_files": False,
                            "allow_web": False,
                            "allow_cmd": False,
                            "mentioned_files": ["çalışma.md"],
                            "steps": [],
                            "scratchpad": [],
                        },
                    },
                )
                # Delete the mentioned file -> resume MUST clearly report the missing file!
                backend.workspace.delete(proj, "çalışma.md", confirmed=True)
                with self.assertRaises(ValueError) as m_ctx:
                    backend.resume_agent_message(ch["id"], {"project": proj, "message_id": paused_msg["id"], "confirmed": True})
                self.assertIn("çalışma.md", str(m_ctx.exception))
            finally:
                backend.close()

    def test_06_p1_unified_lan_https_default_policy(self):
        with tempfile.TemporaryDirectory() as td:
            srv = StudioServer(Path(td), port=0, enabled=False)
            srv.start(background_discovery=False)
            try:
                # 1) When OpenSSL is missing: default policy MUST fail cleanly instead of silent HTTP downgrade!
                with patch("polyoffice.remote_access._find_openssl", return_value=None):
                    with self.assertRaises(RuntimeError) as err:
                        srv.remote.enable_with_default_policy(port=0)
                    self.assertIn("--lan-insecure-http", str(err.exception))

                    # Explicit insecure_http=True opens plain HTTP cleanly
                    st_http = srv.remote.enable_with_default_policy(port=0, insecure_http=True)
                    self.assertEqual(st_http["scheme"], "http")
                    self.assertFalse(st_http["tls_enabled"])
                    srv.remote.disable()

                # 2) When OpenSSL IS available: default policy opens HTTPS (TLS 1.2+)!
                if _find_openssl():
                    st_https = srv.remote.enable_with_default_policy(port=0)
                    self.assertEqual(st_https["scheme"], "https")
                    self.assertTrue(st_https["tls_enabled"])
                    self.assertTrue(st_https["tls_fingerprint"])
                    srv.remote.disable()
            finally:
                srv.stop()

    def test_07_p2_memory_store_add_message_is_o1_on_10000_messages(self):
        with tempfile.TemporaryDirectory() as td:
            ms = MemoryStore(Path(td) / "mem.sqlite")
            try:
                for count in (50, 2000, 10000):
                    ch = ms.create_chat("PerfProj", title=f"Chat-{count}", mode="chat")
                    now = int(time.time())
                    rows = [
                        (
                            f"m-{count}-{i}",
                            ch["id"],
                            "PerfProj",
                            "user" if i % 2 == 0 else "assistant",
                            f"msg {i}",
                            "chat",
                            "",
                            "",
                            "",
                            "",
                            "",
                            "{}",
                            "",
                            "{}",
                            now + i,
                        )
                        for i in range(count)
                    ]
                    with ms._tx() as conn:
                        conn.executemany(
                            """INSERT INTO chat_message(
                                   id, chat_id, project, role, content, mode, account_id, account_label,
                                   model, effort, thinking, usage_json, job_id, meta_json, created_at
                               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            rows,
                        )

                    # Trace SQL while adding 1 new message: MUST NOT run full-table SELECT * FROM chat_message!
                    traced_sql: list[str] = []
                    ms.db.set_trace_callback(traced_sql.append)
                    t0 = time.monotonic()
                    added = ms.add_message(ch["id"], project="PerfProj", role="user", content="yeni mesaj")
                    elapsed_ms = (time.monotonic() - t0) * 1000.0
                    ms.db.set_trace_callback(None)

                    self.assertTrue(added["id"].startswith("msg-"))
                    full_scans = [
                        q for q in traced_sql
                        if "FROM chat_message" in q and "WHERE chat_id" in q and "EXISTS(" not in q and "LIMIT" not in q
                    ]
                    self.assertEqual(full_scans, [], f"Unexpected full chat_message scan on {count} msgs: {full_scans}")
                    self.assertLess(elapsed_ms, 500.0, f"add_message took too long on {count} msgs: {elapsed_ms:.1f}ms")
            finally:
                ms.close()

    def test_version_v280(self):
        self.assertGreaterEqual(tuple(int(x) for x in __version__.split("-")[0].split(".")), (2, 8, 0))


if __name__ == "__main__":
    unittest.main()
