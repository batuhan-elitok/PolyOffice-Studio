"""Tests for persistent multi-chat threads, per-chat architectures, provider-independent
project memory, cross-model/account continuity, and strict security invariants.
"""
import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from polyoffice.memory_store import MEMORY_FENCE_NOTICE, MemoryStore
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.selfdev import TRUST_ROOT
from polyoffice.web_server import StudioServer


class TestMemoryAndChats(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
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
        self.assertIn("memory_store.py", TRUST_ROOT)
        for path in ("/api/chats?project=SUB%C3%9C%20ASIC", "/api/memory?project=SUB%C3%9C%20ASIC"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(path, auth=False)
            self.assertEqual(ctx.exception.code, 401)

    def test_multiple_independent_chats_and_architectures_per_project(self):
        self._create_project("UnityProj")
        c1 = json.loads(
            self._req(
                "/api/chats",
                method="POST",
                body={
                    "project": "UnityProj",
                    "title": "Oynanış Mimarisi",
                    "mode": "team",
                    "draft": {"goal": "Zıplama ve fizik", "members": [{"name": "Gameplay Dev"}], "tasks": []},
                },
            ).read()
        )["chat"]
        c2 = json.loads(
            self._req(
                "/api/chats",
                method="POST",
                body={
                    "project": "UnityProj",
                    "title": "UI & Menü Tasarımı",
                    "mode": "chat",
                    "draft": {"goal": "Ana menü UX", "members": [{"name": "UX Tasarımcı"}], "tasks": []},
                },
            ).read()
        )["chat"]

        listed = json.loads(self._req("/api/chats?project=UnityProj").read())["chats"]
        ids = {x["id"] for x in listed}
        self.assertIn(c1["id"], ids)
        self.assertIn(c2["id"], ids)

        # Each chat retains its own independent architecture draft and mode
        got1 = json.loads(self._req(f"/api/chats/{c1['id']}?project=UnityProj").read())["chat"]
        got2 = json.loads(self._req(f"/api/chats/{c2['id']}?project=UnityProj").read())["chat"]
        self.assertEqual(got1["mode"], "team")
        self.assertEqual(got1["draft"]["goal"], "Zıplama ve fizik")
        self.assertEqual(got2["mode"], "chat")
        self.assertEqual(got2["draft"]["goal"], "Ana menü UX")

        # Renaming a chat persists cleanly
        upd = json.loads(
            self._req(
                f"/api/chats/{c1['id']}/update",
                method="POST",
                body={"project": "UnityProj", "title": "Oynanış & Fizik v2"},
            ).read()
        )["chat"]
        self.assertEqual(upd["title"], "Oynanış & Fizik v2")

    def test_cross_model_memory_continuity_and_project_isolation(self):
        self._create_project("AlphaProj")
        self._create_project("BetaProj")

        # Add shared memories to AlphaProj and BetaProj
        mem_alpha = json.loads(
            self._req(
                "/api/memory",
                method="POST",
                body={
                    "project": "AlphaProj",
                    "title": "Motor Kararı",
                    "category": "architecture",
                    "content": "ALPHA_UNITY6_URP_MANDATORY: Tüm shaderlar URP 17 uyumlu olacak.",
                    "pinned": True,
                },
            ).read()
        )["memory"]
        self._req(
            "/api/memory",
            method="POST",
            body={
                "project": "BetaProj",
                "title": "Gizli Beta Kararı",
                "category": "decision",
                "content": "BETA_SECRET_ARCHITECTURE_SHOULD_NOT_LEAK",
                "pinned": True,
            },
        )

        # Capture prompts sent to mock provider across two different models in the same chat
        seen_prompts = []

        def responder(profile, req):
            seen_prompts.append((req.model, req.instruction, req.prompt))
            return f"Yanıt ({req.model}): anlaşıldı."

        from polyoffice.budget_guard import ProviderKind

        self.server.backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=responder)

        chat = json.loads(
            self._req("/api/chats", method="POST", body={"project": "AlphaProj", "title": "Çapraz Model Test", "mode": "chat"}).read()
        )["chat"]

        # Turn 1 with mock-manager
        self._req(
            f"/api/chats/{chat['id']}/send",
            method="POST",
            body={
                "project": "AlphaProj",
                "content": "TURN1_MARKER: Envanter sistemi için ScriptableObject kullanalım.",
                "account_id": "mock-local",
                "model": "mock-manager",
                "effort": "medium",
                "confirmed": True,
            },
        )
        # Wait briefly for Turn 1 completion
        for _ in range(40):
            cur = json.loads(self._req(f"/api/chats/{chat['id']}?project=AlphaProj").read())["chat"]
            if len(cur["messages"]) >= 2:
                break
            time.sleep(0.05)
        self.assertEqual(len(cur["messages"]), 2)

        # Turn 2 switching to a DIFFERENT model (mock-coder) in the SAME chat
        self._req(
            f"/api/chats/{chat['id']}/send",
            method="POST",
            body={
                "project": "AlphaProj",
                "content": "Şimdi bu kararlara göre kayıt sistemini öner.",
                "account_id": "mock-local",
                "model": "mock-coder",
                "effort": "low",
                "confirmed": True,
            },
        )
        for _ in range(40):
            cur = json.loads(self._req(f"/api/chats/{chat['id']}?project=AlphaProj").read())["chat"]
            if len(cur["messages"]) >= 4:
                break
            time.sleep(0.05)
        self.assertEqual(len(cur["messages"]), 4)
        self.assertEqual(len(seen_prompts), 2)

        # Verify Turn 2 on the NEW model received AlphaProj memory + Turn 1 history + DATA ONLY fence,
        # and ZERO leakage from BetaProj!
        mod2, inst2, prompt2 = seen_prompts[1]
        self.assertEqual(mod2, "mock-coder")
        self.assertIn(MEMORY_FENCE_NOTICE, inst2)
        self.assertIn("ALPHA_UNITY6_URP_MANDATORY", prompt2)
        self.assertIn("TURN1_MARKER", prompt2)
        self.assertNotIn("BETA_SECRET_ARCHITECTURE_SHOULD_NOT_LEAK", prompt2)

        # Deleting the chat MUST NOT delete Project Shared Memory!
        self._req(f"/api/chats/{chat['id']}?project=AlphaProj", method="DELETE")
        mems_after = json.loads(self._req("/api/memory?project=AlphaProj").read())["memories"]
        self.assertTrue(any(m["id"] == mem_alpha["id"] for m in mems_after))

        # Cross-project access to AlphaProj memory via BetaProj fails with 404
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(f"/api/memory/{mem_alpha['id']}?project=BetaProj", method="DELETE")
        self.assertEqual(ctx.exception.code, 404)

    def test_credential_leak_protection_in_memory_and_chats(self):
        self._create_project("SecProj")
        chat = json.loads(
            self._req("/api/chats", method="POST", body={"project": "SecProj", "title": "Güvenlik", "mode": "chat"}).read()
        )["chat"]

        secret_samples = [
            "OpenAI key: sk-proj-abcdefghijklmnopqrstuvwxyz123456",
            "GitHub token: ghp_1234567890abcdefghijklmnopqrstuvwx",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA...",
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc1234567890",
        ]
        for bad in secret_samples:
            with self.assertRaises(urllib.error.HTTPError) as ctx_m:
                self._req(
                    "/api/memory",
                    method="POST",
                    body={"project": "SecProj", "title": "Sır Testi", "content": bad},
                )
            self.assertEqual(ctx_m.exception.code, 400)

            with self.assertRaises(urllib.error.HTTPError) as ctx_c:
                self._req(
                    f"/api/chats/{chat['id']}/send",
                    method="POST",
                    body={
                        "project": "SecProj",
                        "content": bad,
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "confirmed": True,
                    },
                )
            self.assertEqual(ctx_c.exception.code, 400)

        # Ensure nothing leaked into memory or chat messages
        self.assertEqual(json.loads(self._req("/api/memory?project=SecProj").read())["memories"], [])
        got = json.loads(self._req(f"/api/chats/{chat['id']}?project=SecProj").read())["chat"]
        self.assertEqual(got["messages"], [])

    def test_team_dag_job_linked_to_chat_persists_reply_and_injects_memory(self):
        self._create_project("DagChatProj")
        self._req(
            "/api/memory",
            method="POST",
            body={
                "project": "DagChatProj",
                "title": "Test Standardı",
                "category": "constraint",
                "content": "SHARED_MEMORY_DAG_TOKEN_XYZ",
                "pinned": True,
            },
        )
        chat = json.loads(
            self._req("/api/chats", method="POST", body={"project": "DagChatProj", "title": "DAG Sohbeti", "mode": "team"}).read()
        )["chat"]

        draft = json.loads(
            self._req(
                "/api/plan/local",
                method="POST",
                body={
                    "project": "DagChatProj",
                    "goal": "Basit bir görev özeti oluştur",
                    "manager_choice": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
                    "max_revisions": 0,
                },
            ).read()
        )["draft"]

        started = json.loads(
            self._req(
                "/api/jobs/start",
                method="POST",
                body={"project": "DagChatProj", "chat_id": chat["id"], "draft": draft, "confirmed": True},
            ).read()
        )
        job_id = started["job_id"]
        for _ in range(60):
            detail = json.loads(self._req(f"/api/jobs/{job_id}").read())
            if not detail["is_active"] and detail["state"] in ("completed", "needs_review", "failed"):
                break
            time.sleep(0.05)

        self.assertEqual(detail["state"], "completed")
        # Linked chat must now hold user + completed assistant message with job_id!
        got_chat = json.loads(self._req(f"/api/chats/{chat['id']}?project=DagChatProj").read())["chat"]
        self.assertEqual(len(got_chat["messages"]), 2)
        self.assertEqual(got_chat["messages"][0]["role"], "user")
        self.assertEqual(got_chat["messages"][1]["role"], "assistant")
        self.assertEqual(got_chat["messages"][1]["job_id"], job_id)
        self.assertTrue(len(got_chat["messages"][1]["content"]) > 0)
        # Job reference must have received the pinned shared project memory!
        job_row = self.server.backend.orchestrator.get_job(job_id)
        self.assertIn("SHARED_MEMORY_DAG_TOKEN_XYZ", job_row["reference"])


if __name__ == "__main__":
    unittest.main()
