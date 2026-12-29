"""Offline tests for v1.4.0:
- Automatic zero-token Neural Second Brain capture (preferences, rules, decisions) + [[wikilink]] wiring
- Lean 2-hop branch-following retrieval + Hebbian hit reinforcement + user edit/delete of auto notes
- Per-message "2. beyini kullanma" / `use_brain=False` pure native bypass
- Categorized Skill Center (coding, research, management, qa_security, design_ux, custom)
"""
import json
from pathlib import Path
import tempfile
import time
import unittest
import urllib.request

from polyoffice.budget_guard import ProviderKind
from polyoffice.second_brain import should_bypass_brain
from polyoffice.web_server import StudioServer, infer_skill_category


class TestV140NeuralBrainAndSkillCategories(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name) / "studio_data"
        self.server = StudioServer(self.root, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.base = self.server.base_url
        self.tok = self.server.backend.token
        self._json("/api/projects", method="POST", body={"name": "Alpha", "autonomy": 2})

    def tearDown(self):
        self.server.stop()
        self._td.cleanup()

    def _json(self, path: str, *, method: str = "GET", body: dict | None = None):
        headers = {"X-PolyOffice-Token": self.tok}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Origin"] = self.base
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_auto_capture_neural_brain_and_user_edit_delete(self):
        brain = self.server.backend.brain
        # Seed a related note so synaptic [[wikilink]] wiring connects automatically
        seed = brain.create_note(
            title="Unity 6 URP Rehberi",
            content="Unity 6 üzerinde URP Render Graph performans ayarları.",
            para="resources",
            scope="global",
            tags=["unity", "urp"],
        )

        # Conversation automatically teaches preferences, constraints & project decisions (0 extra tokens)
        cap = brain.auto_capture_from_turn(
            "Her zaman kısa ve net Python tip açıklamaları tercih ediyorum. "
            "Asla BinaryFormatter kullanma. "
            "Mimari olarak Unity 6 URP kullanacağım.",
            project="Alpha",
            model="mock-coder",
            chat_id="c1",
        )
        self.assertGreaterEqual(cap["captured"], 3)
        slugs = {n["slug"] for n in cap["notes"]}
        self.assertIn("kullanici-tercihleri", slugs)
        self.assertIn("kullanici-kurallari", slugs)

        # Verify synaptic [[wikilink]] connected decision node to Unity 6 URP seed note
        dec_note = next(n for n in cap["notes"] if n["kind"] == "decision")
        self.assertIn(seed["slug"], dec_note["links"])

        # Credentials in prompt must NEVER be auto-captured
        cap_sec = brain.auto_capture_from_turn(
            "Tercih ediyorum anahtarım sk-proj-abcdefghijklmnopqrstuvwxyz123456 olsun.",
            project="Alpha",
        )
        self.assertEqual(cap_sec["captured"], 0)

        # User can edit AND delete any auto-learned note freely via REST API
        pref_id = next(n["id"] for n in cap["notes"] if n["kind"] == "preference")
        upd = self._json(
            f"/api/brain/notes/{pref_id}/update",
            method="POST",
            body={"content": "Kullanıcı tarafından güncellenen temiz tercih."},
        )
        self.assertIn("güncellenen temiz tercih", upd["note"]["content"])

        deleted = self._json(f"/api/brain/notes/{pref_id}", method="DELETE")
        self.assertTrue(deleted["deleted"])

    def test_lean_branch_following_and_hebbian_hits(self):
        brain = self.server.backend.brain
        n3 = brain.create_note(title="Shader Optimizasyon", content="SRP Batcher uyumluluğunu koru.", para="resources", scope="global", slug="shader-opt")
        n2 = brain.create_note(title="URP Boru Hattı", content="URP detayları için [[shader-opt]] dalına bak.", para="areas", scope="global", slug="urp-hatti")
        n1 = brain.create_note(title="Oyun Motoru Kararı", content="Unity 6 seçildi, bağlı dal: [[urp-hatti]].", para="projects", scope="project", project="Alpha", slug="oyun-motoru")

        block, stats = brain.retrieve_context("Unity oyun motoru kararı", project="Alpha")
        self.assertFalse(stats.get("bypassed"))
        self.assertLessEqual(stats["bytes"], 2400)
        self.assertIn("Dallar:", block)
        self.assertTrue(any("oyun-motoru" in b and "urp-hatti" in b for b in stats["branches"]))
        self.assertTrue(any("urp-hatti" in b and "shader-opt" in b for b in stats["branches"]))

        # Verify Hebbian hit reinforcement incremented hits on retrieved nodes
        n1_after = brain.get_note(n1["id"], project="Alpha")
        self.assertGreaterEqual(n1_after["hits"], 1)
        self.assertGreaterEqual(brain.get_note(n2["id"])["hits"], 1)
        self.assertGreaterEqual(brain.get_note(n3["id"])["hits"], 1)

    def test_bypass_brain_by_phrase_and_toggle(self):
        # Detector accuracy
        self.assertTrue(should_bypass_brain("2. beyini kullanma, bana sıfırdan fikir ver"))
        self.assertTrue(should_bypass_brain("Hafızasız cevapla lütfen"))
        self.assertTrue(should_bypass_brain("Don't use second brain for this answer"))
        self.assertFalse(should_bypass_brain("2. beyin nasıl çalışır açıkla"))

        backend = self.server.backend
        backend.brain.create_note(
            title="Özel Kural",
            content="UNIQUE_SECRET_PREF_XYZ her zaman kullan.",
            para="areas",
            scope="global",
            pinned=True,
        )
        backend.memory.add_memory("Alpha", title="Proje Notu", content="UNIQUE_MEM_ABC", pinned=True)

        mock_adapter = backend.registry._adapters[ProviderKind.MOCK]
        orig_resp = mock_adapter._responder
        seen_prompts: list[str] = []

        def spy(profile, req):
            seen_prompts.append(req.prompt)
            return "Tamam"

        mock_adapter._responder = spy
        try:
            chat = self._json("/api/chats", method="POST", body={"project": "Alpha", "title": "Bypass Test", "mode": "chat"})["chat"]
            cid = chat["id"]

            def _wait_asst(expected_n: int) -> None:
                for _ in range(80):
                    ch = self._json(f"/api/chats/{cid}?project=Alpha")["chat"]
                    asst = [m for m in ch["messages"] if m["role"] == "assistant"]
                    if len(asst) >= expected_n:
                        return
                    time.sleep(0.05)

            # 1) Normal message -> receives Second Brain + Memory
            self._json(
                f"/api/chats/{cid}/send",
                method="POST",
                body={"project": "Alpha", "content": "Merhaba Python önerisi ver", "account_id": "mock-local", "model": "mock-coder", "use_brain": True, "confirmed": True},
            )
            _wait_asst(1)
            # 2) Phrase bypass ("2. beyini kullanma") -> pure native prompt, NO brain, NO memory
            self._json(
                f"/api/chats/{cid}/send",
                method="POST",
                body={"project": "Alpha", "content": "2. beyini kullanma, bana özgün cevap ver", "account_id": "mock-local", "model": "mock-coder", "use_brain": True, "confirmed": True},
            )
            _wait_asst(2)
            # 3) UI Toggle bypass (`use_brain=False`) -> pure native prompt
            self._json(
                f"/api/chats/{cid}/send",
                method="POST",
                body={"project": "Alpha", "content": "Sıradan bir soru soruyorum", "account_id": "mock-local", "model": "mock-coder", "use_brain": False, "confirmed": True},
            )
            _wait_asst(3)

            self.assertEqual(len(seen_prompts), 3)
            self.assertIn("UNIQUE_SECRET_PREF_XYZ", seen_prompts[0])
            self.assertNotIn("UNIQUE_SECRET_PREF_XYZ", seen_prompts[1])
            self.assertNotIn("UNIQUE_MEM_ABC", seen_prompts[1])
            self.assertNotIn("UNIQUE_SECRET_PREF_XYZ", seen_prompts[2])
            self.assertNotIn("UNIQUE_MEM_ABC", seen_prompts[2])

            ch = self._json(f"/api/chats/{cid}?project=Alpha")["chat"]
            asst = [m for m in ch["messages"] if m["role"] == "assistant"]
            self.assertFalse(asst[0]["meta"].get("brain_bypassed"))
            self.assertTrue(asst[1]["meta"].get("brain_bypassed"))
            self.assertTrue(asst[2]["meta"].get("brain_bypassed"))
        finally:
            mock_adapter._responder = orig_resp

    def test_skill_categories_classification_and_creation(self):
        # Load all 15 sample skills and verify clean categorization across domains
        res = self._json("/api/skills/load-samples", method="POST", body={"project": "Alpha"})
        by_name = {s["name"]: s["category"] for s in res["skills"]}
        self.assertEqual(by_name["implementation-engineer"], "coding")
        self.assertEqual(by_name["technical-researcher"], "research")
        self.assertEqual(by_name["project-manager"], "management")
        self.assertEqual(by_name["qa-bug-hunter"], "qa_security")
        self.assertEqual(by_name["user-experience-review"], "design_ux")

        # Creating a custom skill with explicit category preserves frontmatter category
        created = self._json(
            "/api/skills/create",
            method="POST",
            body={
                "name": "my-custom-tool",
                "description": "Özel yardımcı akış",
                "category": "research",
                "body": "## Kurallar\n- Kaynakları doğrula.",
                "auto_approve": True,
                "confirmed": True,
                "project": "Alpha",
            },
        )
        found = [s for s in created["skills"] if s["name"] == "my-custom-tool"][0]
        self.assertEqual(found["category"], "research")
        self.assertEqual(infer_skill_category("foo", "bar", "---\nname: foo\ncategory: management\n---\nBody"), "management")


if __name__ == "__main__":
    unittest.main()
