"""v2.42.0-dev.1 — Zero Silent Hangs, Guaranteed Agent Output, Speed & Live Advisor Visibility."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

from polyoffice.agent_runtime import AgentToolRegistry, UniversalAgentRunner
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.antigravity_cli import resolve_agy_model_flag
from polyoffice.providers.base import ProviderUncertainError, TurnEvent, TurnRequest, TurnResult
from polyoffice.providers.process_guard import run_streaming_cli
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioServer
from polyoffice.workspace import Workspace


class _SeqRegistry:
    """Deterministic multi-turn provider stub capturing every TurnRequest."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[TurnRequest] = []

    def execute_turn(self, request: TurnRequest, consent, *, job_id="", step_id="", on_event=None, cancel_event=None, **kw):
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("Unexpected extra turn")
        item = self.responses.pop(0)
        if callable(item):
            item = item(request, len(self.requests))
        if isinstance(item, Exception):
            raise item
        if on_event is not None:
            on_event(TurnEvent("progress", detail="agy_init"))
            on_event(TurnEvent("text_delta", text=item))
        return TurnResult(
            text=item,
            usage={"input_tokens": 50, "output_tokens": 25, "total_tokens": 75},
            session_id="stub-sess-1",
            model=request.model,
            provider_kind=ProviderKind.MOCK,
        )


