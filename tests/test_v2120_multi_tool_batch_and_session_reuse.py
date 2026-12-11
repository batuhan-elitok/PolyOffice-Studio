"""v2.12.0-dev.1 tests: multi-tool batching, parallel read-only execution, stateful CLI
conversation reuse with cumulative-usage delta accounting, failover session clearing,
non-contradictory CLI guard prefixes, and 400-line read windows.
"""
from __future__ import annotations

from pathlib import Path
import tempfile
import threading
import time
import unittest

from polyoffice.agent_runtime import (
    AgentToolRegistry,
    MAX_TOOLS_PER_TURN,
    UniversalAgentRunner,
    parse_tool_call,
    parse_tool_calls,
)
from polyoffice.budget_guard import AccountProfile, BillingMode, BudgetGuard, ExecutionConsent
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.antigravity_cli import AntigravityCliAdapter
from polyoffice.providers.base import (
    ProviderError,
    ProviderKind,
    ProviderQuotaError,
    TurnRequest,
    TurnResult,
)
from polyoffice.providers.codex_cli import CodexCliAdapter
from polyoffice.providers.gemini_cli import GeminiCliAdapter
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.second_brain import SecondBrain
from polyoffice.workspace import Workspace


class _FakeRegistry:
    """Deterministic registry stub recording every TurnRequest passed by UniversalAgentRunner."""

    def __init__(self, handler):
        self.handler = handler
        self.requests: list[tuple[TurnRequest, dict]] = []

    def execute_turn(
        self,
        request: TurnRequest,
        consent: ExecutionConsent,
        *,
        job_id: str = "direct",
        step_id: str = "single",
        estimated_usd: float = 0.0,
        on_event=None,
        cancel_event=None,
        auto_failover=None,
    ) -> TurnResult:
        self.requests.append((request, {"job_id": job_id, "step_id": step_id, "auto_failover": auto_failover}))
        return self.handler(len(self.requests), request)


