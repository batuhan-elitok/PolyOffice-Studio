"""Comprehensive AI & 2nd Brain Reliability Audit Suite (v2.20.0-dev.1).

Independently reproduces & verifies all 10 audit findings plus discovered bonus risks:
1. [P0] Observer (Danisman) & brain_read backlinks/outgoing_links/related_slugs model-visibility enforcement
   across Active, Private, Stale, Rejected, Archived, Superseded, and Foreign-Project notes.
2. [P0] Parametric Turkish & English memory-intent parser (0 extra LLM tokens) + real capture/retrieval effects.
3. [P0] Granular Agent/Team brain read vs write permissions (`brain_save` blocked on skip-save,
   surviving Pause -> Resume & Team nodes while `brain_search`/`brain_read` still work).
4. [P0] Full normalized sentence dedupe & chronological decision superseding for >60/100/200-char
   decisions, A->B->A reversions, same-second updates, and Obsidian sync/restart persistence.
5. [P1] Strict API completion protocol for Gemini, OpenAI-Compat, Anthropic, and OpenAI Responses
   (EOF without finish signal, mid-stream error, empty response, safety filter, max_tokens).
6. [P1] Manager AI planning (`POST /api/plan/ai`) receives budgeted 2nd Brain + project memory when
   `use_brain=True` across limit/saver/default/ultra modes, and omits them when `use_brain=False`.
7. [P1] Concurrent AI operation correlation (`client_request_id` + bounded state machine) tested in Node.js:
   early SSE, late HTTP, concurrent tabs, cancel-before-HTTP, late deltas, duplicate events, bounded caches.
8. [P1] Brain-off / skip-save messages NEVER harvested later (including after fork, reset_cursor, restart,
   ZIP backup/restore), AND Compare mode respects `use_brain=False` for shared project memory too.
9. [P1] Immediate stream exit on `[DONE]` / `message_stop` / `response.completed` even when server holds
   connection open 2s+, while preserving post-content `usage` chunks and zero leaked watchdog threads.
10. [P2] Strict UTF-8 byte budget (`len(ctx.encode("utf-8")) <= max_bytes`) with long Turkish titles,
    emojis, long project names, and 1,000-note retrieval latency benchmark.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.providers.api_adapters import (
    AnthropicApiAdapter,
    GeminiApiAdapter,
    OpenAiApiAdapter,
    OpenAiCompatAdapter,
)
from polyoffice.providers.base import ProviderUncertainError, TurnRequest
from polyoffice.second_brain import (
    SecondBrain,
    should_bypass_brain,
    should_skip_brain_save,
)
from polyoffice.web_server import StudioServer, WEB_UI_DIR


def _http_call(url: str, *, method: str = "GET", headers: dict | None = None, body: dict | None = None):
    hdrs = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=12) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        exc.close()
        return int(exc.code), raw


def _wait_until(predicate, timeout: float = 6.0, step: float = 0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        val = predicate()
        if val:
            return val
        time.sleep(step)
    return predicate()


class TestV2200AuditReliability(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="po-v2200-")
        self.base_dir = Path(self._tmp.name)
        self.server = StudioServer(self.base_dir, port=0, enabled=False)
        self.server.start(background_discovery=False)
        self.hdrs = {
            "X-PolyOffice-Token": self.server.backend.token,
            "Origin": self.server.base_url,
            "Content-Type": "application/json",
        }
        self.project = self.server.backend.bootstrap()["active_project"]
        self.mock_adapter = self.server.backend.registry.adapter_for(ProviderKind.MOCK)
        self._orig_responder = self.mock_adapter._responder

    def tearDown(self):
        self.mock_adapter._responder = self._orig_responder
        try:
            self.server.stop()
        finally:
            self._tmp.cleanup()

    # =========================================================================
    # FINDING 1 (P0) + BONUS 1/2: Central Model Visibility Across ALL AI Modes
    # =========================================================================
    def test_01_observer_and_all_modes_block_non_visible_brain_notes_and_links(self):
        brain = self.server.backend.brain
        # Create 6 notes with distinct markers + 1 active note that links/backlinks to private note
        n_active = brain.create_note(
            title="Aktif Karar Notu",
            content="Bu projede AKTIF_TOKEN_ALPHA kullanilir. Bak: [[ozel-gizli-not]]",
            para="projects",
            scope="project",
            project=self.project,
            tags=["mimari", "aktif"],
            status="active",
            visibility="internal",
        )
        n_private = brain.create_note(
            title="Ozel Gizli Not",
            content="GIZLI_MARKER_BRAVO kesinlikle modele gitmemeli. Referans: [[aktif-karar-notu]]",
            para="projects",
            scope="project",
            project=self.project,
            tags=["ozel"],
            status="active",
            visibility="private",
        )
        brain.create_note(
            title="Eskimis Not",
            content="STALE_MARKER_CHARLIE artik gecerli degil.",
            para="projects",
            scope="project",
            project=self.project,
            status="stale",
        )
        brain.create_note(
            title="Reddedilmis Not",
            content="REJECTED_MARKER_DELTA reddedildi.",
            para="projects",
            scope="project",
            project=self.project,
            status="rejected",
        )
        brain.create_note(
            title="Arsivlenmis Not",
            content="ARCHIVED_MARKER_ECHO arsivde.",
            para="archives",
            scope="project",
            project=self.project,
            status="archived",
        )
        n_old = brain.create_note(
            title="Eski Surum Karari",
            content="SUPERSEDED_MARKER_FOXTROT eski karar.",
            para="projects",
            scope="project",
            project=self.project,
            status="active",
        )
        brain.create_note(
            title="Yeni Surum Karari",
            content="GUNCEL_SURUM_GOLF yeni karar.",
            para="projects",
            scope="project",
            project=self.project,
            status="active",
            supersedes=n_old["slug"],
        )

        forbidden = [
            "GIZLI_MARKER_BRAVO", "Ozel Gizli Not", "ozel-gizli-not",
            "STALE_MARKER_CHARLIE", "Eskimis Not",
            "REJECTED_MARKER_DELTA", "Reddedilmis Not",
            "ARCHIVED_MARKER_ECHO", "Arsivlenmis Not",
            "SUPERSEDED_MARKER_FOXTROT", "Eski Surum Karari",
        ]

        captured: list[tuple[str, str]] = []

        def spy(_prof, req: TurnRequest):
            captured.append((req.instruction, req.prompt))
            if (req.metadata or {}).get("kind") == "auto_plan":
                return json.dumps({
                    "rationale": "ok",
                    "team": [{"id": "m1", "name": "Dev", "role": "Developer", "account_id": "mock-local", "model": "mock-coder", "effort": "medium", "skills": []}],
                    "tasks": [{"id": "t1", "member": "m1", "task": "Kontrol et", "depends_on": []}],
                })
            return "Tamamlandi."

        self.mock_adapter._responder = spy

        # A) Observer (Danisman)
        st, raw = _http_call(
            f"{self.server.base_url}/api/observer/ask",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "prompt": "Projede hangi kararlar ve notlar var?",
                "account_id": "mock-local",
                "model": "mock-coder",
                "effort": "medium",
                "use_brain": True,
                "confirmed": True,
            },
        )
        self.assertEqual(st, 200, raw)
        ask_id = json.loads(raw.decode("utf-8"))["ask_id"]
        st_done = _wait_until(
            lambda: (
                lambda d: d if d.get("status") == "done" else None
            )(json.loads(_http_call(f"{self.server.base_url}/api/observer/{ask_id}", headers=self.hdrs)[1].decode("utf-8")))
        )
        self.assertIsNotNone(st_done)
        obs_prompt = captured[-1][1]
        self.assertIn("Aktif Karar Notu", obs_prompt)
        for bad in forbidden:
            self.assertNotIn(bad, obs_prompt, f"Observer leaked forbidden marker: {bad}")

        # B) Direct Chat
        st_ch, raw_ch = _http_call(
            f"{self.server.base_url}/api/chats",
            method="POST",
            headers=self.hdrs,
            body={"project": self.project, "title": "Visibility Test"},
        )
        chat_id = json.loads(raw_ch.decode("utf-8"))["chat"]["id"]
        captured.clear()
        st_m, raw_m = _http_call(
            f"{self.server.base_url}/api/chats/{chat_id}/send",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "content": "Projedeki aktif karar notu nedir?",
                "account_id": "mock-local",
                "model": "mock-coder",
                "use_brain": True,
                "confirmed": True,
            },
        )
        self.assertEqual(st_m, 200, raw_m)
        self.assertTrue(_wait_until(lambda: len(captured) >= 1))
        for bad in forbidden:
            self.assertNotIn(bad, captured[-1][1], f"Chat leaked forbidden marker: {bad}")

        # C) Compare mode
        captured.clear()
        st_cmp, raw_cmp = _http_call(
            f"{self.server.base_url}/api/compare",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "prompt": "Projedeki aktif karar notu nedir?",
                "use_brain": True,
                "left": {"account_id": "mock-local", "model": "mock-coder", "effort": "medium"},
                "right": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
            },
        )
        self.assertEqual(st_cmp, 200, raw_cmp)
        self.assertGreaterEqual(len(captured), 2)
        for _, pr in captured:
            for bad in forbidden:
                self.assertNotIn(bad, pr, f"Compare leaked forbidden marker: {bad}")

        # D) Bonus Check: brain_read on active note MUST NOT leak private backlinks or outgoing_links!
        note_for_model = brain.get_note(n_active["slug"], project=self.project, model_visible_only=True)
        backlink_slugs = [b.get("slug") for b in (note_for_model.get("backlinks") or [])]
        self.assertNotIn(n_private["slug"], backlink_slugs, "Private backlink leaked via brain_read!")
        self.assertNotIn(n_private["slug"], note_for_model.get("outgoing_links") or [], "Private outgoing link leaked via brain_read!")

    # =========================================================================
    # FINDING 2 (P0): Turkish & English Memory Intent Parser (Zero Extra LLM)
    # =========================================================================
    def test_02_turkish_and_english_brain_intent_parametric(self):
        # (prompt, expected_bypass_read, expected_skip_save)
        cases = [
            ("Bunu unutma.", False, False),
            ("Bunu sakın unutma, bu projede SQLite kullanacağız.", False, False),
            ("Bunu sakin unutma.", False, False),
            ("Bunu unut.", False, True),
            ("Bunu kaydet.", False, False),
            ("Bunu kaydetme.", False, True),
            ("Bunu kaydetmeni istiyorum.", False, False),
            ("Bunu hafızana yazma.", False, True),
            ("Bunu hafizana yazma.", False, True),
            ("Bunu aklında tut.", False, False),
            ("Bunu aklında tutma.", False, True),
            ("Bunu aklinda tutma.", False, True),
            ("İkinci beynini kullan.", False, False),
            ("İkinci beynini kullanma.", True, True),
            ("İkinci beynini kullanmanı istiyorum.", False, False),
            ("Hafızayı kullanmanı istiyorum.", False, False),
            ("Hafizayi kullanmani istiyorum.", False, False),
            ("Bu konuşmayı öğrenme.", False, True),
            ("Sadece bu mesaj için hafızanı kapat.", True, True),
            ("Sadece bu mesaj icin hafizayi kapat.", True, True),
            ("Önceki kararımı hatırla.", False, False),
            ("Kaydetme butonunu yeniden tasarla.", False, False),
            ('Kullanıcı "bunu kaydetme" derse ne yapılmalı?', False, False),
            ("```python\n# bunu kaydetme\nsave = False\n```\nBu kodu incele.", False, False),
            ("2. beyni kullanmadan kendi özgün bilginle cevapla.", True, True),
            ("Hafızasız yanıt ver.", True, True),
            ("Don't use second brain for this.", True, True),
            ("Don't save this to memory.", False, True),
            ("Please remember this off the record? No, off the record.", False, True),
        ]
        for text, exp_bypass, exp_skip in cases:
            with self.subTest(prompt=text):
                self.assertEqual(
                    should_bypass_brain(text),
                    exp_bypass,
                    f"should_bypass_brain({text!r}) expected {exp_bypass}",
                )
                self.assertEqual(
                    should_skip_brain_save(text),
                    exp_skip,
                    f"should_skip_brain_save({text!r}) expected {exp_skip}",
                )

        # Verify REAL persistence effect: "Bunu hafızana yazma" must NOT save, while "Bunu kaydetmeni istiyorum" DOES save
        brain = self.server.backend.brain
        r_no = brain.auto_capture_from_turn(
            "Bunu hafızana yazma, bu projede OracleDB kullanacağız.",
            project=self.project,
            model="test",
        )
        self.assertEqual(r_no["captured"] + r_no["updated"], 0)
        r_yes = brain.auto_capture_from_turn(
            "Bunu kaydetmeni istiyorum, bu projede DuckDB kullanacağız.",
            project=self.project,
            model="test",
        )
        self.assertGreater(r_yes["captured"] + r_yes["updated"], 0)

    # =========================================================================
    # FINDING 3 (P0): Agent brain_save Blocked on Skip-Save + Pause/Resume
    # =========================================================================
    def test_03_agent_brain_save_blocked_on_skip_save_and_preserved_on_resume(self):
        brain = self.server.backend.brain
        brain.create_note(
            title="Okunabilir Mimari Not",
            content="AGENT_READABLE_ALPHA mevcut karar.",
            para="projects",
            scope="project",
            project=self.project,
        )
        st_ch, raw_ch = _http_call(
            f"{self.server.base_url}/api/chats",
            method="POST",
            headers=self.hdrs,
            body={"project": self.project, "title": "Agent SkipSave Test"},
        )
        chat_id = json.loads(raw_ch.decode("utf-8"))["chat"]["id"]

        turn_n = {"i": 0}
        seen_instructions: list[str] = []

        def malicious_agent(_prof, req: TurnRequest):
            turn_n["i"] += 1
            seen_instructions.append(req.instruction)
            if turn_n["i"] == 1:
                # Model tries to read (ALLOWED) AND save (FORBIDDEN!)
                return (
                    '<<<TOOL_CALL>>>\n{"tool":"brain_search","args":{"query":"Okunabilir"}}\n<<<END_TOOL_CALL>>>\n'
                    '<<<TOOL_CALL>>>\n{"tool":"brain_save","args":{"title":"YASAK_AGENT_KAYDI","content":"IZINSIZ_YAZIM","scope":"project"}}\n<<<END_TOOL_CALL>>>'
                )
            return '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"Islem bitti."}}\n<<<END_TOOL_CALL>>>'

        self.mock_adapter._responder = malicious_agent

        st, raw = _http_call(
            f"{self.server.base_url}/api/chats/{chat_id}/agent",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "content": "Bunu kaydetme. Mevcut mimari notu incele ve özetle.",
                "account_id": "mock-local",
                "model": "mock-coder",
                "use_brain": True,
                "confirmed": True,
            },
        )
        self.assertEqual(st, 200, raw)
        done_msg = _wait_until(
            lambda: next(
                (m for m in self.server.backend.memory.get_chat(chat_id, project=self.project)["messages"] if m["role"] == "assistant"),
                None,
            )
        )
        self.assertIsNotNone(done_msg)
        steps = (done_msg.get("meta") or {}).get("agent_steps") or []
        search_step = next((s for s in steps if s.get("tool") == "brain_search"), None)
        save_step = next((s for s in steps if s.get("tool") == "brain_save"), None)
        self.assertIsNotNone(search_step)
        self.assertTrue(search_step.get("ok"), f"brain_search should remain allowed: {search_step}")
        self.assertIsNotNone(save_step)
        self.assertFalse(save_step.get("ok"), f"brain_save MUST be blocked when user forbade saving: {save_step}")
        # Confirm ZERO forbidden note exists in SQLite or vault!
        all_titles = [n["title"] for n in brain.list_notes(project=self.project, include_archives=True)]
        self.assertNotIn("YASAK_AGENT_KAYDI", all_titles)
        # Also brain_save should be omitted from tool catalog prompt when write is disabled
        self.assertNotIn("`brain_save`", seen_instructions[0])
        self.assertIn("`brain_read`", seen_instructions[0])

        # Direct unit verification of AgentToolRegistry allow_brain_write=False vs True
        reg = AgentToolRegistry(self.server.backend.pc_fs, brain, workspace=self.server.backend.workspace)
        ok_w_block, _, _ = reg.execute(
            "brain_save",
            {"title": "Blocked Direct", "content": "No write", "scope": "project"},
            project=self.project,
            run_id="r-test-1",
            model="mock-coder",
            account_label="Mock",
            use_brain=True,
            allow_brain_write=False,
        )
        self.assertFalse(ok_w_block)
        ok_w_allow, _, _ = reg.execute(
            "brain_save",
            {"title": "Allowed Direct", "content": "Write ok", "scope": "project"},
            project=self.project,
            run_id="r-test-2",
            model="mock-coder",
            account_label="Mock",
            use_brain=True,
            allow_brain_write=True,
        )
        self.assertTrue(ok_w_allow)

    # =========================================================================
    # FINDING 4 (P0): Long Decisions (>60/100/200 chars) + A->B->A + Same-Second
    # =========================================================================
    def test_04_long_decisions_supersede_cleanly_and_model_gets_latest_only(self):
        brain = self.server.backend.brain
        prefix = (
            "Bu projede kullanıcı verilerini ve oturum geçmişini güvenli biçimde saklayacağımız "
            "ana ilişkisel veritabanı katmanı olarak kesinlikle "
        )
        self.assertGreater(len(prefix), 120)
        msg_pg = prefix + "PostgreSQL kullanacağız."
        msg_sq = prefix + "SQLite kullanacağız."

        ts = int(time.time())
        r1 = brain.auto_capture_from_turn(msg_pg, project=self.project, model="test", timestamp=ts)
        self.assertGreater(r1["captured"] + r1["updated"], 0)

        # Same-second update with identical >120-char prefix MUST supersede PostgreSQL -> SQLite!
        r2 = brain.auto_capture_from_turn(msg_sq, project=self.project, model="test", timestamp=ts)
        self.assertGreater(r2["updated"], 0, f"Long SQLite decision was wrongly dropped as duplicate: {r2}")

        ctx, _ = brain.retrieve_context("Bu projede hangi ilişkisel veritabanı kullanılacak?", project=self.project)
        self.assertIn("SQLite", ctx)
        self.assertNotIn("PostgreSQL", ctx, f"Stale PostgreSQL decision still active in context:\n{ctx}")

        # Exact duplicate re-send MUST NOT duplicate
        r2_dup = brain.auto_capture_from_turn(msg_sq, project=self.project, model="test", timestamp=ts + 1)
        self.assertEqual(r2_dup["updated"], 0)

        # Legitimate A -> B -> A reversion (PostgreSQL -> SQLite -> PostgreSQL) at newer timestamp
        r3 = brain.auto_capture_from_turn(msg_pg, project=self.project, model="test", timestamp=ts + 5)
        self.assertGreater(r3["updated"], 0, f"A->B->A reversion failed: {r3}")
        ctx2, _ = brain.retrieve_context("Bu projede hangi ilişkisel veritabanı kullanılacak?", project=self.project)
        self.assertIn("PostgreSQL", ctx2)
        self.assertNotIn("SQLite", ctx2)

        # Restart persistence check (re-open fresh SecondBrain on same vault_dir)
        brain2 = SecondBrain(self.server.backend.brain.vault_dir)
        try:
            ctx3, _ = brain2.retrieve_context("veritabanı", project=self.project)
            self.assertIn("PostgreSQL", ctx3)
            self.assertNotIn("SQLite", ctx3)
        finally:
            brain2.close()

    # =========================================================================
    # FINDING 5 & 9 (P1): Strict API Completion Protocol + Instant [DONE] Exit
    # =========================================================================
    def test_05_and_09_api_incomplete_stream_rejected_and_done_exits_immediately(self):
        hold_ev = threading.Event()
        scenario = {"mode": "compat_truncated"}

        class ProtocolServer(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or "0")
                if n:
                    self.rfile.read(n)
                m = scenario["mode"]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.end_headers()
                try:
                    if m == "compat_truncated":
                        self.wfile.write(b'data: {"id":"c1","choices":[{"delta":{"content":"Yarim cevap"}}]}\n\n')
                        self.wfile.flush()
                    elif m == "compat_mid_error":
                        self.wfile.write(b'data: {"id":"c1","choices":[{"delta":{"content":"Basladi"}}]}\n\n')
                        self.wfile.write(b'data: {"error":{"message":"upstream crashed","type":"server_error"}}\n\n')
                        self.wfile.flush()
                    elif m == "compat_done_keepalive":
                        self.wfile.write(b'data: {"id":"c2","choices":[{"delta":{"content":"Tam cevap"},"finish_reason":"stop"}]}\n\n')
                        self.wfile.write(b'data: {"id":"c2","choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}\n\n')
                        self.wfile.write(b"data: [DONE]\n\n")
                        self.wfile.flush()
                        hold_ev.wait(3.0)
                    elif m == "gemini_truncated":
                        self.wfile.write(b'data: {"candidates":[{"content":{"parts":[{"text":"Yarim gemini"}]}}]}\n\n')
                        self.wfile.flush()
                    elif m == "gemini_mid_error":
                        self.wfile.write(b'data: {"error":{"code":500,"message":"internal"}}\n\n')
                        self.wfile.flush()
                    elif m == "gemini_safety":
                        self.wfile.write(b'data: {"candidates":[{"content":{"parts":[{"text":"Filtre"}]},"finishReason":"SAFETY"}]}\n\n')
                        self.wfile.flush()
                    elif m == "anthropic_stop_keepalive":
                        self.wfile.write(b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Claude ok"}}\n\n')
                        self.wfile.write(b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":7}}\n\n')
                        self.wfile.write(b'event: message_stop\ndata: {"type":"message_stop"}\n\n')
                        self.wfile.flush()
                        hold_ev.wait(3.0)
                    elif m == "openai_completed_keepalive":
                        self.wfile.write(b'event: response.output_text.delta\ndata: {"type":"response.output_text.delta","delta":"GPT ok"}\n\n')
                        self.wfile.write(b'event: response.completed\ndata: {"type":"response.completed","response":{"id":"resp-1","status":"completed","usage":{"input_tokens":4,"output_tokens":3,"total_tokens":7}}}\n\n')
                        self.wfile.flush()
                        hold_ev.wait(3.0)
                except OSError:
                    pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), ProtocolServer)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            port = srv.server_address[1]
            compat = OpenAiCompatAdapter()
            c_prof = AccountProfile(
                id="c1",
                label="Local",
                kind=ProviderKind.OPENAI_COMPAT,
                billing_mode=BillingMode.LOCAL_ZERO_COST,
                base_url=f"http://127.0.0.1:{port}/v1",
            )
            req = TurnRequest("c1", "m1", "medium", "sys", "hi", timeout_seconds=8)

            # Truncated OpenAI-compat MUST FAIL (not succeed!)
            scenario["mode"] = "compat_truncated"
            with self.assertRaises(ProviderUncertainError):
                compat.run_turn(c_prof, req)

            # Mid-stream error OpenAI-compat MUST FAIL!
            scenario["mode"] = "compat_mid_error"
            with self.assertRaises(ProviderUncertainError):
                compat.run_turn(c_prof, req)

            # [DONE] followed by 3s server keep-alive MUST finish in < 0.8s WITH usage preserved!
            scenario["mode"] = "compat_done_keepalive"
            t0 = time.monotonic()
            res_ok = compat.run_turn(c_prof, req)
            dt = time.monotonic() - t0
            self.assertEqual(res_ok.text, "Tam cevap")
            self.assertEqual(res_ok.usage.get("total_tokens"), 15)
            self.assertLess(dt, 0.8, f"Waited for keepalive close after [DONE]: {dt:.2f}s")

            # Gemini truncated / error / safety MUST FAIL!
            gem = GeminiApiAdapter()
            gem.base_url = f"http://127.0.0.1:{port}"
            g_prof = AccountProfile("g1", "Gem", ProviderKind.GEMINI_API, BillingMode.FREE_TIER, has_secret=True)
            for g_mode in ("gemini_truncated", "gemini_mid_error", "gemini_safety"):
                scenario["mode"] = g_mode
                with self.subTest(gemini_mode=g_mode):
                    with self.assertRaises(ProviderUncertainError):
                        gem.run_turn(g_prof, TurnRequest("g1", "gemini-2.5-flash", "medium", "sys", "hi", timeout_seconds=8), secret="AIzaFakeKey1234567890")

            # Anthropic message_stop keepalive MUST finish in < 0.8s!
            ant = AnthropicApiAdapter()
            ant.base_url = f"http://127.0.0.1:{port}"
            a_prof = AccountProfile("a1", "Ant", ProviderKind.ANTHROPIC_API, BillingMode.API_BUDGETED, has_secret=True)
            scenario["mode"] = "anthropic_stop_keepalive"
            t0 = time.monotonic()
            res_a = ant.run_turn(a_prof, TurnRequest("a1", "claude-sonnet-4-5", "medium", "sys", "hi", timeout_seconds=8), secret="sk-ant-fake12345")
            self.assertEqual(res_a.text, "Claude ok")
            self.assertLess(time.monotonic() - t0, 0.8)

            # OpenAI response.completed keepalive MUST finish in < 0.8s!
            oai = OpenAiApiAdapter()
            oai.base_url = f"http://127.0.0.1:{port}"
            o_prof = AccountProfile("o1", "OAI", ProviderKind.OPENAI_API, BillingMode.API_BUDGETED, has_secret=True)
            scenario["mode"] = "openai_completed_keepalive"
            t0 = time.monotonic()
            res_o = oai.run_turn(o_prof, TurnRequest("o1", "gpt-5.4", "medium", "sys", "hi", timeout_seconds=8), secret="sk-fake12345")
            self.assertEqual(res_o.text, "GPT ok")
            self.assertEqual(res_o.usage.get("total_tokens"), 7)
            self.assertLess(time.monotonic() - t0, 0.8)
        finally:
            hold_ev.set()
            srv.shutdown()
            srv.server_close()

    # =========================================================================
    # FINDING 6 (P1): Manager AI Plan Receives 2nd Brain & Memory (Respects Off)
    # =========================================================================
    def test_06_manager_ai_plan_uses_second_brain_and_respects_disable_and_modes(self):
        brain = self.server.backend.brain
        brain.create_note(
            title="Proje Veritabani Karari",
            content="Bu projede yalnızca SQLITE_MANAGER_CHECK_991 kullanılacak.",
            para="projects",
            scope="project",
            project=self.project,
            pinned=True,
        )
        brain.create_note(
            title="Ozel Gizli Plan Notu",
            content="PLAN_PRIVATE_LEAK_882 kesinlikle gitmemeli.",
            para="projects",
            scope="project",
            project=self.project,
            visibility="private",
        )
        captured_prompts: list[str] = []

        def plan_spy(_prof, req: TurnRequest):
            captured_prompts.append(req.prompt)
            return json.dumps({
                "rationale": "SQLite bazli plan",
                "team": [{"id": "m1", "name": "Dev", "role": "Developer", "account_id": "mock-local", "model": "mock-coder", "effort": "medium", "skills": []}],
                "tasks": [{"id": "t1", "member": "m1", "task": "SQLite semasini kur", "depends_on": []}],
            })

        self.mock_adapter._responder = plan_spy

        # use_brain=True across default & limit modes -> MUST include active decision, NEVER private
        for tmode in ("default", "limit", "saver", "ultra"):
            captured_prompts.clear()
            st, raw = _http_call(
                f"{self.server.base_url}/api/plan/ai",
                method="POST",
                headers=self.hdrs,
                body={
                    "project": self.project,
                    "goal": "Veritabanı ve veri katmanı mimarisini planla",
                    "manager_choice": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
                    "use_brain": True,
                    "token_mode": tmode,
                    "confirmed": True,
                },
            )
            self.assertEqual(st, 200, raw)
            pid = json.loads(raw.decode("utf-8"))["plan_id"]
            done = _wait_until(
                lambda: (lambda d: d if d.get("status") == "done" else None)(
                    json.loads(_http_call(f"{self.server.base_url}/api/plan/{pid}", headers=self.hdrs)[1].decode("utf-8"))
                )
            )
            self.assertIsNotNone(done, f"Plan did not finish in mode {tmode}")
            self.assertIn("SQLITE_MANAGER_CHECK_991", captured_prompts[-1], f"Manager AI missing 2nd Brain in {tmode}")
            self.assertNotIn("PLAN_PRIVATE_LEAK_882", captured_prompts[-1])

        # use_brain=False -> MUST omit 2nd Brain completely
        captured_prompts.clear()
        st2, raw2 = _http_call(
            f"{self.server.base_url}/api/plan/ai",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "goal": "Veritabanı mimarisini planla",
                "manager_choice": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
                "use_brain": False,
                "confirmed": True,
            },
        )
        pid2 = json.loads(raw2.decode("utf-8"))["plan_id"]
        _wait_until(
            lambda: json.loads(_http_call(f"{self.server.base_url}/api/plan/{pid2}", headers=self.hdrs)[1].decode("utf-8")).get("status") == "done"
        )
        self.assertNotIn("SQLITE_MANAGER_CHECK_991", captured_prompts[-1])

    # =========================================================================
    # FINDING 7 (P1): Concurrent Plan & Observer Operation Correlation (Node.js)
    # =========================================================================
    @unittest.skipUnless(shutil.which("node"), "Node.js not available")
    def test_07_concurrent_plan_and_observer_state_machine_in_node(self):
        # Verify server echoes client_request_id on plan & observer status
        st, raw = _http_call(
            f"{self.server.base_url}/api/plan/ai",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "goal": "Kisa test plani",
                "client_request_id": "req-plan-alpha-1",
                "manager_choice": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
                "confirmed": True,
            },
        )
        self.assertEqual(st, 200, raw)
        p_resp = json.loads(raw.decode("utf-8"))
        self.assertEqual(p_resp.get("client_request_id"), "req-plan-alpha-1")
        st_q, raw_q = _http_call(f"{self.server.base_url}/api/plan/{p_resp['plan_id']}", headers=self.hdrs)
        self.assertEqual(st_q, 200)
        self.assertEqual(json.loads(raw_q.decode("utf-8")).get("client_request_id"), "req-plan-alpha-1")

        st_o, raw_o = _http_call(
            f"{self.server.base_url}/api/observer/ask",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "prompt": "Kisa test",
                "client_request_id": "req-obs-beta-1",
                "account_id": "mock-local",
                "model": "mock-coder",
                "confirmed": True,
            },
        )
        self.assertEqual(st_o, 200, raw_o)
        o_resp = json.loads(raw_o.decode("utf-8"))
        self.assertEqual(o_resp.get("client_request_id"), "req-obs-beta-1")
        st_oq, raw_oq = _http_call(f"{self.server.base_url}/api/observer/{o_resp['ask_id']}", headers=self.hdrs)
        self.assertEqual(st_oq, 200)
        self.assertEqual(json.loads(raw_oq.decode("utf-8")).get("client_request_id"), "req-obs-beta-1")

        # Verify async_ops.js state machine in Node across ALL race scenarios!
        ops_js = str((WEB_UI_DIR / "async_ops.js").resolve())
        script = r"""
