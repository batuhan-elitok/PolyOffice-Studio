"""Regression tests for v2.21.0 live AI efficiency, prompt caching, 2nd Brain & Team accuracy."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from polyoffice.agent_runtime import AgentToolRegistry
from polyoffice.auto_planner import _roles_for_goal
from polyoffice.budget_guard import AccountProfile, BillingMode, ProviderKind
from polyoffice.orchestrator import AgentBinding, MultiAgentOrchestrator
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.base import ProviderUncertainError, TurnRequest, TurnResult, normalize_usage
from polyoffice.providers.process_guard import cli_sandbox_cwd
from polyoffice.second_brain import SecondBrain
from polyoffice.team import plan_roles
from polyoffice.web_server import StudioBackend


class _StatefulStubAdapter:
    """Simulates a stateful subscription CLI (like Antigravity) with cumulative usage & session IDs."""

    kind = ProviderKind.ANTIGRAVITY_CLI

    def __init__(self, *, fail_resumed_once: bool = False):
        self.requests: list[TurnRequest] = []
        self.fail_resumed_once = fail_resumed_once
        self._did_fail = False
        self._turn_counts: dict[str, int] = {}

    def run_turn(self, profile, request: TurnRequest, *, secret=None, on_event=None, cancel_event=None):
        self.requests.append(request)
        if request.session_id and self.fail_resumed_once and not self._did_fail:
            self._did_fail = True
            raise ProviderUncertainError("Simulated expired CLI conversation", reason="session_expired")
        sid = request.session_id or f"agy-conv-{len(self.requests)}"
        n = self._turn_counts.get(sid, 0) + 1
        self._turn_counts[sid] = n
        # Cumulative usage mirroring real `agy`: Turn 1 = 15,000 fresh / 0 cached; Turn 2+ = +2,400 fresh / +12,500 cached
        cum_in = 15_000 + (n - 1) * 2_400
        cum_out = n * 100
        cum_cached = (n - 1) * 12_500
        return TurnResult(
            text=f"Yanıt #{len(self.requests)} (sid={sid}, turn={n})",
            usage={
                "input_tokens": cum_in,
                "output_tokens": cum_out,
                "cached_tokens": cum_cached,
                "total_tokens": cum_in + cum_out,
            },
            session_id=sid,
            model=request.model,
            provider_kind=self.kind,
        )


def _wait_for_sse(q, wanted: set[str], match_fn, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            item = q.get(timeout=0.2)
        except Exception:
            continue
        if isinstance(item, dict) and item.get("type") in wanted and match_fn(item):
            return item
    raise TimeoutError(f"Timed out waiting for SSE {wanted}")


class LiveAiEfficiencyAndAccuracyTests(unittest.TestCase):
    def test_01_stable_cli_sandbox_cwd_and_non_subset_cached_usage(self):
        with cli_sandbox_cwd(ProviderKind.ANTIGRAVITY_CLI) as c1:
            with cli_sandbox_cwd(ProviderKind.ANTIGRAVITY_CLI) as c2:
                self.assertEqual(c1, c2)
                self.assertTrue(Path(c1).is_dir())
        with cli_sandbox_cwd(ProviderKind.ANTIGRAVITY_CLI, explicit_workdir="C:/custom/dir") as c3:
            self.assertEqual(c3, "C:/custom/dir")
        # Default normalize_usage still strips impossible cached > input for OpenAI/Codex
        self.assertNotIn("cached_tokens", normalize_usage({"input_tokens": 100, "cached_tokens": 120, "output_tokens": 5}))
        # Antigravity non-subset mode preserves cumulative cache_read_tokens > cumulative uncached input_tokens (Turn 3+)
        u_agy = normalize_usage({"input_tokens": 19500, "cached_tokens": 25000, "output_tokens": 60}, cached_is_subset=False)
        self.assertEqual(u_agy["cached_tokens"], 25000)
        self.assertEqual(u_agy["total_tokens"], 19560)

    def test_02_second_brain_filters_imperatives_scopes_project_name_and_strips_boilerplate(self):
        with tempfile.TemporaryDirectory() as td:
            brain = SecondBrain(Path(td) / "vault")
            try:
                # 1) Explicit project name ("DiagProj projesinde") -> scoped to project="DiagProj"
                c1 = brain.auto_capture_from_turn(
                    "Bundan sonra DiagProj projesinde her zaman FastAPI ve PostgreSQL kullanacağız, cevapları 3 kısa maddeyle ver.",
                    "",
                    project="DiagProj",
                    model="gemini-4-neon-medium",
                    chat_id="c1",
                )
                self.assertGreaterEqual(c1["captured"], 1)
                self.assertEqual(c1["notes"][0]["scope"], "project")
                self.assertEqual(c1["notes"][0]["project"], "DiagProj")

                # 2) One-off imperative Agent command must NOT pollute 2nd Brain knowledge
                c2 = brain.auto_capture_from_turn(
                    "Çalışma alanındaki calc.py ve test_calc.py dosyalarını oku, calc.py içindeki indirim hatasını düzelt ve python -m unittest test_calc.py ile doğrula.",
                    "",
                    project="DiagProj",
                    model="gemini-4-neon-medium",
                    chat_id="c2",
                )
                self.assertEqual(c2["captured"], 0)
                self.assertEqual(c2["updated"], 0)

                # 2b) Short Turkish suggestion request ("... önerisi ver.") must NOT pollute 2nd Brain either
                c2b = brain.auto_capture_from_turn(
                    "Bunun için 3 kısa klasör önerisi ver.",
                    "",
                    project="DiagProj",
                    model="gemini-4-neon-medium",
                    chat_id="c2",
                )
                self.assertEqual(c2b["captured"], 0)
                self.assertEqual(c2b["updated"], 0)

                # 3) Tight limit budget (900B) retrieves FastAPI + PostgreSQL cleanly without UI boilerplate
                blk, st = brain.retrieve_context(
                    "DiagProj'da hangi backend framework seçildi? Tek cümleyle söyle.",
                    project="DiagProj",
                    max_notes=2,
                    max_bytes=900,
                )
                self.assertIn("FastAPI", blk)
                self.assertIn("PostgreSQL", blk)
                self.assertNotIn("Otomatik 2. Beyin düğümü", blk)
                self.assertLessEqual(len(blk.encode("utf-8")), 900)
                self.assertGreaterEqual(st["notes_used"], 1)

                # 4) Does NOT leak to another project
                blk_other, _ = brain.retrieve_context(
                    "Hangi backend framework seçildi?",
                    project="OtherProj",
                    max_notes=3,
                    max_bytes=1200,
                )
                self.assertNotIn("FastAPI", blk_other)
            finally:
                brain.close()

    def test_03_team_role_selection_and_live_tool_instructions(self):
        # Coding prompt with .py files & Turkish verbs MUST choose Developer + QA (NOT Researcher!)
        goal = "calc.py dosyasına KDV ekleyen vat_price(price, rate=20.0) fonksiyonunu ekle ve test_calc.py içine birim testini ekleyip çalıştır."
        roles = plan_roles(goal)
        self.assertIn("Developer", roles)
        self.assertIn("QA", roles)
        specs = _roles_for_goal(goal)
        self.assertEqual(specs[0], "Developer")
        self.assertIn("QA", specs)
        # Pure research prompt remains Researcher (not Developer)
        self.assertEqual(plan_roles("Kaynak araştır ve güvenlik denetimi yap"), ("Manager", "Researcher", "Critic"))

        # Verify orchestrator gives live ws_edit instructions (no conflicting <<<FILE>>>) when tools are enabled
        with tempfile.TemporaryDirectory() as td:
            be = StudioBackend(Path(td), enabled=False, vault_dir=Path(td) / "vault")
            try:
                dev = AgentBinding("a1", "Dev", "Developer", "Mühendislik", "mock-local", "mock-coder", "low")
                qa = AgentBinding("a2", "QA", "QA", "Kalite", "mock-local", "mock-coder", "low")
                mgr = AgentBinding("m0", "Mgr", "Manager", "Yönetim", "mock-local", "mock-coder", "low")
                jid = be.orchestrator.create_job(
                    "P1",
                    goal,
                    [mgr, dev, qa],
                    prebuilt_tasks=[
                        {"id": "dev1", "agent": "a1", "task": "vat_price ekle", "depends_on": []},
                        {"id": "qa1", "agent": "a2", "task": "doğrula", "depends_on": ["dev1"]},
                    ],
                    tool_config={"enabled": True, "access_mode": "project", "allow_cmd": True},
                )
                job = be.orchestrator.get_job(jid)
                nodes = be.orchestrator.nodes(jid)
                dev_inst, _ = be.orchestrator._build_context(job, nodes[0], [mgr, dev, qa], nodes)
                qa_inst, _ = be.orchestrator._build_context(job, nodes[1], [mgr, dev, qa], nodes)
                self.assertIn("ws_write", dev_inst)
                self.assertIn("CANLI ÇALIŞMA ALANI", dev_inst)
                self.assertIn("ws_read", qa_inst)
                self.assertIn("reject", qa_inst)
            finally:
                be.close()

    def test_04_direct_chat_session_reuse_delta_usage_and_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            be = StudioBackend(base, enabled=True, vault_dir=base / "vault")
            try:
                stub = _StatefulStubAdapter()
                be.registry._adapters[ProviderKind.ANTIGRAVITY_CLI] = stub
                acc = be.vault.add_account(
                    label="Test Agy",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    default_model="gemini-4-neon-low",
                )
                be.office_actor.call(lambda o: o.create_project("P1"))
                chat = be.memory.create_chat("P1", title="Reuse Test", mode="chat")
                cid = chat["id"]
                q = be.sse.subscribe()

                # Turn 1: Cold session
                r1 = be.send_chat_message(
                    cid,
                    {
                        "project": "P1",
                        "content": "FastAPI mimarisi için temel katmanları kısaca açıkla.",
                        "account_id": acc.id,
                        "model": "gemini-4-neon-low",
                        "effort": "low",
                        "token_mode": "default",
                        "confirmed": True,
                    },
                )
                ev1 = _wait_for_sse(q, {"chat_done", "chat_error"}, lambda d: d.get("ask_id") == r1["ask_id"])
                self.assertEqual(ev1["type"], "chat_done")
                m1 = ev1["message"]
                self.assertEqual(m1["usage"]["input_tokens"], 15_000)
                self.assertEqual(m1["usage"]["cached_tokens"], 0)
                self.assertGreaterEqual(m1["meta"]["duration_ms"], 1)
                self.assertFalse(m1["meta"]["session_reused"])

                # Turn 2: Same settings -> MUST reuse session_id & compute delta usage (2,400 fresh / 12,500 cached)!
                r2 = be.send_chat_message(
                    cid,
                    {
                        "project": "P1",
                        "content": "Şimdi SQLAlchemy katmanını da kısaca ekle.",
                        "account_id": acc.id,
                        "model": "gemini-4-neon-low",
                        "effort": "low",
                        "token_mode": "default",
                        "confirmed": True,
                    },
                )
                ev2 = _wait_for_sse(q, {"chat_done", "chat_error"}, lambda d: d.get("ask_id") == r2["ask_id"])
                self.assertEqual(ev2["type"], "chat_done")
                m2 = ev2["message"]
                self.assertTrue(m2["meta"]["session_reused"])
                self.assertEqual(stub.requests[-1].session_id, "agy-conv-1")
                self.assertEqual(m2["usage"]["input_tokens"], 2_400)
                self.assertEqual(m2["usage"]["cached_tokens"], 12_500)
                self.assertEqual(m2["usage"]["total_tokens"], 2_500)

                # Turn 3: Switch model -> MUST invalidate session and run clean stateless turn!
                r3 = be.send_chat_message(
                    cid,
                    {
                        "project": "P1",
                        "content": "Önceki adımları özetle.",
                        "account_id": acc.id,
                        "model": "claude-sonnet-5-5-low",
                        "effort": "low",
                        "token_mode": "default",
                        "confirmed": True,
                    },
                )
                ev3 = _wait_for_sse(q, {"chat_done", "chat_error"}, lambda d: d.get("ask_id") == r3["ask_id"])
                self.assertEqual(ev3["type"], "chat_done")
                self.assertIsNone(stub.requests[-1].session_id)
                self.assertFalse(ev3["message"]["meta"]["session_reused"])

                # Active status endpoint reports idle/done cleanly
                act = be.get_chat_active_status(cid)
                self.assertFalse(act["running"])
                self.assertEqual(act["status"], "done")
            finally:
                be.close()

    def test_05_direct_chat_resumed_session_failure_falls_back_statelessly(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            be = StudioBackend(base, enabled=True, vault_dir=base / "vault")
            try:
                stub = _StatefulStubAdapter(fail_resumed_once=True)
                be.registry._adapters[ProviderKind.ANTIGRAVITY_CLI] = stub
                acc = be.vault.add_account(
                    label="Test Agy FB",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    default_model="gemini-4-neon-low",
                )
                be.office_actor.call(lambda o: o.create_project("P1"))
                chat = be.memory.create_chat("P1", title="Fallback Test", mode="chat")
                q = be.sse.subscribe()

                r1 = be.send_chat_message(
                    chat["id"],
                    {"project": "P1", "content": "İlk teknik mesaj burada.", "account_id": acc.id, "model": "gemini-4-neon-low", "effort": "low", "confirmed": True},
                )
                _wait_for_sse(q, {"chat_done"}, lambda d: d.get("ask_id") == r1["ask_id"])

                r2 = be.send_chat_message(
                    chat["id"],
                    {"project": "P1", "content": "İkinci teknik mesaj devamı.", "account_id": acc.id, "model": "gemini-4-neon-low", "effort": "low", "confirmed": True},
                )
                ev2 = _wait_for_sse(q, {"chat_done", "chat_error"}, lambda d: d.get("ask_id") == r2["ask_id"])
                self.assertEqual(ev2["type"], "chat_done")
                # Attempt 1 tried resumed session_id, failed; Attempt 2 fell back statelessly with session_id=None
                self.assertEqual(len(stub.requests), 3)
                self.assertEqual(stub.requests[1].session_id, "agy-conv-1")
                self.assertIsNone(stub.requests[2].session_id)
                self.assertFalse(ev2["message"]["meta"]["session_reused"])
                dl = time.monotonic() + 2.0
                while chat["id"] in be.chat_cancels and time.monotonic() < dl:
                    time.sleep(0.02)
            finally:
                be.close()

    def test_06_observer_token_mode_clamping_session_reuse_and_lean_agent_catalog(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            be = StudioBackend(base, enabled=True, vault_dir=base / "vault")
            try:
                stub = _StatefulStubAdapter()
                be.registry._adapters[ProviderKind.ANTIGRAVITY_CLI] = stub
                acc = be.vault.add_account(
                    label="Obs Agy",
                    kind=ProviderKind.ANTIGRAVITY_CLI,
                    billing_mode=BillingMode.SUBSCRIPTION_CLI,
                    default_model="gemini-4-neon-low",
                )
                be.office_actor.call(lambda o: o.create_project("P1"))
                # Create a large workspace file so token_mode clamping is measurable
                (be.workspace.root("P1") / "big.py").write_text("# " + ("x" * 9000) + "\n", encoding="utf-8")
                q = be.sse.subscribe()

                # Observer in `limit` mode MUST clamp effort & max_output_tokens & prompt size
                r1 = be.ask_observer(
                    {
                        "project": "P1",
                        "prompt": "Bu projede hangi dosyalar var?",
                        "account_id": acc.id,
                        "model": "gemini-4-neon-high",
                        "effort": "high",
                        "token_mode": "limit",
                        "include_files": True,
                        "confirmed": True,
                    }
                )
                ev1 = _wait_for_sse(q, {"observer_done", "observer_error"}, lambda d: d.get("ask_id") == r1["ask_id"])
                self.assertEqual(ev1["type"], "observer_done")
                req1 = stub.requests[0]
                self.assertEqual(req1.effort, "low")
                self.assertEqual(req1.max_output_tokens, 768)
                self.assertLess(len(req1.prompt.encode("utf-8")), 5_500)
                self.assertGreaterEqual(ev1["message"]["duration_ms"], 1)

                # Follow-up Observer question with unchanged snapshot reuses session & computes delta!
                r2 = be.ask_observer(
                    {
                        "project": "P1",
                        "prompt": "Peki en önemli eksiklik ne?",
                        "account_id": acc.id,
                        "model": "gemini-4-neon-high",
                        "effort": "high",
                        "token_mode": "limit",
                        "include_files": True,
                        "confirmed": True,
                    }
                )
                ev2 = _wait_for_sse(q, {"observer_done", "observer_error"}, lambda d: d.get("ask_id") == r2["ask_id"])
                self.assertEqual(ev2["type"], "observer_done")
                self.assertEqual(stub.requests[1].session_id, "agy-conv-1")
                self.assertTrue(ev2["message"]["session_reused"])
                self.assertEqual(ev2["message"]["usage"]["input_tokens"], 2_400)
                self.assertEqual(ev2["message"]["usage"]["cached_tokens"], 12_500)

                # Lean Agent catalog_prompt omits fs_* and git_* when no roots & no .git & not full_access
                cat_lean = be.agent_tools.catalog_prompt(project="P1", full_access=False, allow_cmd=False)
                self.assertNotIn("fs_write", cat_lean)
                self.assertNotIn("git_status", cat_lean)
                self.assertLess(len(cat_lean.encode("utf-8")), 3_600)

                # Resumed Team tool_config preserves allow_brain_write=False
                resumed_cfg = be._resolve_resumed_team_tool_cfg(
                    {"tool_config": json.dumps({"enabled": True, "access_mode": "project", "use_brain": True, "allow_brain_write": False})},
                    {},
                )
                self.assertTrue(resumed_cfg["use_brain"])
                self.assertFalse(resumed_cfg["allow_brain_write"])

                # Read-only ws_read must NOT populate workspace_files ("created/edited files" badge)
                class _ReadOnlyAgentStub:
                    kind = ProviderKind.ANTIGRAVITY_CLI
                    def __init__(self):
                        self.n = 0
                    def run_turn(self, profile, request, *, secret=None, on_event=None, cancel_event=None):
                        self.n += 1
                        if self.n == 1:
                            return TurnResult(
                                text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"big.py","start_line":1,"end_line":2}}\n<<<END_TOOL_CALL>>>',
                                usage={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
                                session_id="ro-sid",
                                model=request.model,
                                provider_kind=self.kind,
                            )
                        return TurnResult(
                            text="Okundu.",
                            usage={"input_tokens": 110, "output_tokens": 10, "total_tokens": 120},
                            session_id="ro-sid",
                            model=request.model,
                            provider_kind=self.kind,
                        )

                be.registry._adapters[ProviderKind.ANTIGRAVITY_CLI] = _ReadOnlyAgentStub()
                from polyoffice.budget_guard import ExecutionConsent
                ro_res = be.agent_runner.run(
                    account=acc,
                    model="gemini-4-neon-low",
                    effort="low",
                    project="P1",
                    user_prompt="big.py oku",
                    consent=ExecutionConsent(
                        allowed_accounts=frozenset({acc.id}),
                        allow_paid_api=False,
                        allow_native_cli_tools=False,
                        max_calls=5,
                        expires_at=time.time() + 120,
                        confirmed_by_user=True,
                    ),
                )
                self.assertEqual(ro_res.stopped_reason, "completed")
                self.assertEqual(len(ro_res.steps), 1)
                self.assertEqual(ro_res.workspace_files, [])
            finally:
                be.close()


if __name__ == "__main__":
    unittest.main()
