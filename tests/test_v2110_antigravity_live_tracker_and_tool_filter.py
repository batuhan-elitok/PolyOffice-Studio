"""Regression suite for v2.11.0-dev.1:
1. Streaming `_ToolProtocolStreamFilter` + `strip_tool_call_blocks`: guarantees raw `<<<TOOL_CALL>>>`
   JSON blocks NEVER leak into user-visible `text_delta` across any chunk boundary.
2. Human-friendly Antigravity-style live focus (`format_tool_focus`), `step_start`, `focus`, `tool_start`,
   `tool_done` (with `duration_ms`), and `step_reset` events in both Agent and Team modes.
3. Team `serialize_job_detail()` persists structured `tool_steps` per node and replays structured
   `stream_buffer` events (`thinking_delta`, `focus`, `tool_start`, `tool_done`, `step_reset`).
4. Frontend `app.js` protocol sanitizer, live node activity tracker, Antigravity UI classes, and global
   `unhandledrejection` handler.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from polyoffice import __version__
from polyoffice.agent_runtime import (
    _ToolProtocolStreamFilter,
    format_tool_focus,
    strip_tool_call_blocks,
)
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.providers.base import TurnEvent, TurnResult
from polyoffice.web_server import StudioBackend

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestAntigravityLiveTrackerV2110(unittest.TestCase):
    def test_version_v2110(self) -> None:
        parts = tuple(int(x) for x in __version__.split("-")[0].split(".")[:3])
        self.assertGreaterEqual(parts, (2, 11, 0))

    def test_streaming_protocol_filter_hides_tool_calls_across_arbitrary_chunks(self) -> None:
        raw = (
            'Önce klasörleri kontrol ediyorum (a < b).\n'
            '<<<TOOL_CALL>>>\n{"tool":"fs_roots","args":{}}\n<<<END_TOOL_CALL>>>\n'
            'Şimdi komutu hazırlıyorum.\n'
            '<<<TOOL_CALL>>>{"tool":"cmd_run","args":{"command":"python -V"}}<<<END_TOOL_CALL>>>'
            'Bitti.'
        )
        for chunk_size in (1, 2, 3, 7, 19, len(raw)):
            visible_parts: list[str] = []
            building_hits = {"n": 0}
            flt = _ToolProtocolStreamFilter(
                on_visible=visible_parts.append,
                on_tool_building=lambda: building_hits.__setitem__("n", building_hits["n"] + 1),
            )
            for i in range(0, len(raw), chunk_size):
                flt.feed(raw[i : i + chunk_size])
            flt.flush()
            joined = "".join(visible_parts)
            self.assertNotIn("<<<TOOL_CALL", joined, f"chunk_size={chunk_size}: {joined!r}")
            self.assertNotIn("<<<END_TOOL_CALL", joined, f"chunk_size={chunk_size}: {joined!r}")
            self.assertNotIn('"fs_roots"', joined, f"chunk_size={chunk_size}: {joined!r}")
            self.assertIn("a < b", joined)
            self.assertIn("Bitti.", joined)
            self.assertEqual(building_hits["n"], 2, f"chunk_size={chunk_size}")

        # Unclosed trailing protocol block must also be hidden completely
        self.assertEqual(
            strip_tool_call_blocks('Merhaba\n<<<TOOL_CALL>>>\n{"tool":"cmd_run"'),
            "Merhaba",
        )

    def test_format_tool_focus_tr_and_en(self) -> None:
        self.assertIn("klasör", format_tool_focus("fs_roots", {}, is_en=False).lower())
        self.assertIn("allowed folders", format_tool_focus("fs_roots", {}, is_en=True).lower())
        self.assertIn("web_server.py", format_tool_focus("fs_read", {"path": "polyoffice/web_server.py"}, is_en=False))
        self.assertIn("python -V", format_tool_focus("cmd_run", {"command": "python -V"}, is_en=False))
        self.assertIn("2. Beyin", format_tool_focus("brain_search", {"query": "mimari"}, is_en=False))
        self.assertIn("MCP", format_tool_focus("mcp_github_list", {}, is_en=True))

    def test_agent_runner_emits_structured_focus_steps_and_zero_raw_tool_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            backend = StudioBackend(root / "data", enabled=False)
            try:
                turn_no = {"n": 0}

                def fake_execute_turn(req, consent, *, job_id, step_id, on_event=None, cancel_event=None):
                    turn_no["n"] += 1
                    if turn_no["n"] == 1:
                        if on_event:
                            on_event(TurnEvent(kind="thinking_delta", text="Proje klasörlerini tarayıp eksikleri bulacağım."))
                            # Stream raw <<<TOOL_CALL>>> in tiny fragments just like real Antigravity/Gemini CLI!
                            payload = '<<<TOOL_CALL>>>\n{"tool":"fs_roots","args":{}}\n<<<END_TOOL_CALL>>>'
                            for i in range(0, len(payload), 4):
                                on_event(TurnEvent(kind="text_delta", text=payload[i : i + 4]))
                        return TurnResult(
                            text='<<<TOOL_CALL>>>\n{"tool":"fs_roots","args":{}}\n<<<END_TOOL_CALL>>>',
                            usage={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                            session_id="s1",
                            model="mock-gemini",
                            provider_kind=ProviderKind.MOCK,
                            thinking="Proje klasörlerini tarayıp eksikleri bulacağım.",
                        )
                    if on_event:
                        on_event(TurnEvent(kind="thinking_delta", text="Sonuçları özetliyorum."))
                        on_event(TurnEvent(kind="text_delta", text="Tarama tamamlandı: tüm klasörler doğrulandı."))
                    return TurnResult(
                        text="Tarama tamamlandı: tüm klasörler doğrulandı.",
                        usage={"input_tokens": 60, "output_tokens": 30, "total_tokens": 90},
                        session_id="s1",
                        model="mock-gemini",
                        provider_kind=ProviderKind.MOCK,
                        thinking="Sonuçları özetliyorum.",
                    )

                backend.registry.execute_turn = fake_execute_turn  # type: ignore[method-assign]
                events: list[dict] = []
                acc = AccountProfile(
                    id="mock-local",
                    label="Mock",
                    kind=ProviderKind.MOCK,
                    billing_mode=BillingMode.MOCK,
                    default_model="mock-gemini",
                )
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"mock-local"}),
                    allow_paid_api=False,
                    max_calls=10,
                    expires_at=time.time() + 120,
                    confirmed_by_user=True,
                )
                res = backend.agent_runner.run(
                    account=acc,
                    model="mock-gemini",
                    effort="medium",
                    project="Workspace",
                    user_prompt="Klasörleri kontrol et",
                    consent=consent,
                    on_event=events.append,
                    language="tr",
                )
                self.assertEqual(res.text, "Tarama tamamlandı: tüm klasörler doğrulandı.")
                self.assertEqual(len(res.steps), 1)
                self.assertEqual(res.steps[0]["tool"], "fs_roots")
                self.assertIn("klasör", res.steps[0]["focus"].lower())
                self.assertIsInstance(res.steps[0]["duration_ms"], int)

                # NO text_delta event may EVER contain raw <<<TOOL_CALL>>> protocol!
                text_deltas = "".join(e.get("text", "") for e in events if e.get("kind") == "text_delta")
                self.assertNotIn("<<<TOOL_CALL", text_deltas)
                self.assertNotIn("<<<END_TOOL_CALL", text_deltas)
                self.assertIn("Tarama tamamlandı", text_deltas)

                # Structured Antigravity-style events all emitted
                kinds = [e.get("kind") for e in events]
                self.assertIn("step_start", kinds)
                self.assertIn("focus", kinds)
                self.assertIn("tool_start", kinds)
                self.assertIn("tool_done", kinds)
                self.assertIn("step_reset", kinds)
                self.assertIn("thinking_delta", kinds)
            finally:
                backend.close()

    def test_team_node_runner_streams_structured_steps_and_persists_node_tool_steps(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            backend = StudioBackend(root / "data", enabled=False)
            try:
                turn_no = {"n": 0}

                def fake_execute_turn(req, consent, *, job_id, step_id, on_event=None, cancel_event=None):
                    turn_no["n"] += 1
                    if turn_no["n"] == 1:
                        if on_event:
                            on_event(TurnEvent(kind="thinking_delta", text="Önce izinli klasörleri listeleyeceğim."))
                            on_event(TurnEvent(kind="text_delta", text='<<<TOOL_CALL>>>{"tool":"fs_roots","args":{}}<<<END_TOOL_CALL>>>'))
                        return TurnResult(
                            text='<<<TOOL_CALL>>>{"tool":"fs_roots","args":{}}<<<END_TOOL_CALL>>>',
                            usage={"total_tokens": 40},
                            session_id="s2",
                            model="mock-coder",
                            provider_kind=ProviderKind.MOCK,
                            thinking="Önce izinli klasörleri listeleyeceğim.",
                        )
                    if on_event:
                        on_event(TurnEvent(kind="text_delta", text="Özet rapor hazır."))
                    return TurnResult(
                        text="Özet rapor hazır.",
                        usage={"total_tokens": 50},
                        session_id="s2",
                        model="mock-coder",
                        provider_kind=ProviderKind.MOCK,
                    )

                backend.registry.execute_turn = fake_execute_turn  # type: ignore[method-assign]
                draft = backend.plan_local({"project": "Workspace", "goal": "Kısa klasör kontrolü yap"})
                chat = backend.create_chat({"project": "Workspace", "title": "Team Live Steps"})
                # Inject force_mock_tools by starting a job and directly invoking the runner to test team stream events cleanly
                started = backend.start_job({"project": "Workspace", "chat_id": chat["id"], "draft": draft, "confirmed": True})
                job_id = started["job_id"]
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline and job_id in backend.job_cancels:
                    time.sleep(0.05)

                # Now exercise _make_team_node_runner directly with force_mock_tools=True and capture TurnEvents
                turn_no["n"] = 0
                runner = backend._make_team_node_runner(
                    job_id,
                    {"enabled": True, "force_mock_tools": True, "language": "tr", "access_mode": "safe"},
                )
                detail = backend.serialize_job_detail(job_id)
                first_node = detail["nodes"][0]
                emitted: list[TurnEvent] = []
                from polyoffice.orchestrator import AgentBinding

                binding = AgentBinding(
                    id=first_node["agent_id"],
                    name=first_node["agent_name"],
                    role=first_node["role"] or "Researcher",
                    department=first_node["department"] or "Araştırma",
                    account_id="mock-local",
                    model="mock-coder",
                    effort="medium",
                )
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"mock-local"}),
                    allow_paid_api=False,
                    max_calls=10,
                    expires_at=time.time() + 120,
                    confirmed_by_user=True,
                )
                import threading as _threading

                result = runner(
                    detail,
                    first_node,
                    binding,
                    "Klasörleri incele",
                    "Kısa özet ver",
                    consent,
                    emitted.append,
                    _threading.Event(),
                )
                self.assertIsNotNone(result)
                self.assertIn("Özet rapor hazır.", result.text)
                emitted_kinds = [e.kind for e in emitted]
                self.assertIn("thinking_delta", emitted_kinds)
                self.assertIn("tool_start", emitted_kinds)
                self.assertIn("tool_done", emitted_kinds)
                self.assertIn("step_reset", emitted_kinds)
                # Zero raw <<<TOOL_CALL>>> in any emitted text_delta!
                raw_stream = "".join(e.text for e in emitted if e.kind == "text_delta")
                self.assertNotIn("<<<TOOL_CALL", raw_stream)

                # serialize_job_detail now exposes structured tool_steps on the node!
                detail_after = backend.serialize_job_detail(job_id)
                updated_node = next(n for n in detail_after["nodes"] if n["node_id"] == first_node["node_id"])
                self.assertEqual(len(updated_node["tool_steps"]), 1)
                self.assertEqual(updated_node["tool_steps"][0]["tool"], "fs_roots")
            finally:
                backend.close()

    def test_frontend_app_js_sanitizes_tool_protocol_and_wires_antigravity_tracker(self) -> None:
        ui = REPO_ROOT / "polyoffice" / "web_ui"
        js = "\n".join((ui / f).read_text(encoding="utf-8") for f in ("app.js", "model_picker.js", "live_stream_cards.js"))
        css = "\n".join((ui / f).read_text(encoding="utf-8") for f in ("styles.css", "styles_views.css", "styles_enhancements.css"))
        self.assertIn("function stripToolCallProtocol(", js)
        self.assertIn("function applyJobStreamEvent(", js)
        self.assertIn("function renderTeamProgressCard(", js)
        self.assertIn("function renderToolStepsTimeline(", js)
        self.assertIn("function renderLiveFocusBar(", js)
        self.assertIn("window.addEventListener('unhandledrejection'", js)
        self.assertIn(".ag-focus-bar", css)
        self.assertIn(".ag-plan-node", css)
        self.assertIn(".ag-tool-row", css)

        # Execute the real JS stripToolCallProtocol function under Node to prove zero protocol leaks
        node_script = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const m = src.match(/function stripToolCallProtocol\(raw\) \{[\s\S]*?\n  \}/);
if (!m) { console.error('stripToolCallProtocol not found'); process.exit(2); }
const fn = new Function(m[0] + '; return stripToolCallProtocol;')();
const sample1 = 'Başlık\n<<<TOOL_CALL>>>\n{"tool":"cmd_run","args":{"command":"dir"}}\n<<<END_TOOL_CALL>>>\nNihai özet';
const sample2 = 'Ara metin\n<<<TOOL_CALL>>>{"tool":"fs_roots"';
const sample3 = 'Parça <<<TOO';
if (fn(sample1).includes('TOOL_CALL') || !fn(sample1).includes('Nihai özet')) process.exit(3);
if (fn(sample2) !== 'Ara metin') process.exit(4);
if (fn(sample3) !== 'Parça') process.exit(5);
console.log('JS_SANITIZER_OK');
"""
        proc = subprocess.run(
            ["node", "-e", node_script, str(REPO_ROOT / "polyoffice" / "web_ui" / "live_stream_cards.js")],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("JS_SANITIZER_OK", proc.stdout)

    def test_full_access_exposes_running_polyoffice_root_and_safe_mode_hides_it(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            backend = StudioBackend(root / "data", enabled=False)
            try:
                # Safe / Project mode MUST NOT expose host PolyOffice source root
                safe_prompt = backend.agent_tools.catalog_prompt(project="Workspace", full_access=False)
                self.assertNotIn("Çalışan PolyOffice Studio Kaynak Dizini", safe_prompt)
                ok_s, res_s, _ = backend.agent_tools.execute(
                    "fs_roots", {}, project="Workspace", run_id="r1", model="mock", account_label="Mock", full_access=False
                )
                self.assertTrue(ok_s)
                self.assertNotIn("running_polyoffice_root", res_s)

                # Full Access mode exposes the exact running repo root + version (no %TEMP% guessing!)
                full_prompt = backend.agent_tools.catalog_prompt(project="Workspace", full_access=True)
                self.assertIn(str(REPO_ROOT), full_prompt)
                self.assertIn(__version__, full_prompt)
                ok_f, res_f, _ = backend.agent_tools.execute(
                    "fs_roots", {}, project="Workspace", run_id="r1", model="mock", account_label="Mock", full_access=True
                )
                self.assertTrue(ok_f)
                self.assertEqual(Path(res_f["running_polyoffice_root"]).resolve(), REPO_ROOT.resolve())
                self.assertEqual(res_f["running_polyoffice_version"], __version__)
            finally:
                backend.close()


if __name__ == "__main__":
    unittest.main()
