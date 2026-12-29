"""v2.44.0-dev.1 — All 6 Speed & Token Optimizations Verification Suite."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

from polyoffice.agent_runtime import (
    AgentToolRegistry,
    UniversalAgentRunner,
    _compact_test_runner_stream,
    _outline_source_file,
    _serialize_tool_result_for_llm,
)
from polyoffice.budget_guard import AccountProfile, BillingMode, ExecutionConsent, ProviderKind
from polyoffice.orchestrator import AgentBinding, MultiAgentOrchestrator
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter, AntigravityStreamSession, WarmAntigravitySessionPool
from polyoffice.providers.base import ProviderCancelledError, TurnRequest, TurnResult
from polyoffice.providers.codex_cli import CodexAppServerSession, CodexCliAdapter
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioServer
from polyoffice.workspace import Workspace

_MOCK_AGY_WORKER = r"""
import json, os, sys
pid = os.getpid()
turn = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line: continue
    turn += 1
    if turn == 1:
        print(json.dumps({"event": "init", "init": {"conversation_id": f"agy-warm-{pid}", "model": "gemini-4-neon-medium"}}), flush=True)
    ans = f"AGY_PID={pid} TURN={turn}"
    print(json.dumps({"event": "step_update", "step_update": {"text_delta": ans}}), flush=True)
    print(json.dumps({"event": "result", "result": {"status": "SUCCESS", "conversation_id": f"agy-warm-{pid}", "response": ans, "usage": {"input_tokens": 50 * turn, "output_tokens": 10 * turn, "total_tokens": 60 * turn}}}), flush=True)
"""

_MOCK_CODEX_RPC_WORKER = r"""
import json, os, sys, time
pid = os.getpid()
tid = f"00000000-0000-4000-8000-{pid:012d}"
turn = 0
for raw in sys.stdin:
    line = raw.strip()
    if not line: continue
    msg = json.loads(line)
    meth = msg.get("method")
    rid = msg.get("id")
    if meth == "initialize":
        print(json.dumps({"id": rid, "result": {"serverInfo": {"name": "mock-codex"}}}), flush=True)
    elif meth == "initialized":
        continue
    elif meth == "thread/start":
        print(json.dumps({"id": rid, "result": {"thread": {"id": tid}, "model": "gpt-6-luna"}}), flush=True)
    elif meth == "turn/start":
        turn += 1
        inp = ((msg.get("params") or {}).get("input") or [{}])[0].get("text", "")
        print(json.dumps({"id": rid, "result": {"turn": {"id": f"turn-{turn}"}}}), flush=True)
        if "SLEEP_FOREVER" in inp:
            time.sleep(20)
            continue
        ans = f"CX_PID={pid} TURN={turn}"
        print(json.dumps({"method": "item/agentMessage/delta", "params": {"delta": ans}}), flush=True)
        print(json.dumps({"method": "item/completed", "params": {"item": {"type": "agentMessage", "text": ans}}}), flush=True)
        print(json.dumps({"method": "thread/tokenUsage/updated", "params": {"tokenUsage": {"total": {"inputTokens": 100 * turn, "cachedInputTokens": 80 * turn, "outputTokens": 15 * turn, "totalTokens": 115 * turn}}}}), flush=True)
        print(json.dumps({"method": "turn/completed", "params": {"turn": {"id": f"turn-{turn}", "status": "completed"}}}), flush=True)
    elif meth == "turn/interrupt":
        if rid is not None:
            print(json.dumps({"id": rid, "result": {}}), flush=True)
