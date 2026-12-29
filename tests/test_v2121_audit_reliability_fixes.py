"""v2.12.1-dev.1 audit reliability tests covering all 4 findings:

1. P1 — Mixed tool+final & malformed/truncated tool protocol never fake completion.
2. P1 — Team propagates specialist failures (`repeated_failure` / `max_steps` / `protocol_error`),
   fails safe on ambiguous QA (`unknown` -> `needs_review`), and reports single-specialist / QA summary.
3. P1 — Parallel & large tool outputs ALWAYS serialize as valid JSON with exact `delivered_end_line`
   and `next_start_line` continuation pointers.
4. P2 — Team job nodes & chat messages separate `planned_model` vs provider `reported_model`,
   surface unreported models clearly, and record quota failover model/account provenance.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
import time
import unittest

from polyoffice.agent_runtime import (
    AgentToolRegistry,
    UniversalAgentRunner,
    _serialize_tool_result_for_llm,
    detect_malformed_tool_protocol,
)
from polyoffice.budget_guard import AccountProfile, BillingMode, BudgetGuard, ExecutionConsent
from polyoffice.orchestrator import AgentBinding, MultiAgentOrchestrator
from polyoffice.pc_fs_tool import PCFilesystemGuard
from polyoffice.providers.base import ProviderKind, ProviderQuotaError, TurnRequest, TurnResult
from polyoffice.providers.registry import ProviderRegistry
from polyoffice.second_brain import SecondBrain
from polyoffice.web_server import StudioBackend
from polyoffice.workspace import Workspace


class _StubRegistry:
    def __init__(self, handler):
        self.handler = handler
        self.requests: list[TurnRequest] = []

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
        self.requests.append(request)
        return self.handler(len(self.requests), request)


class TestV2121AuditReliabilityFixes(unittest.TestCase):
    def _make_agent_env(self):
        td = tempfile.TemporaryDirectory()
        root = Path(td.name)
        ws = Workspace(root / "ws", project_exists=lambda p: p == "demo")
        ws.root("demo").mkdir(parents=True, exist_ok=True)
        pc_fs = PCFilesystemGuard(root / "fs_state", extra_forbidden=(root / "vault",), workspace_base=root / "ws")
        brain = SecondBrain(root / "brain")
        tools = AgentToolRegistry(pc_fs, brain, workspace=ws)
        acc = AccountProfile(
            id="mock-1",
            label="Mock",
            kind=ProviderKind.MOCK,
            billing_mode=BillingMode.MOCK,
            default_model="mock-coder",
        )
        consent = ExecutionConsent(allowed_accounts=frozenset({"mock-1"}), confirmed_by_user=True, expires_at=time.time() + 300)
        return td, root, ws, pc_fs, brain, tools, acc, consent

    # ------------------------------------------------------------------
    # FINDING 1 (P1): Mixed tool+final & malformed/truncated tool blocks
    # ------------------------------------------------------------------
    def test_f1_mixed_ws_read_and_final_executes_read_before_completion(self):
        td, root, ws, pc_fs, brain, tools, acc, consent = self._make_agent_env()
        try:
            ws.path("demo", "secret_check.txt").write_text("ACTUAL_CONTENT_7788\n", encoding="utf-8")

            def handler(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    # Prematurely mixes ws_read + final in the same turn!
                    return TurnResult(
                        text=(
                            '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"secret_check.txt"}}\n<<<END_TOOL_CALL>>>\n'
                            '<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"dosya doğrulandı"}}\n<<<END_TOOL_CALL>>>'
                        ),
                        session_id="s1",
                        model="mock-coder",
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 100, "output_tokens": 50, "total_tokens": 150},
                    )
                # Turn 2 MUST contain real read contents AND premature-final warning
                self.assertIn("ACTUAL_CONTENT_7788", req.prompt)
                self.assertIn("erken `final`", req.prompt)
                return TurnResult(
                    text='<<<TOOL_CALL>>>\n{"tool":"final","args":{"answer":"Doğrulandı: ACTUAL_CONTENT_7788"}}\n<<<END_TOOL_CALL>>>',
                    session_id="s1",
                    model="mock-coder",
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 140, "output_tokens": 30, "total_tokens": 170},
                )

            reg = _StubRegistry(handler)
            res = UniversalAgentRunner(reg, tools).run(
                account=acc,
                model="mock-coder",
                effort="medium",
                project="demo",
                user_prompt="secret_check.txt dosyasını oku ve doğrula",
                consent=consent,
                max_steps=4,
                use_brain=False,
            )
            self.assertEqual(len(reg.requests), 2)
            self.assertEqual(res.stopped_reason, "completed")
            self.assertEqual(len(res.steps), 1)
            self.assertEqual(res.steps[0]["tool"], "ws_read")
            self.assertTrue(res.steps[0]["ok"])
            self.assertIn("ACTUAL_CONTENT_7788", res.text)

            # With max_steps=1, mixed [ws_read, final] MUST execute ws_read and stop as max_steps (NOT completed!)
            reg2 = _StubRegistry(handler)
            res2 = UniversalAgentRunner(reg2, tools).run(
                account=acc,
                model="mock-coder",
                effort="medium",
                project="demo",
                user_prompt="secret_check.txt dosyasını oku",
                consent=consent,
                max_steps=1,
                use_brain=False,
            )
            self.assertEqual(len(reg2.requests), 1)
            self.assertEqual(res2.stopped_reason, "max_steps")
            self.assertEqual(len(res2.steps), 1)
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    def test_f1_truncated_block_malformed_json_recovery_and_plain_text_completion(self):
        td, root, ws, pc_fs, brain, tools, acc, consent = self._make_agent_env()
        try:
            ws.path("demo", "ok.py").write_text("VALUE = 99\n", encoding="utf-8")

            # 1) Permanently truncated unclosed tool block -> protocol_error (NEVER fake completed!)
            self.assertEqual(detect_malformed_tool_protocol('<<<TOOL_CALL>>>\n{"tool":"ws_read"'), "unclosed_tool_block")
            reg_trunc = _StubRegistry(
                lambda n, r: TurnResult(
                    text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"ok.py"',
                    session_id="st",
                    model="mock-coder",
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                )
            )
            res_trunc = UniversalAgentRunner(reg_trunc, tools).run(
                account=acc,
                model="mock-coder",
                effort="low",
                project="demo",
                user_prompt="ok.py oku",
                consent=consent,
                max_steps=2,
                use_brain=False,
            )
            self.assertEqual(len(reg_trunc.requests), 2)  # strictly obeys max_steps=2
            self.assertEqual(res_trunc.stopped_reason, "protocol_error")
            self.assertEqual(len(res_trunc.steps), 0)
            self.assertNotIn("görevi tamamladı", res_trunc.text.lower())

            # 2) Malformed JSON on Turn 1 recovers cleanly on Turn 2 -> Turn 3 final completes!
            def recover_handler(n: int, req: TurnRequest) -> TurnResult:
                if n == 1:
                    return TurnResult(
                        text='<<<TOOL_CALL>>>\n{not valid json}\n<<<END_TOOL_CALL>>>',
                        session_id="sr",
                        model="mock-coder",
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                    )
                if n == 2:
                    self.assertIn("PROTOKOL HATASI", req.prompt)
                    return TurnResult(
                        text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"ok.py"}}\n<<<END_TOOL_CALL>>>',
                        session_id="sr",
                        model="mock-coder",
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 80, "output_tokens": 25, "total_tokens": 105},
                    )
                self.assertIn("VALUE = 99", req.prompt)
                return TurnResult(
                    text="ok.py içeriği `VALUE = 99` olarak doğrulandı.",
                    session_id="sr",
                    model="mock-coder",
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 100, "output_tokens": 25, "total_tokens": 125},
                )

            reg_rec = _StubRegistry(recover_handler)
            res_rec = UniversalAgentRunner(reg_rec, tools).run(
                account=acc,
                model="mock-coder",
                effort="low",
                project="demo",
                user_prompt="ok.py oku",
                consent=consent,
                max_steps=4,
                use_brain=False,
            )
            self.assertEqual(len(reg_rec.requests), 3)
            self.assertEqual(res_rec.stopped_reason, "completed")
            self.assertEqual(len(res_rec.steps), 1)
            self.assertIn("VALUE = 99", res_rec.text)

            # 3) Valid plain-text response without tools completes normally in 1 turn
            reg_plain = _StubRegistry(
                lambda n, r: TurnResult(
                    text="Doğrudan sohbet cevabı: 2 + 2 = 4.",
                    session_id="sp",
                    model="mock-coder",
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 40, "output_tokens": 15, "total_tokens": 55},
                )
            )
            res_plain = UniversalAgentRunner(reg_plain, tools).run(
                account=acc,
                model="mock-coder",
                effort="low",
                project="demo",
                user_prompt="2+2 kaç?",
                consent=consent,
                max_steps=4,
                use_brain=False,
            )
            self.assertEqual(len(reg_plain.requests), 1)
            self.assertEqual(res_plain.stopped_reason, "completed")
            self.assertEqual(res_plain.text, "Doğrudan sohbet cevabı: 2 + 2 = 4.")
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    # ------------------------------------------------------------------
    # FINDING 2 (P1): Team specialist failure, QA approve/reject/unknown & single-specialist metadata
    # ------------------------------------------------------------------
    def test_f2_team_specialist_repeated_failure_marks_job_failed(self):
        td = tempfile.TemporaryDirectory()
        root = Path(td.name)
        backend = StudioBackend(root, enabled=False, vault_dir=root / "vault")
        orig_exec = backend.registry.execute_turn
        try:
            proj = backend.bootstrap()["active_project"]
            # Force mock specialist to fail ws_read 3 times on a nonexistent file

            def fake_exec(req, consent, **kw):
                return TurnResult(
                    text='<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"missing_file.py"}}\n<<<END_TOOL_CALL>>>',
                    session_id="s-fail",
                    model=req.model,
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 60, "output_tokens": 25, "total_tokens": 85},
                )

            backend.registry.execute_turn = fake_exec
            team = [
                AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "mock-local", "mock-manager", "medium"),
                AgentBinding("dev", "Geliştirici", "Developer", "Mühendislik", "mock-local", "mock-coder", "medium"),
            ]
            job_id = backend.orchestrator.create_job(
                proj,
                "missing_file.py dosyasını incele",
                team,
                prebuilt_tasks=[{"id": "t1", "agent": "dev", "task": "missing_file.py oku", "depends_on": []}],
            )
            consent = ExecutionConsent(allowed_accounts=frozenset({"mock-local"}), confirmed_by_user=True, expires_at=time.time() + 300)
            state = backend.orchestrator.run(
                job_id,
                consent,
                node_runner=backend._make_team_node_runner(
                    job_id,
                    {"enabled": True, "force_mock_tools": True, "access_mode": "project", "use_brain": False, "allow_cmd": False},
                ),
            )
            self.assertEqual(state, "failed")
            detail = backend.serialize_job_detail(job_id, include_buffers=False)
            self.assertEqual(detail["state"], "failed")
            t1 = next(n for n in detail["nodes"] if n["node_id"] == "t1")
            self.assertEqual(t1["state"], "failed")
            self.assertNotIn("Canlı Araç Kanıtı", t1["answer"])
            self.assertEqual(detail["team_summary"]["failed_nodes"], 1)
            self.assertTrue(detail["team_summary"]["single_specialist"])
            reply_text, *_ = backend._extract_job_primary_reply(detail)
            self.assertIn("Başarısız", reply_text)

            # Also verify specialist hitting max_steps marks job needs_review (partial result, NOT completed)
            step_counter = {"n": 0}

            def max_step_exec(req, consent, **kw):
                step_counter["n"] += 1
                return TurnResult(
                    text=f'<<<TOOL_CALL>>>\n{{"tool":"ws_list","args":{{"path":""}}}}\n<<<END_TOOL_CALL>>>',
                    session_id="s-max",
                    model=req.model,
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 30, "output_tokens": 15, "total_tokens": 45},
                )

            backend.registry.execute_turn = max_step_exec
            jid_max = backend.orchestrator.create_job(
                proj,
                "Adım sınırı testi",
                team,
                prebuilt_tasks=[{"id": "t1", "agent": "dev", "task": "Listele", "depends_on": []}],
            )
            st_max = backend.orchestrator.run(
                jid_max,
                consent,
                node_runner=backend._make_team_node_runner(
                    jid_max,
                    {"enabled": True, "force_mock_tools": True, "access_mode": "project", "token_mode": "limit", "use_brain": False},
                ),
            )
            self.assertEqual(st_max, "needs_review")
            det_max = backend.serialize_job_detail(jid_max, include_buffers=False)
            self.assertEqual(det_max["nodes"][0]["state"], "needs_review")
            self.assertEqual(det_max["team_summary"]["needs_review_nodes"], 1)
        finally:
            backend.registry.execute_turn = orig_exec
            backend.close()
            td.cleanup()

    def test_f2_qa_approve_reject_unknown_and_single_specialist_summary(self):
        td = tempfile.TemporaryDirectory()
        root = Path(td.name)
        backend = StudioBackend(root, enabled=False, vault_dir=root / "vault")
        try:
            proj = backend.bootstrap()["active_project"]
            team = [
                AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "mock-local", "mock-manager", "medium"),
                AgentBinding("dev", "Geliştirici", "Developer", "Mühendislik", "mock-local", "mock-coder", "medium"),
                AgentBinding("qa", "QA Denetçi", "QA", "Kalite", "mock-local", "mock-qa", "medium"),
            ]
            consent = ExecutionConsent(allowed_accounts=frozenset({"mock-local"}), confirmed_by_user=True, expires_at=time.time() + 300)

            def _run_scenario(qa_responder, *, max_revisions=1):
                orig = backend.registry.execute_turn
                qa_calls = {"n": 0}

                def fake_exec(req, cons, **kw):
                    role = (req.metadata or {}).get("role")
                    if role == "QA":
                        qa_calls["n"] += 1
                        txt = qa_responder(qa_calls["n"])
                    elif role == "Manager":
                        txt = "Nihai özet tamamlandı."
                    else:
                        txt = "Uzman inceleme çıktısı."
                    return TurnResult(
                        text=txt,
                        session_id="s-qa",
                        model=req.model,
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 50, "output_tokens": 20, "total_tokens": 70},
                    )

                backend.registry.execute_turn = fake_exec
                try:
                    jid = backend.orchestrator.create_job(
                        proj,
                        "Modülü denetle",
                        team,
                        max_revisions=max_revisions,
                        prebuilt_tasks=[
                            {"id": "t1", "agent": "dev", "task": "İncele", "depends_on": []},
                            {"id": "t2", "agent": "qa", "task": "Doğrula", "depends_on": ["t1"]},
                        ],
                    )
                    # Add explicit final node waiting on t2 so we verify final runs on approve and is skipped on unknown!
                    with backend.orchestrator.tx():
                        backend.orchestrator.db.execute(
                            """INSERT INTO dag_node(job_id, node_id, round, ordinal, agent_id, account_id, model, effort,
                               kind, task, depends_on, state) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (jid, "final", 0, 3, "mgr", "mock-local", "mock-manager", "medium", "final", "Özetle", '["t2"]', "ready"),
                        )
                    st = backend.orchestrator.run(jid, consent)
                    return st, backend.serialize_job_detail(jid, include_buffers=False)
                finally:
                    backend.registry.execute_turn = orig

            # 1) QA approve -> completed + final ran
            st_ok, det_ok = _run_scenario(lambda n: '{"decision":"approve","summary":"Hepsi doğrulandı","findings":[]}')
            self.assertEqual(st_ok, "completed")
            self.assertEqual(det_ok["team_summary"]["qa_verdict"], "approve")
            self.assertTrue(det_ok["team_summary"]["final_ran"])

            # 2) QA reject -> revision round queued -> round 1 approve -> completed!
            st_rej, det_rej = _run_scenario(
                lambda n: '{"decision":"reject","summary":"Eksik var","findings":["test ekle"]}' if n == 1 else '{"decision":"approve","summary":"Düzeltildi","findings":[]}',
                max_revisions=1,
            )
            self.assertEqual(st_rej, "completed")
            node_ids = {n["node_id"] for n in det_rej["nodes"]}
            self.assertIn("t1__r1", node_ids)
            self.assertIn("t2__r1", node_ids)
            self.assertEqual(det_rej["team_summary"]["qa_verdict"], "approve")

            # 3) QA unknown ("doğrulayamadım") -> needs_review (NEVER completed!), final skipped!
            st_unk, det_unk = _run_scenario(lambda n: "Dosyaları doğrulayamadım, emin değilim.")
            self.assertEqual(st_unk, "needs_review")
            qa_node = next(n for n in det_unk["nodes"] if n["node_id"] == "t2")
            final_node = next(n for n in det_unk["nodes"] if n["node_id"] == "final")
            self.assertEqual(qa_node["verdict"], "unknown")
            self.assertEqual(final_node["state"], "skipped")
            self.assertEqual(det_unk["team_summary"]["qa_verdict"], "unknown")
            reply_unk, *_ = backend._extract_job_primary_reply(det_unk)
            self.assertIn("QA Kararı Belirsiz", reply_unk)

            # 4) Single-specialist fast plan (1 worker, no QA, no final) -> clear summary metadata
            jid_single = backend.orchestrator.create_job(
                proj,
                "Hızlı tek uzman taraması",
                team[:2],
                prebuilt_tasks=[{"id": "t1", "agent": "dev", "task": "Hızlı tara", "depends_on": []}],
            )
            st_single = backend.orchestrator.run(jid_single, consent)
            self.assertEqual(st_single, "completed")
            det_single = backend.serialize_job_detail(jid_single, include_buffers=False)
            ts = det_single["team_summary"]
            self.assertEqual(ts["worker_count"], 1)
            self.assertFalse(ts["qa_ran"])
            self.assertEqual(ts["qa_verdict"], "none")
            self.assertFalse(ts["final_ran"])
            self.assertTrue(ts["single_specialist"])
        finally:
            backend.close()
            td.cleanup()

    # ------------------------------------------------------------------
    # FINDING 3 (P1): JSON-safe structured truncation & continuation lines in parallel reads
    # ------------------------------------------------------------------
    def test_f3_parallel_reads_always_produce_valid_json_and_exact_continuation(self):
        td, root, ws, pc_fs, brain, tools, acc, consent = self._make_agent_env()
        try:
            # Create 3 large files (~15 KB each, > 10 KB per-tool parallel cap) with unique end markers
            for name, marker in (
                ("big_a.py", "END_MARKER_ALPHA_901"),
                ("big_b.py", "END_MARKER_BETA_902"),
                ("big_c.py", "END_MARKER_GAMMA_903"),
            ):
                lines = [f"# {name} padding line {i:03d} — Türkçe içerik ğüşiöçĞÜŞİÖÇ " + ("x" * 45) for i in range(1, 180)]
                lines.append(f"FINAL_TOKEN = '{marker}'")
                ws.path("demo", name).write_text("\n".join(lines) + "\n", encoding="utf-8")

            # Also verify short + Turkish file untouched in single read
            ws.path("demo", "kisa_tr.txt").write_text("Merhaba Dünya!\nŞekerli çay ğüşiöç.\n", encoding="utf-8")
            ok_short, res_short, _ = tools.execute(
                "ws_read", {"path": "kisa_tr.txt", "start_line": 1, "end_line": 50},
                project="demo", run_id="r1", model="mock-coder", account_label="Mock",
            )
            self.assertTrue(ok_short)
            ser_short = _serialize_tool_result_for_llm("ws_read", res_short, 14_000)
            parsed_short = json.loads(ser_short)
            self.assertFalse(parsed_short.get("output_truncated", False))
            self.assertIn("Şekerli çay ğüşiöç.", parsed_short["content"])

            captured_jsons_by_turn: dict[int, list[dict]] = {}
            all_seen_content: list[str] = []

            def handler(call_no: int, req: TurnRequest) -> TurnResult:
                if call_no == 1:
                    return TurnResult(
                        text="\n".join([
                            '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"big_a.py","start_line":1,"end_line":250}}\n<<<END_TOOL_CALL>>>',
                            '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"big_b.py","start_line":1,"end_line":250}}\n<<<END_TOOL_CALL>>>',
                            '<<<TOOL_CALL>>>\n{"tool":"ws_read","args":{"path":"big_c.py","start_line":1,"end_line":250}}\n<<<END_TOOL_CALL>>>',
                        ]),
                        session_id="s-par",
                        model="mock-coder",
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 100, "output_tokens": 80, "total_tokens": 180},
                    )
                # Inspect the latest batch's JSON blocks (last 3 entries)
                blocks = re.findall(r"```json\n(.*?)\n```", req.prompt, re.S)
                self.assertGreaterEqual(len(blocks), 3)
                latest_blocks = blocks[-3:]
                next_calls = []
                parsed_objs = []
                for blk in latest_blocks:
                    obj = json.loads(blk)  # MUST NOT raise JSONDecodeError!
                    parsed_objs.append(obj)
                    all_seen_content.append(obj.get("content", ""))
                    if obj.get("truncated"):
                        self.assertTrue(obj.get("output_truncated"))
                        self.assertEqual(obj["next_start_line"], obj["delivered_end_line"] + 1)
                        self.assertEqual(obj["end_line"], obj["delivered_end_line"])
                        next_calls.append(
                            "<<<TOOL_CALL>>>\n"
                            + json.dumps({"tool": "ws_read", "args": {"path": obj["workspace_path"], "start_line": obj["next_start_line"], "end_line": 250}})
                            + "\n<<<END_TOOL_CALL>>>"
                        )
                captured_jsons_by_turn[call_no] = parsed_objs
                if next_calls:
                    return TurnResult(
                        text="\n".join(next_calls),
                        session_id="s-par",
                        model="mock-coder",
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 200, "output_tokens": 80, "total_tokens": 280},
                    )
                return TurnResult(
                    text="All 3 end markers retrieved cleanly.",
                    session_id="s-par",
                    model="mock-coder",
                    provider_kind=ProviderKind.MOCK,
                    usage={"input_tokens": 300, "output_tokens": 40, "total_tokens": 340},
                )

            reg = _StubRegistry(handler)
            res = UniversalAgentRunner(reg, tools).run(
                account=acc,
                model="mock-coder",
                effort="medium",
                project="demo",
                user_prompt="3 dosyayı paralel oku ve son işaretçileri bul",
                consent=consent,
                max_steps=6,
                use_brain=False,
            )
            self.assertEqual(res.stopped_reason, "completed")
            self.assertIn(2, captured_jsons_by_turn)
            self.assertTrue(all(o.get("truncated") for o in captured_jsons_by_turn[2]))
            combined_seen = "\n".join(all_seen_content)
            # Continuation reads via next_start_line MUST deliver all 3 exact end markers!
            for marker in ("END_MARKER_ALPHA_901", "END_MARKER_BETA_902", "END_MARKER_GAMMA_903"):
                self.assertIn(marker, combined_seen)
        finally:
            pc_fs.close()
            brain.close()
            td.cleanup()

    # ------------------------------------------------------------------
    # FINDING 4 (P2): Provider-reported model vs planned model + unreported + failover
    # ------------------------------------------------------------------
    def test_f4_team_reported_model_same_different_unreported_and_failover(self):
        td = tempfile.TemporaryDirectory()
        root = Path(td.name)
        backend = StudioBackend(root, enabled=False, vault_dir=root / "vault")
        try:
            proj = backend.bootstrap()["active_project"]
            team = [
                AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "mock-local", "gemini-4-neon-high", "high"),
                AgentBinding("dev", "Geliştirici", "Developer", "Mühendislik", "mock-local", "gemini-4-neon-high", "high"),
            ]
            consent = ExecutionConsent(allowed_accounts=frozenset({"mock-local"}), confirmed_by_user=True, expires_at=time.time() + 300)

            def _run_with_reported(rep_model_str: str | None):
                orig = backend.registry.execute_turn

                def fake_exec(req, cons, **kw):
                    diag = {"reported_model": rep_model_str} if rep_model_str is not None else {}
                    return TurnResult(
                        text="İnceleme tamamlandı.",
                        session_id="s-m",
                        model=(rep_model_str or ""),
                        provider_kind=ProviderKind.MOCK,
                        usage={"input_tokens": 40, "output_tokens": 20, "total_tokens": 60},
                        diagnostics=diag,
                    )

                backend.registry.execute_turn = fake_exec
                try:
                    jid = backend.orchestrator.create_job(
                        proj,
                        "Model doğrulaması",
                        team,
                        prebuilt_tasks=[{"id": "t1", "agent": "dev", "task": "Kontrol", "depends_on": []}],
                    )
                    st = backend.orchestrator.run(jid, consent)
                    self.assertEqual(st, "completed")
                    det = backend.serialize_job_detail(jid, include_buffers=False)
                    meta = backend._extract_job_message_meta(det, st)
                    return det["nodes"][0], meta
                finally:
                    backend.registry.execute_turn = orig

            # Case 1: Provider reports exact same model
            n_same, m_same = _run_with_reported("gemini-4-neon-high")
            self.assertEqual(n_same["planned_model"], "gemini-4-neon-high")
            self.assertEqual(n_same["reported_model"], "gemini-4-neon-high")
            self.assertTrue(n_same["model_confirmed"])
            self.assertFalse(n_same["model_changed"])
            self.assertEqual(m_same["reported_model"], "gemini-4-neon-high")
            self.assertFalse(m_same["model_changed"])

            # Case 2: Provider reports a DIFFERENT model
            n_diff, m_diff = _run_with_reported("gemini-4-carbon-high")
            self.assertEqual(n_diff["planned_model"], "gemini-4-neon-high")
            self.assertEqual(n_diff["reported_model"], "gemini-4-carbon-high")
            self.assertEqual(n_diff["model"], "gemini-4-carbon-high")
            self.assertTrue(n_diff["model_confirmed"])
            self.assertTrue(n_diff["model_changed"])
            self.assertEqual(m_diff["planned_model"], "gemini-4-neon-high")
            self.assertEqual(m_diff["reported_model"], "gemini-4-carbon-high")
            self.assertTrue(m_diff["model_changed"])

            # Case 3: Provider reports NO model name
            n_none, m_none = _run_with_reported("")
            self.assertEqual(n_none["planned_model"], "gemini-4-neon-high")
            self.assertEqual(n_none["reported_model"], "")
            self.assertFalse(n_none["model_confirmed"])
            self.assertFalse(n_none["model_changed"])
            self.assertEqual(m_none["reported_model"], "")
            self.assertFalse(m_none["model_confirmed"])

            # Case 4: Real ProviderRegistry quota failover from primary Antigravity -> backup Gemini CLI!
            acc1 = AccountProfile(
                id="agy-p1",
                label="Primary Antigravity",
                kind=ProviderKind.ANTIGRAVITY_CLI,
                billing_mode=BillingMode.SUBSCRIPTION_CLI,
                default_model="gemini-4-neon-high",
            )
            acc2 = AccountProfile(
                id="gem-b2",
                label="Backup Gem",
                kind=ProviderKind.GEMINI_CLI,
                billing_mode=BillingMode.SUBSCRIPTION_CLI,
                default_model="gemini-2.5-pro",
            )

            class _MemVault:
                def list_accounts(self):
                    return [acc1, acc2]

                def get_account(self, aid):
                    return acc1 if aid == "agy-p1" else acc2

                def get_secret(self, aid):
                    return None

            class _QuotaFailoverPrimary:
                kind = ProviderKind.ANTIGRAVITY_CLI

                def run_turn(self, profile, request, *, secret=None, on_event=None, cancel_event=None):
                    raise ProviderQuotaError("primary quota exhausted")

            class _QuotaFailoverBackup:
                kind = ProviderKind.GEMINI_CLI

                def run_turn(self, profile, request, *, secret=None, on_event=None, cancel_event=None):
                    return TurnResult(
                        text="Yedek hesap yanıtı.",
                        session_id="s-fo",
                        model="gemini-2.5-pro-preview",
                        provider_kind=ProviderKind.GEMINI_CLI,
                        usage={"input_tokens": 30, "output_tokens": 15, "total_tokens": 45},
                        diagnostics={"reported_model": "gemini-2.5-pro-preview"},
                    )

            budget_fo = BudgetGuard(root / "fo_budget.sqlite")
            try:
                reg_fo = ProviderRegistry(
                    vault=_MemVault(),
                    budget=budget_fo,
                    adapters={
                        ProviderKind.ANTIGRAVITY_CLI: _QuotaFailoverPrimary(),
                        ProviderKind.GEMINI_CLI: _QuotaFailoverBackup(),
                    },
                    auto_failover_fn=lambda: True,
                )
                orch_fo = MultiAgentOrchestrator(root / "fo_orch.sqlite", reg_fo)
                try:
                    team_fo = [
                        AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", "agy-p1", "gemini-4-neon-high", "high"),
                        AgentBinding("dev", "Geliştirici", "Developer", "Mühendislik", "agy-p1", "gemini-4-neon-high", "high"),
                    ]
                    jid_fo = orch_fo.create_job(
                        proj,
                        "Failover modeli testi",
                        team_fo,
                        prebuilt_tasks=[{"id": "t1", "agent": "dev", "task": "Çalıştır", "depends_on": []}],
                    )
                    st_fo = orch_fo.run(
                        jid_fo,
                        ExecutionConsent(allowed_accounts=frozenset({"agy-p1"}), confirmed_by_user=True, expires_at=time.time() + 300),
                    )
                    self.assertEqual(st_fo, "completed")
                    # Swap backend's orchestrator & accounts briefly to check full serialization!
                    orig_orch = backend.orchestrator
                    orig_all = backend.all_accounts
                    backend.orchestrator = orch_fo
                    backend.all_accounts = lambda: [acc1, acc2]
                    try:
                        det_fo = backend.serialize_job_detail(jid_fo, include_buffers=False)
                        meta_fo = backend._extract_job_message_meta(det_fo, st_fo)
                    finally:
                        backend.orchestrator = orig_orch
                        backend.all_accounts = orig_all

                    nf = det_fo["nodes"][0]
                    self.assertEqual(nf["planned_model"], "gemini-4-neon-high")
                    self.assertEqual(nf["reported_model"], "gemini-2.5-pro-preview")
                    self.assertTrue(nf["model_confirmed"])
                    self.assertTrue(nf["model_changed"])
                    self.assertEqual(nf["executed_account_id"], "gem-b2")
                    self.assertEqual(nf["account_label"], "Backup Gem")
                    self.assertEqual(nf["failover"]["from"], "Primary Antigravity")
                    self.assertEqual(nf["failover"]["to"], "Backup Gem")
                    self.assertEqual(nf["failover"]["requested_model"], "gemini-2.5-pro")
                    self.assertEqual(meta_fo["planned_model"], "gemini-4-neon-high")
                    self.assertEqual(meta_fo["reported_model"], "gemini-2.5-pro-preview")
                    self.assertEqual(meta_fo["failover_requested_model"], "gemini-2.5-pro")
                    self.assertEqual(meta_fo["failover_to"], "Backup Gem")
                finally:
                    orch_fo.close()
            finally:
                budget_fo.close()
        finally:
            backend.close()
            td.cleanup()

    def test_frontend_app_js_wires_qa_unverified_team_summary_and_model_labels(self):
        ui = Path(__file__).resolve().parent.parent / "polyoffice" / "web_ui"
        app_js = "\n".join((ui / f).read_text(encoding="utf-8") for f in ("app.js", "model_picker.js", "live_stream_cards.js"))
        for marker in (
            "function formatQaVerdictPill(",
            "QA BELİRSİZ",
            "function formatNodeModelLabel(",
            "model bildirilmedi",
            "function formatTeamSummaryTag(",
            "QA Yok",
        ):
            self.assertIn(marker, app_js)


if __name__ == "__main__":
    unittest.main()