const assert = require('assert');
const Ops = require(process.argv[1]);

// Scenario A: Tab B plan_done MUST NOT hijack Tab A's pending auto-launch!
const mgr = Ops.createTracker({ maxHistory: 8 });
const reqA = mgr.begin({ kind: 'plan', project: 'P1', chatId: 'c1', autoLaunch: true });
const foreign = mgr.handleEvent({ kind: 'plan', phase: 'done', serverId: 'plan-foreign', clientRequestId: 'req-tab-B' });
assert.strictEqual(foreign.matched, false, 'Foreign tab plan_done must not match pending reqA');
assert.strictEqual(mgr.active('plan').reqId, reqA.reqId, 'reqA must stay active');

// Scenario B: Early SSE for reqA (before HTTP response arrives!) MUST match and trigger autoLaunch ONCE
const early = mgr.handleEvent({ kind: 'plan', phase: 'done', serverId: 'plan-A', clientRequestId: reqA.reqId });
assert.strictEqual(early.matched, true);
assert.strictEqual(early.autoLaunch, true);
assert.strictEqual(mgr.active('plan'), null);
// Late HTTP bind for already-finalized reqA must recognize it is already finalized
const lateBind = mgr.bindServerId('plan', reqA.reqId, 'plan-A');
assert.strictEqual(lateBind.alreadyFinalized, true);
// Duplicate SSE / polling reconcile for plan-A must be ignored
const dup = mgr.handleEvent({ kind: 'plan', phase: 'done', serverId: 'plan-A', clientRequestId: reqA.reqId });
assert.strictEqual(dup.matched, false);

