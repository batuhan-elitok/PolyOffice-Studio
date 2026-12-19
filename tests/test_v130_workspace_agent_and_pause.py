"""Offline tests for v1.3.0:
- In-Project Workspace Agent tools (ws_list, ws_read, ws_write, ws_edit, ws_mkdir, ws_delete) + 1-click Undo + security guards
- Universal Agent Pause -> Durable Checkpoint -> Resume -> Complete & Close
- Team DAG Job Pause -> Resume (skipping completed nodes) & Terminate/Close
- Bilingual TR/EN i18n asset & backend language propagation (Direct Chat, Agent, Observer)
"""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.request

from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.budget_guard import ProviderKind
from polyoffice.providers.base import TurnResult
from polyoffice.web_server import StudioServer


class TestV130WorkspaceAgentAndPause(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name) / "studio_data"
        self.server = StudioServer(self.root, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.base = self.server.base_url
        self.tok = self.server.backend.token
        self._req("/api/projects", method="POST", body={"name": "AlphaApp", "autonomy": 2})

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

    def _json(self, path: str, *, method: str = "GET", body: dict | None = None):
        with self._req(path, method=method, body=body) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_workspace_agent_tools_undo_and_security(self):
        backend = self.server.backend
        tools = AgentToolRegistry(
            pc_fs=backend.pc_fs,
            brain=backend.brain,
            workspace=backend.workspace,
        )
        kw = dict(project="AlphaApp", run_id="r1", model="mock-agent", account_label="Mock")

        # 1) ws_mkdir + ws_write inside active project workspace
        ok_dir, _, _ = tools.execute("ws_mkdir", {"path": "src/core"}, **kw)
        self.assertTrue(ok_dir)
        ok_wr, res_wr, _ = tools.execute(
            "ws_write",
            {"path": "src/core/app.py", "content": "def greet():\r\n    return 'v1'\r\n"},
            **kw,
        )
        self.assertTrue(ok_wr)
        self.assertTrue(res_wr["backup_id"])
        ws_file = backend.workspace.root("AlphaApp") / "src" / "core" / "app.py"
        self.assertTrue(ws_file.is_file())

        # 2) ws_list + ws_read
        ok_ls, res_ls, _ = tools.execute("ws_list", {}, **kw)
        self.assertTrue(ok_ls)
        self.assertTrue(any(e["path"] == "src/core/app.py" for e in res_ls["entries"]))
        ok_rd, res_rd, _ = tools.execute("ws_read", {"path": "src/core/app.py"}, **kw)
        self.assertTrue(ok_rd)
        self.assertIn("return 'v1'", res_rd["content"])

        # 3) ws_edit preserves CRLF and records 1-click Undo backup
        ok_ed, res_ed, _ = tools.execute(
            "ws_edit",
            {"path": "src/core/app.py", "target": "return 'v1'", "replacement": "return 'v2'"},
            **kw,
        )
        self.assertTrue(ok_ed)
        self.assertTrue(res_ed["backup_id"])
        raw_after_edit = ws_file.read_bytes()
        self.assertIn(b"return 'v2'\r\n", raw_after_edit)

        # Undo ws_edit restores 'v1'
        undo_res = backend.pc_fs.undo_backup(res_ed["backup_id"])
        self.assertTrue(undo_res["undone"])
        self.assertIn(b"return 'v1'\r\n", ws_file.read_bytes())

        # 4) ws_delete + Undo restores deleted workspace file
        ok_del, res_del, _ = tools.execute("ws_delete", {"path": "src/core/app.py"}, **kw)
        self.assertTrue(ok_del)
        self.assertTrue(res_del["backup_id"])
        self.assertFalse(ws_file.exists())

        undo_del = backend.pc_fs.undo_backup(res_del["backup_id"])
        self.assertTrue(undo_del["undone"])
        self.assertTrue(ws_file.is_file())
        self.assertIn("return 'v1'", ws_file.read_text(encoding="utf-8"))

        # 5) Path traversal & credential leak attempts MUST be blocked
        ok_trav, _, _ = tools.execute("ws_write", {"path": "../escape.txt", "content": "nope"}, **kw)
        self.assertFalse(ok_trav)
        ok_leak, _, _ = tools.execute(
            "ws_write",
            {"path": "secret.py", "content": "KEY = 'sk-proj-abcdefghijklmnopqrstuvwxyz123456'"},
            **kw,
        )
        self.assertFalse(ok_leak)

    def test_agent_pause_checkpoint_resume_and_close(self):
        backend = self.server.backend
        chat = self._json("/api/chats", method="POST", body={"project": "AlphaApp", "title": "Agent Pause Test", "mode": "agent"})["chat"]
        cid = chat["id"]

        mock_adapter = backend.registry._adapters[ProviderKind.MOCK]
        orig_resp = mock_adapter._responder
        call_count = {"n": 0}
        step2_started = threading.Event()
        allow_step2_continue = threading.Event()
        pause_on_step2 = {"enabled": True}

        def scripted_resp(profile, req):
            call_count["n"] += 1
            n = call_count["n"]
            if n == 1:
                return (
                    "<<<TOOL_CALL>>>\n"
                    '{"tool":"ws_write","args":{"path":"hello.py","content":"print(\\"step1\\")\\n"}}\n'
                    "<<<END_TOOL_CALL>>>"
                )
            if n == 2 and pause_on_step2["enabled"]:
                step2_started.set()
                allow_step2_continue.wait(timeout=5)
                return "should be interrupted by pause"
            if n == 3:
                # Resumed step! Should create step2.py and finish on next turn
                return (
                    "<<<TOOL_CALL>>>\n"
                    '{"tool":"ws_write","args":{"path":"step2.py","content":"print(\\"step2\\")\\n"}}\n'
                    "<<<END_TOOL_CALL>>>"
                )
            return "Both hello.py and step2.py are created cleanly."

        mock_adapter._responder = scripted_resp
        try:
            # Start Agent run
            self._json(
                f"/api/chats/{cid}/agent",
                method="POST",
                body={
                    "project": "AlphaApp",
                    "content": "Create hello.py and step2.py",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "effort": "medium",
                    "max_steps": 6,
                    "language": "en",
                    "confirmed": True,
                },
            )
            self.assertTrue(step2_started.wait(timeout=5), "Agent step 2 did not start")

            # Send pause while step 2 is running (step 1 already created hello.py!)
            p_res = self._json(f"/api/chats/{cid}/pause", method="POST", body={})
            self.assertTrue(p_res["paused"])
            allow_step2_continue.set()

            # Wait for paused message with checkpoint to persist
            paused_msg = None
            for _ in range(80):
                ch = self._json(f"/api/chats/{cid}?project=AlphaApp")["chat"]
                asst = [m for m in ch["messages"] if m["role"] == "assistant"]
                if asst and asst[-1].get("meta", {}).get("agent_paused"):
                    paused_msg = asst[-1]
                    break
                time.sleep(0.05)

            self.assertIsNotNone(paused_msg, "Paused Agent message did not persist")
            self.assertIn("hello.py", paused_msg["meta"].get("workspace_files", []))
            self.assertTrue((backend.workspace.root("AlphaApp") / "hello.py").is_file())
            self.assertFalse((backend.workspace.root("AlphaApp") / "step2.py").exists())

            # Resume from checkpoint!
            pause_on_step2["enabled"] = False
            r_res = self._json(
                f"/api/chats/{cid}/agent/resume",
                method="POST",
                body={"project": "AlphaApp", "message_id": paused_msg["id"], "language": "en", "confirmed": True},
            )
            self.assertTrue(r_res["resumed"])

            resumed_msg = None
            for _ in range(80):
                ch = self._json(f"/api/chats/{cid}?project=AlphaApp")["chat"]
                found = [m for m in ch["messages"] if m["role"] == "assistant" and m.get("meta", {}).get("resumed_from") == paused_msg["id"]]
                if found and not found[-1].get("meta", {}).get("agent_paused"):
                    resumed_msg = found[-1]
                    break
                time.sleep(0.05)

            self.assertIsNotNone(resumed_msg, "Resumed Agent did not complete")
            self.assertTrue((backend.workspace.root("AlphaApp") / "step2.py").is_file())
            self.assertIn("hello.py", resumed_msg["meta"].get("workspace_files", []))
            self.assertIn("step2.py", resumed_msg["meta"].get("workspace_files", []))
            self.assertEqual(len(resumed_msg["meta"].get("agent_steps", [])), 2)

            # Also verify Close endpoint cleanly clears agent_paused without resuming
            backend.memory.update_message_meta(paused_msg["id"], {"agent_paused": True})
            cl_res = self._json(
                f"/api/chats/{cid}/agent/close",
                method="POST",
                body={"project": "AlphaApp", "message_id": paused_msg["id"]},
            )
            self.assertTrue(cl_res["closed"])
            closed_m = [m for m in cl_res["chat"]["messages"] if m["id"] == paused_msg["id"]][0]
            self.assertFalse(closed_m["meta"].get("agent_paused"))
            self.assertEqual(closed_m["meta"].get("stopped_reason"), "closed")
        finally:
            pause_on_step2["enabled"] = False
            allow_step2_continue.set()
            mock_adapter._responder = orig_resp

    def test_team_dag_pause_resume_and_terminate(self):
        backend = self.server.backend
        chat = self._json("/api/chats", method="POST", body={"project": "AlphaApp", "title": "DAG Pause", "mode": "team"})["chat"]
        cid = chat["id"]

        draft = {
            "goal": "Build two dependent steps",
            "source": "manual",
            "max_revisions": 0,
            "include_files": False,
            "manager": {
                "temp_id": "mgr",
                "name": "Manager",
                "role": "Manager",
                "account_id": "mock-local",
                "account_label": "Mock",
                "model": "mock-manager",
                "effort": "medium",
                "skills": [],
            },
            "members": [
                {
                    "temp_id": "m1",
                    "name": "Dev 1",
                    "role": "Developer",
                    "account_id": "mock-local",
                    "account_label": "Mock",
                    "model": "mock-coder",
                    "effort": "medium",
                    "skills": [],
                },
                {
                    "temp_id": "m2",
                    "name": "Dev 2",
                    "role": "Developer",
                    "account_id": "mock-local",
                    "account_label": "Mock",
                    "model": "mock-coder",
                    "effort": "medium",
                    "skills": [],
                },
            ],
            "tasks": [
                {"id": "t1", "member_id": "m1", "agent_name": "Dev 1", "role": "Developer", "task": "Step one", "depends_on": [], "wave": 0},
                {"id": "t2", "member_id": "m2", "agent_name": "Dev 2", "role": "Developer", "task": "Step two", "depends_on": ["t1"], "wave": 1},
            ],
        }

        mock_adapter = backend.registry._adapters[ProviderKind.MOCK]
        orig_resp = mock_adapter._responder
        t2_started = threading.Event()
        release_t2 = threading.Event()
        pause_on_t2 = {"enabled": True}
        executed_nodes: list[str] = []

        def dag_resp(profile, req):
            nid = (req.metadata or {}).get("node_id", "")
            executed_nodes.append(nid)
            if nid == "t2" and pause_on_t2["enabled"]:
                t2_started.set()
                release_t2.wait(timeout=5)
            return f"Completed {nid}"

        mock_adapter._responder = dag_resp
        try:
            started = self._json(
                "/api/jobs/start",
                method="POST",
                body={"project": "AlphaApp", "chat_id": cid, "draft": draft, "allow_paid_api": False, "confirmed": True},
            )
            jid = started["job_id"]
            self.assertTrue(t2_started.wait(timeout=5), "t2 did not start")

            # Pause while t2 is running -> t1 is already completed, t2 pauses cleanly!
            p_res = self._json(f"/api/jobs/{jid}/pause", method="POST", body={})
            self.assertTrue(p_res["paused"])
            release_t2.set()

            paused_job = None
            for _ in range(80):
                j = self._json(f"/api/jobs/{jid}")
                if not j["is_active"] and j["state"] == "paused":
                    paused_job = j
                    break
                time.sleep(0.05)

            self.assertIsNotNone(paused_job, "Team DAG job did not enter paused state")
            by_id = {n["node_id"]: n for n in paused_job["nodes"]}
            self.assertEqual(by_id["t1"]["state"], "completed")
            self.assertIn(by_id["t2"]["state"], ("paused", "ready"))

            # Resume paused job -> t1 MUST NOT re-run, t2 and final complete
            pause_on_t2["enabled"] = False
            self._json(f"/api/jobs/{jid}/resume", method="POST", body={"allow_paid_api": False, "confirmed": True})
            done_job = None
            for _ in range(80):
                j = self._json(f"/api/jobs/{jid}")
                if not j["is_active"] and j["state"] == "completed":
                    done_job = j
                    break
                time.sleep(0.05)

            self.assertIsNotNone(done_job, "Resumed Team DAG job did not complete")
            self.assertEqual(executed_nodes.count("t1"), 1, "Completed node t1 should not re-run on resume")
            self.assertIn("t2", executed_nodes)
            self.assertIn("final", executed_nodes)

            # Start a second job, pause it on t2, then Terminate & Close it cleanly
            pause_on_t2["enabled"] = True
            t2_started.clear()
            release_t2.clear()
            started2 = self._json(
                "/api/jobs/start",
                method="POST",
                body={"project": "AlphaApp", "chat_id": cid, "draft": draft, "allow_paid_api": False, "confirmed": True},
            )
            jid2 = started2["job_id"]
            self.assertTrue(t2_started.wait(timeout=5))
            self._json(f"/api/jobs/{jid2}/pause", method="POST", body={})
            release_t2.set()
            for _ in range(80):
                j = self._json(f"/api/jobs/{jid2}")
                if not j["is_active"] and j["state"] == "paused":
                    break
                time.sleep(0.05)

            term_res = self._json(f"/api/jobs/{jid2}/terminate", method="POST", body={})
            self.assertTrue(term_res["terminated"])
            self.assertEqual(term_res["job"]["state"], "cancelled")
            by_id2 = {n["node_id"]: n for n in term_res["job"]["nodes"]}
            self.assertEqual(by_id2["t1"]["state"], "completed")
            self.assertEqual(by_id2["t2"]["state"], "skipped")
        finally:
            pause_on_t2["enabled"] = False
            release_t2.set()
            mock_adapter._responder = orig_resp
            for _ in range(40):
                if not backend.job_cancels:
                    break
                time.sleep(0.05)

    def test_i18n_asset_and_language_propagation(self):
        # 1) Static i18n.js is served cleanly with both TR and EN tables
        with self._req("/assets/i18n.js") as resp:
            self.assertEqual(resp.status, 200)
            js = resp.read().decode("utf-8")
        self.assertIn("window.PO_I18N", js)
        self.assertTrue(
            "'welcome.title': 'How can I help?'" in js or "'welcome.title': 'How can I help you build?'" in js,
            "EN welcome.title key missing in i18n.js",
        )
        self.assertTrue(
            "'welcome.title': 'Nasıl yardımcı olabilirim?'" in js or "'welcome.title': 'Nasıl yardımcı olayım?'" in js,
            "TR welcome.title key missing in i18n.js",
        )

        # 2) Language='en' propagates to Direct Chat & Observer instructions
        backend = self.server.backend
        mock_adapter = backend.registry._adapters[ProviderKind.MOCK]
        orig_resp = mock_adapter._responder
        seen_instructions: list[str] = []

        def spy_resp(profile, req):
            seen_instructions.append(req.instruction)
            return "English reply OK"

        mock_adapter._responder = spy_resp
        try:
            chat = self._json("/api/chats", method="POST", body={"project": "AlphaApp", "title": "EN Chat", "mode": "chat"})["chat"]
            cid = chat["id"]
            self._json(
                f"/api/chats/{cid}/send",
                method="POST",
                body={
                    "project": "AlphaApp",
                    "content": "Hello in English",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "language": "en",
                    "confirmed": True,
                },
            )
            self._json(
                "/api/observer/ask",
                method="POST",
                body={
                    "project": "AlphaApp",
                    "prompt": "Summarize this project",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "language": "en",
                    "confirmed": True,
                },
            )
            for _ in range(60):
                if len(seen_instructions) >= 2:
                    break
                time.sleep(0.05)
            self.assertEqual(len(seen_instructions), 2)
            self.assertTrue(any("clear English Markdown" in s for s in seen_instructions))
            self.assertTrue(any("PolyOffice Observer" in s for s in seen_instructions))
        finally:
            mock_adapter._responder = orig_resp


if __name__ == "__main__":
    unittest.main()
