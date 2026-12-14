"""Global and project-only Codex connections share the live Studio vault."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from polyoffice.brain_mcp_server import BrainMcpServer, TOOLS_SPEC
from polyoffice.second_brain import SecondBrain


class TestCodexBrain(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.vault = Path(tmp.name)
        self.studio = SecondBrain(self.vault)
        self.addCleanup(self.studio.close)
        self.codex = BrainMcpServer(self.vault, codex_project="PolyOffice")
        self.addCleanup(self.codex.close)

    def call(self, name, *, error=False, **args):
        response = self.codex.handle_message({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args},
        })["result"]
        self.assertEqual(response["isError"], error, response)
        return json.loads(response["content"][0]["text"])

    def test_capture_is_scoped_attributed_and_deduplicated(self):
        fact = "PolyOffice projesinde 2. Beyin için her zaman kısa ve net Türkçe yanıt tercih ediyorum."
        result = self.call("brain_capture", user_message=fact)
        self.assertEqual(result["captured"], 1)
        slug = result["notes"][0]["slug"]
        again = self.call("brain_capture", user_message=fact)
        self.assertEqual(again["captured"] + again["updated"] + again["failed"], 0)
        note = self.studio.get_note(slug, project="PolyOffice")
        self.assertEqual(note["content"].count(fact.rstrip(".")), 1)
        self.assertEqual((note["source_model"], note["source_chat_id"]), ("codex", "codex-mcp"))
        self.assertIn("Türkçe", self.call("brain_roadmap", query="Türkçe yanıt")["context"])
        self.assertEqual(self.studio.list_model_visible_notes(project="Another"), [])
        self.studio.update_note(note["id"], visibility="private")
        blocked = self.call("brain_capture", user_message="Bundan sonra uzun yanıt tercih ediyorum.")
        self.assertEqual(blocked["updated"], 0)
        self.assertEqual(self.studio.get_note(slug, project="PolyOffice")["content"], note["content"])

    def test_project_is_fixed_without_changing_other_clients(self):
        tools = self.codex.handle_message({"id": 1, "method": "tools/list"})["result"]["tools"]
        for tool in tools:
            self.assertNotIn("project", tool["inputSchema"]["properties"])
        self.assertIn("project", TOOLS_SPEC[0]["inputSchema"]["properties"])
        foreign = self.studio.create_note(title="Other", content="Hidden", scope="project", project="Other")
        self.studio.create_note(title="Public", content="Visible")
        self.assertEqual(self.call("brain_search")["count"], 1)
        self.call("brain_read", slug=foreign["slug"], error=True)
        self.call("brain_search", project="Other", error=True)
        self.call("brain_save", title="Test", content="Example", scope="global", error=True)
        self.call("brain_save", title="Test", content="Example", supersedes="public", error=True)
        saved = self.call("brain_save", title="Test", content="Project details")
        self.assertEqual((saved["scope"], saved["project"]), ("project", "PolyOffice"))
        self.assertEqual(self.studio.get_note(saved["slug"], project="PolyOffice")["source_model"], "codex-mcp")

    def test_opt_out_and_secret_guards(self):
        self.assertTrue(self.call("brain_roadmap", query="2. beyni kullanma")["bypassed"])
        skip = "Bunu kaydetme. Her zaman Türkçe yanıt tercih ediyorum."
        self.assertTrue(self.call("brain_capture", user_message=skip)["skipped_by_user_cue"])
        self.assertTrue(self.call("brain_save", title="Özel", content=skip)["skipped_by_user_cue"])
        self.call("brain_capture", user_message="Her zaman kullandığım şifre: dummy123", error=True)
        self.call("brain_capture", user_message="Her zaman Türkçe yanıt tercih ediyorum.\nİkinci satır.", error=True)
        self.call("brain_save", title="Test", content="sk-" + "z" * 32, error=True)
        self.assertEqual(self.studio.stats()["total"], 0)

    def test_missing_vault_does_not_silently_create_a_second_brain(self):
        missing = self.vault / "missing"
        with self.assertRaises(FileNotFoundError):
            BrainMcpServer(missing, codex_project="PolyOffice")
        self.assertFalse(missing.exists())

    def workspace(self, name):
        root = self.vault / "workspaces" / name
        (root / ".git").mkdir(parents=True)
        (root / "src").mkdir()
        with patch.object(Path, "cwd", return_value=root / "src"):
            client = BrainMcpServer(self.vault, codex=True)
        self.addCleanup(client.close)
        return client

    def test_global_preferences_and_profile_across_projects(self):
        self.codex = self.workspace("ASIC_Duzenleme")
        local = self.call("brain_capture", scope="project",
                          user_message="Bu projede raporları Markdown olarak yazmayı tercih ediyorum.")
        project_slug = local["notes"][0]["slug"]
        self.assertEqual(self.call("brain_read", slug=project_slug)["project"], "ASIC_Duzenleme")
        for kind, fact in [
            ("preference", "Tüm projelerde 2. Beyin için kısa ve net Türkçe raporları tercih ediyorum."),
            ("profile", "Benim adım Test Kullanıcısı."),
        ]:
            result = self.call("brain_capture", scope="global", user_message=fact)
            self.assertEqual(result["captured"], 1)
            note = result["notes"][0]
            self.assertEqual((note["scope"], note["kind"], note["project"]), ("global", kind, ""))
            body = self.studio.get_note(note["slug"])["content"]
            self.assertNotIn(project_slug, body)
            self.assertNotIn("ASIC_Duzenleme", body)
        self.codex = self.workspace("ChaCha20")
        self.assertEqual(self.call("brain_roadmap", query="Türkçe raporlar")["project"], "ChaCha20")
        self.assertEqual(self.call("brain_search")["count"], 2)
        self.call("brain_read", slug=project_slug, error=True)
        self.call("brain_search", project="ASIC_Duzenleme", error=True)
        updated = self.call("brain_capture", scope="global", user_message="Her zaman sade tablolar tercih ediyorum.")
        self.assertEqual(updated["updated"], 1)
        self.assertEqual(self.studio.stats()["total"], 3)

    def test_global_scope_is_explicit_and_protected(self):
        self.codex = self.workspace("ChaCha20")
        self.call("brain_capture", user_message="Her zaman Türkçe yanıt tercih ediyorum.", error=True)
        self.call("brain_save", title="Test", content="Invalid scope", scope="other", error=True)
        self.call("brain_capture", scope="global", user_message="Benim şifre: dummy123", error=True)
        skipped = self.call("brain_capture", scope="global", user_message="Bunu kaydetme. Benim adım Test.")
        self.assertTrue(skipped["skipped_by_user_cue"])
        self.assertEqual(self.studio.stats()["total"], 0)
        saved = self.call("brain_save", scope="global", title="Shared", content="Global note")
        self.assertEqual((saved["scope"], saved["project"]), ("global", ""))
        hidden = self.studio.create_note(title="Private", content="Secret", visibility="private",
                                         hub_key="global:profile")
        self.call("brain_capture", scope="global", user_message="Benim adım Test Kullanıcısı.")
        self.assertEqual(self.studio.get_note(hidden["slug"])["content"], "Secret")
        self.call("brain_read", slug=hidden["slug"], error=True)
