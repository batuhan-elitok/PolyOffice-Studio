"""Opt-in installed App Server test. The Responses service runs on 127.0.0.1."""
import json
import os
import shutil
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from polyoffice import plan
from polyoffice.conversations import Office
from polyoffice.provider import Availability


@unittest.skipUnless(os.environ.get("POLYOFFICE_LOOPBACK_TEST") == "1" and shutil.which("codex"),
                     "Opt-in: installed Codex and loopback sockets required")
class AppServerIntegration(unittest.TestCase):
    def test_conversation_after_process_restart(self):
        calls = []
        class Responses(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                if self.path != "/v1/responses" or self.headers.get("Authorization") != "Bearer fixture-only":
                    self.send_error(404)
                    return
                calls.append(body)
                n = len(calls)
                item = {"id": "msg-" + str(n), "type": "message", "role": "assistant",
                        "content": [{"type": "output_text", "text": "fixture-answer-" + str(n)}]}
                response = {"id": "resp-" + str(n), "object": "response", "status": "completed",
                            "output": [item], "usage": {"input_tokens": 8, "output_tokens": 2, "total_tokens": 10}}
                events = [
                    {"type": "response.created", "response": {"id": response["id"], "status":"in_progress"}},
                    {"type": "response.output_item.added", "output_index": 0, "item": {**item, "content":[]}},
                    {"type": "response.output_text.delta", "item_id":item["id"], "output_index":0,
                     "content_index":0, "delta":item["content"][0]["text"]},
                    {"type": "response.output_item.done", "output_index":0, "item":item},
                    {"type": "response.completed", "response":response},
                ]
                payload = "".join("event: " + e["type"] + "\ndata: " + json.dumps(e) + "\n\n" for e in events).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Responses) as http:
            worker = Thread(target=http.serve_forever, daemon=True)
            worker.start()
            try:
                self.exercise(Path(tmp), http.server_port, calls)
            finally:
                http.shutdown()
                worker.join(3)

    def exercise(self, root, port, calls):
        from contextlib import closing
        with closing(Office(root / "sessions.sqlite")) as office:
            account = str(uuid4())
            session = office.new_session("chatgpt-plan", account, "p", "d", "a", "gpt-6.2-sol", "low")
            record = dict(client="fixture-client", subject="fixture-subject", access="fixture-only",
                          expires=time.time()+300,
                          scope="chatgpt.tokens.use.direct resource.invoke")
            policy = Mock()
            policy.read.return_value = plan.PlanPolicy(account, record["client"], time.time()+300, True, Availability(True))
            from polyoffice.spending import BoundPlanPolicy
            policy.read_bound.side_effect = lambda identity, route: BoundPlanPolicy(identity, route, time.time()+300, True, True)
            with patch.object(plan, "RESOURCE", f"http://127.0.0.1:{port}/v1"), \
                 patch.object(plan, "credentials", return_value=record), \
                 patch.object(plan.SubscriptionProvider, "models", return_value={"gpt-6.2-sol"}):
                threads = []
                for prompt in ("fixture-first-question", "fixture-followup"):
                    with closing(plan.SubscriptionProvider(None, root, policy)) as provider:
                        op = office.queue(session, "fixture-task", prompt)
                        provider.approve_trial(office, op)
                        self.assertEqual(office.step(op, provider), "completed")
                        threads.append(office.context(op)["thread"])
                self.assertEqual(threads[0], threads[1])
                self.assertEqual(len(calls), 2)
                self.assertEqual([r["answer"] for r in office.history(session)],
                                 ["fixture-answer-1", "fixture-answer-2"])
                self.assertIn(b"fixture-answer-1", calls[1])
                self.assertEqual(office.totals("project")["p"]["totalTokens"],
                                 {"reported": 20, "unknown_turns": 0})
                # Simulate losing the final local commit after a persisted turn acknowledgement.
                office.db.execute("UPDATE chat_turn SET state='uncertain',answer=NULL,usage=NULL WHERE id=?", (op,))
                with closing(plan.SubscriptionProvider(None, root, policy)) as provider:
                    self.assertEqual(office.reconcile(op, provider), "completed")
                self.assertEqual(office.history(session)[-1]["answer"], "fixture-answer-2")
                self.assertEqual(len(calls), 2)