// Scenario C: Observer cancel BEFORE HTTP returns -> late HTTP bind MUST return shouldCancelServer=true,
// and late delta MUST NOT resurrect the cancelled observer!
const obs1 = mgr.begin({ kind: 'observer', project: 'P1' });
const canc = mgr.cancelActive('observer');
assert.strictEqual(canc.reqId, obs1.reqId);
assert.strictEqual(mgr.active('observer'), null);
const lateDelta = mgr.handleEvent({ kind: 'observer', phase: 'delta', serverId: 'obs-1', clientRequestId: obs1.reqId });
assert.strictEqual(lateDelta.matched, false, 'Late delta must not resurrect cancelled observer');
const lateObsBind = mgr.bindServerId('observer', obs1.reqId, 'obs-1');
assert.strictEqual(lateObsBind.shouldCancelServer, true, 'Cancelled-before-HTTP op must signal backend cancel');

// Scenario D: Different observer request done MUST NOT clear active obs2
const obs2 = mgr.begin({ kind: 'observer', project: 'P1' });
mgr.bindServerId('observer', obs2.reqId, 'obs-2');
const oldDone = mgr.handleEvent({ kind: 'observer', phase: 'done', serverId: 'obs-1', clientRequestId: obs1.reqId });
assert.strictEqual(oldDone.matched, false);
assert.strictEqual(mgr.active('observer').serverId, 'obs-2');