"""


class TestV2440AllSixOptimizations(unittest.TestCase):
    def test_01_warm_agy_session_pool_reuses_lru_and_closes_cleanly(self):
        pool = WarmAntigravitySessionPool(max_sessions=2, idle_ttl_sec=120.0)
        try:
            def mk():
                return AntigravityStreamSession([sys.executable, "-u", "-c", _MOCK_AGY_WORKER], resolved_model="gemini-4-neon-medium")

            s1, r1 = pool.acquire("chat:A", ("acc1", "gemini-4-neon-medium"), mk)
            self.assertFalse(r1)
            out1 = s1.send_turn(TurnRequest(account_id="acc1", model="gemini-4-neon-medium", effort="medium", prompt="hi 1"))
            pool.release("chat:A", s1)

            # Second turn on chat:A reuses exact same PID!
            s2, r2 = pool.acquire("chat:A", ("acc1", "gemini-4-neon-medium"), mk)
            self.assertTrue(r2)
            self.assertIs(s1, s2)
            out2 = s2.send_turn(TurnRequest(account_id="acc1", model="gemini-4-neon-medium", effort="medium", prompt="hi 2"))
            pool.release("chat:A", s2)
            self.assertEqual(out1.text.split()[0], out2.text.split()[0])
            self.assertIn("TURN=2", out2.text)

            # Adding chat:B and chat:C evicts LRU chat:A cleanly (max_sessions=2)
            sb, _ = pool.acquire("chat:B", ("acc1", "gemini-4-neon-medium"), mk)
            pool.release("chat:B", sb)
            sc, _ = pool.acquire("chat:C", ("acc1", "gemini-4-neon-medium"), mk)
            pool.release("chat:C", sc)
            self.assertFalse(s1.is_usable(), "LRU evicted session must be closed to prevent RAM bloat!")
        finally:
            pool.close_all()

    def test_02_advisor_delta_snapshot_reuses_session_and_sends_only_changed_sections(self):
        with tempfile.TemporaryDirectory(prefix="po_v244_obs_") as td:
            base = Path(td)
            srv = StudioServer(base / "data", port=0, enabled=True, vault_dir=base / "vault")
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                proj = b.bootstrap()["projects"][0]["name"]
                ws_root = b.workspace.root(proj)
                ws_root.mkdir(parents=True, exist_ok=True)
                (ws_root / "alpha.py").write_text("x = 1\n" * 60, encoding="utf-8")

                # Add a dummy AGY CLI account so can_reuse_obs is True
                acc = b.vault.add_account(
                    label="AGY Stub",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                )
                captured_reqs: list[TurnRequest] = []

                def fake_exec(req: TurnRequest, consent, **kw):
                    captured_reqs.append(req)
                    return TurnResult(
                        text="Kısa danışman cevabı.",
                        usage={"input_tokens": 120, "output_tokens": 20, "total_tokens": 140},
                        session_id="obs-conv-42",
                        model=req.model,
                        provider_kind=ProviderKind.ANTIGRAVITY_CLI,
                    )

                b.registry.execute_turn = fake_exec

                # Turn 1: full snapshot sent
                r1 = b.ask_observer({
                    "project": proj,
                    "prompt": "Durum nedir?",
                    "account_id": acc.id,
                    "model": "gemini-4-neon-medium",
                    "effort": "medium",
                    "confirmed": True,
                })
                deadline = time.monotonic() + 5.0
                while len(captured_reqs) < 1 and time.monotonic() < deadline:
                    time.sleep(0.05)
                time.sleep(0.2)

                # Mutate ONLY chat history (add a new chat message) — previously this broke snap_sig and forced full reload!
                ch = b.memory.create_chat(proj, title="Yeni Konu")
                b.memory.add_message(ch["id"], project=proj, role="user", content="Sadece sohbet bölümü değişti!")

                # Turn 2: MUST STILL REUSE obs-conv-42 AND send ONLY the changed section (delta)!
                b.ask_observer({
                    "project": proj,
                    "thread_id": r1["thread_id"],
                    "prompt": "Şimdi ne değişti?",
                    "account_id": acc.id,
                    "model": "gemini-4-neon-medium",
                    "effort": "medium",
                    "confirmed": True,
                })
                deadline = time.monotonic() + 5.0
                while len(captured_reqs) < 2 and time.monotonic() < deadline:
                    time.sleep(0.05)
                time.sleep(0.2)

                self.assertEqual(len(captured_reqs), 2)
                self.assertEqual(captured_reqs[1].session_id, "obs-conv-42")
                self.assertIn("YALNIZ DEĞİŞEN BÖLÜMLER", captured_reqs[1].prompt)
                self.assertIn("Proje Sohbet Geçmişi", captured_reqs[1].prompt)
                # Unchanged Workspace Files section must NOT be resent in delta!
                self.assertNotIn("Proje Çalışma Alanı Dosyaları", captured_reqs[1].prompt)
                self.assertLess(len(captured_reqs[1].prompt), len(captured_reqs[0].prompt))
                self.assertGreater(int(captured_reqs[1].metadata.get("delta_saved_bytes") or 0), 0)
            finally:
                srv.stop()

    def test_03_ws_outline_tool_and_lean_catalog_budget(self):
        with tempfile.TemporaryDirectory(prefix="po_v244_out_") as td:
            base = Path(td)
            ws = Workspace(base / "ws", lambda _p: True)
            root = ws.root("Demo")
            root.mkdir(parents=True, exist_ok=True)
            (root / "engine.py").write_text(
                "class Engine:\n    def start(self):\n        pass\n    def stop(self):\n        pass\n\ndef helper(x):\n    return x + 1\n",
                encoding="utf-8",
            )
            (root / "ui.js").write_text(
                "function renderApp() {\n  return 1;\n}\nclass Panel {}\n",
                encoding="utf-8",
            )
            pc_fs = PCFilesystemGuard(base / "afs")
            brain = SecondBrain(base / "brain")
            try:
                tools = AgentToolRegistry(pc_fs, brain, workspace=ws)
                ok, res, summ = tools.execute("ws_outline", {"path": ""}, project="Demo", run_id="r1", model="mock", account_label="Mock")
                self.assertTrue(ok)
                self.assertEqual(len(res["files"]), 2)
                by_p = {f["path"]: f["symbols"] for f in res["files"]}
                self.assertTrue(any("class Engine" in s and "start(L2)" in s for s in by_p["engine.py"]))
                self.assertTrue(any("def helper()" in s for s in by_p["engine.py"]))
                self.assertTrue(any("function renderApp()" in s for s in by_p["ui.js"]))
                # Lean catalog must stay under 3,600 bytes!
                cat = tools.catalog_prompt(project="Demo", language="tr", use_brain=True, allow_web=False, allow_cmd=False, full_access=False)
                self.assertIn("ws_outline", cat)
                self.assertLess(len(cat.encode("utf-8")), 3_600)
            finally:
                pc_fs.close()
                brain.close()

    def test_04_cmd_run_smart_test_output_compactor_preserves_failures(self):
        passing = "\n".join(f"test_case_{i:03d} (tests.test_suite.Suite.test_case_{i:03d}) ... ok" for i in range(60))
        failing = (
            "\n======================================================================\n"
            "FAIL: test_critical_auth (tests.test_suite.Suite.test_critical_auth)\n"
            "----------------------------------------------------------------------\n"
            "Traceback (most recent call last):\n"
            '  File "test_suite.py", line 99, in test_critical_auth\n'
            "AssertionError: 401 != 200\n"
            "----------------------------------------------------------------------\n"
            "Ran 61 tests in 1.234s\n\nFAILED (failures=1)\n"
        )
        raw_out = passing + failing
        comp, count = _compact_test_runner_stream(raw_out)
        self.assertEqual(count, 60)
        self.assertLess(len(comp), len(raw_out) // 2)
        self.assertIn("AssertionError: 401 != 200", comp)
        self.assertIn("FAIL: test_critical_auth", comp)

        # Also verify via _serialize_tool_result_for_llm for cmd_run
        ser = _serialize_tool_result_for_llm(
            "cmd_run",
            {"ok": False, "command": "python -m unittest tests/test_suite.py -v", "returncode": 1, "stdout": raw_out, "stderr": ""},
            10_000,
        )
        parsed = json.loads(ser)
        self.assertTrue(parsed.get("test_output_compacted"))
        self.assertIn("AssertionError: 401 != 200", parsed["stdout"])

    def test_05_codex_app_server_persistent_session_reuses_pid_and_cancels(self):
        acc = AccountProfile(
            id="codex-1",
            kind=ProviderKind.CODEX_CLI,
            label="Codex Stub",
            billing_mode=BillingMode.SUBSCRIPTION_CLI,
        )

        class _TestCodexSession(CodexAppServerSession):
            def _ensure_started(self, *, allow_native_tools: bool = False, developer_instructions: str = "", cancel_event=None):
                if self._started:
                    return
                # Launch our mock JSON-RPC Python worker instead of real codex.exe
                orig_exe = self._exe
                self._exe = sys.executable
                # Patch argv build by starting Popen directly
                import os as _os, subprocess as _sp
                from polyoffice.providers.process_guard import ProcessTreeGuard, silent_windows_popen_kwargs
                kw = {"stdin": _sp.PIPE, "stdout": _sp.PIPE, "stderr": _sp.PIPE, "cwd": tempfile.gettempdir(), "bufsize": 0}
                if _os.name == "nt":
                    kw.update(silent_windows_popen_kwargs())
                self._guard = ProcessTreeGuard()
                self._proc = _sp.Popen([sys.executable, "-u", "-c", _MOCK_CODEX_RPC_WORKER], **kw)
                self._job_protected = bool(self._guard.active_job_object and self._guard.assign(self._proc))
                self._started = True
                self._last_activity = time.monotonic()

                def _ro():
                    try:
                        while True:
                            ln = self._proc.stdout.readline()
                            if not ln: break
                            self._last_activity = time.monotonic()
                            self._lines.put(ln)
                    finally:
                        self._lines.put(None)

                self._t_out = threading.Thread(target=_ro, daemon=True)
                self._t_out.start()
                self._rpc_call("initialize", {"clientInfo": {"name": "test"}}, timeout=5.0)
                self._send_rpc({"method": "initialized", "params": {}})
                th = self._rpc_call("thread/start", {"cwd": tempfile.gettempdir()}, timeout=5.0)
                self.thread_id = th["thread"]["id"]
                self.reported_model = th.get("model", "")
                self._exe = orig_exe

        adapter = CodexCliAdapter(session_factory=lambda exe, prof, mod, wd: _TestCodexSession(exe, profile=prof, model=mod, workdir=wd))
        adapter._command = lambda _p: [sys.executable]
        with adapter.persistent_session(acc, model="gpt-6-luna", effort="low") as sess:
            r1 = adapter.run_turn(acc, TurnRequest(account_id="codex-1", model="gpt-6-luna", effort="low", prompt="Turn 1"))
            r2 = adapter.run_turn(acc, TurnRequest(account_id="codex-1", model="gpt-6-luna", effort="low", prompt="Turn 2"))
            self.assertIn("TURN=1", r1.text)
            self.assertIn("TURN=2", r2.text)
            self.assertEqual(r1.text.split()[0], r2.text.split()[0])
            self.assertEqual(r1.diagnostics.get("engine"), "codex_app_server_stream")
            self.assertEqual(r2.diagnostics.get("turn_index"), 2)
            self.assertEqual(r2.usage.get("cached_tokens"), 160)

            cev = threading.Event()
            threading.Timer(0.15, cev.set).start()
            with self.assertRaises(ProviderCancelledError):
                adapter.run_turn(acc, TurnRequest(account_id="codex-1", model="gpt-6-luna", effort="low", prompt="SLEEP_FOREVER"), cancel_event=cev)
        self.assertFalse(sess.is_usable())

    def test_06_team_saver_mode_skips_redundant_final_on_clean_round0_qa_approve(self):
        with tempfile.TemporaryDirectory(prefix="po_v244_team_") as td:
            base = Path(td)
            calls: list[str] = []

            class _StubReg:
                budget = None

                def resolve_account(self, aid):
                    return (
                        AccountProfile(id=aid, kind=ProviderKind.MOCK, label="Mock", billing_mode=BillingMode.MOCK),
                        None,
                    )

                def execute_turn(self, req: TurnRequest, consent, *, job_id="", step_id="", on_event=None, cancel_event=None):
                    calls.append(step_id)
                    if step_id == "qa":
                        txt = '```json\n{"decision":"approve","summary":"Her şey temiz.","findings":[]}\n```'
                    else:
                        txt = f"Uzman çıktısı ({step_id})"
                    return TurnResult(
                        text=txt,
                        usage={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                        session_id="",
                        model=req.model,
                        provider_kind=ProviderKind.MOCK,
                    )

            orch = MultiAgentOrchestrator(base / "mm.sqlite", _StubReg())
            try:
                team = [
                    AgentBinding(id="mgr", name="Yönetici", role="Manager", department="Core", account_id="m1", model="mock-mgr", effort="medium"),
                    AgentBinding(id="w1", name="Uzman1", role="Developer", department="Dev", account_id="m1", model="mock-w1", effort="medium"),
                    AgentBinding(id="w2", name="Uzman2", role="Researcher", department="Res", account_id="m1", model="mock-w2", effort="medium"),
                    AgentBinding(id="qa", name="QA", role="QA", department="QA", account_id="m1", model="mock-qa", effort="medium"),
                ]
                prebuilt = [
                    {"id": "t1", "agent": "w1", "task": "Görev 1", "depends_on": []},
                    {"id": "t2", "agent": "w2", "task": "Görev 2", "depends_on": []},
                    {"id": "qa", "agent": "qa", "task": "Doğrula", "depends_on": ["t1", "t2"]},
                ]
                consent = ExecutionConsent(
                    allowed_accounts=frozenset({"m1"}),
                    allow_paid_api=False,
                    allow_native_cli_tools=False,
                    max_calls=10,
                    expires_at=time.time() + 300,
                    confirmed_by_user=True,
                )
                # In saver mode, clean Round-0 QA approve MUST skip redundant `final` call!
                jid = orch.create_job("Demo", "İki görev yap", team, prebuilt_tasks=prebuilt, tool_config={"token_mode": "saver"})
                st = orch.run(jid, consent)
                self.assertEqual(st, "completed")
                self.assertNotIn("final", calls)
                nodes_by_id = {n["node_id"]: n for n in orch.nodes(jid)}
                self.assertEqual(nodes_by_id["final"]["state"], "skipped")
            finally:
                orch.close()

    def test_07_naber_exact_small_talk_brain_rule_and_agent_fast_path(self):
        """Explicit tag-matched 2nd Brain rule ('naber') reaches Chat & Agent while skipping heavy tool catalog."""
        with tempfile.TemporaryDirectory(prefix="po_v244_naber_") as td:
            base = Path(td)
            srv = StudioServer(base / "data", port=0, enabled=False, vault_dir=base / "vault")
            srv.start(background_discovery=False)
            try:
                b = srv.backend
                proj = b.bootstrap()["projects"][0]["name"]
                b.brain.create_note(
                    title="Naber 5 Saatlik Sayaç Kuralı",
                    content="Kullanıcı sadece naber yazınca 5 saatlik sayaç başlasın ister; en kısa şekilde 'İyidir, sayaç başladı!' yaz.",
                    scope="global",
                    para="areas",
                    tags=["naber", "quota-timer"],
                )
                b.brain.create_note(
                    title="Alakasız Proje Notu",
                    content="UNRELATED_BIG_BRAIN_NOTE " * 20,
                    scope="global",
                    para="projects",
                    tags=["architecture"],
                )
                chat = b.memory.create_chat(proj, title="Naber Test")
                seen: list[TurnRequest] = []

                def cap_exec(req: TurnRequest, consent, **kw):
                    seen.append(req)
                    return TurnResult(
                        text="İyidir, 5 saatlik sayaç başladı!",
                        usage={"input_tokens": 20, "output_tokens": 8, "total_tokens": 28},
                        session_id="",
                        model=req.model,
                        provider_kind=ProviderKind.MOCK,
                    )

                b.registry.execute_turn = cap_exec
                b.run_agent_message(
                    chat["id"],
                    {"project": proj, "content": "naber", "account_id": "mock-local", "model": "mock-coder", "effort": "high"},
                )
                deadline = time.monotonic() + 5.0
                while len(seen) < 1 and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual(len(seen), 1)
                self.assertIn("sayaç", seen[0].instruction.lower())
                self.assertNotIn("<<<TOOL_CALL>>>", seen[0].instruction)
                self.assertNotIn("UNRELATED_BIG_BRAIN_NOTE", seen[0].instruction + seen[0].prompt)
                self.assertEqual(seen[0].effort, "low")
                self.assertLessEqual(seen[0].max_output_tokens, 192)
            finally:
                srv.stop()


if __name__ == "__main__":
    unittest.main()
