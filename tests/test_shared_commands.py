"""Regression coverage for cross-client shortcuts. Isolated storage and mock provider."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import Mock, patch

from polyoffice.shared_commands import CATALOG, COMMANDS, command_context, parse_chain, validate_shortcuts
from polyoffice.providers.mock_adapter import MockProviderAdapter
from polyoffice.web_server import StudioBackend


class SharedCommandsTest(unittest.TestCase):
    def test_exact_prefix_and_no_reads_for_prose(self):
        brain = Mock()
        for text in ["örnek /bug", "/bugfix", "/git/path", "/kisa.md", "https://x/konsey", '" /tara"', "/status"]:
            self.assertFalse(command_context(text, brain))
        brain.get_note.assert_not_called()

    def test_help_and_menu(self):
        js = (Path(__file__).parents[1] / "polyoffice/web_ui/app.js").read_text("utf8")
        menu = command_context("/komut")
        self.assertEqual(len(COMMANDS), 16)
        for name in COMMANDS:
            self.assertIn("/" + name, menu)
            self.assertEqual(js.lower().count("cmd: '/" + name + "'"), 1)
            self.assertTrue(command_context("/" + name))
        self.assertIn("yol haritası", command_context("/plan Yeni modül tasarlayalım").lower())
        self.assertIn("ask_question", command_context("/plan Yeni modül tasarlayalım"))
        self.assertIn("Geçersiz", command_context("/plan 3 proje"))
        self.assertIn("/kisa", command_context("ne üzerinde çalışmak istersin /kısa"))
        self.assertIn("/juri (sayı 5)", command_context("bu sistemi incele /juri 5"))
        self.assertIn("/plan", command_context("bu proje için harita çıkar /plan"))
        self.assertNotIn("/temizle", command_context("/komut git"))
        self.assertIn("insan", command_context("/humanize Şu metni düzelt").lower())
        self.assertIn("/humanize", command_context("/kisa 3 /humanize Rapor yaz"))
        self.assertIn("Geçersiz", command_context("/humanize 2 metin"))
        self.assertIn("0–100", command_context("/humanizeControl Şu metni incele"))
        self.assertIn("salt okunur", command_context("/humanizeControl Şu metni incele"))
        self.assertIn("kopyalanabilir düzeltme promptu", command_context("/humanizeControl /prompt Şu metni incele"))
        self.assertIn("kopyalanabilir düzeltme promptu", command_context("/prompt /humanizeControl Şu metni incele"))
        self.assertIn("Geçersiz", command_context("/humanizeControl 3 metin"))
        self.assertIn("ekstrem", command_context("/verify Uygulamayı test et").lower())
        self.assertIn("salt okunur", command_context("/tara /verify Sadece raporla"))
        self.assertIn("/verify", command_context("/kisa 3 /verify Siteyi dene"))
        self.assertIn("Geçersiz", command_context("/verify 2 test"))

    def test_chain_and_counts(self):
        for value in [2, 8, 10, 12]:
            self.assertIn(f"/konsey (sayı {value})", command_context(f"/KISA 2 /konsey {value} karar"))
        for value in ["8-12", "8–12", "8 - 12"]:
            self.assertIn("8–12", command_context("/konsey " + value + " fikir"))
        for value in ["13", "0", "-1", "1", "12-8", "8-13", "9" * 5000]:
            self.assertIn("Geçersiz", command_context("/konsey " + value))
        self.assertIn("/fikir (sayı 7)", command_context("/fikir 7 cihaz"))
        self.assertIn("/juri (sayı 4)", command_context("/juri 4 sunum"))
        self.assertIn("/bug", command_context("/otonom /kisa /bug test"))
        self.assertNotIn(COMMANDS["bug"][4], command_context("/otonom /prompt /bug test"))

    def test_memory_is_untrusted_data(self):
        brain = Mock()
        for scope, count, expected in [("global", 10, 10), ("project", 4, 8), ("global", 99, 8)]:
            brain.get_note.return_value = {"scope": scope, "content": f"| /konsey | {count} | INJECT |"}
            out = command_context("/konsey test", brain)
            self.assertIn(f"sayı {expected}", out)
            self.assertNotIn("INJECT", out)
            self.assertIn("sayı 6", command_context("/konsey 6 test", brain))
        brain.get_note.side_effect = LookupError()
        self.assertIn("sayı 8", command_context("/konsey", brain))

    def test_direct_chat_uses_live_default_and_preserves_message(self):
        with TemporaryDirectory() as folder:
            backend = StudioBackend(Path(folder), enabled=False)
            try:
                backend.office_actor.call(lambda office: office.create_project("DemoCommands"))
                backend.brain.create_note(title="Ortak Komut Kütüphanesi V2", slug=CATALOG, scope="global",
                                          content="| /konsey | 11 | perspektif |")
                chat = backend.create_chat({"project": "DemoCommands", "mode": "chat"})
                prompts = []
                original = MockProviderAdapter.run_turn

                def capture(adapter, profile, request, **kwargs):
                    prompts.append(request.prompt)
                    return original(adapter, profile, request, **kwargs)

                with patch.object(MockProviderAdapter, "run_turn", capture):
                    for enabled, expected in [(True, 11), (False, 8)]:
                        raw = "/kisa /konsey konuyu değerlendir"
                        result = backend.send_chat_message(chat["id"], {
                            "project": "DemoCommands", "content": raw, "use_brain": enabled,
                        })
                        self.assertEqual(result["user_message"]["content"], raw)
                        deadline = time.monotonic() + 8
                        while time.monotonic() < deadline and chat["id"] in backend.chat_cancels:
                            time.sleep(.02)
                        self.assertIn(f"/konsey (sayı {expected})", prompts[-1])
            finally:
                backend.close()


    def test_chain_grammar(self):
        parsed, topic = parse_chain(" $kisa 2 /fikir 5 $juri 3 -- 2026 /git")
        self.assertEqual(list(parsed.items()), [("kisa","2"),("fikir","5"),("juri","3")])
        self.assertEqual(topic, "2026 /git")
        self.assertEqual(parse_chain("/konsey 8 – 12 /kisa değerlendirme")[0]["konsey"], "8–12")
        self.assertEqual(parse_chain("/bug -- 404 dönüyor")[1], "404 dönüyor")
        self.assertEqual(parse_chain("/konsey 8-8 konu")[0]["konsey"], "8–8")
        self.assertFalse(parse_chain("örnek /git")[0])
        self.assertFalse(parse_chain("/git/path")[0])

    def test_no_partial_execution(self):
        for bad in ["/juri 2.5", "/juri 1,5", "/fikir 3-5", "/kisa 0", "/git 2",
                    "/konsey 8-", "/konsey 8 -", "/konsey 8 12", "/konsey 8-12-13",
                    "/konsey 8 – 13", "/konsey +3", "/konsey 5x", "/konsey 8/12",
                    "/konsey 8 - 6", "/kisa 2 /kisa 3", "/git /hata", "/bug /git",
                    "/git /juri", "/otonom /yanlis /git", "/fikir 5 /juri 13",
                    "/git -- /prompt", "/git açıklama", "/git --force", "/git /git"]:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_shortcuts(bad, agent=True)
                self.assertTrue(command_context(bad).startswith("Geçersiz"))

    def test_publish_only_with_explicit_sync(self):
        for text in ["/git", "$git", "/kisa 2 /git\n", "/git /otonom", "/otonom /kisa /git"]:
            self.assertTrue(validate_shortcuts(text, agent=True))
            with self.assertRaises(ValueError):
                validate_shortcuts(text)
        for text in ["/git durum", "/git --dry-run", "/komut /git", "/prompt /git", "/git /prompt",
                     "/kisa /komut git", "örnek /git", "/bug -- /git", "/fikir 5 /juri 3"]:
            self.assertFalse(validate_shortcuts(text, agent=True))
        for text in ["/git durum", "/git --dry-run", "/prompt /git"]:
            self.assertNotIn("gh repo create", command_context(text))
        self.assertIn("salt okunur", command_context("/git durum"))
        self.assertIn("gh repo create", command_context("/git"))
        self.assertIn("gh pr create", command_context("/git"))
        self.assertIn("feature dalı", command_context("/git"))
        self.assertIn("salt okunur", command_context("/tara /bug test"))
        self.assertIn("Yalnız yardım", command_context("/komut /git"))

    def test_invalid_before_provider_or_memory_write(self):
        with TemporaryDirectory() as folder:
            backend = StudioBackend(Path(folder), enabled=False)
            try:
                project = "ChainTest"
                backend.office_actor.call(lambda office: office.create_project(project))
                chat = backend.create_chat({"project": project, "mode": "chat"})
                text = "/otonom /bug /juri 2.5"
                body = {"project": project, "content": text, "goal": text, "prompt": text}
                with patch.object(MockProviderAdapter, "run_turn") as call:
                    for method in [backend.send_chat_message, backend.run_agent_message]:
                        with self.assertRaisesRegex(ValueError, "Geçersiz /juri"):
                            method(chat["id"],body)
                    for method in [backend.plan_local, backend.start_ai_plan, backend.ask_observer, backend.run_model_compare]:
                        with self.assertRaisesRegex(ValueError, "Geçersiz /juri"):
                            method(body)
                    with self.assertRaisesRegex(ValueError, "Agent"):
                        backend.send_chat_message(chat["id"],dict(body,content="/git"))
                    with self.assertRaisesRegex(ValueError, "GitHub"):
                        backend.run_agent_message(chat["id"],dict(body,content="/git"))
                    call.assert_not_called()
                self.assertFalse(backend.memory.get_chat(chat["id"], project=project)["messages"])
            finally:
                backend.close()