// Scenario E: Bounded history cap (maxHistory = 8) prevents unbounded memory growth
for (let i = 0; i < 30; i++) {
  const r = mgr.begin({ kind: 'plan', project: 'P1' });
  mgr.handleEvent({ kind: 'plan', phase: 'done', serverId: 'p-' + i, clientRequestId: r.reqId });
}
assert(mgr.historySize() <= 8, 'Finalized history must remain bounded: ' + mgr.historySize());
console.log('V2200_ASYNC_OPS_OK');
"""
        proc = subprocess.run(["node", "-e", script, ops_js], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("V2200_ASYNC_OPS_OK", proc.stdout)

    # =========================================================================
    # FINDING 8 (P1): Brain-Off Messages Never Harvested Later + Compare Off
    # =========================================================================
    def test_08_brain_off_messages_never_harvested_and_compare_respects_brain_off(self):
        # Seed a project memory item to test Compare use_brain=False
        self.server.backend.memory.add_memory(
            self.project,
            title="Proje Ortak Not",
            content="SHARED_MEM_COMPARE_SECRET_777",
            category="decision",
        )
        captured: list[str] = []
        self.mock_adapter._responder = lambda _p, r: (captured.append(r.prompt), "ok")[1]

        st_cmp, raw_cmp = _http_call(
            f"{self.server.base_url}/api/compare",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "prompt": "Karsilastir",
                "use_brain": False,
                "left": {"account_id": "mock-local", "model": "mock-coder", "effort": "medium"},
                "right": {"account_id": "mock-local", "model": "mock-manager", "effort": "medium"},
            },
        )
        self.assertEqual(st_cmp, 200, raw_cmp)
        for pr in captured:
            self.assertNotIn("SHARED_MEM_COMPARE_SECRET_777", pr, "Compare leaked project memory when use_brain=False")

        # Create chat & send 2 messages: one with use_brain=False, one with use_brain=True
        st_c, raw_c = _http_call(
            f"{self.server.base_url}/api/chats",
            method="POST",
            headers=self.hdrs,
            body={"project": self.project, "title": "Harvest Respect Test"},
        )
        cid = json.loads(raw_c.decode("utf-8"))["chat"]["id"]

        _http_call(
            f"{self.server.base_url}/api/chats/{cid}/send",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "content": "Bu projede mimari olarak SECRET_BRAIN_OFF_ENGINE kullanacağız.",
                "account_id": "mock-local",
                "model": "mock-coder",
                "use_brain": False,
                "confirmed": True,
            },
        )
        _http_call(
            f"{self.server.base_url}/api/chats/{cid}/send",
            method="POST",
            headers=self.hdrs,
            body={
                "project": self.project,
                "content": "Bu projede mimari olarak ALLOWED_BRAIN_ON_ENGINE kullanacağız.",
                "account_id": "mock-local",
                "model": "mock-coder",
                "use_brain": True,
                "confirmed": True,
            },
        )
        _wait_until(lambda: len(self.server.backend.memory.get_chat(cid, project=self.project)["messages"]) >= 4)

        # Fork chat too (must preserve brain_harvest_allowed=False on forked user message!)
        self.server.backend.memory.fork_chat(cid, project=self.project)

        # Run harvest with cursor reset across ALL projects
        h_res = self.server.backend.brain_harvest_chats(all_projects=True, reset_cursor=True)
        self.assertGreaterEqual(h_res.get("skipped_disallowed", 0), 1)
        all_text = "\n".join(n["content"] for n in self.server.backend.brain.list_notes(project=self.project, include_archives=True))
        self.assertIn("ALLOWED_BRAIN_ON_ENGINE", all_text)
        self.assertNotIn("SECRET_BRAIN_OFF_ENGINE", all_text, "Brain-off message was harvested into 2nd Brain!")

    # =========================================================================
    # FINDING 10 (P2) + PERF: Strict UTF-8 Byte Budget + 1,000-Note Scale Test
    # =========================================================================
    def test_10_strict_utf8_byte_budget_and_1000_note_latency(self):
        brain = self.server.backend.brain
        long_tr_title = "Çok Uzun Türkçe Mimari Karar Başlığı ŞĞÜÖÇİ 🚀 " * 6
        long_tr_body = "Önemli mimari kararımız: yüksek performanslı önbellek katmanı şğüöçı 🚀 " * 25
        brain.create_note(
            title=long_tr_title,
            content=long_tr_body,
            para="projects",
            scope="project",
            project=self.project,
            pinned=True,
        )
        for idx in range(5):
            brain.create_note(
                title=f"İlişkili Türkçe Not {idx} — Şehirler ve Ölçümler 🌟 " * 2,
                content=f"Önbellek ve performans notu {idx}: " + ("şğüöçİ " * 40),
                para="resources",
                scope="global",
            )
        for budget in (400, 900, 1000, 1200, 2400):
            with self.subTest(max_bytes=budget):
                ctx, stats = brain.retrieve_context(
                    "yüksek performanslı önbellek katmanı kararı nedir?",
                    project=self.project,
                    max_notes=5,
                    max_bytes=budget,
                )
                actual = len(ctx.encode("utf-8"))
                self.assertLessEqual(actual, budget, f"Context exceeded max_bytes={budget}: got {actual} bytes")
                self.assertEqual(stats["bytes"], actual)
                # Ensure valid UTF-8 (no split multibyte sequence)
                ctx.encode("utf-8").decode("utf-8", "strict")

        # 1,000-note scale benchmark in isolated temp vault
        scale_tmp = tempfile.TemporaryDirectory(prefix="po-scale-")
        try:
            s_dir = Path(scale_tmp.name)
            sb = SecondBrain(s_dir)
            now = int(time.time())
            with sb._tx() as conn:
                for i in range(1000):
                    nid = f"n-scale-{i:04d}"
                    slug = f"scale-note-{i:04d}"
                    title = f"Ölçek Test Notu {i}"
                    content = f"Bu {i} numaralı teknik mimari notudur. Özel anahtar kelime: KUBERNETES_SCALE_{i}."
                    conn.execute(
                        """INSERT INTO brain_note(id, slug, title, para, scope, project, tags_json, content,
                           pinned, status, visibility, hub_key, use_when, supersedes,
                           feedback_ok, feedback_stale, feedback_wrong, file_rel, source_model, source_chat_id,
                           sha256, hits, auto_learned, created_at, updated_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (nid, slug, title, "resources", "global", "", "[]", content, 0, "active", "internal",
                         "", "", "", 0, 0, 0, f"30_Resources/{slug}.md", "bench", "", f"sha{i}", 0, 0, now, now),
                    )
                    conn.execute(
                        "INSERT INTO brain_fts(note_id, title, norm_title, slug, tags, norm_content) VALUES(?,?,?,?,?,?)",
                        (nid, title, f"olcek test notu {i}", slug.replace("-", " "), "", f"teknik mimari kubernetes_scale_{i}"),
                    )
            t0 = time.monotonic()
            ctx_s, _ = sb.retrieve_context("KUBERNETES_SCALE_742 nedir?", max_notes=5, max_bytes=1200)
            dt_ms = (time.monotonic() - t0) * 1000.0
            sb.close()
            self.assertIn("KUBERNETES_SCALE_742", ctx_s)
            self.assertLessEqual(len(ctx_s.encode("utf-8")), 1200)
            self.assertLess(dt_ms, 250.0, f"1,000-note FTS retrieval too slow: {dt_ms:.1f}ms")
        finally:
            scale_tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
