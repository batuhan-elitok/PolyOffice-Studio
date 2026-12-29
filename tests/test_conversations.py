import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from polyoffice.conversations import Blocked, MissingThread, Office, Result
from polyoffice.plan import PlanPolicy, SubscriptionProvider
from polyoffice.provider import Availability, QuotaReached


class FixtureProvider:
    name = "fixture"

    def __init__(self):
        self.status = Availability(True)
        self.threads = {}
        self.calls = []

    def available(self, session):
        return self.status

    def preflight(self, session, operation):
        pass

    def open_thread(self, session, resume):
        if resume:
            thread = session["thread"]
            if thread not in self.threads:
                raise MissingThread()
            return thread
        thread = str(uuid4())
        self.threads[thread] = 0
        return thread

    def run(self, session, operation, thread, prompt, on_started):
        self.calls.append((thread, prompt))
        self.threads[thread] += 7
        turn = str(uuid4())
        on_started(turn)
        return Result(turn, "completed", "answer-" + operation["prompt"],
                      {"totalTokens": self.threads[thread]})


class Chats(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "office.sqlite"
        self.office = Office(self.path)
        self.addCleanup(lambda: self.office.close())
        self.p = FixtureProvider()

    def session(self, agent="alice", account="a"):
        return self.office.new_session("fixture", account, "project", "QA", agent, "test-model", "low")

    def test_restart_fallback_scope_and_dimensions(self):
        a, b = self.session(), self.session("bob")
        for session, prompt in ((a, "alpha"), (b, "beta")):
            self.office.step(self.office.queue(session, "task", prompt), self.p)
        self.office.close()
        self.office = Office(self.path)
        self.office.step(self.office.queue(a, "task", "second"), self.p)
        self.assertEqual(self.p.calls[0][0], self.p.calls[2][0])
        self.p.threads.clear()
        op = self.office.queue(a, "task", "recover")
        self.office.step(op, self.p)
        self.office.step(op, self.p)
        self.assertEqual(len(self.p.calls), 4)
        self.assertIn("answer-alpha", self.p.calls[-1][1])
        self.assertNotIn("beta", self.p.calls[-1][1])
        self.assertNotEqual(self.p.calls[-1][0], self.p.calls[0][0])
        for dimension, group, total in (("account","a",28), ("project","project",28),
                ("agent",self.office.context(op)["agent"],21), ("department","QA",28), ("task","task",28)):
            sums = self.office.totals(dimension)[group]
            self.assertEqual(sums["totalTokens"], {"reported": total, "unknown_turns": 0})
            self.assertIsNone(sums["inputTokens"]["reported"])

    def test_reset_and_confirmed_capacity(self):
        a, b = self.session(), self.session(account="different")
        self.p.status = Availability(False, 10)
        one, two = self.office.queue(a, "1", "A"), self.office.queue(b, "2", "B")
        self.assertEqual(self.office.step(one, self.p, 1), "quota_paused")
        self.p.status = Availability(True)
        self.assertEqual(self.office.tick(self.p, 2), {two: "completed"})
        self.p.status = Availability(None)
        self.assertEqual(self.office.tick(self.p, 10), {one: "quota_paused"})
        self.p.status = Availability(True)
        self.assertEqual(self.office.tick(self.p, 39), {})
        self.assertEqual(self.office.tick(self.p, 40), {one: "completed"})

    def test_lost_ack_never_resent(self):
        a = self.session()
        op = self.office.queue(a, "t", "message")
        with patch.object(self.p, "run", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            self.office.step(op, self.p)
        self.assertEqual(self.office.step(op, self.p), "uncertain")
        self.assertEqual(self.office.tick(self.p), {})
        self.assertEqual(self.office.history(a), [])

    def test_quota_refusal_before_ack_is_retryable(self):
        a = self.session()
        op = self.office.queue(a, "t", "message")
        with patch.object(self.p, "run", side_effect=QuotaReached(10)):
            self.assertEqual(self.office.step(op, self.p, 1), "quota_paused")
        self.assertEqual(self.office.tick(self.p, 9), {})
        self.assertEqual(self.office.tick(self.p, 10), {op: "completed"})
        self.assertEqual(len(self.p.calls), 1)

    def test_switch_does_not_move_previous_session(self):
        a, b = self.session(account="old"), self.session(account="new")
        old = self.office.queue(a, "task", "old")
        new = self.office.queue(b, "task", "new")
        self.office.step(new, self.p)
        self.assertEqual(self.office.context(old)["account"], "old")
        self.assertEqual(self.office.context(old)["agent"], self.office.context(new)["agent"])
        self.assertEqual(self.office.history(a), [])
        self.assertEqual(self.office.totals("account").keys(), {"new"})


class Spending(unittest.TestCase):
    def setUp(self):
        self.p = SubscriptionProvider(None, Path("."))
        self.s = {"account": "a", "id": "s"}
        self.op = {"approved_until": time.time() + 100}
        self.record = {"client":"c", "access":"fake", "scope":"resource.invoke chatgpt.tokens.use.direct"}

    def test_no_evidence_no_dispatch_even_with_approval(self):
        self.p.rpc = Mock()
        rpc = self.p.rpc
        with patch("polyoffice.plan.credentials", return_value=self.record), self.assertRaises(Blocked):
            self.p.run(self.s, self.op, "thread", "message", Mock())
        rpc.call.assert_not_called()

    def test_expired_mismatched_or_ambiguous_evidence(self):
        now = time.time()
        for account, client, expiry, disabled in (("b","c",now+30,True), ("a","x",now+30,True),
                ("a","c",now-1,True), ("a","c",now+30,None), ("a","c",now+30,False)):
            self.p.policies = Mock()
            self.p.policies.read.return_value = PlanPolicy(account, client, expiry, disabled, Availability(True))
            with patch("polyoffice.plan.credentials", return_value=self.record), self.assertRaises(Blocked):
                self.p.preflight(self.s, self.op)

    def test_scope_and_operation_consent_independent(self):
        self.p.policies = Mock()
        self.p.policies.read.return_value = PlanPolicy("a","c",time.time()+60,True,Availability(True))
        with patch("polyoffice.plan.credentials", return_value={**self.record,"scope":"openid"}), \
             self.assertRaisesRegex(Blocked, "permission"):
            self.p.preflight(self.s, self.op)
        with patch("polyoffice.plan.credentials", return_value=self.record), \
             self.assertRaisesRegex(Blocked, "approval"):
            self.p.preflight(self.s, {"approved_until": None})