class TestV2420RuntimeReliabilityAndSpeed(unittest.TestCase):
    def test_cli_done_signal_early_exit_and_idle_stall_guard(self):
        """run_streaming_cli must exit quickly after result event even if child lingers, and abort silent stalls."""
        done_ev = threading.Event()
        seen: list[str] = []

        def on_line(raw: bytes):
            txt = raw.decode("utf-8", "replace").strip()
            seen.append(txt)
            if '"result"' in txt:
                done_ev.set()

        # 1. Child emits result JSON then lingers 15s holding stdout open -> must exit cleanly in ~1s!
        linger_code = (
            "import sys, time; "
            "print('{\"event\":\"result\",\"response\":\"OK\"}', flush=True); "
            "time.sleep(15)"
        )
        t0 = time.monotonic()
        rc, _, _ = run_streaming_cli(
            [sys.executable, "-u", "-c", linger_code],
            "",
            cwd=tempfile.gettempdir(),
            env={},
            timeout=15,
            on_line=on_line,
            done_signal=done_ev,
            done_grace_seconds=0.6,
        )
        dt = time.monotonic() - t0
        self.assertEqual(rc, 0)
        self.assertLess(dt, 4.5, f"Expected fast early-exit after done_signal, took {dt:.2f}s")
        self.assertTrue(any('"result"' in s for s in seen))

        # 2. Completely silent hanging child -> idle_timeout=1 must trigger cli_idle_timeout fast!
        t1 = time.monotonic()
        with self.assertRaises(ProviderUncertainError) as ctx:
            run_streaming_cli(
                [sys.executable, "-u", "-c", "import time; time.sleep(15)"],
                "",
                cwd=tempfile.gettempdir(),
                env={},
                timeout=15,
                idle_timeout=1,
            )
        dt2 = time.monotonic() - t1
        self.assertEqual(ctx.exception.reason, "cli_idle_timeout")
        self.assertLess(dt2, 4.5, f"Expected fast idle_timeout abort, took {dt2:.2f}s")

    def test_agent_final_turn_warning_synthesis_dedup_and_nonconsecutive_fail_breaker(self):
        with tempfile.TemporaryDirectory(prefix="po_v242_ag_") as td:
            base = Path(td)
            ws = Workspace(base / "ws", lambda _p: True)
            ws_root = ws.root("Demo")
            ws_root.mkdir(parents=True, exist_ok=True)
            (ws_root / "hello.txt").write_text("line1\nline2\nsecret-token-42\n", encoding="utf-8")
            pc_fs = PCFilesystemGuard(base / "agent-fs")
            brain = SecondBrain(base / "brain")
            try:
                tools = AgentToolRegistry(pc_fs, brain, workspace=ws)
                acc = AccountProfile(
                    id="mock-local",
                    kind=ProviderKind.MOCK,
                    label="Mock",
                    billing_mode=BillingMode.MOCK,
                )
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"mock-local"}),
                    allow_paid_api=False,
                    allow_native_cli_tools=False,
                    max_calls=12,
                    expires_at=time.time() + 600,
                    confirmed_by_user=True,
                )
                # A. max_steps=2 with synthesize_on_max_steps=True:
                # Turn 1 reads hello.txt, Turn 2 tries another read (receives FINAL TURN warning),
                # Synthesis turn produces real verified report instead of bare tool bullet list!
                reg_syn = _SeqRegistry([
                    '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"hello.txt","start_line":1,"end_line":10}}\n<<<END_TOOL_CALL>>>',
                    '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"hello.txt","start_line":1,"end_line":10}}\n<<<END_TOOL_CALL>>>',
                    "## Doğrulanmış Rapor\n`hello.txt` dosyası okundu ve `secret-token-42` doğrulandı.",
                ])
                runner_syn = UniversalAgentRunner(reg_syn, tools)
                res_syn = runner_syn.run(
                    account=acc,
                    model="mock-pro",
                    effort="medium",
                    project="Demo",
                    user_prompt="hello.txt dosyasını incele",
                    consent=consent,
                    max_steps=2,
                    synthesize_on_max_steps=True,
                )
                self.assertEqual(res_syn.stopped_reason, "completed")
                self.assertIn("secret-token-42", res_syn.text)
                # Turn 2 prompt had SON TUR warning, and Turn 2 duplicate read hit cache (0ms)!
                self.assertIn("SON TUR", reg_syn.requests[1].prompt)
                self.assertTrue(any("Önbellekten atlandı" in s.get("summary", "") for s in res_syn.steps))

                # B. Same scenario with synthesize_on_max_steps=False preserves max_steps contract
                reg_nosyn = _SeqRegistry([
                    '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"hello.txt","start_line":1,"end_line":5}}\n<<<END_TOOL_CALL>>>',
                    '<<<TOOL_CALL>>>\n{"tool":"ws_list","args":{"path":""}}\n<<<END_TOOL_CALL>>>',
                ])
                res_nosyn = UniversalAgentRunner(reg_nosyn, tools).run(
                    account=acc,
                    model="mock-pro",
                    effort="medium",
                    project="Demo",
                    user_prompt="listele",
                    consent=consent,
                    max_steps=2,
                    synthesize_on_max_steps=False,
                )
                self.assertEqual(res_nosyn.stopped_reason, "max_steps")

                # C. Non-consecutive repeat-failure circuit-breaker:
                # fail -> ok ws_list -> fail -> ok ws_list -> fail (must abort on 3rd fail!)
                bad_read = '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"missing.txt"}}\n<<<END_TOOL_CALL>>>'
                ok_list = '<<<TOOL_CALL>>>\n{"tool":"ws_list","args":{"path":""}}\n<<<END_TOOL_CALL>>>'
                reg_fail = _SeqRegistry([bad_read, ok_list, bad_read, ok_list, bad_read, "never reached"])
                res_fail = UniversalAgentRunner(reg_fail, tools).run(
                    account=acc,
                    model="mock-pro",
                    effort="medium",
                    project="Demo",
                    user_prompt="missing oku",
                    consent=consent,
                    max_steps=8,
                )
                self.assertEqual(res_fail.stopped_reason, "repeated_failure")
                self.assertEqual(len(reg_fail.requests), 5)

                # D. Mixed batch [ws_read, ws_list, ws_write] runs cleanly and invalidates read cache after write
                reg_mix = _SeqRegistry([
                    (
                        '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"hello.txt","start_line":1,"end_line":5}}\n<<<END_TOOL_CALL>>>\n'
                        '<<<TOOL_CALL>>>\n{"tool":"ws_list","args":{"path":""}}\n<<<END_TOOL_CALL>>>\n'
                        '<<<TOOL_CALL>>>\n{"tool":"ws_write","args":{"path":"hello.txt","content":"updated-v2"}}\n<<<END_TOOL_CALL>>>'
                    ),
                    '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"hello.txt","start_line":1,"end_line":5}}\n<<<END_TOOL_CALL>>>',
                    "Güncellendi ve yeniden okundu.",
                ])
                res_mix = UniversalAgentRunner(reg_mix, tools).run(
                    account=acc,
                    model="mock-pro",
                    effort="medium",
                    project="Demo",
                    user_prompt="güncelle ve oku",
                    consent=consent,
                    max_steps=4,
                )
                self.assertEqual(res_mix.stopped_reason, "completed")
                # Second read after ws_write must NOT be skipped from cache!
                self.assertFalse(any("Önbellekten atlandı" in s.get("summary", "") for s in res_mix.steps))
            finally:
                pc_fs.close()
                brain.close()

    def test_live_agent_advisor_visibility_and_persistent_error_output(self):
        """Advisor must see live running Agent steps, and mid-run errors must persist completed steps to chat."""
        with tempfile.TemporaryDirectory(prefix="po_v242_srv_") as td:
            base = Path(td)
            srv = StudioServer(base_dir=base / "data", port=0, vault_dir=base / "vault")
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                proj = b.bootstrap()["projects"][0]["name"]
                ws_root = b.workspace.root(proj)
                ws_root.mkdir(parents=True, exist_ok=True)
                (ws_root / "app.py").write_text("print('hi')\n", encoding="utf-8")
                chat = b.memory.create_chat(proj, title="Agent Test")

                mid_run_snapshot = {}
                turn_gate = threading.Event()
                snap_ready = threading.Event()

                def controlled_turn(req, idx):
                    if idx == 1:
                        return '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"app.py","start_line":1,"end_line":5}}\n<<<END_TOOL_CALL>>>'
                    # On Turn 2, signal test to capture Advisor snapshot while Agent is actively running!
                    snap_ready.set()
                    turn_gate.wait(timeout=5.0)
                    raise ProviderUncertainError("Simüle CLI idle timeout", reason="cli_idle_timeout")

                b.agent_runner = UniversalAgentRunner(_SeqRegistry([controlled_turn, controlled_turn]), b.agent_tools)
                b.run_agent_message(
                    chat["id"],
                    {
                        "project": proj,
                        "content": "app.py dosyasını kontrol et",
                        "account_id": "mock-local",
                        "model": "mock-coder",
                        "max_steps": 4,
                    },
                )
                self.assertTrue(snap_ready.wait(timeout=5.0), "Agent should reach Turn 2")
                snap = b._build_observer_project_snapshot(proj)
                mid_run_snapshot["text"] = snap
                turn_gate.set()

                # Wait for error persistence to finish
                deadline = time.monotonic() + 5.0
                asst_msgs = []
                while time.monotonic() < deadline:
                    ch_now = b.memory.get_chat(chat["id"], project=proj)
                    asst_msgs = [m for m in ch_now.get("messages", []) if m.get("role") == "assistant"]
                    if asst_msgs:
                        break
                    time.sleep(0.05)

                # 1. Advisor saw the live running Agent with its tool step!
                self.assertIn("[Evrensel Agent ÇALIŞIYOR]", mid_run_snapshot["text"])
                self.assertIn("app.py", mid_run_snapshot["text"])
                # 2. Even though Turn 2 crashed, a persisted assistant message saved the error + completed step!
                self.assertTrue(asst_msgs, "Persisted error/partial assistant message must be saved to chat!")
                self.assertIn("Simüle CLI idle timeout", asst_msgs[-1]["content"])
                self.assertIn("ws_read", asst_msgs[-1]["content"])
                self.assertEqual(asst_msgs[-1]["meta"].get("stopped_reason"), "error")
            finally:
                srv.stop()

    def test_gemini_helium_slug_resolution_and_line_budgets(self):
        self.assertEqual(resolve_agy_model_flag("gemini-helium", "medium"), "gemini-helium-medium")
        self.assertEqual(resolve_agy_model_flag("gemini-helium-low", "high"), "gemini-helium-high")
        root = Path(__file__).resolve().parents[1]
        ws_lines = len((root / "polyoffice" / "web_server.py").read_text(encoding="utf-8").splitlines())
        app_lines = len((root / "polyoffice" / "web_ui" / "app.js").read_text(encoding="utf-8").splitlines())
        self.assertLess(ws_lines, 6000)
        self.assertLess(app_lines, 8200)


if __name__ == "__main__":
    unittest.main()
