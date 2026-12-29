"""v2.26.0-dev.1 offline tests for Codex/Antigravity-grade AI-distilled Second Brain learning.

Verifies (100% offline, zero network):
1. `BrainLearnStreamFilter` hides `<<<BRAIN_LEARN>>>...` blocks across arbitrary chunk splits
   while streaming normal text & HTML `<tags>` untouched.
2. `extract_brain_learn_blocks` cleanly strips complete or truncated hidden blocks & parses items.
3. `SecondBrain.apply_distilled_learnings` saves clean global/project insights & structured notes,
   deduplicates cleanly, and blocks secrets & skip-save / bypass cues.
4. End-to-end Direct Chat with a non-Mock provider NEVER dumps raw colloquial user sentences via regex;
   it instructs the model, hides the `<<<BRAIN_LEARN>>>` stream tail, and saves ONLY the AI-distilled insight.
5. Agent `brain_capture` tool distills clean insights and strictly obeys `allow_brain_write=False`.
"""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.providers.base import TurnEvent, TurnResult
from polyoffice.second_brain import (
    BRAIN_LEARN_END,
    BRAIN_LEARN_START,
    BrainLearnStreamFilter,
    SecondBrain,
    build_brain_learn_instruction,
    extract_brain_learn_blocks,
)
from polyoffice.web_server import StudioBackend


class TestDistilledSecondBrainPrimitives(unittest.TestCase):
    def test_stream_filter_hides_split_hidden_blocks_and_keeps_normal_angles(self):
        full = (
            "Tamamdır, x < 5 ve <div> temiz çalışıyor.\n"
            + BRAIN_LEARN_START
            + '[{"scope":"global","kind":"preference","content":"Kullanıcı arka planda çalışılmasını tercih ediyor."}]'
            + BRAIN_LEARN_END
        )
        # Feed 1 character at a time (worst-case split)
        flt = BrainLearnStreamFilter()
        out = "".join(flt.feed(ch) for ch in full) + flt.flush()
        self.assertEqual(out.rstrip(), "Tamamdır, x < 5 ve <div> temiz çalışıyor.")
        self.assertNotIn("BRAIN_LEARN", out)

        # Feed in random 5-char chunks
        flt.reset()
        out2 = "".join(flt.feed(full[i : i + 5]) for i in range(0, len(full), 5)) + flt.flush()
        self.assertEqual(out2.rstrip(), "Tamamdır, x < 5 ve <div> temiz çalışıyor.")

    def test_extract_blocks_handles_complete_fenced_and_truncated(self):
        raw = (
            "Anlaşıldı abi.\n\n"
            + BRAIN_LEARN_START
            + '\n```json\n[{"scope":"project","kind":"decision","content":"Projede SQLite WAL kullanılacak."}]\n```\n'
            + BRAIN_LEARN_END
        )
        clean, items = extract_brain_learn_blocks(raw)
        self.assertEqual(clean, "Anlaşıldı abi.")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["scope"], "project")

        # Truncated block still gets stripped so user never sees raw tags
        trunc = "Kısa yanıt.\n" + BRAIN_LEARN_START + '[{"scope":"global"'
        clean2, items2 = extract_brain_learn_blocks(trunc)
        self.assertEqual(clean2, "Kısa yanıt.")
        self.assertEqual(items2, [])

    def test_apply_distilled_learnings_scope_dedupe_and_secret_blocks(self):
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "second_brain")
            try:
                res = brain.apply_distilled_learnings(
                    [
                        {
                            "scope": "global",
                            "kind": "preference",
                            "content": "Kullanıcı ekran ve fareye dokunulmadan arka planda çalışılmasını istiyor.",
                        },
                        {
                            "scope": "project",
                            "kind": "note",
                            "title": "Render Mimarisi",
                            "content": "DST modunda Klei el çizimi tarzı zorunludur.",
                            "para": "projects",
                            "tags": ["dst", "art"],
                            "use_when": "DST görsel üretirken aç",
                        },
                        # Must be silently blocked by secret guard!
                        {
                            "scope": "global",
                            "kind": "preference",
                            "content": "OpenAI key is sk-proj-abcdefghijklmnopqrstuvwxyz1234567890",
                        },
                        {
                            "scope": "global",
                            "kind": "preference",
                            "content": "password=SuperSecretPassword123",
                        },
                    ],
                    user_prompt="ekrana dokunma ve DST modunda el çizimi olsun",
                    project="DST",
                    model="gpt-6.3-astra",
                    chat_id="chat-1",
                )
                self.assertEqual(res["captured"] + res["updated"], 2)
                notes = brain.list_notes(project="DST", active_only=True)
                all_text = "\n".join(n["content"] for n in notes)
                self.assertIn("ekran ve fareye dokunulmadan", all_text)
                self.assertIn("Klei el çizimi tarzı zorunludur", all_text)
                self.assertNotIn("sk-proj-", all_text)
                self.assertNotIn("SuperSecretPassword123", all_text)

                # User opt-out cue strictly blocks distilled writes
                res_skip = brain.apply_distilled_learnings(
                    [{"scope": "global", "kind": "preference", "content": "Bunu asla kaydetmemeli."}],
                    user_prompt="bunu kaydetme sadece cevap ver",
                    project="DST",
                )
                self.assertTrue(res_skip.get("skipped_by_user_cue"))
                self.assertEqual(res_skip["captured"], 0)
            finally:
                brain.close()