class TestV2120MultiToolAndSessionReuse(unittest.TestCase):
    def _make_env(self):
        td = tempfile.TemporaryDirectory()
        root = Path(td.name)
        ws = Workspace(root / "workspaces", project_exists=lambda p: p == "demo")
        ws.root("demo").mkdir(parents=True, exist_ok=True)
        pc_fs = PCFilesystemGuard(root / "fs_state", extra_forbidden=(root / "vault",), workspace_base=root / "workspaces")
        brain = SecondBrain(root / "brain")
        tools = AgentToolRegistry(pc_fs, brain, workspace=ws)
        return td, root, ws, pc_fs, brain, tools

    def test_parse_tool_calls_multi_block_cap_and_compat(self):
        blocks = "\n".join(
            f'<<<TOOL_CALL>>>\n{{"tool":"ws_read","args":{{"path":"f{i}.py","start_line":1}}}}\n<<<END_TOOL_CALL>>>'
            for i in range(1, 9)
        )
        calls = parse_tool_calls(blocks)
        self.assertEqual(len(calls), MAX_TOOLS_PER_TURN)
        self.assertEqual([c["args"]["path"] for c in calls], [f"f{i}.py" for i in range(1, MAX_TOOLS_PER_TURN + 1)])

        # Backward-compatible parse_tool_call still returns the first call
        first = parse_tool_call(blocks)
        self.assertEqual(first, {"tool": "ws_read", "args": {"path": "f1.py", "start_line": 1}})

        # Fallback JSON array inside markdown fence
        fenced_array = '```json\n[{"tool":"ws_list","args":{}},{"tool":"ws_read","args":{"path":"a.py"}}]\n```'
        arr_calls = parse_tool_calls(fenced_array)
        self.assertEqual([c["tool"] for c in arr_calls], ["ws_list", "ws_read"])

    def test_parallel_readonly_batch_executes_four_tools_in_one_turn(self):
        td, root, ws, pc_fs, brain, tools = self._make_env()
        try:
            ext = root / "sample_repo"
            ext.mkdir()
            for name, body in (
                ("alpha.py", "def alpha():\n    return 1\n"),
                ("beta.py", "def beta():\n    return 2\n"),
                ("gamma.py", "def gamma():\n    return 3\n"),
            ):
                (ext / name).write_text(body, encoding="utf-8")
            pc_fs.add_root(str(ext), label="SampleRepo", read_only=True)

            # Verify true concurrency: hold a barrier inside execute for read-only fs_read calls
            orig_execute = tools.execute
            in_flight = 0
            max_in_flight = 0
            lk = threading.Lock()

            def wrapped_execute(tool, args, **kw):
                nonlocal in_flight, max_in_flight
                with lk:
                    in_flight += 1
                    max_in_flight = max(max_in_flight, in_flight)
                time.sleep(0.04)
                try:
                    return orig_execute(tool, args, **kw)
                finally:
                    with lk:
                        in_flight -= 1

            tools.execute = wrapped_execute

            def fake_turn(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    text = (
                        f'<<<TOOL_CALL>>>\n{{"tool":"fs_list","args":{{"path":{str(ext)!r}}}}}\n<<<END_TOOL_CALL>>>\n'
                        f'<<<TOOL_CALL>>>\n{{"tool":"fs_read","args":{{"path":{str(ext / "alpha.py")!r}}}}}\n<<<END_TOOL_CALL>>>\n'
                        f'<<<TOOL_CALL>>>\n{{"tool":"fs_read","args":{{"path":{str(ext / "beta.py")!r}}}}}\n<<<END_TOOL_CALL>>>\n'
                        f'<<<TOOL_CALL>>>\n{{"tool":"fs_read","args":{{"path":{str(ext / "gamma.py")!r}}}}}\n<<<END_TOOL_CALL>>>'
                    )
                    # Replace single-quoted repr paths with valid JSON via json.dumps
                    import json as _json
                    text = "\n".join([
                        "<<<TOOL_CALL>>>\n" + _json.dumps({"tool": "fs_list", "args": {"path": str(ext)}}) + "\n<<<END_TOOL_CALL>>>",
                        "<<<TOOL_CALL>>>\n" + _json.dumps({"tool": "fs_read", "args": {"path": str(ext / "alpha.py")}}) + "\n<<<END_TOOL_CALL>>>",
                        "<<<TOOL_CALL>>>\n" + _json.dumps({"tool": "fs_read", "args": {"path": str(ext / "beta.py")}}) + "\n<<<END_TOOL_CALL>>>",
                        "<<<TOOL_CALL>>>\n" + _json.dumps({"tool": "fs_read", "args": {"path": str(ext / "gamma.py")}}) + "\n<<<END_TOOL_CALL>>>",
                    ])
                    return TurnResult(text=text, session_id="m1", model="mock-fast", provider_kind=ProviderKind.MOCK, usage={"input_tokens": 500, "output_tokens": 120, "total_tokens": 620})
                self.assertIn("def alpha()", req.prompt)
                self.assertIn("def beta()", req.prompt)
                self.assertIn("def gamma()", req.prompt)
                return TurnResult(text="Verified all 3 files cleanly.", session_id="m1", model="mock-fast", provider_kind=ProviderKind.MOCK, usage={"input_tokens": 900, "output_tokens": 80, "total_tokens": 980})

            reg = _FakeRegistry(fake_turn)
            runner = UniversalAgentRunner(reg, tools)
            acc = AccountProfile(id="mock-1", label="Mock", kind=ProviderKind.MOCK, billing_mode=BillingMode.MOCK, default_model="mock-fast")
            consent = ExecutionConsent(allowed_accounts=frozenset({"mock-1"}), confirmed_by_user=True)
            events: list[dict] = []

            res = runner.run(
                account=acc,
                model="mock-fast",
                effort="medium",
                project="demo",
                user_prompt="Inspect alpha, beta, gamma",
                consent=consent,
                on_event=events.append,
                language="en",
                use_brain=False,
            )

            self.assertEqual(len(reg.requests), 2)
            self.assertEqual(res.stopped_reason, "completed")
            self.assertEqual(res.text, "Verified all 3 files cleanly.")
            self.assertEqual(len(res.steps), 4)
            self.assertEqual([s["step"] for s in res.steps], [1, 2, 3, 4])
            self.assertTrue(all(s["turn"] == 1 for s in res.steps))
            self.assertTrue(all(s["ok"] for s in res.steps))
            self.assertGreaterEqual(max_in_flight, 2, "Read-only batch should run concurrently")
            tool_starts = [e for e in events if e.get("kind") == "tool_start"]
            tool_dones = [e for e in events if e.get("kind") == "tool_done"]
            self.assertEqual([e["step"] for e in tool_starts], [1, 2, 3, 4])
            self.assertEqual([e["step"] for e in tool_dones], [1, 2, 3, 4])
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    def test_mutating_batch_runs_strictly_sequentially(self):
        td, root, ws, pc_fs, brain, tools = self._make_env()
        try:
            def fake_turn(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    return TurnResult(
                        text=(
                            '<<<TOOL_CALL>>>\n{"tool":"ws_write","args":{"path":"app.py","content":"VAL = 1\\n"}}\n<<<END_TOOL_CALL>>>\n'
                            '<<<TOOL_CALL>>>\n{"tool":"ws_edit","args":{"path":"app.py","target":"VAL = 1","replacement":"VAL = 42"}}\n<<<END_TOOL_CALL>>>'
                        ),
                        session_id="m2",
                        model="mock-fast",
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 300, "output_tokens": 90, "total_tokens": 390},
                    )
                return TurnResult(text="Created and patched app.py.", session_id="m2", model="mock-fast", provider_kind=ProviderKind.MOCK, usage={"input_tokens": 400, "output_tokens": 40, "total_tokens": 440})

            reg = _FakeRegistry(fake_turn)
            runner = UniversalAgentRunner(reg, tools)
            acc = AccountProfile(id="mock-1", label="Mock", kind=ProviderKind.MOCK, billing_mode=BillingMode.MOCK, default_model="mock-fast")
            consent = ExecutionConsent(allowed_accounts=frozenset({"mock-1"}), confirmed_by_user=True)

            res = runner.run(
                account=acc,
                model="mock-fast",
                effort="medium",
                project="demo",
                user_prompt="Write and patch app.py",
                consent=consent,
                language="en",
                use_brain=False,
            )

            self.assertEqual(len(reg.requests), 2)
            self.assertEqual([s["tool"] for s in res.steps], ["ws_write", "ws_edit"])
            self.assertTrue(all(s["ok"] for s in res.steps))
            self.assertEqual(len(res.backups), 2)
            content, _ = ws.read("demo", "app.py")
            self.assertEqual(content, "VAL = 42\n")
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    def test_antigravity_session_reuse_and_cumulative_usage_delta(self):
        td, root, ws, pc_fs, brain, tools = self._make_env()
        try:
            ws.path("demo", "hello.py").write_text("print('hello v2.12')\n", encoding="utf-8")

            def fake_turn(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    self.assertIsNone(req.session_id)
                    self.assertIn("AVAILABLE TOOLS", req.instruction)
                    self.assertIn("BASE_CONTEXT_MARKER_991", req.prompt)
                    return TurnResult(
                        text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"hello.py"}}\n<<<END_TOOL_CALL>>>',
                        session_id="conv-agy-77",
                        model="gemini-4-neon-medium",
                        provider_kind=ProviderKind.ANTIGRAVITY_CLI,
                        usage={"input_tokens": 15000, "output_tokens": 300, "cached_tokens": 0, "reasoning_tokens": 50, "total_tokens": 15300},
                    )
                if call_no == 2:
                    # Must reuse session_id and send compact delta instead of re-sending full catalog & base context!
                    self.assertEqual(req.session_id, "conv-agy-77")
                    self.assertNotIn("AVAILABLE TOOLS", req.instruction)
                    self.assertNotIn("BASE_CONTEXT_MARKER_991", req.prompt)
                    self.assertIn("hello v2.12", req.prompt)
                    # Antigravity reports CUMULATIVE session totals across turns!
                    return TurnResult(
                        text="Confirmed hello.py prints `hello v2.12`.",
                        session_id="conv-agy-77",
                        model="gemini-4-neon-medium",
                        provider_kind=ProviderKind.ANTIGRAVITY_CLI,
                        usage={"input_tokens": 31200, "output_tokens": 750, "cached_tokens": 12000, "reasoning_tokens": 140, "total_tokens": 31950},
                    )
                raise AssertionError("Unexpected 3rd turn")

            reg = _FakeRegistry(fake_turn)
            runner = UniversalAgentRunner(reg, tools)
            acc = AccountProfile(id="agy-1", label="Antigravity", kind=ProviderKind.ANTIGRAVITY_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-4-neon-medium")
            consent = ExecutionConsent(allowed_accounts=frozenset({"agy-1"}), confirmed_by_user=True)

            res = runner.run(
                account=acc,
                model="gemini-4-neon-medium",
                effort="medium",
                project="demo",
                user_prompt="Check hello.py",
                base_context="BASE_CONTEXT_MARKER_991",
                consent=consent,
                language="en",
                use_brain=False,
            )

            self.assertEqual(len(reg.requests), 2)
            # Cumulative usage MUST NOT be double-counted (31200, not 15000 + 31200 = 46200!)
            self.assertEqual(res.usage["input_tokens"], 31200)
            self.assertEqual(res.usage["output_tokens"], 750)
            self.assertEqual(res.usage["total_tokens"], 31950)
            self.assertEqual(res.usage["cached_tokens"], 12000)
            self.assertEqual(res.usage["reasoning_tokens"], 140)
            # Resumed turn disables mid-session auto_failover so quota failover triggers full-context fallback
            self.assertIs(reg.requests[1][1]["auto_failover"], False)
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    def test_resumed_session_error_falls_back_to_stateless_full_context(self):
        td, root, ws, pc_fs, brain, tools = self._make_env()
        try:
            ws.path("demo", "notes.txt").write_text("SECRET_CHECK_OK\n", encoding="utf-8")

            def fake_turn(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    return TurnResult(
                        text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"notes.txt"}}\n<<<END_TOOL_CALL>>>',
                        session_id="conv-stale-1",
                        model="gemini-4-neon-medium",
                        provider_kind=ProviderKind.ANTIGRAVITY_CLI,
                        usage={"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100},
                    )
                if call_no == 2:
                    self.assertEqual(req.session_id, "conv-stale-1")
                    raise ProviderError("Conversation expired on server")
                if call_no == 3:
                    # Stateless fallback MUST clear session_id and restore full instruction + scratchpad!
                    self.assertIsNone(req.session_id)
                    self.assertIn("AVAILABLE TOOLS", req.instruction)
                    self.assertIn("SECRET_CHECK_OK", req.prompt)
                    return TurnResult(
                        text="Recovered cleanly via stateless fallback.",
                        session_id="conv-fresh-2",
                        model="gemini-4-neon-medium",
                        provider_kind=ProviderKind.ANTIGRAVITY_CLI,
                        usage={"input_tokens": 1400, "output_tokens": 120, "total_tokens": 1520},
                    )
                raise AssertionError(f"Unexpected call {call_no}")

            reg = _FakeRegistry(fake_turn)
            runner = UniversalAgentRunner(reg, tools)
            acc = AccountProfile(id="agy-1", label="Antigravity", kind=ProviderKind.ANTIGRAVITY_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-4-neon-medium")
            consent = ExecutionConsent(allowed_accounts=frozenset({"agy-1"}), confirmed_by_user=True)

            res = runner.run(
                account=acc,
                model="gemini-4-neon-medium",
                effort="medium",
                project="demo",
                user_prompt="Read notes.txt",
                consent=consent,
                language="en",
                use_brain=False,
            )

            self.assertEqual(len(reg.requests), 3)
            self.assertEqual(res.text, "Recovered cleanly via stateless fallback.")
            self.assertEqual(res.usage["input_tokens"], 2400)
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    def test_failover_clears_foreign_session_id(self):
        td = tempfile.TemporaryDirectory()
        try:
            root = Path(td.name)
            acc1 = AccountProfile(id="a1", label="Gem1", kind=ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-2.5-pro")
            acc2 = AccountProfile(id="a2", label="Gem2", kind=ProviderKind.GEMINI_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gemini-2.5-pro")

            class _MemVault:
                def list_accounts(self):
                    return [acc1, acc2]

                def get_account(self, aid):
                    return acc1 if aid == "a1" else acc2

                def get_secret(self, aid):
                    return None

            budget = BudgetGuard(root / "budget.sqlite")
            seen_sessions: list[tuple[str, str | None]] = []

            class _FailoverCliAdapter:
                kind = ProviderKind.GEMINI_CLI

                def run_turn(self, profile, request, *, secret=None, on_event=None, cancel_event=None):
                    seen_sessions.append((profile.id, request.session_id))
                    if profile.id == "a1":
                        raise ProviderQuotaError("quota full")
                    return TurnResult(text="Backup succeeded", session_id="s-bak", model=request.model, provider_kind=ProviderKind.GEMINI_CLI, usage={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15})

            reg = ProviderRegistry(vault=_MemVault(), budget=budget, adapters={ProviderKind.GEMINI_CLI: _FailoverCliAdapter()}, auto_failover_fn=lambda: True)
            consent = ExecutionConsent(allowed_accounts=frozenset({"a1"}), confirmed_by_user=True, expires_at=time.time() + 300)

            res = reg.execute_turn(
                TurnRequest(account_id="a1", model="gemini-2.5-pro", effort="low", instruction="hi", prompt="go", session_id="foreign-conv-99"),
                consent,
            )
            self.assertEqual(res.text, "Backup succeeded")
            self.assertEqual(seen_sessions, [("a1", "foreign-conv-99"), ("a2", None)])
        finally:
            budget.close()
            td.cleanup()

    def test_cli_guard_prefixes_allow_tool_protocol_and_400_line_reads(self):
        import inspect

        for cls in (AntigravityCliAdapter, CodexCliAdapter, GeminiCliAdapter):
            src = inspect.getsource(cls.run_turn)
            self.assertIn("<<<TOOL_CALL>>>", src, f"{cls.__name__} guard_prefix must explicitly allow <<<TOOL_CALL>>>")

        td, root, ws, pc_fs, brain, tools = self._make_env()
        try:
            big = "\n".join(f"line_{i}" for i in range(1, 501))
            ws.path("demo", "big.txt").write_text(big, encoding="utf-8")
            ok, out, _ = tools.execute(
                "ws_read",
                {"path": "big.txt", "start_line": 1, "end_line": 400},
                project="demo",
                run_id="r1",
                model="m",
                account_label="a",
            )
            self.assertTrue(ok)
            self.assertEqual(out["end_line"], 400)

            ext_dir = root / "ext"
            ext_dir.mkdir()
            (ext_dir / "big_ext.txt").write_text(big, encoding="utf-8")
            pc_fs.add_root(str(ext_dir), label="Ext", read_only=True)
            res = pc_fs.read_file(str(ext_dir / "big_ext.txt"), start_line=1, end_line=400)
            self.assertEqual(res["end_line"], 400)

            cat_tr = tools.catalog_prompt(project="demo", language="tr", full_access=True)
            cat_en = tools.catalog_prompt(project="demo", language="en", full_access=True)
            self.assertIn("6", cat_tr)
            self.assertIn("shell=True", cat_tr)
            self.assertIn("6", cat_en)
            self.assertIn("shell=True", cat_en)
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    def test_codex_persist_session_flag_and_compact_llm_observations(self):
        from polyoffice.agent_runtime import _compact_tool_result_for_llm

        codex = CodexCliAdapter()
        stateless = codex.build_argv(["codex"], TurnRequest("cx", "gpt-6.2-sol", "medium", "sys", "hi"), "C:\\tmp")
        self.assertIn("--ephemeral", stateless)
        persisted = codex.build_argv(
            ["codex"],
            TurnRequest("cx", "gpt-6.2-sol", "medium", "sys", "hi", metadata={"persist_session": True}),
            "C:\\tmp",
        )
        self.assertNotIn("--ephemeral", persisted)

        # Compact fs_list strips redundant 90-char absolute paths while keeping names & sizes
        raw_list = {
            "path": r"C:\Users\dev\Long\Repo\Dir",
            "root": "Repo",
            "truncated": False,
            "entries": [
                {"name": "src", "path": r"C:\Users\dev\Long\Repo\Dir\src", "is_dir": True, "bytes": 0},
                {"name": "app.py", "path": r"C:\Users\dev\Long\Repo\Dir\app.py", "is_dir": False, "bytes": 420},
            ],
        }
        comp_list = _compact_tool_result_for_llm("fs_list", raw_list)
        self.assertEqual(comp_list["entries"], ["src/", "app.py (420B)"])
        self.assertEqual(comp_list["path"], raw_list["path"])

        raw_search = {
            "path": r"C:\Users\dev\Long\Repo",
            "query": "TODO",
            "hits": [{"path": r"C:\Users\dev\Long\Repo\pkg\a.py", "line": 12, "match": "# TODO fix"}],
        }
        comp_search = _compact_tool_result_for_llm("fs_search", raw_search)
        self.assertEqual(comp_search["hits"], [{"file": "pkg/a.py", "line": 12, "match": "# TODO fix"}])

        # Verify CODEX_CLI reuses session + computes cumulative usage delta cleanly
        td, root, ws, pc_fs, brain, tools = self._make_env()
        try:
            ws.path("demo", "mod.py").write_text("X = 7\n", encoding="utf-8")

            def fake_cx(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    self.assertTrue(req.metadata.get("persist_session"))
                    self.assertIsNone(req.session_id)
                    return TurnResult(
                        text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"mod.py"}}\n<<<END_TOOL_CALL>>>',
                        session_id="11111111-2222-3333-4444-555555555555",
                        model="gpt-6.2-sol",
                        provider_kind=ProviderKind.CODEX_CLI,
                        usage={"input_tokens": 12000, "output_tokens": 120, "cached_tokens": 0, "total_tokens": 12120},
                    )
                self.assertEqual(req.session_id, "11111111-2222-3333-4444-555555555555")
                return TurnResult(
                    text="Verified X = 7.",
                    session_id="11111111-2222-3333-4444-555555555555",
                    model="gpt-6.2-sol",
                    provider_kind=ProviderKind.CODEX_CLI,
                    usage={"input_tokens": 24500, "output_tokens": 200, "cached_tokens": 11800, "total_tokens": 24700},
                )

            reg = _FakeRegistry(fake_cx)
            runner = UniversalAgentRunner(reg, tools)
            acc = AccountProfile(id="cx-1", label="Codex", kind=ProviderKind.CODEX_CLI, billing_mode=BillingMode.SUBSCRIPTION_CLI, default_model="gpt-6.2-sol")
            consent = ExecutionConsent(allowed_accounts=frozenset({"cx-1"}), confirmed_by_user=True)
            res = runner.run(account=acc, model="gpt-6.2-sol", effort="medium", project="demo", user_prompt="Check mod.py", consent=consent, language="en", use_brain=False)
            self.assertEqual(res.usage["input_tokens"], 24500)
            self.assertEqual(res.usage["total_tokens"], 24700)
            self.assertEqual(res.usage["cached_tokens"], 11800)
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()


if __name__ == "__main__":
    unittest.main()
