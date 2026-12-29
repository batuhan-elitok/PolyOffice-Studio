"""Tests for v2.1.1-dev.1 user feedback fixes:
1. Second Brain ignores pure research/question requests ("bana bi ufak araştırma yapsana ... hangi yarışmalara...")
2. Second Brain captures personal facts ("2242 ne abi ben mesela 2209B raporu yazıp gönderdim ama bunu bilmiyorum")
   into GLOBAL profile (`kisisel-profil`) cleanly — never dumping question chatter into a project note!
3. 4-level Token Mode (`limit`, `saver`, `default`, `ultra`) + casual small-talk zero-bloat fast path ("naber")
4. Left activity bar removes static persistent badges (`badgeArtifacts`, `badgeBrain`, `badgeAgentRoots`).
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from polyoffice.providers.base import TurnRequest
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioBackend, resolve_token_profile


REPO_ROOT = Path(__file__).resolve().parent.parent


class TestV211UserFeedbackFixes(unittest.TestCase):
    def test_brain_ignores_questions_and_routes_personal_2209b_to_global_profile(self):
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "brain")
            try:
                # 1. Research request / question MUST NOT be captured as noise
                r_q = brain.auto_capture_from_turn(
                    "bana bi ufak araştırma yapsana üniversite bünyesindeki topluluklar genel olarak hangi yarışmalara katılmayı hedefliyor",
                    project="Workspace",
                )
                self.assertEqual(r_q["captured"], 0, msg=r_q)
                self.assertEqual(r_q["updated"], 0, msg=r_q)

                # 2. Casual greeting MUST NOT be captured
                r_hi = brain.auto_capture_from_turn("naber", project="Workspace")
                self.assertEqual(r_hi["captured"], 0)

                # 3. Mixed question + personal achievement ("2209B raporu yazıp gönderdim") MUST go to GLOBAL profile cleanly!
                r_me = brain.auto_capture_from_turn(
                    "2242 ne abi ben mesela 2209B raporu yazıp gönderdim ama bunu bilmiyorum",
                    project="Workspace",
                )
                self.assertEqual(r_me["captured"], 1, msg=r_me)
                prof_note = brain.get_note("kisisel-profil", project="Workspace")
                self.assertEqual(prof_note["scope"], "global")
                self.assertIn("2209B", prof_note["content"])
                self.assertNotIn("2242 ne abi", prof_note["content"])
                self.assertNotIn("ama bunu bilmiyorum", prof_note["content"])
                # Visible from another project because it's Global!
                other_notes = brain.list_notes(project="OtherProject")
                self.assertTrue(any(n["slug"] == "kisisel-profil" for n in other_notes))
            finally:
                brain.close()

    def test_token_modes_and_small_talk_zero_bloat_fast_path(self):
        # 1. Pure small-talk "naber" skips all context even in default mode!
        p_hi = resolve_token_profile("default", prompt="naber", effort="high")
        self.assertTrue(p_hi["small_talk"])
        self.assertEqual(p_hi["effort"], "low")
        self.assertEqual(p_hi["brain_notes"], 0)
        self.assertEqual(p_hi["hist_turns"], 0)
        self.assertEqual(p_hi["mem_bytes"], 0)
        self.assertLessEqual(p_hi["chat_max_output"], 512)

        # 2. 4-level ladder strictly scales budget & effort: limit < saver < default < ultra
        p_lim = resolve_token_profile("limit", prompt="Python ile test yaz", effort="high")
        p_sav = resolve_token_profile("saver", prompt="Python ile test yaz", effort="high")
        p_def = resolve_token_profile("default", prompt="Python ile test yaz", effort="medium")
        p_ult = resolve_token_profile("ultra", prompt="Python ile test yaz", effort="low")

        self.assertEqual(p_lim["effort"], "low")
        self.assertEqual(p_sav["effort"], "medium")
        self.assertEqual(p_def["effort"], "medium")
        self.assertEqual(p_ult["effort"], "high")
        self.assertLess(p_lim["chat_max_output"], p_sav["chat_max_output"])
        self.assertLess(p_sav["chat_max_output"], p_def["chat_max_output"])
        self.assertLess(p_def["chat_max_output"], p_ult["chat_max_output"])
        self.assertLess(p_lim["brain_bytes"], p_sav["brain_bytes"])
        self.assertLess(p_sav["brain_bytes"], p_def["brain_bytes"])
        self.assertLess(p_def["brain_bytes"], p_ult["brain_bytes"])

        # 3. End-to-end send_chat_message with "naber" sends ultra-short prompt (no memory/brain bloat)
        with tempfile.TemporaryDirectory() as td:
            backend = StudioBackend(Path(td), enabled=False)
            try:
                backend.brain.create_note(
                    title="Dev Not",
                    content="BIG_CONTEXT_SHOULD_NOT_APPEAR_FOR_NABER " * 20,
                    scope="global",
                    pinned=True,
                    para="areas",
                )
                chat = backend.create_chat({"project": "Workspace", "title": "Token QA", "mode": "chat"})
                seen: list[TurnRequest] = []
                orig = backend.registry.execute_turn

                def spy(req, *a, **kw):
                    seen.append(req)
                    return orig(req, *a, **kw)

                with patch.object(backend.registry, "execute_turn", side_effect=spy):
                    backend.send_chat_message(
                        chat["id"],
                        {
                            "project": "Workspace",
                            "content": "naber",
                            "account_id": "mock-local",
                            "model": "mock-coder",
                            "effort": "high",
                            "token_mode": "default",
                            "confirmed": True,
                        },
                    )
                    deadline = time.monotonic() + 5.0
                    while not seen and time.monotonic() < deadline:
                        time.sleep(0.05)

                self.assertEqual(len(seen), 1)
                self.assertEqual(seen[0].prompt.strip(), "naber")
                self.assertEqual(seen[0].effort, "low")
                self.assertLessEqual(seen[0].max_output_tokens, 512)
                self.assertNotIn("BIG_CONTEXT_SHOULD_NOT_APPEAR_FOR_NABER", seen[0].prompt)
            finally:
                backend.close()

    def test_left_activity_bar_has_no_persistent_static_badges(self):
        html = (REPO_ROOT / "polyoffice" / "web_ui" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn('id="badgeArtifacts"', html)
        self.assertNotIn('id="badgeBrain"', html)
        self.assertNotIn('id="badgeAgentRoots"', html)
        self.assertIn('id="tokenModeSelect"', html)
        self.assertIn('value="limit"', html)
        self.assertIn('value="saver"', html)
        self.assertIn('value="default"', html)
        self.assertIn('value="ultra"', html)


if __name__ == "__main__":
    unittest.main()