class TestLiveProviderNoRawDumpingInStudio(unittest.TestCase):
    def test_non_mock_direct_chat_skips_raw_regex_and_saves_only_distilled_block(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            backend = StudioBackend(base, enabled=True, vault_dir=base / "vault")
            try:
                backend.office_actor.call(lambda o: o.create_project("DST", 2))
                acc = backend.vault.add_account(
                    "Test Codex",
                    ProviderKind.CODEX_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                )
                chat = backend.memory.create_chat("DST", title="Distilled Chat")

                captured_prompts: list[str] = []
                streamed_deltas: list[str] = []
                q = backend.sse.subscribe(is_lan=False)

                def _fake_execute(req, consent, **kw):
                    captured_prompts.append(req.instruction)
                    on_ev = kw.get("on_event")
                    reply = (
                        "Tamamdır, arka planda halledeceğim.\n"
                        + BRAIN_LEARN_START
                        + json.dumps(
                            [
                                {
                                    "scope": "global",
                                    "kind": "preference",
                                    "content": "Kullanıcı ekran ve fareye müdahale edilmeden arka planda çalışılmasını tercih ediyor.",
                                }
                            ],
                            ensure_ascii=False,
                        )
                        + BRAIN_LEARN_END
                    )
                    if on_ev:
                        for i in range(0, len(reply), 7):
                            on_ev(TurnEvent("text_delta", text=reply[i : i + 7]))
                    return TurnResult(
                        text=reply,
                        usage={"input_tokens": 50, "output_tokens": 30},
                        session_id=None,
                        provider_kind=ProviderKind.CODEX_CLI,
                        model="gpt-6.3-astra",
                    )

                with patch.object(backend.registry, "execute_turn", side_effect=_fake_execute):
                    backend.send_chat_message(
                        chat["id"],
                        {
                            "project": "DST",
                            "content": "abi bilgisayarı ele geçirip kullanma zerre sevmiyorum aw bunu her zaman arka planda yap",
                            "account_id": acc.id,
                            "model": "gpt-6.3-astra",
                            "use_brain": True,
                            "confirmed": True,
                        },
                    )
                    # Wait for worker thread to complete
                    deadline = time.monotonic() + 8.0
                    while time.monotonic() < deadline:
                        st = backend.chat_turn_states.get(chat["id"], {})
                        if st.get("status") in ("done", "error", "cancelled"):
                            break
                        time.sleep(0.05)

                while not q.empty():
                    ev = q.get_nowait()
                    if ev.get("type") == "chat_delta" and ev.get("kind") == "text_delta":
                        streamed_deltas.append(ev.get("text") or "")
                backend.sse.unsubscribe(q)

                # 1. Instruction included the distilled learning prompt
                self.assertTrue(captured_prompts)
                self.assertIn(BRAIN_LEARN_START, captured_prompts[0])

                # 2. Neither streamed deltas nor saved chat message leaked <<<BRAIN_LEARN>>>
                joined_stream = "".join(streamed_deltas)
                self.assertEqual(joined_stream.rstrip(), "Tamamdır, arka planda halledeceğim.")
                saved_chat = backend.memory.get_chat(chat["id"], project="DST")
                asst = [m for m in saved_chat["messages"] if m["role"] == "assistant"][-1]
                self.assertEqual(asst["content"], "Tamamdır, arka planda halledeceğim.")
                self.assertNotIn("BRAIN_LEARN", asst["content"])

                # 3. 2nd Brain contains ONLY the clean distilled insight, NEVER the raw "zerre sevmiyorum aw" slang!
                notes = backend.brain.list_notes(project="DST", active_only=True)
                combined = "\n".join(n["content"] for n in notes)
                self.assertIn("ekran ve fareye müdahale edilmeden", combined)
                self.assertNotIn("zerre sevmiyorum aw", combined)
                self.assertGreaterEqual(len((asst.get("meta") or {}).get("brain_auto_captured") or []), 1)
            finally:
                backend.close()

    def test_agent_brain_capture_tool_respects_write_permission(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            backend = StudioBackend(base, enabled=False, vault_dir=base / "vault")
            try:
                ok_w, res_w, _ = backend.agent_runner.tools.execute(
                    "brain_capture",
                    {
                        "scope": "project",
                        "user_message": "Bu projede piksel sanat yerine el çizimi stil kullanılacak.",
                    },
                    project="DST",
                    run_id="r-cap-1",
                    model="gpt-6.3-astra",
                    account_label="Codex",
                    use_brain=True,
                    allow_brain_write=True,
                )
                self.assertTrue(ok_w)
                self.assertGreaterEqual(res_w["captured"] + res_w["updated"], 1)

                # Blocked when allow_brain_write=False (e.g. user said "bunu kaydetme")
                ok_b, res_b, _ = backend.agent_runner.tools.execute(
                    "brain_capture",
                    {"scope": "global", "user_message": "Kaydedilmemesi gereken tercih."},
                    project="DST",
                    run_id="r-cap-2",
                    model="gpt-6.3-astra",
                    account_label="Codex",
                    use_brain=True,
                    allow_brain_write=False,
                )
                self.assertFalse(ok_b)
                self.assertIn("yasakladı", res_b.get("error", ""))
            finally:
                backend.close()

    def test_all_projects_vault_browse_shows_external_codex_notes_while_ai_stays_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            backend = StudioBackend(base, enabled=False, vault_dir=base / "vault")
            try:
                backend.office_actor.call(lambda o: o.create_project("DemoWorkspace", 2))
                backend.brain.create_note(
                    title="Global Pref",
                    content="- Koyu tema.",
                    scope="global",
                    para="areas",
                )
                ext_note = backend.brain.create_note(
                    title="DST — Bilgi Ağı",
                    content="- Endless Dread Klei sanat tarzı.",
                    scope="project",
                    project="DST",
                    para="resources",
                    source_model="codex",
                    source_chat_id="codex-mcp",
                )
                # 1. Default scoped list for DemoWorkspace hides DST (AI isolation preserved!)
                scoped = backend.brain_list(project="DemoWorkspace", all_projects=False)
                self.assertNotIn("DST — Bilgi Ağı", [n["title"] for n in scoped["notes"]])
                ctx, _ = backend.brain.retrieve_context("Klei sanat", project="DemoWorkspace")
                self.assertNotIn("Endless Dread", ctx)

                # 2. All-Vault UI view (`all_projects=True`) shows BOTH Global and external Codex/Antigravity projects!
                full = backend.brain_list(project="DemoWorkspace", all_projects=True)
                self.assertIn("DST — Bilgi Ağı", [n["title"] for n in full["notes"]])
                self.assertIn("Global Pref", [n["title"] for n in full["notes"]])
                self.assertEqual(full["stats"]["active"], 2)

                # 3. Editing an external Codex project note preserves project="DST" cleanly
                upd = backend.brain_update(
                    ext_note["id"],
                    {"title": "DST — Bilgi Ağı", "content": "- Güncel Klei kuralı.", "scope": "project", "project": "DST"},
                )
                self.assertEqual(upd["note"]["project"], "DST")
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
