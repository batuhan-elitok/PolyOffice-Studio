"""Offline tests for Phase 2: Universal ReAct Agent Runtime, Allowlisted PC Filesystem Tool,
Atomic 1-Click Undo Backups, Security Fortress Boundaries, and Phase 1 regression fixes.
"""
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
import urllib.request

from polyoffice.agent_runtime import parse_tool_call
from polyoffice.budget_guard import ProviderKind
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.selfdev import TRUST_ROOT
from polyoffice.web_server import StudioServer


class TestUniversalAgentAndPCFs(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name) / "studio_data"
        self.pc_work = Path(self._td.name) / "my_unity_game"
        self.pc_outside = Path(self._td.name) / "outside_secret"
        self.pc_work.mkdir(parents=True)
        self.pc_outside.mkdir(parents=True)

        self.server = StudioServer(self.root, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.base = self.server.base_url
        self.tok = self.server.backend.token

    def tearDown(self):
        self.server.stop()
        self._td.cleanup()

    def _req(self, path: str, *, method: str = "GET", body: dict | None = None, auth: bool = True):
        headers = {}
        if auth:
            headers["X-PolyOffice-Token"] = self.tok
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Origin"] = self.base
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        return urllib.request.urlopen(req, timeout=15)

    def _create_project(self, name: str):
        self._req("/api/projects", method="POST", body={"name": name, "autonomy": 2})

    def test_trust_root_and_auth_guards(self):
        self.assertIn("pc_fs_tool.py", TRUST_ROOT)
        self.assertIn("agent_runtime.py", TRUST_ROOT)
        for path in ("/api/agent/roots", "/api/agent/backups", "/api/agent/audit"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(path, auth=False)
            self.assertEqual(ctx.exception.code, 401)

    def test_pc_fs_security_fortress_boundaries(self):
        guard = self.server.backend.pc_fs

        # 1) Bare drive root, bare home dir, OS dir, and PolyOffice's own data dir MUST be rejected
        with self.assertRaises(ValueError):
            guard.add_root(str(Path(self.root.anchor)))
        with self.assertRaises(ValueError):
            guard.add_root(str(Path.home()))
        with self.assertRaises(ValueError):
            guard.add_root(str(self.root))
        if os.name == "nt" and os.environ.get("WINDIR"):
            with self.assertRaises(ValueError):
                guard.add_root(os.environ["WINDIR"])

        # 2) Add legitimate project folder
        added = guard.add_root(str(self.pc_work), label="Unity Oyunum", read_only=False)
        self.assertEqual(added["label"], "Unity Oyunum")
        self.assertFalse(added["read_only"])

        # 3) Path outside allowlist and traversal attempts are blocked
        outside_file = self.pc_outside / "private.txt"
        outside_file.write_text("TOP_SECRET", encoding="utf-8")
        with self.assertRaises(PermissionError):
            guard.read_file(str(outside_file))
        with self.assertRaises(PermissionError):
            guard.read_file(str(self.pc_work / ".." / "outside_secret" / "private.txt"))

        # 4) Sensitive files nested INSIDE an allowed folder are permanently blocked
        env_file = self.pc_work / ".env"
        env_file.write_text("DB_PASS=1234", encoding="utf-8")
        with self.assertRaises(PermissionError):
            guard.read_file(str(env_file))
        with self.assertRaises(PermissionError):
            guard.write_file(str(self.pc_work / "id_rsa"), "fake")

        # 5) Normal source file containing a raw API secret is blocked by DLP on read & write
        leak_file = self.pc_work / "config.py"
        leak_file.write_text("API_KEY = 'sk-proj-abcdefghijklmnopqrstuvwxyz123456'\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            guard.read_file(str(leak_file))
        with self.assertRaises(ValueError):
            guard.write_file(str(self.pc_work / "bad.py"), "ghp_1234567890abcdefghijklmnopqrstuvwx")

        # 6) Read-only root allows read, blocks edit/write
        guard.update_root(added["id"], read_only=True)
        ok_file = self.pc_work / "readme.txt"
        ok_file.write_text("Merhaba Unity\n", encoding="utf-8")
        rd = guard.read_file(str(ok_file))
        self.assertIn("Merhaba Unity", rd["content"])
        with self.assertRaises(PermissionError):
            guard.edit_file(str(ok_file), "Merhaba", "Selam")

        # Verify blocked attempts were audited
        audit = guard.list_audit()
        self.assertTrue(any(a["status"] == "blocked" for a in audit))

    def test_windows_backslash_tool_call_parser(self):
        # Local models often emit unescaped single Windows backslashes inside JSON strings
        raw = '<<<TOOL_CALL>>>\n{"tool":"fs_read","args":{"path":"C:\\Users\\Dev\\Player.cs"}}\n<<<END_TOOL_CALL>>>'
        parsed = parse_tool_call(raw)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["tool"], "fs_read")
        self.assertEqual(parsed["args"]["path"], r"C:\Users\Dev\Player.cs")

    def test_universal_agent_multi_step_edit_brain_save_and_one_click_undo(self):
        self._create_project("AgentGameProj")
        player_cs = self.pc_work / "Assets" / "Player.cs"
        player_cs.parent.mkdir(parents=True, exist_ok=True)
        original_code = (
            "public class Player {\n"
            "    public float jumpForce = 5f;\n"
            "    public void Jump() {}\n"
            "}\n"
        )
        player_cs.write_text(original_code, encoding="utf-8")

        # Allow PC folder via REST API
        root_res = json.loads(
            self._req(
                "/api/agent/roots",
                method="POST",
                body={"path": str(self.pc_work), "label": "Unity Oyunum", "read_only": False},
            ).read()
        )
        self.assertEqual(len(root_res["roots"]), 1)

        # Scripted 4-step ReAct model sequence: fs_read -> fs_edit -> brain_save -> final answer
        step_counter = {"n": 0}
        p_str = str(player_cs)

        def agent_responder(profile, req):
            step_counter["n"] += 1
            n = step_counter["n"]
            if n == 1:
                return "<<<TOOL_CALL>>>\n" + json.dumps({"tool": "fs_read", "args": {"path": p_str}}) + "\n<<<END_TOOL_CALL>>>"
            if n == 2:
                self.assertIn("jumpForce = 5f;", req.prompt)
                return (
                    "<<<TOOL_CALL>>>\n"
                    + json.dumps(
                        {
                            "tool": "fs_edit",
                            "args": {
                                "path": p_str,
                                "target": "jumpForce = 5f;",
                                "replacement": "jumpForce = 9.5f;",
                            },
                        }
                    )
                    + "\n<<<END_TOOL_CALL>>>"
                )
            if n == 3:
                return (
                    "<<<TOOL_CALL>>>\n"
                    + json.dumps(
                        {
                            "tool": "brain_save",
                            "args": {
                                "title": "Player Jump Kalibrasyonu",
                                "content": "Player.cs içinde jumpForce 9.5f yapıldı.",
                                "scope": "global",
                                "para": "projects",
                                "tags": ["unity", "fizik"],
                            },
                        }
                    )
                    + "\n<<<END_TOOL_CALL>>>"
                )
            return "Player.cs dosyasında `jumpForce` değeri `9.5f` olarak güncellendi ve 2. Beyin'e kaydedildi."

        self.server.backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=agent_responder)

        chat = json.loads(
            self._req(
                "/api/chats",
                method="POST",
                body={"project": "AgentGameProj", "title": "PC Agent Test", "mode": "agent"},
            ).read()
        )["chat"]

        started = json.loads(
            self._req(
                f"/api/chats/{chat['id']}/agent",
                method="POST",
                body={
                    "project": "AgentGameProj",
                    "content": f"{p_str} dosyasındaki zıplama kuvvetini 9.5f yap.",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "max_steps": 8,
                    "confirmed": True,
                },
            ).read()
        )
        self.assertTrue(started["run_id"].startswith("agent-"))

        for _ in range(60):
            cur = json.loads(self._req(f"/api/chats/{chat['id']}?project=AgentGameProj").read())["chat"]
            if len(cur["messages"]) >= 2:
                break
            time.sleep(0.05)

        self.assertEqual(len(cur["messages"]), 2)
        asst = cur["messages"][1]
        self.assertEqual(asst["mode"], "agent")
        self.assertIn("9.5f", asst["content"])
        self.assertEqual(len(asst["meta"]["agent_steps"]), 3)
        self.assertEqual(len(asst["meta"]["agent_backups"]), 1)

        # Verify REAL file on PC was directly edited!
        self.assertIn("jumpForce = 9.5f;", player_cs.read_text(encoding="utf-8"))

        # Verify Second Brain received the note created by the Agent!
        b_notes = json.loads(self._req("/api/brain/notes?project=AgentGameProj").read())["notes"]
        self.assertTrue(any(n["title"] == "Player Jump Kalibrasyonu" for n in b_notes))

        # Verify 1-Click UNDO restores exact original file contents!
        bak_id = asst["meta"]["agent_backups"][0]["backup_id"]
        undo_res = json.loads(self._req(f"/api/agent/backups/{bak_id}/undo", method="POST", body={}).read())
        self.assertTrue(undo_res["result"]["undone"])
        self.assertEqual(player_cs.read_text(encoding="utf-8"), original_code)

        # Undo on a newly created file cleanly deletes it
        new_file = self.pc_work / "Assets" / "NewScript.cs"
        w_res = self.server.backend.pc_fs.write_file(str(new_file), "public class NewScript {}\n")
        self.assertTrue(new_file.is_file())
        self.server.backend.pc_fs.undo_backup(w_res["backup_id"])
        self.assertFalse(new_file.exists())

    def test_phase1_regression_turkish_not_fts_and_backlink_isolation(self):
        self._create_project("ProjOne")
        self._create_project("ProjTwo")

        # Global note linked by a private ProjTwo note
        g = json.loads(
            self._req(
                "/api/brain/notes",
                method="POST",
                body={
                    "title": "Genel Not Defteri",
                    "slug": "genel-not-defteri",
                    "content": "Ortak referans notu.",
                    "scope": "global",
                    "para": "areas",
                },
            ).read()
        )["note"]
        self._req(
            "/api/brain/notes",
            method="POST",
            body={
                "title": "ProjTwo Gizli Bağlantı",
                "content": "İlgili: [[genel-not-defteri]]",
                "scope": "project",
                "project": "ProjTwo",
                "para": "projects",
            },
        )

        # Searching Turkish word "not" must NOT trigger SQLite FTS5 NOT syntax error!
        search_res = json.loads(self._req("/api/brain/notes?project=ProjOne&q=not+defteri").read())["notes"]
        self.assertTrue(any(n["id"] == g["id"] for n in search_res))

        # ProjOne viewing Global note must NOT see ProjTwo's private backlink!
        got_one = json.loads(self._req(f"/api/brain/note/{g['id']}?project=ProjOne").read())["note"]
        self.assertEqual(got_one["backlinks"], [])

        # ProjTwo viewing Global note DOES see its own backlink!
        got_two = json.loads(self._req(f"/api/brain/note/{g['id']}?project=ProjTwo").read())["note"]
        self.assertEqual(len(got_two["backlinks"]), 1)

        # Listing scope=project without project returns empty (no cross-project leakage!)
        leak_try = json.loads(self._req("/api/brain/notes?scope=project").read())["notes"]
        self.assertEqual(leak_try, [])

    def test_p0_audit_regressions_observer_after_edit_crlf_paths_cancel_and_brain_sync(self):
        import threading
        from polyoffice.agent_runtime import AgentToolRegistry, UniversalAgentRunner, parse_tool_call
        from polyoffice.budget_guard import ExecutionConsent, ProviderKind
        from polyoffice.providers.base import ProviderCancelledError, ProviderQuotaError, TurnRequest
        from polyoffice.providers.codex_cli import CodexCliAdapter
        from polyoffice.providers.mock_adapter import MockProviderAdapter

        backend = self.server.backend

        # 1. Windows path backslash escaping for \n, \t, \r, \u, \b, \f prefixes
        for raw_win_path in (r"C:\new_proj\test\readme.txt", r"D:\users\files\build.py"):
            raw_json = '<<<TOOL_CALL>>>\n{"tool": "fs_read", "args": {"path": "' + raw_win_path + '"}}\n<<<END_TOOL_CALL>>>'
            parsed = parse_tool_call(raw_json)
            self.assertIsNotNone(parsed)
            self.assertEqual(parsed["args"]["path"], raw_win_path)

        # 2. Multi-line fs_edit on Windows CRLF + UTF-8 BOM file preserves CRLF & BOM
        crlf_file = self.pc_work / "Script.cs"
        crlf_file.write_bytes(b"\xef\xbb\xbfusing UnityEngine;\r\npublic class A {\r\n    int hp = 10;\r\n}\r\n")
        backend.pc_fs.add_root(str(self.pc_work), label="Unity Oyun", read_only=False)
        edit_res = backend.pc_fs.edit_file(
            str(crlf_file),
            "public class A {\n    int hp = 10;\n}",
            "public class A {\n    int hp = 99;\n}",
        )
        self.assertTrue(edit_res["backup_id"])
        raw_after = crlf_file.read_bytes()
        self.assertTrue(raw_after.startswith(b"\xef\xbb\xbf"))
        self.assertIn(b"int hp = 99;\r\n", raw_after)

        # 3. Observer ask AFTER an Agent PC edit must NOT crash with KeyError('operation')
        captured_obs: list[str] = []
        orig_mock = backend.registry._adapters[ProviderKind.MOCK]
        backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(
            responder=lambda prof, req: (captured_obs.append(req.prompt), "Danışman düzenlemeyi gördü.")[1]
        )
        try:
            r = self._req(
                "/api/observer/ask",
                method="POST",
                body={
                    "project": "Workspace",
                    "prompt": "Son yapılan dosya değişiklikleri neler?",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "effort": "medium",
                    "include_files": True,
                },
            )
            self.assertEqual(r.status, 200)
            for _ in range(80):
                if captured_obs:
                    break
                time.sleep(0.05)
        finally:
            backend.registry._adapters[ProviderKind.MOCK] = orig_mock
        self.assertEqual(len(captured_obs), 1)
        self.assertIn("[fs_edit]", captured_obs[0])
        self.assertIn("Script.cs", captured_obs[0])

        # 4. Agent mid-run cancel (ProviderCancelledError) preserves completed steps & backups
        step_counter = {"n": 0}
        cancel_ev = threading.Event()

        def step_then_cancel(prof, req):
            step_counter["n"] += 1
            if step_counter["n"] == 1:
                return (
                    '<<<TOOL_CALL>>>\n'
                    + json.dumps({"tool": "fs_write", "args": {"path": str(self.pc_work / "mid.txt"), "content": "ok"}})
                    + "\n<<<END_TOOL_CALL>>>"
                )
            raise ProviderCancelledError("Kullanıcı durdurdu", reason="user_cancelled")

        backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=step_then_cancel)
        try:
            runner = UniversalAgentRunner(backend.registry, AgentToolRegistry(backend.pc_fs, backend.brain))
            mock_acc = next(a for a in backend.all_accounts() if a.kind is ProviderKind.MOCK)
            consent = ExecutionConsent(
                allowed_accounts=frozenset({mock_acc.id}),
                allow_paid_api=False,
                allow_native_cli_tools=False,
                max_calls=8,
                expires_at=time.time() + 120,
                confirmed_by_user=True,
            )
            run_res = runner.run(
                account=mock_acc,
                model="mock-coder",
                effort="medium",
                project="Workspace",
                user_prompt="mid.txt yaz",
                consent=consent,
                cancel_event=cancel_ev,
            )
        finally:
            backend.registry._adapters[ProviderKind.MOCK] = orig_mock
        self.assertEqual(run_res.stopped_reason, "cancelled")
        self.assertEqual(len(run_res.steps), 1)
        self.assertEqual(len(run_res.backups), 1)

        # 5. Second Brain sync_from_vault prunes externally deleted files & relocates moved PARA files
        n_move = backend.brain.create_note(title="Tasinacak Not", content="Icerik 1", para="inbox", scope="global")
        n_del = backend.brain.create_note(title="Silinecek Not", content="Icerik 2", para="inbox", scope="global")
        old_move_path = backend.brain.vault_dir / n_move["file_rel"]
        new_move_path = backend.brain.vault_dir / "10_Projects" / old_move_path.name
        new_move_path.parent.mkdir(parents=True, exist_ok=True)
        old_move_path.replace(new_move_path)
        (backend.brain.vault_dir / n_del["file_rel"]).unlink()

        sync_out = backend.brain.sync_from_vault()
        self.assertEqual(sync_out["removed"], 1)
        all_after = backend.brain.list_notes(include_archives=True)
        ids_after = {x["id"]: x for x in all_after}
        self.assertNotIn(n_del["id"], ids_after)
        self.assertIn(n_move["id"], ids_after)
        self.assertEqual(ids_after[n_move["id"]]["para"], "projects")
        self.assertEqual(sum(1 for x in all_after if x["title"] == "Tasinacak Not"), 1)

        # 6. Codex CLI error event with message only (no nested error dict) properly detects quota error
        def fake_quota_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            on_line(json.dumps({"type": "turn.failed", "message": "Usage limit reached for account"}).encode() + b"\n")
            return 1, "", True

        codex = CodexCliAdapter(runner=fake_quota_runner)
        from polyoffice.budget_guard import AccountProfile, BillingMode
        import sys
        prof = AccountProfile("c1", "Codex", ProviderKind.CODEX_CLI, BillingMode.SUBSCRIPTION_CLI, cli_path=sys.executable)
        with self.assertRaises(ProviderQuotaError):
            codex.run_turn(prof, TurnRequest("c1", "gpt-5.4", "medium", "sys", "hi"))


if __name__ == "__main__":
    unittest.main()
