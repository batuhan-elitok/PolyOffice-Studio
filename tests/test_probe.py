import io
import json
import unittest
from types import SimpleNamespace

from polyoffice.codex_probe import Client, METHODS, RpcFault, limit_fields
from polyoffice.turn_evidence import TurnEvidence


class Probe(unittest.TestCase):
    def test_rpc_allowlist_excludes_inference_login_and_spending(self):
        self.assertEqual(METHODS, {"initialize", "account/read", "account/rateLimits/read",
                                   "model/list", "thread/start", "thread/resume"})
        pipes = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO())
        client = Client(pipes)
        for method in ("turn/start", "account/login/start", "account/rateLimitResetCredit/consume"):
            with self.subTest(method=method), self.assertRaises(ValueError):
                client.call(method, {})
        self.assertEqual(pipes.stdin.getvalue(), b"")

    def test_unsolicited_request_denied_and_error_sanitized(self):
        frames = [
            {"id": 1, "method": "item/commandExecution/requestApproval", "params": {}},
            {"id": 1, "error": {"code": -32600, "message": "private detail"}},
        ]
        pipes = SimpleNamespace(stdin=io.BytesIO(), stdout=io.BytesIO(
            b"".join(json.dumps(frame).encode() + b"\n" for frame in frames)))
        with self.assertRaisesRegex(RpcFault, "^-32600$"):
            Client(pipes).call("model/list", {})
        reply = json.loads(pipes.stdin.getvalue().splitlines()[1])
        self.assertEqual(reply["error"]["code"], -32601)

    def test_absent_windows_remain_unknown(self):
        windows = limit_fields({"rateLimits": {"primary": {"usedPercent": 0}}})
        self.assertEqual(windows["primary"]["usedPercent"], 0)
        self.assertIsNone(windows["primary"]["resetsAt"])
        self.assertTrue(all(value is None for value in windows["secondary"].values()))

    def test_parallel_streams_and_terminal_status(self):
        a, b = TurnEvidence("a", "turn1"), TurnEvidence("b", "turn2")
        events = [
            ("item/agentMessage/delta", {"threadId": "a", "turnId": "turn1", "delta": "hello"}),
            ("thread/tokenUsage/updated", {"threadId": "a", "turnId": "old", "tokenUsage": {}}),
            ("turn/completed", {"threadId": "b", "turn": {"id": "turn2", "status": "interrupted"}}),
            ("turn/completed", {"threadId": "a", "turn": {"id": "turn1", "status": "completed"}}),
        ]
        for method, params in events:
            for evidence in (a, b):
                evidence.observe({"method": method, "params": params})
        self.assertTrue(a.saw_text_delta)
        self.assertFalse(b.saw_text_delta)
        self.assertEqual((a.terminal_status, b.terminal_status), ("completed", "interrupted"))
        self.assertEqual(a.usage, {})

    def test_token_snapshots_not_double_counted(self):
        evidence = TurnEvidence("a", "1")
        event = {"method": "thread/tokenUsage/updated", "params": {
            "threadId": "a", "turnId": "1", "tokenUsage": {"last": {"inputTokens": 7}}}}
        evidence.observe(event)
        evidence.observe(event)
        self.assertEqual(evidence.usage["inputTokens"], 7)
        self.assertIsNone(evidence.usage["totalTokens"])
