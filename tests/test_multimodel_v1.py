"""Comprehensive offline & Windows verification for PolyOffice v1.0 multi-provider engine.

Zero unauthorized live model calls. Verifies Vault v2 (real Windows DPAPI),
BudgetGuard, Windows Job Object process cleanup, Codex/Gemini/Claude CLI parsers,
Ollama loopback streaming, Gemini/Anthropic/OpenAI SSE API adapters, parallel
heterogeneous DAG orchestration, per-account quota isolation, and QA revision loops.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock

from polyoffice.auto_planner import (
    ensure_sample_skills_approved,
    materialize_plan,
    plan_deterministic,
    plan_with_manager_ai,
)
from polyoffice.budget_guard import (
    AccountProfile,
    BillingMode,
    BudgetExceededError,
    BudgetGuard,
    ExecutionConsent,
    PolicyDeniedError,
    PoolPausedError,
    ProviderKind,
    ensure_no_paid_fallback,
)
from polyoffice.dispatch_context import digest
from polyoffice.orchestrator import (
    AgentBinding,
    MultiAgentOrchestrator,
    parse_dag_plan,
    parse_qa_verdict,
)
from polyoffice.providers import (
    AntigravityCliAdapter,
    AnthropicApiAdapter,
    ClaudeCliAdapter,
    CodexCliAdapter,
    GeminiApiAdapter,
    GeminiCliAdapter,
    MockProviderAdapter,
    OllamaLocalAdapter,
    OpenAiApiAdapter,
    ProcessTreeGuard,
    ProviderAuthError,
    ProviderBlockedError,
    ProviderCancelledError,
    ProviderQuotaError,
    ProviderRegistry,
    ProviderUncertainError,
    TurnEvent,
    TurnRequest,
    TurnResult,
    detect_local_providers,
)
from polyoffice.providers.antigravity_cli import parse_agy_models_output, parse_agy_usage_output, resolve_agy_model_flag
from polyoffice.providers.process_guard import run_streaming_cli
from polyoffice.vault_v2 import ProviderVault
from polyoffice.workspace import Workspace


class _XorCipher:
    def seal(self, raw: bytes) -> bytes:
        return bytes(b ^ 0x3C for b in raw)

    def unseal(self, raw: bytes) -> bytes:
        return bytes(b ^ 0x3C for b in raw)


def _fake_stream_response(payload_bytes: bytes, status: int = 200):
    buf = io.BytesIO(payload_bytes)
    buf.status = status
    buf.headers = {"Content-Type": "text/event-stream"}
    return buf


class _FakeOpener:
    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []

    def open(self, req, timeout=None):
        self.requests.append((req.full_url, req.get_method(), dict(req.header_items())))
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class Phase0VaultAndBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_vault_v2_roundtrip_hides_secrets_and_validates(self):
        cipher = None if os.name == "nt" else _XorCipher()
        v = ProviderVault(self.root / "vault", cipher=cipher)
        c_cli = v.add_account("Codex Sub", ProviderKind.CODEX_CLI, default_model="gpt-5.4")
        g_api = v.add_account(
            "Gemini Free",
            ProviderKind.GEMINI_API,
            billing_mode=BillingMode.FREE_TIER,
            secret="AIzaSyFakeTestKey1234567890",
            default_model="gemini-2.5-flash",
        )
        cl_api = v.add_account(
            "Claude Paid",
            ProviderKind.ANTHROPIC_API,
            billing_mode=BillingMode.API_BUDGETED,
            secret="sk-ant-fake-test-secret-key-999999",
            max_daily_usd=5.0,
        )
        self.assertFalse(c_cli.has_secret)
        self.assertTrue(g_api.has_secret)
        self.assertTrue(cl_api.has_secret)

        # Public listing never leaks secrets
        listed = v.list_accounts()
        self.assertEqual(len(listed), 3)
        dumped = json.dumps([a.to_public_dict() for a in listed])
        self.assertNotIn("AIzaSyFakeTestKey", dumped)
        self.assertNotIn("sk-ant-fake", dumped)
        self.assertEqual(v.get_secret(g_api.id), "AIzaSyFakeTestKey1234567890")

        # Duplicate label rejected
        with self.assertRaises(ValueError):
            v.add_account("codex sub", ProviderKind.CODEX_CLI)

        # CLI cannot store API secret
        with self.assertRaises(ValueError):
            v.add_account("Bad CLI", ProviderKind.CLAUDE_CLI, secret="sk-should-not-be-here")

        # Non-loopback Ollama URL rejected
        with self.assertRaises(ValueError):
            v.add_account("Bad Ollama", ProviderKind.OLLAMA_LOCAL, base_url="https://remote.example.com")

        # Re-open from disk (real Windows DPAPI on nt)
        v2 = ProviderVault(self.root / "vault", cipher=cipher)
        self.assertEqual(v2.get_secret(cl_api.id), "sk-ant-fake-test-secret-key-999999")
        raw_disk = (self.root / "vault" / "providers.dpapi").read_bytes()
        self.assertNotIn(b"sk-ant-fake", raw_disk)

    def test_budget_guard_caps_paid_consent_and_no_paid_fallback(self):
        bg = BudgetGuard(self.root / "budget.sqlite")
        self.addCleanup(bg.close)

        cli_prof = AccountProfile("acc-cli", "Codex CLI", ProviderKind.CODEX_CLI, BillingMode.SUBSCRIPTION_CLI, max_calls_per_job=2, max_daily_calls=3)
        paid_prof = AccountProfile("acc-paid", "Claude API", ProviderKind.ANTHROPIC_API, BillingMode.API_BUDGETED, max_calls_per_job=5, max_daily_calls=5, max_daily_usd=0.50)

        # Forbidden fallback from CLI -> paid API
        with self.assertRaises(PolicyDeniedError):
            ensure_no_paid_fallback(cli_prof, paid_prof)

        # Paid API blocked unless allow_paid_api=True
        no_paid_consent = ExecutionConsent(
            allowed_accounts=frozenset({cli_prof.id, paid_prof.id}),
            allow_paid_api=False,
            max_calls=10,
            expires_at=time.time() + 300,
            confirmed_by_user=True,
        )
        with self.assertRaises(PolicyDeniedError):
            bg.reserve(paid_prof, no_paid_consent, job_id="j1", step_id="s1", model="claude-sonnet-4-6", estimated_usd=0.1)

        # CLI reserves up to job limit (2) then blocks
        r1 = bg.reserve(cli_prof, no_paid_consent, job_id="j1", step_id="s1", model="gpt-5.4")
        bg.finalize(r1, status="completed", input_tokens=100, output_tokens=50)
        r2 = bg.reserve(cli_prof, no_paid_consent, job_id="j1", step_id="s2", model="gpt-5.4")
        bg.finalize(r2, status="completed", input_tokens=80, output_tokens=40)
        with self.assertRaises(BudgetExceededError):
            bg.reserve(cli_prof, no_paid_consent, job_id="j1", step_id="s3", model="gpt-5.4")

        # Paid API respects daily USD cap
        paid_consent = ExecutionConsent(
            allowed_accounts=frozenset({paid_prof.id}),
            allow_paid_api=True,
            max_calls=10,
            expires_at=time.time() + 300,
            confirmed_by_user=True,
        )
        rp = bg.reserve(paid_prof, paid_consent, job_id="j2", step_id="s1", model="claude-sonnet-4-6", estimated_usd=0.30)
        bg.finalize(rp, status="completed", input_tokens=500, output_tokens=200, actual_usd=0.40)
        with self.assertRaises(BudgetExceededError):
            bg.reserve(paid_prof, paid_consent, job_id="j2", step_id="s2", model="claude-sonnet-4-6", estimated_usd=0.20)

        # Quota pool pause blocks only that account
        bg.mark_quota_pause(cli_prof.id, reset_at=int(time.time()) + 60, reason="429")
        with self.assertRaises(PoolPausedError):
            bg.reserve(cli_prof, no_paid_consent, job_id="j3", step_id="s1", model="gpt-5.4")
        bg.clear_quota_pause(cli_prof.id)
        r3 = bg.reserve(cli_prof, no_paid_consent, job_id="j3", step_id="s1", model="gpt-5.4")
        bg.finalize(r3, status="completed")


class Phase1ProcessAndCliAdapterTests(unittest.TestCase):
    def test_windows_job_object_and_live_cancellation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cancel = threading.Event()
            t = threading.Timer(0.25, cancel.set)
            t.start()
            started = time.monotonic()
            try:
                with self.assertRaises(ProviderCancelledError):
                    run_streaming_cli(
                        [sys.executable, "-c", "import time; print('ready', flush=True); time.sleep(30)"],
                        "",
                        cwd=tmp,
                        env=dict(os.environ),
                        timeout=20,
                        cancel_event=cancel,
                    )
            finally:
                t.cancel()
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 4.0)
            if os.name == "nt":
                with ProcessTreeGuard() as guard:
                    self.assertTrue(guard.active_job_object)

    def test_codex_cli_adapter_streaming_and_errors(self):
        lines = [
            json.dumps({"type": "thread.started", "thread_id": "11111111-2222-3333-4444-555555555555"}).encode(),
            json.dumps({"type": "turn.started"}).encode(),
            json.dumps({"type": "item.updated", "item": {"type": "agent_message", "text": "Merhaba "}}).encode(),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "Merhaba PolyOffice"}}).encode(),
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 50, "output_tokens": 12, "cached_input_tokens": 10}}).encode(),
        ]

        def fake_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            self.assertIn("--json", argv)
            self.assertNotIn("secret prompt", " ".join(argv))  # Prompt only on stdin
            for ln in lines:
                on_line(ln + b"\n")
            return 0, "", True

        adapter = CodexCliAdapter(runner=fake_runner)
        prof = AccountProfile("a1", "Codex", ProviderKind.CODEX_CLI, BillingMode.SUBSCRIPTION_CLI, cli_path=sys.executable)
        events: list[TurnEvent] = []
        res = adapter.run_turn(
            prof,
            TurnRequest("a1", "gpt-5.4", "high", "sys", "secret prompt"),
            on_event=events.append,
        )
        self.assertEqual(res.text, "Merhaba PolyOffice")
        self.assertEqual(res.session_id, "11111111-2222-3333-4444-555555555555")
        self.assertEqual(res.usage["total_tokens"], 62)
        deltas = "".join(e.text for e in events if e.kind == "text_delta")
        self.assertEqual(deltas, "Merhaba PolyOffice")

        # Quota error detection
        q_adapter = CodexCliAdapter(runner=lambda *a, **kw: (1, "Error: usage limit reached", True))
        with self.assertRaises(ProviderQuotaError):
            q_adapter.run_turn(prof, TurnRequest("a1", "gpt-5.4", "default", "sys", "hi"))

    def test_gemini_cli_adapter_streaming_and_tool_violation(self):
        lines = [
            json.dumps({"type": "init", "session_id": "gem-sess-1", "model": "gemini-2.5-pro"}).encode(),
            json.dumps({"type": "message", "role": "assistant", "content": "Gemini ", "delta": True}).encode(),
            json.dumps({"type": "message", "role": "assistant", "content": "hazır!", "delta": True}).encode(),
            json.dumps({"type": "result", "status": "success", "stats": {"input_tokens": 30, "output_tokens": 10, "total_tokens": 40}}).encode(),
        ]

        def fake_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            self.assertIn("--output-format", argv)
            self.assertIn("stream-json", argv)
            for ln in lines:
                on_line(ln + b"\n")
            return 0, "", True

        adapter = GeminiCliAdapter(runner=fake_runner)
        prof = AccountProfile("g1", "Gemini CLI", ProviderKind.GEMINI_CLI, BillingMode.SUBSCRIPTION_CLI, cli_path=sys.executable)
        events: list[TurnEvent] = []
        res = adapter.run_turn(prof, TurnRequest("g1", "gemini-2.5-pro", "default", "sys", "selam"), on_event=events.append)
        self.assertEqual(res.text, "Gemini hazır!")
        self.assertEqual(res.session_id, "gem-sess-1")
        self.assertEqual(res.usage["total_tokens"], 40)

        # Tool violation blocked when allow_native_tools=False
        def bad_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            on_line(json.dumps({"type": "tool_use", "tool_name": "run_shell"}).encode() + b"\n")
            on_line(json.dumps({"type": "result", "status": "success", "response": "done"}).encode() + b"\n")
            return 0, "", True

        with self.assertRaises(ProviderUncertainError):
            GeminiCliAdapter(runner=bad_runner).run_turn(prof, TurnRequest("g1", "gemini-2.5-pro", "default", "sys", "hi"))

    def test_claude_cli_adapter_streaming_thinking_and_auth(self):
        lines = [
            json.dumps({"type": "system", "session_id": "cl-sess-42", "model": "claude-sonnet-4-6"}).encode(),
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "plan..."}}}).encode(),
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Claude "}}}).encode(),
            json.dumps({"type": "stream_event", "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "cevap!"}}}).encode(),
            json.dumps({"type": "result", "session_id": "cl-sess-42", "result": "Claude cevap!", "usage": {"input_tokens": 90, "output_tokens": 20, "cache_read_input_tokens": 15}}).encode(),
        ]

        def fake_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            self.assertIn("--tools", argv)
            self.assertIn("--include-partial-messages", argv)
            for ln in lines:
                on_line(ln + b"\n")
            return 0, "", True

        adapter = ClaudeCliAdapter(runner=fake_runner)
        prof = AccountProfile("c1", "Claude CLI", ProviderKind.CLAUDE_CLI, BillingMode.SUBSCRIPTION_CLI, cli_path=sys.executable)
        events: list[TurnEvent] = []
        res = adapter.run_turn(prof, TurnRequest("c1", "sonnet", "high", "sys", "selam"), on_event=events.append)
        self.assertEqual(res.text, "Claude cevap!")
        self.assertEqual(res.thinking, "plan...")
        self.assertEqual(res.usage["cached_tokens"], 15)
        self.assertTrue(any(e.kind == "thinking_delta" for e in events))

        auth_adapter = ClaudeCliAdapter(runner=lambda *a, **kw: (1, "Not logged in. Please run `claude login`.", True))
        with self.assertRaises(ProviderAuthError):
            auth_adapter.run_turn(prof, TurnRequest("c1", "sonnet", "default", "sys", "hi"))

    def test_antigravity_cli_adapter_neon_streaming_and_errors(self):
        self.assertEqual(resolve_agy_model_flag("gemini-4-neon", "xhigh"), "gemini-4-neon-xhigh")
        self.assertEqual(resolve_agy_model_flag("gemini-4-neon-medium", "high"), "gemini-4-neon-high")
        # Exact official agy v1.5+ NDJSON `event` stream-json wire format
        lines = [
            json.dumps({"event": "init", "conversation_id": "agy-s1", "init": {"model": "gemini-4-neon-xhigh", "permission_mode": "request-review"}}).encode(),
            json.dumps({"event": "step_update", "step_update": {"conversation_id": "agy-s1", "step_index": 0, "state": "DONE", "step_type": "user_input"}}).encode(),
            json.dumps({"event": "step_update", "step_update": {"conversation_id": "agy-s1", "step_index": 1, "state": "ACTIVE", "step_type": "agent_response", "thinking_delta": "mimari analiz", "text_delta": "Neon "}}).encode(),
            json.dumps({"event": "step_update", "step_update": {"conversation_id": "agy-s1", "step_index": 1, "state": "DONE", "step_type": "agent_response", "text_delta": "ajan hazır!"}}).encode(),
            json.dumps({"event": "result", "result": {"conversation_id": "agy-s1", "status": "SUCCESS", "response": "Neon ajan hazır!", "usage": {"input_tokens": 120, "output_tokens": 45, "thinking_tokens": 15, "cache_read_tokens": 20, "total_tokens": 165}}}).encode(),
        ]

        def fake_runner(argv, stdin_text, *, cwd, env, timeout, cancel_event, on_line):
            self.assertIn("--input-format", argv)
            self.assertIn("--output-format", argv)
            self.assertNotIn("--print", argv)
            self.assertIn("--model", argv)
            self.assertIn("gemini-4-neon-xhigh", argv)
            self.assertNotIn("--effort", argv)  # Already suffixed slug
            payload = json.loads(stdin_text.strip())
            self.assertEqual(payload["event"], "user")
            self.assertIn("gorev", payload["message"]["content"])
            for ln in lines:
                on_line(ln + b"\n")
            return 0, "", True

        adapter = AntigravityCliAdapter(runner=fake_runner, subcmd_runner=lambda *a, **kw: (1, ""))
        prof = AccountProfile("ag1", "Antigravity", ProviderKind.ANTIGRAVITY_CLI, BillingMode.SUBSCRIPTION_CLI, cli_path=sys.executable)
        models = adapter.list_models(prof)
        self.assertTrue(any(m.id == "gemini-4-neon-xhigh" for m in models))
        live_parsed = parse_agy_models_output("gemini-4-neon-xhigh\tGemini 4 Neon (XHigh)\nclaude-sonnet-5-5-high\tClaude Sonnet 5.5 (High)\n")
        self.assertEqual([m.id for m in live_parsed], ["gemini-4-neon-xhigh", "claude-sonnet-5-5-high"])
        usage_parsed = parse_agy_usage_output("Gemini Models\tFive Hour Limit Remaining\t65%\t2026-12-07T16:40:38Z\n")
        self.assertEqual(usage_parsed[0]["remaining"], "65%")
        events: list[TurnEvent] = []
        res = adapter.run_turn(prof, TurnRequest("ag1", "gemini-4-neon", "xhigh", "sys", "gorev"), on_event=events.append)
        self.assertEqual(res.text, "Neon ajan hazır!")
        self.assertEqual(res.thinking, "mimari analiz")
        self.assertEqual(res.usage["total_tokens"], 165)
        self.assertEqual(res.usage["reasoning_tokens"], 15)
        self.assertEqual(res.usage["cached_tokens"], 20)
        self.assertEqual(res.session_id, "agy-s1")

        # Auth & quota errors
        with self.assertRaises(ProviderAuthError):
            AntigravityCliAdapter(runner=lambda *a, **kw: (1, "Error: not authenticated, please sign in", True)).run_turn(
                prof, TurnRequest("ag1", "gemini-4-neon-high", "high", "sys", "hi")
            )
        with self.assertRaises(ProviderQuotaError):
            AntigravityCliAdapter(runner=lambda *a, **kw: (1, "429 resource_exhausted capacity", True)).run_turn(
                prof, TurnRequest("ag1", "gemini-4-neon-high", "high", "sys", "hi")
            )

    def test_detect_local_providers_is_safe_readonly(self):
        found = detect_local_providers()
        self.assertEqual(
            set(found.keys()),
            {
                ProviderKind.ANTIGRAVITY_CLI,
                ProviderKind.CODEX_CLI,
                ProviderKind.GEMINI_CLI,
                ProviderKind.CLAUDE_CLI,
                ProviderKind.OLLAMA_LOCAL,
            },
        )
        for info in found.values():
            self.assertIn("installed", info)
            self.assertIn("install_hint", info)


class Phase1ApiAndOllamaStreamingTests(unittest.TestCase):
    def test_gemini_api_sse_and_catalog(self):
        catalog_resp = io.BytesIO(
            json.dumps(
                {
                    "models": [
                        {"name": "models/gemini-2.5-flash", "displayName": "Gemini 2.5 Flash", "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1048576},
                    ]
                }
            ).encode()
        )
        sse = (
            b'data: {"candidates":[{"content":{"parts":[{"text":"Merhaba "}]}}]}\n\n'
            b'data: {"candidates":[{"content":{"parts":[{"text":"Gemini API"}]},"finishReason":"STOP"}],"usageMetadata":{"promptTokenCount":20,"candidatesTokenCount":5,"totalTokenCount":25}}\n\n'
        )
        opener = _FakeOpener([catalog_resp, _fake_stream_response(sse)])
        adapter = GeminiApiAdapter(opener=opener)
        prof = AccountProfile("ga1", "Gemini Free", ProviderKind.GEMINI_API, BillingMode.FREE_TIER, has_secret=True)
        models = adapter.list_models(prof, "AIzaFakeKey1234567890")
        self.assertEqual([m.id for m in models], ["gemini-2.5-flash"])
        deltas = []
        res = adapter.run_turn(
            prof,
            TurnRequest("ga1", "gemini-2.5-flash", "medium", "sys", "test"),
            secret="AIzaFakeKey1234567890",
            on_event=lambda e: deltas.append(e.text) if e.kind == "text_delta" else None,
        )
        self.assertEqual(res.text, "Merhaba Gemini API")
        self.assertEqual("".join(deltas), "Merhaba Gemini API")
        self.assertEqual(res.usage["total_tokens"], 25)
        self.assertEqual(res.estimated_usd, 0.0)

    def test_anthropic_api_sse_and_dlp_guard(self):
        sse = (
            b'event: message_start\ndata: {"type":"message_start","message":{"id":"msg_1","model":"claude-sonnet-4-6","usage":{"input_tokens":100,"cache_read_input_tokens":20}}}\n\n'
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"thinking_delta","thinking":"dusun"}}\n\n'
            b'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Anthropic OK"}}\n\n'
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":30}}\n\n'
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n'
        )
        opener = _FakeOpener([_fake_stream_response(sse)])
        adapter = AnthropicApiAdapter(opener=opener)
        prof = AccountProfile("aa1", "Claude API", ProviderKind.ANTHROPIC_API, BillingMode.API_BUDGETED, max_daily_usd=5.0, has_secret=True)
        res = adapter.run_turn(prof, TurnRequest("aa1", "claude-sonnet-4-6", "low", "sys", "merhaba"), secret="sk-ant-test-key-1234567890")
        self.assertEqual(res.text, "Anthropic OK")
        self.assertEqual(res.thinking, "dusun")
        self.assertEqual(res.usage["total_tokens"], 130)
        self.assertGreater(res.estimated_usd, 0.0)

        # DLP rejects credential leak before HTTP call
        with self.assertRaises(ProviderBlockedError):
            adapter.run_turn(prof, TurnRequest("aa1", "claude-sonnet-4-6", "default", "sys", "key is sk-proj-1234567890abcdefghij123456"), secret="sk-ant-test-key-1234567890")

    def test_openai_api_responses_sse(self):
        sse = (
            b'data: {"type":"response.output_text.delta","delta":"GPT "}\n\n'
            b'data: {"type":"response.output_text.delta","delta":"Responses OK"}\n\n'
            b'data: {"type":"response.completed","response":{"id":"resp_9","status":"completed","model":"gpt-5.4","usage":{"input_tokens":40,"output_tokens":15,"total_tokens":55,"input_tokens_details":{"cached_tokens":10}}}}\n\n'
        )
        opener = _FakeOpener([_fake_stream_response(sse)])
        adapter = OpenAiApiAdapter(opener=opener)
        prof = AccountProfile("oa1", "OpenAI API", ProviderKind.OPENAI_API, BillingMode.API_BUDGETED, max_daily_usd=5.0, has_secret=True)
        res = adapter.run_turn(prof, TurnRequest("oa1", "gpt-5.4", "medium", "sys", "selam"), secret="sk-test-openai-key-1234567890")
        self.assertEqual(res.text, "GPT Responses OK")
        self.assertEqual(res.session_id, "resp_9")
        self.assertEqual(res.usage["cached_tokens"], 10)

    def test_ollama_local_real_loopback_streaming(self):
        digest_hex = "a" * 64
        tags_body = json.dumps({"models": [{"name": "qwen2.5-coder:7b", "model": "qwen2.5-coder:7b", "digest": digest_hex, "size": 1024, "details": {"format": "gguf"}}]}).encode()
        chat_body = (
            json.dumps({"model": "qwen2.5-coder:7b", "message": {"role": "assistant", "content": "Yerel "}, "done": False}).encode()
            + b"\n"
            + json.dumps({"model": "qwen2.5-coder:7b", "message": {"role": "assistant", "content": "Ollama!"}, "done": True, "done_reason": "stop", "prompt_eval_count": 22, "eval_count": 8}).encode()
            + b"\n"
        )

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(tags_body)

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                self.rfile.read(length)
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                self.wfile.write(chat_body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        th = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        th.start()
        try:
            prof = AccountProfile(
                "ol1",
                "Ollama Local",
                ProviderKind.OLLAMA_LOCAL,
                BillingMode.LOCAL_ZERO_COST,
                base_url=f"http://127.0.0.1:{server.server_port}",
            )
            adapter = OllamaLocalAdapter()
            health = adapter.health_check(prof)
            self.assertTrue(health.ok)
            self.assertEqual(health.models_count, 1)
            chunks = []
            res = adapter.run_turn(
                prof,
                TurnRequest("ol1", "qwen2.5-coder:7b", "default", "sys", "merhaba"),
                on_event=lambda e: chunks.append(e.text) if e.kind == "text_delta" else None,
            )
            self.assertEqual(res.text, "Yerel Ollama!")
            self.assertEqual("".join(chunks), "Yerel Ollama!")
            self.assertEqual(res.usage["total_tokens"], 30)
        finally:
            server.shutdown()
            th.join(timeout=2)


class Phase2ParallelMixedModelOrchestratorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.vault = ProviderVault(self.root / "vault", cipher=_XorCipher())
        self.budget = BudgetGuard(self.root / "budget.sqlite")
        self.addCleanup(self.budget.close)

        self.acc_codex = self.vault.add_account("Codex Sub", ProviderKind.CODEX_CLI, max_concurrency=2)
        self.acc_claude = self.vault.add_account("Claude Sub", ProviderKind.CLAUDE_CLI, max_concurrency=2)
        self.acc_gemini = self.vault.add_account("Gemini Sub", ProviderKind.GEMINI_CLI, max_concurrency=2)
        self.acc_ollama = self.vault.add_account("Ollama Local", ProviderKind.OLLAMA_LOCAL, max_concurrency=2)

    def _make_team(self, skill_content: str | None = None) -> list[AgentBinding]:
        skills = ({"name": "rtl-skill", "content": skill_content, "digest": digest(skill_content)},) if skill_content else ()
        return [
            AgentBinding("mgr", "Yönetici", "Manager", "Yönetim", self.acc_codex.id, "gpt-5.4", "high"),
            AgentBinding("dev", "Geliştirici", "Developer", "Mühendislik", self.acc_claude.id, "sonnet", "high", skills=skills),
            AgentBinding("res", "Araştırmacı", "Researcher", "Araştırma", self.acc_gemini.id, "gemini-2.5-pro", "medium"),
            AgentBinding("qa", "Test Uzmanı", "QA", "Kalite", self.acc_ollama.id, "qwen2.5-coder:7b", "default"),
        ]

    def _consent(self, team: list[AgentBinding]) -> ExecutionConsent:
        return ExecutionConsent(
            allowed_accounts=frozenset(a.account_id for a in team),
            allow_paid_api=False,
            max_calls=30,
            expires_at=time.time() + 600,
            confirmed_by_user=True,
        )

    def test_true_parallel_mixed_model_dag_and_qa_revision_loop(self):
        # Barrier proves Developer (Claude) and Researcher (Gemini) truly run simultaneously!
        parallel_barrier = threading.Barrier(2, timeout=5.0)
        seen_skill_in_dev = []
        streamed = []

        def responder(profile: AccountProfile, req: TurnRequest):
            nid = req.metadata.get("node_id", "")
            rnd = req.metadata.get("round", 0)
            if nid == "plan":
                return json.dumps(
                    {
                        "tasks": [
                            {"id": "dev1", "agent": "dev", "task": "Modülü yaz", "depends_on": []},
                            {"id": "res1", "agent": "res", "task": "Standartları araştır", "depends_on": []},
                            {"id": "qa1", "agent": "qa", "task": "Çıktıları incele", "depends_on": ["dev1", "res1"]},
                        ]
                    }
                )
            if nid == "dev1":
                parallel_barrier.wait()
                seen_skill_in_dev.append("MANDATORY_SKILL_MARKER" in req.prompt)
                return "İlk geliştirme taslağı (bilinçli kenar durum eksik)"
            if nid == "res1":
                parallel_barrier.wait()
                return "Gemini araştırma raporu tamamlandı"
            if nid == "qa1" and rnd == 0:
                return json.dumps(
                    {
                        "decision": "reject",
                        "summary": "Kenar durum testi eksik",
                        "findings": ["Sıfır giriş kontrolü eklenmeli"],
                    }
                )
            if nid == "dev1__r1":
                self.assertIn("Sıfır giriş kontrolü eklenmeli", req.prompt)
                return "Revizyon 1: Sıfır giriş kontrolü eklendi"
            if nid == "qa1__r1":
                return json.dumps({"decision": "approve", "summary": "Tüm bulgular giderildi", "findings": []})
            if nid == "final":
                return "Nihai özet: Karma ekip (GPT+Claude+Gemini+Ollama) revizyonla tamamladı."
            return "ok"

        mock = MockProviderAdapter(responder=responder)
        reg = ProviderRegistry(
            self.vault,
            self.budget,
            adapters={k: mock for k in (ProviderKind.CODEX_CLI, ProviderKind.CLAUDE_CLI, ProviderKind.GEMINI_CLI, ProviderKind.OLLAMA_LOCAL)},
        )
        orch = MultiAgentOrchestrator(self.root / "orch.sqlite", reg)
        self.addCleanup(orch.close)

        team = self._make_team(skill_content="---\nname: rtl-skill\ndescription: test\n---\nMANDATORY_SKILL_MARKER")
        job_id = orch.create_job("SUBÜ ASIC", "Karma ekip paralel modül geliştir", team, max_revisions=2)
        state = orch.run(
            job_id,
            self._consent(team),
            on_stream=lambda jid, nid, aname, ev: streamed.append((nid, aname, ev.kind)),
        )
        self.assertEqual(state, "completed")
        self.assertEqual(seen_skill_in_dev, [True])

        nodes = {n["node_id"]: n for n in orch.nodes(job_id)}
        self.assertEqual(nodes["qa1"]["verdict"], "reject")
        self.assertEqual(nodes["qa1__r1"]["verdict"], "approve")
        self.assertEqual(nodes["final"]["state"], "completed")
        self.assertIn("Karma ekip", nodes["final"]["answer"])
        self.assertTrue(any(kind == "text_delta" for _, _, kind in streamed))

        # Usage summary aggregates across all 4 heterogeneous models
        summary = orch.usage_summary("SUBÜ ASIC")
        self.assertIn("model:gpt-5.4", summary)
        self.assertIn("model:sonnet", summary)
        self.assertIn("model:gemini-2.5-pro", summary)
        self.assertIn("model:qwen2.5-coder:7b", summary)

    def test_per_account_quota_isolation_and_resume(self):
        fail_claude_once = {"flag": True}

        def responder(profile: AccountProfile, req: TurnRequest):
            nid = req.metadata.get("node_id", "")
            if nid == "plan":
                return json.dumps(
                    {
                        "tasks": [
                            {"id": "dev1", "agent": "dev", "task": "Kod yaz", "depends_on": []},
                            {"id": "res1", "agent": "res", "task": "Araştır", "depends_on": []},
                            {"id": "qa1", "agent": "qa", "task": "İncele", "depends_on": ["dev1", "res1"]},
                        ]
                    }
                )
            if nid == "dev1" and fail_claude_once["flag"]:
                fail_claude_once["flag"] = False
                raise ProviderQuotaError("Claude kotası doldu", reason="claude_quota", retryable=True, reset_at=int(time.time()) + 300)
            if nid == "qa1":
                return json.dumps({"decision": "approve", "summary": "OK", "findings": []})
            return f"Tamam: {nid}"

        mock = MockProviderAdapter(responder=responder)
        reg = ProviderRegistry(
            self.vault,
            self.budget,
            adapters={k: mock for k in (ProviderKind.CODEX_CLI, ProviderKind.CLAUDE_CLI, ProviderKind.GEMINI_CLI, ProviderKind.OLLAMA_LOCAL)},
        )
        orch = MultiAgentOrchestrator(self.root / "orch.sqlite", reg)
        self.addCleanup(orch.close)

        team = self._make_team()
        job_id = orch.create_job("P", "Kota izolasyon testi", team)
        st1 = orch.run(job_id, self._consent(team))
        self.assertEqual(st1, "quota_paused")

        # Gemini researcher completed independently while Claude dev paused!
        nodes_mid = {n["node_id"]: n for n in orch.nodes(job_id)}
        self.assertEqual(nodes_mid["res1"]["state"], "completed")
        self.assertEqual(nodes_mid["dev1"]["state"], "quota_paused")
        self.assertEqual(nodes_mid["qa1"]["state"], "ready")

        # Resume paused quota account -> completes without re-running Gemini researcher!
        resumed = orch.resume_quota_paused(job_id, self.acc_claude.id)
        self.assertEqual(resumed, 1)
        st2 = orch.run(job_id, self._consent(team))
        self.assertEqual(st2, "completed")
        res1_calls = [c for c in mock.calls if c["metadata"].get("node_id") == "res1"]
        self.assertEqual(len(res1_calls), 1)

    def test_qa_stall_detection_stops_infinite_revisions(self):
        def responder(profile: AccountProfile, req: TurnRequest):
            nid = req.metadata.get("node_id", "")
            if nid == "plan":
                return json.dumps({"tasks": [{"id": "d1", "agent": "dev", "task": "Yaz"}, {"id": "q1", "agent": "qa", "task": "Kontrol"}]})
            if nid.startswith("q1"):
                return json.dumps({"decision": "reject", "summary": "Aynı hata", "findings": ["Aynı eksik devam ediyor"]})
            return "Düzeltme denemesi"

        mock = MockProviderAdapter(responder=responder)
        reg = ProviderRegistry(
            self.vault,
            self.budget,
            adapters={k: mock for k in (ProviderKind.CODEX_CLI, ProviderKind.CLAUDE_CLI, ProviderKind.GEMINI_CLI, ProviderKind.OLLAMA_LOCAL)},
        )
        orch = MultiAgentOrchestrator(self.root / "orch.sqlite", reg)
        self.addCleanup(orch.close)
        team = self._make_team()
        job_id = orch.create_job("P", "Stall testi", team, max_revisions=5)
        st = orch.run(job_id, self._consent(team))
        self.assertEqual(st, "needs_review")
        self.assertEqual(orch.get_job(job_id)["round"], 1)  # Stopped at round 1 instead of looping to 5

    def test_crash_recovery_marks_inflight_uncertain_no_replay(self):
        reg = ProviderRegistry(self.vault, self.budget)
        orch = MultiAgentOrchestrator(self.root / "orch.sqlite", reg)
        self.addCleanup(orch.close)
        team = [AgentBinding("solo", "Tek", "Developer", "Mühendislik", "mock-local", "mock-coder")]
        job_id = orch.create_job("P", "Çökme kurtarma", team)
        with orch.tx():
            orch.db.execute("UPDATE dag_job SET state='running' WHERE id=?", (job_id,))
            orch.db.execute("UPDATE dag_node SET state='running' WHERE job_id=? AND node_id='single'", (job_id,))
            orch.db.execute("INSERT INTO dag_claim VALUES(?,?,?)", (job_id, "single", int(time.time())))
        recovered = orch.recover()
        self.assertEqual(recovered, 1)
        self.assertEqual(orch.get_job(job_id)["state"], "uncertain")
        self.assertEqual(orch.nodes(job_id)[0]["state"], "uncertain")

    def test_dag_plan_rejects_cycles(self):
        team = self._make_team()
        cyclic = json.dumps(
            {
                "tasks": [
                    {"id": "a", "agent": "dev", "task": "1", "depends_on": ["b"]},
                    {"id": "b", "agent": "res", "task": "2", "depends_on": ["a"]},
                ]
            }
        )
        with self.assertRaisesRegex(ValueError, "döngüsel"):
            parse_dag_plan(cyclic, team)

    def test_qa_verdict_parser(self):
        v = parse_qa_verdict('```json\n{"decision":"reject","summary":"bad","findings":["f1","f2"]}\n```')
        self.assertEqual(v["decision"], "reject")
        self.assertEqual(v["findings"], ["f1", "f2"])

    def test_auto_planner_cross_model_skills_locks_and_artifact_publish(self):
        from polyoffice.demo import DemoOffice

        office = DemoOffice(self.root / "demo.sqlite")
        self.addCleanup(office.close)
        office.create_project("ASIC")
        office.seed_base("ASIC")
        office.db.execute(
            "CREATE TABLE IF NOT EXISTS ui_multimodel_binding(agent TEXT PRIMARY KEY, account_id TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL)"
        )
        approved = ensure_sample_skills_approved(office, "ASIC")
        self.assertGreaterEqual(approved, 10)

        acc_agy = self.vault.add_account("Antigravity Neon", ProviderKind.ANTIGRAVITY_CLI, default_model="gemini-4-neon-high")
        acc_paid = self.vault.add_account(
            "Paid Claude API",
            ProviderKind.ANTHROPIC_API,
            billing_mode=BillingMode.API_BUDGETED,
            secret="sk-ant-test-secret-00000000000",
            max_daily_usd=5.0,
        )
        accounts = self.vault.list_accounts()

        # 1) Deterministic planner chooses best non-paid models, cross-model QA, and RTL skills
        draft = plan_deterministic(
            office,
            "ASIC",
            "Verilog RTL UART modulu gelistir ve testbench ile dogrula",
            accounts=accounts,
            allow_paid_api=False,
        )
        all_members = [draft.manager, *draft.members]
        # Paid API must NOT be selected when allow_paid_api=False
        self.assertTrue(all(m.account_id != acc_paid.id for m in all_members))
        dev = next(m for m in draft.members if m.role == "Developer")
        qa = next(m for m in draft.members if m.role == "QA")
        self.assertIn("rtl-designer", dev.skills)
        self.assertIn("testbench-engineer", qa.skills)
        # Cross-model QA diversity: QA picks a different provider family than Developer
        acc_map = {a.id: a for a in accounts}
        self.assertNotEqual(acc_map[dev.account_id].family, acc_map[qa.account_id].family)

        # 2) Manager AI planner + direct prebuilt DAG execution + 20KB multi-file artifact staging & publish
        big_code = "# Auto-generated controller\n" + ("VALUE = 42\n" * 1800)  # > 19 KB (> old 6 KB cap!)
        self.assertGreater(len(big_code.encode("utf-8")), 18_000)

        def ai_responder(profile: AccountProfile, req: TurnRequest):
            if req.metadata.get("kind") == "auto_plan":
                return json.dumps(
                    {
                        "rationale": "Neon yönetici, Codex geliştirici, Claude QA seçildi.",
                        "team": [
                            {"id": "dev1", "name": "RTL Dev", "role": "Developer", "account_id": self.acc_codex.id, "model": "gpt-5.4", "effort": "high", "skills": ["implementation-engineer", "rtl-designer"]},
                            {"id": "qa1", "name": "QA Denetci", "role": "QA", "account_id": self.acc_claude.id, "model": "sonnet", "effort": "high", "skills": ["qa-bug-hunter"]},
                        ],
                        "tasks": [
                            {"id": "code1", "member": "dev1", "task": "Kontrol modulu yaz", "depends_on": []},
                            {"id": "verify1", "member": "qa1", "task": "Incele", "depends_on": ["code1"]},
                        ],
                    }
                )
            nid = req.metadata.get("node_id", "")
            if nid == "code1":
                return f"Modül oluşturuldu.\n<<<FILE: src/controller.py>>>\n{big_code}\n<<<END_FILE>>>\n<<<FILE: tests/test_ctrl.py>>>\nassert True\n<<<END_FILE>>>"
            if nid == "verify1":
                return json.dumps({"decision": "approve", "summary": "2 dosya temiz", "findings": []})
            return "Nihai sentez tamamlandı."

        mock = MockProviderAdapter(responder=ai_responder)
        reg = ProviderRegistry(
            self.vault,
            self.budget,
            adapters={k: mock for k in (ProviderKind.ANTIGRAVITY_CLI, ProviderKind.CODEX_CLI, ProviderKind.CLAUDE_CLI, ProviderKind.GEMINI_CLI, ProviderKind.OLLAMA_LOCAL)},
        )
        consent = ExecutionConsent(
            allowed_accounts=frozenset({acc_agy.id, self.acc_codex.id, self.acc_claude.id}),
            allow_paid_api=False,
            max_calls=20,
            expires_at=time.time() + 600,
            confirmed_by_user=True,
        )
        ai_draft = plan_with_manager_ai(
            office,
            reg,
            "ASIC",
            "Python kontrol modulu yaz",
            consent,
            accounts=accounts,
            manager_choice=(acc_agy.id, "gemini-4-neon-high", "high"),
            allow_paid_api=False,
        )
        self.assertEqual(ai_draft.source, "manager_ai")
        bindings, prebuilt = materialize_plan(office, "ASIC", ai_draft)
        orch = MultiAgentOrchestrator(self.root / "orch_plan.sqlite", reg)
        self.addCleanup(orch.close)
        job_id = orch.create_job("ASIC", ai_draft.goal, bindings, prebuilt_tasks=prebuilt)
        self.assertEqual(orch.run(job_id, consent), "completed")

        # Verify >18KB artifact + second file captured, diffed, and published atomically
        arts = orch.artifacts(job_id)
        self.assertEqual([a["path"] for a in arts], ["src/controller.py", "tests/test_ctrl.py"])
        ws = Workspace(self.root / "ws", lambda p: p == "ASIC")
        diff_txt = orch.artifact_diff(job_id, "src/controller.py", ws, "ASIC")
        self.assertIn("VALUE = 42", diff_txt)
        written = orch.publish_artifacts(job_id, ["src/controller.py", "tests/test_ctrl.py"], ws, "ASIC")
        self.assertEqual(written, ["src/controller.py", "tests/test_ctrl.py"])
        self.assertEqual(ws.read("ASIC", "src/controller.py")[0], big_code)
        self.assertEqual(ws.read("ASIC", "tests/test_ctrl.py")[0], "assert True")


@unittest.skipUnless(os.environ.get("POLYOFFICE_UI_TEST") == "1", "Opt-in: desktop display required")
class MultiModelUiTests(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from polyoffice.demo import DemoOffice
        from polyoffice.desktop import Desktop

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = tk.Tk()
        self.app = Desktop(self.root, DemoOffice(Path(self.tmp.name) / "ui.sqlite"), enable_accounts=False)
        self.root.update()
        self.addCleanup(self.app.close)

    def test_multimodel_ui_zero_button_clipping_and_auto_plan_execution(self):
        a = self.app
        a.open_page("multimodel")
        panel = a.multimodel_panel

        # Verify ZERO horizontal clipping of ANY WrapToolbar button across all 3 views & window sizes
        for width, height in ((1280, 720), (1050, 620)):
            self.root.geometry(f"{width}x{height}+0+0")
            for view_key, toolbars in (
                ("plan", (panel.plan_toolbar, panel.team_toolbar, panel.dag_toolbar)),
                ("live", (panel.live_toolbar,)),
                ("providers", (panel.cli_toolbar, panel.acc_toolbar)),
            ):
                panel.show_view(view_key)
                self.root.update()
                panel.relayout_toolbars()
                self.root.update()
                for tb in toolbars:
                    tb_w = tb.winfo_width()
                    self.assertGreater(tb_w, 100)
                    for btn in tb._items:
                        bx = btn.winfo_x()
                        bw = btn.winfo_width()
                        self.assertGreaterEqual(bx, 0, f"Negative x in {view_key} at {width}x{height}")
                        self.assertLessEqual(
                            bx + bw,
                            tb_w + 3,
                            f"Button clipped in {view_key} at {width}x{height}: {bx}+{bw} > {tb_w}",
                        )

        # End-to-end UI flow: local smart plan -> start prebuilt parallel DAG -> verify completion
        panel.show_view("plan")
        self.root.update()
        panel.goal_text.insert("1.0", "Python modulu gelistir ve test et")
        panel.run_local_planner()
        self.assertIsNotNone(panel.current_draft)
        self.assertGreaterEqual(len(panel.team_tree.get_children()), 2)
        self.assertGreaterEqual(len(panel.dag_tree.get_children()), 1)

        panel.start_plan()
        panel.thread.join(timeout=8)
        panel.poll()
        self.root.update()
        self.assertEqual(panel.switcher.current, "live")
        self.assertGreaterEqual(len(panel.node_tree.get_children()), 2)
        self.assertIn("SİMÜLASYON", panel.stream_log.get("1.0", "end"))


if __name__ == "__main__":
    unittest.main()
