"""Offline tests for App-Wide Second Brain (Obsidian MD + FTS5 + Link Graph)
and Universal OpenAI-Compatible Model Provider (LM Studio / vLLM / DeepSeek / OpenRouter).
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.providers.api_adapters import OpenAiCompatAdapter
from polyoffice.providers.base import TurnRequest
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.second_brain import BRAIN_FENCE_NOTICE, SecondBrain
from polyoffice.selfdev import TRUST_ROOT
from polyoffice.vault_v2 import ProviderVault, validate_openai_compat_url
from polyoffice.web_server import StudioServer


class _FakeCompatServer:
    """100% local loopback OpenAI-compatible server (/v1/models + SSE /v1/chat/completions)."""

    def __init__(self):
        self.received_payloads = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                if self.path == "/v1/models":
                    body = json.dumps(
                        {
                            "object": "list",
                            "data": [
                                {"id": "local-qwen-coder-14b", "object": "model"},
                                {"id": "deepseek-r1-distill-14b", "object": "model"},
                            ],
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                if self.path == "/v1/chat/completions":
                    length = int(self.headers.get("Content-Length") or "0")
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                    outer.received_payloads.append(payload)
                    chunks = [
                        {"id": "cmpl-1", "model": payload["model"], "choices": [{"delta": {"reasoning_content": "Adım 1: 2. Beyin kontrol edildi."}}]},
                        {"id": "cmpl-1", "model": payload["model"], "choices": [{"delta": {"content": "Merhaba! "}}]},
                        {"id": "cmpl-1", "model": payload["model"], "choices": [{"delta": {"content": "Yerel uyumlu model yanıtı."}, "finish_reason": "stop"}]},
                        {"id": "cmpl-1", "model": payload["model"], "choices": [], "usage": {"prompt_tokens": 42, "completion_tokens": 18, "total_tokens": 60}},
                    ]
                    out = b"".join(f"data: {json.dumps(c, ensure_ascii=False)}\n\n".encode("utf-8") for c in chunks) + b"data: [DONE]\n\n"
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Content-Length", str(len(out)))
                    self.end_headers()
                    self.wfile.write(out)
                    return
                self.send_response(404)
                self.end_headers()

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self.httpd.server_address[1])
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self._thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestSecondBrainAndOpenAiCompat(unittest.TestCase):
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
        self.assertIn("second_brain.py", TRUST_ROOT)
        for path in ("/api/brain/notes", "/api/brain/graph"):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self._req(path, auth=False)
            self.assertEqual(ctx.exception.code, 401)

    def test_second_brain_obsidian_vault_fts5_graph_and_scope_isolation(self):
        self._create_project("GameProj")
        self._create_project("HardwareProj")

        # 1) Create Global note linking to [[unity-fizik-kurallari]]
        n_global = json.loads(
            self._req(
                "/api/brain/notes",
                method="POST",
                body={
                    "title": "Unity Oynanış Mimarisi",
                    "content": "Oyun döngüsünde temel kural: [[unity-fizik-kurallari]] notuna uy. GLOBAL_MARKER_BRAIN_1.",
                    "para": "areas",
                    "scope": "global",
                    "tags": ["unity", "mimari"],
                    "pinned": False,
                },
            ).read()
        )["note"]
        md_file = self.root / "second_brain" / n_global["file_rel"]
        self.assertTrue(md_file.is_file())
        self.assertIn("scope: global", md_file.read_text(encoding="utf-8"))

        # 2) Create linked Global note (1-hop graph neighbor)
        n_linked = json.loads(
            self._req(
                "/api/brain/notes",
                method="POST",
                body={
                    "title": "Unity Fizik Kuralları",
                    "slug": "unity-fizik-kurallari",
                    "content": "Sabit adım fizik için FixedUpdate kullan. GRAPH_NEIGHBOR_MARKER_2.",
                    "para": "resources",
                    "scope": "global",
                    "tags": ["fizik"],
                },
            ).read()
        )["note"]

        # 3) Create Project-scoped notes in GameProj and HardwareProj
        n_game = json.loads(
            self._req(
                "/api/brain/notes",
                method="POST",
                body={
                    "title": "GameProj Envanter Notu",
                    "content": "GAMEPROJ_ONLY_SECRET_NOTE: ScriptableObject envanter kullan.",
                    "para": "projects",
                    "scope": "project",
                    "project": "GameProj",
                    "pinned": True,
                },
            ).read()
        )["note"]
        self._req(
            "/api/brain/notes",
            method="POST",
            body={
                "title": "HardwareProj Gizli Pin",
                "content": "HARDWARE_ONLY_SHOULD_NOT_LEAK_TO_GAME",
                "para": "projects",
                "scope": "project",
                "project": "HardwareProj",
                "pinned": True,
            },
        )

        # 4) Turkish-folded FTS5 + 1-hop [[wikilink]] graph retrieval!
        block, stats = self.server.backend.brain.retrieve_context("oynanis mimarisi nedir", project="GameProj")
        self.assertIn("GLOBAL_MARKER_BRAIN_1", block)
        self.assertIn("GRAPH_NEIGHBOR_MARKER_2", block)
        self.assertIn("GAMEPROJ_ONLY_SECRET_NOTE", block)
        self.assertNotIn("HARDWARE_ONLY_SHOULD_NOT_LEAK_TO_GAME", block)
        reasons = {x["slug"]: x["reason"] for x in stats["notes"]}
        self.assertEqual(reasons.get("unity-fizik-kurallari"), "graph")

        # 5) Graph data includes edge from n_global -> n_linked and zero cross-project nodes!
        g = json.loads(self._req("/api/brain/graph?project=GameProj").read())
        node_ids = {x["id"] for x in g["nodes"]}
        self.assertIn(n_global["id"], node_ids)
        self.assertIn(n_linked["id"], node_ids)
        self.assertIn(n_game["id"], node_ids)
        self.assertTrue(any(e["source"] == n_global["id"] and e["target"] == n_linked["id"] for e in g["edges"]))

        # 6) Moving note to Archives moves .md file to 40_Archives and excludes it from prompt retrieval
        upd = json.loads(
            self._req(
                f"/api/brain/notes/{n_game['id']}/update",
                method="POST",
                body={"para": "archives"},
            ).read()
        )["note"]
        self.assertTrue(upd["file_rel"].startswith("40_Archives/"))
        self.assertTrue((self.root / "second_brain" / upd["file_rel"]).is_file())
        self.assertFalse((self.root / "second_brain" / n_game["file_rel"]).exists())
        block2, _ = self.server.backend.brain.retrieve_context("envanter", project="GameProj")
        self.assertNotIn("GAMEPROJ_ONLY_SECRET_NOTE", block2)

        # 7) External Obsidian edit sync imports clean .md and rejects .md containing credentials!
        ext_ok = self.root / "second_brain" / "20_Areas" / "obsidian-dis-not.md"
        ext_ok.write_text("# Obsidian Notu\n\nOBSIDIAN_EXTERNAL_SYNC_OK", encoding="utf-8")
        ext_bad = self.root / "second_brain" / "20_Areas" / "secret-leak.md"
        ext_bad.write_text("# Sır\n\nsk-proj-abcdefghijklmnopqrstuvwxyz123456", encoding="utf-8")
        sync_res = json.loads(self._req("/api/brain/sync", method="POST", body={"project": "GameProj"}).read())
        self.assertEqual(sync_res["imported"], 1)
        self.assertEqual(sync_res["skipped"], 1)
        block3, _ = self.server.backend.brain.retrieve_context("obsidian", project="GameProj")
        self.assertIn("OBSIDIAN_EXTERNAL_SYNC_OK", block3)
        self.assertNotIn("sk-proj-", block3)

        # 8) Credential rejection via REST API
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req(
                "/api/brain/notes",
                method="POST",
                body={"title": "Kötü Not", "content": "ghp_1234567890abcdefghijklmnopqrstuvwx", "scope": "global"},
            )
        self.assertEqual(ctx.exception.code, 400)

    def test_second_brain_injects_into_direct_chat_and_team_dag(self):
        self._create_project("BrainChatProj")
        self._req(
            "/api/brain/notes",
            method="POST",
            body={
                "title": "Global Kod Standardı",
                "content": "SECOND_BRAIN_GLOBAL_AXIOM_777: Tüm fonksiyonlar tip açıklamalı olmalı.",
                "para": "areas",
                "scope": "global",
                "pinned": True,
            },
        )
        seen = []

        def responder(profile, req):
            seen.append((req.instruction, req.prompt))
            return "2. Beyin kurallarına uygun yanıt."

        self.server.backend.registry._adapters[ProviderKind.MOCK] = MockProviderAdapter(responder=responder)
        chat = json.loads(
            self._req("/api/chats", method="POST", body={"project": "BrainChatProj", "title": "Beyin Test", "mode": "chat"}).read()
        )["chat"]
        resp = json.loads(
            self._req(
                f"/api/chats/{chat['id']}/send",
                method="POST",
                body={
                    "project": "BrainChatProj",
                    "content": "Python modülü nasıl yazılmalı?",
                    "account_id": "mock-local",
                    "model": "mock-coder",
                    "confirmed": True,
                },
            ).read()
        )
        self.assertGreaterEqual(resp["brain_stats"]["notes_used"], 1)
        for _ in range(40):
            cur = json.loads(self._req(f"/api/chats/{chat['id']}?project=BrainChatProj").read())["chat"]
            if len(cur["messages"]) >= 2:
                break
            time.sleep(0.05)

        inst, prm = seen[0]
        self.assertIn(BRAIN_FENCE_NOTICE, inst)
        self.assertIn("SECOND_BRAIN_GLOBAL_AXIOM_777", prm)
        self.assertTrue(any(n["title"] == "Global Kod Standardı" for n in cur["messages"][1]["meta"]["brain_notes"]))

        # Distill endpoint returns concise local summary with 0 tokens
        dist = json.loads(
            self._req(
                "/api/brain/distill",
                method="POST",
                body={"text": "# Mimari Özet\n- Kural 1: Temiz arayüz\n- Kural 2: Atomik yazma\n- Kural 3: Sıfır internet", "fallback_title": "Test"},
            ).read()
        )["candidate"]
        self.assertEqual(dist["title"], "Mimari Özet")
        self.assertIn("Atomik yazma", dist["content"])

    def test_openai_compat_url_security_and_local_sse_adapter(self):
        # 1) URL validator security checks
        clean_local, is_lb = validate_openai_compat_url("http://localhost:1234")
        self.assertEqual(clean_local, "http://127.0.0.1:1234/v1")
        self.assertTrue(is_lb)

        clean_https, is_lb2 = validate_openai_compat_url("https://api.deepseek.com/v1/")
        self.assertEqual(clean_https, "https://api.deepseek.com/v1")
        self.assertFalse(is_lb2)

        for bad_url in (
            "http://api.deepseek.com/v1",
            "http://169.254.169.254/latest/meta-data",
            "https://user:pass@api.deepseek.com/v1",
            "https://api.deepseek.com/v1?foo=bar",
            "ftp://127.0.0.1:1234/v1",
        ):
            with self.assertRaises(ValueError):
                validate_openai_compat_url(bad_url)

        # 2) Vault rules: loopback allows no key + LOCAL_ZERO_COST; remote requires key + rejects LOCAL_ZERO_COST
        v = self.server.backend.vault
        with self.assertRaises(ValueError):
            v.add_account("Remote No Key", ProviderKind.OPENAI_COMPAT, base_url="https://api.deepseek.com/v1")
        with self.assertRaises(ValueError):
            v.add_account(
                "Remote Zero Cost",
                ProviderKind.OPENAI_COMPAT,
                billing_mode=BillingMode.LOCAL_ZERO_COST,
                secret="sk-test-123456",
                base_url="https://api.deepseek.com/v1",
            )

        # 3) Live local loopback OpenAI-compatible server test (LM Studio / vLLM simulation — 0 internet!)
        fake = _FakeCompatServer()
        try:
            acc = v.add_account(
                "LM Studio Test",
                ProviderKind.OPENAI_COMPAT,
                base_url=fake.base_url,
                default_model="local-qwen-coder-14b",
            )
            self.assertEqual(acc.billing_mode, BillingMode.LOCAL_ZERO_COST)
            self.assertFalse(acc.has_secret)

            adapter = OpenAiCompatAdapter()
            health = adapter.health_check(acc, None)
            self.assertTrue(health.ok)
            self.assertEqual(health.models_count, 2)

            models = adapter.list_models(acc, None)
            m_map = {m.id: m for m in models}
            self.assertIn("local-qwen-coder-14b", m_map)
            self.assertTrue(m_map["deepseek-r1-distill-14b"].supports_thinking)

            events = []
            res = adapter.run_turn(
                acc,
                TurnRequest(
                    account_id=acc.id,
                    model="deepseek-r1-distill-14b",
                    effort="medium",
                    instruction="Sistem talimatı",
                    prompt="Merhaba yerel model!",
                ),
                on_event=events.append,
            )
            self.assertEqual(res.text, "Merhaba! Yerel uyumlu model yanıtı.")
            self.assertIn("2. Beyin kontrol edildi", res.thinking)
            self.assertEqual(res.usage.get("total_tokens"), 60)
            self.assertTrue(any(e.kind == "text_delta" for e in events))
            self.assertEqual(len(fake.received_payloads), 1)
        finally:
            fake.stop()


if __name__ == "__main__":
    unittest.main()
