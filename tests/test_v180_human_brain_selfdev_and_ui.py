"""Tests for v1.8.0-dev.1:
- Human-like multi-lobe Second Brain auto-capture (profile, preferences, constraints, decisions, episodic knowledge)
- Explicit "kaydetme / don't save" opt-out & trivial/question filtering
- User facts preserved in Second Brain even if a downstream provider turn fails
- PolyOffice Self-Dev Python Syntax Shield blocking broken `.py` overwrites
"""
import json
from pathlib import Path
import tempfile
import unittest
import urllib.request

from polyoffice.second_brain import SecondBrain, should_skip_brain_save
from polyoffice.web_server import StudioServer


class TestV180HumanBrainAndSelfDev(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory(prefix="po-v180-")
        self.root = Path(self._td.name)
        self.server = StudioServer(self.root / "data", port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.token = self.server.backend.token
        self.base = self.server.base_url
        self.server.backend.office_actor.call(lambda o: o.create_project("DemoWorkspace", 2))

    def tearDown(self):
        self.server.stop()
        self._td.cleanup()

    def _json(self, path: str, *, method: str = "GET", body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self.base}{path}",
            data=data,
            method=method,
            headers={
                "X-PolyOffice-Token": self.token,
                "Origin": self.base,
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_human_brain_multi_lobe_auto_capture_and_opt_out(self):
        brain = SecondBrain(self.root / "brain_human")

        # 1) Learns personal profile + episodic project knowledge without rigid magic keywords
        r1 = brain.auto_capture_from_turn(
            "Benim adım Alex, üniversitede ASIC ve oyun geliştirme üzerine çalışıyorum. "
            "Yarışma demosunda 60 FPS kare hızı ve 80 milisaniye altı gecikme hedefimiz var.",
            project="DemoWorkspace",
            chat_id="chat-1",
        )
        slugs = {n["slug"] for n in r1["notes"]}
        self.assertIn("kisisel-profil", slugs)
        self.assertTrue(any("bilgi-agi" in s for s in slugs))

        # 2) Explicit "kaydetme / don't save" is strictly respected
        self.assertTrue(should_skip_brain_save("Bunu kaydetme, sadece geçici deneme yapıyorum."))
        self.assertTrue(should_skip_brain_save("Don't save this temporary note please."))
        r_skip = brain.auto_capture_from_turn(
            "Bunu kaydetme, geçici bir şifre dışı test cümlesi yazıyorum.",
            project="DemoWorkspace",
        )
        self.assertEqual(r_skip["captured"], 0)
        self.assertEqual(r_skip["updated"], 0)

        # 3) Trivial greetings & bare questions are not noisy clutter
        self.assertEqual(brain.auto_capture_from_turn("Selam", project="DemoWorkspace")["captured"], 0)
        self.assertEqual(
            brain.auto_capture_from_turn("Bu chatte sana hangi mesajları attım bana yaz", project="DemoWorkspace")["captured"],
            0,
        )

        # 4) Retrieval immediately finds both personal profile and project episodic knowledge
        ctx, stats = brain.retrieve_context("Alex gecikme 60 FPS hedefi neydi?", project="DemoWorkspace")
        self.assertGreaterEqual(stats["notes_used"], 1)
        self.assertIn("Alex", ctx)
        brain.close()

    def test_user_facts_captured_immediately_on_chat_send(self):
        ch = self._json("/api/chats", method="POST", body={"project": "DemoWorkspace", "title": "Brain Live"})["chat"]
        self._json(
            f"/api/chats/{ch['id']}/send",
            method="POST",
            body={
                "project": "DemoWorkspace",
                "content": "Her zaman kısa ve maddeli Türkçe yanıt vermeni tercih ediyorum. Mimari olarak projemde Python ve SQLite kullanacağım.",
                "account_id": "mock-local",
                "model": "mock-coder",
                "use_brain": True,
                "confirmed": True,
            },
        )
        # Immediately captured into Second Brain without waiting on remote CLI success
        notes_res = self._json("/api/brain/notes?project=DemoWorkspace")
        self.assertGreaterEqual(len(notes_res["notes"]), 2)

    def test_self_dev_python_syntax_shield_protects_polyoffice_modules(self):
        repo_mock = self.root / "fake_repo"
        pkg = repo_mock / "polyoffice"
        pkg.mkdir(parents=True)
        core_file = pkg / "web_server.py"
        core_file.write_text("VALUE = 1\n", encoding="utf-8")

        guard = self.server.backend.pc_fs
        guard.add_root(str(repo_mock), label="PolyOffice Dev", read_only=False)

        # Broken Python syntax inside polyoffice/*.py MUST be blocked before overwriting!
        with self.assertRaises(ValueError) as ctx:
            guard.write_file(str(core_file), "def broken(:\n    pass\n", run_id="ai-selfdev", model="mock")
        self.assertIn("Öz-Koruma", str(ctx.exception))
        self.assertEqual(core_file.read_text(encoding="utf-8"), "VALUE = 1\n")

        # Valid Python edit succeeds cleanly with Undo backup
        ok_res = guard.write_file(str(core_file), "VALUE = 2\n", run_id="ai-selfdev", model="mock")
        self.assertTrue(ok_res["backup_id"])
        self.assertEqual(core_file.read_text(encoding="utf-8"), "VALUE = 2\n")


if __name__ == "__main__":
    unittest.main()
