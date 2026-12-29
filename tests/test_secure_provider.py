"""Regressions for credential binding and the offline Windows probe."""
import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from polyoffice import plan
from polyoffice.conversations import BeforeSend, Blocked
from polyoffice.provider import Availability
from polyoffice.spending import BoundPlanPolicy, PlanIdentity, PlanPolicy, PublishedPolicy, require_bound_policy
from polyoffice.windows_isolation import check_input_tree, sandbox_config, sandbox_prefix


class PlanAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.deadline = time.time() + 60
        self.route = "http://127.0.0.1:8000/v1"
        self.session = {"account": "test-account", "id": "test-session", "model": "test-model", "effort": "low"}
        self.operation = {"session": self.session["id"], "approved_until": self.deadline}
        self.record = {"access": "fixture-access", "subject": "fixture-subject", "client": "fixture-client",
                       "scope": "chatgpt.tokens.use.direct resource.invoke", "expires": self.deadline}
        self.identity = PlanIdentity.from_record(self.session["account"], self.record)
        self.policy = BoundPlanPolicy(self.identity, self.route, self.deadline, True, True)
        self.source = Mock()
        self.source.read.return_value = PlanPolicy(self.identity.account, self.identity.client, self.deadline,
                                                  True, Availability(True))
        self.source.read_bound.return_value = self.policy
        self.provider = plan.SubscriptionProvider(None, Path("."), self.source)
        self.rpc = Mock(resource=self.route)
        self.provider.rpc = self.rpc
        self.provider.binding = (self.session["id"], self.identity, "fixture-thread",
                                 self.session["model"], self.session["effort"], self.route)

    def test_published_policy_refuses(self):
        with self.assertRaisesRegex(PermissionError, "unverified"):
            require_bound_policy(PublishedPolicy(), self.identity, self.route, self.deadline, self.deadline)

    def test_account_subject_client_and_credential_are_bound(self):
        variants = (
            replace(self.identity, account="other-account"),
            replace(self.identity, subject="other-subject"),
            replace(self.identity, client="other-client"),
            replace(self.identity, access_digest="other-digest"),
        )
        for identity in variants:
            self.source.read_bound.return_value = replace(self.policy, identity=identity)
            with self.subTest(identity=identity), self.assertRaises(PermissionError):
                require_bound_policy(self.source, self.identity, self.route, self.deadline, self.deadline)

    def test_credits_and_included_capacity_require_exact_true(self):
        for policy in (replace(self.policy, credits_disabled=False),
                       replace(self.policy, credits_disabled=1),
                       replace(self.policy, included_capacity=None),
                       replace(self.policy, included_capacity=False),
                       replace(self.policy, route="http://127.0.0.1:8001/v1")):
            self.source.read_bound.return_value = policy
            with self.subTest(policy=policy), self.assertRaises(PermissionError):
                require_bound_policy(self.source, self.identity, self.route, self.deadline, self.deadline)

    def test_proof_credential_and_approval_expire_independently(self):
        for policy_margin, credential_margin, approval_margin in ((0, 60, 60), (60, 0, 60), (60, 60, 0)):
            now = time.time()
            self.source.read_bound.return_value = replace(self.policy, expires=now + policy_margin)
            with self.assertRaisesRegex(PermissionError, "expired"):
                require_bound_policy(self.source, self.identity, self.route, now + credential_margin, now + approval_margin)

    def test_real_route_refuses_before_credentials_or_rpc_even_with_policy(self):
        with patch.object(plan, "credentials") as credentials:
            with self.assertRaisesRegex(Blocked, "dispatch_locked"):
                self.provider.open_thread(self.session, False)
            with self.assertRaisesRegex(BeforeSend, "dispatch_locked"):
                self.provider.run(self.session, self.operation, "fixture-thread", "fixture", Mock())
        credentials.assert_not_called()
        self.rpc.call.assert_not_called()

    def test_default_rpc_refuses_turn_without_writing_to_process(self):
        rpc = object.__new__(plan.PlanRPC)
        rpc.resource = None
        with patch.object(rpc, "send") as send, self.assertRaisesRegex(BeforeSend, "dispatch_locked"):
            rpc.call("turn/start", {})
        send.assert_not_called()

    def test_rotated_credential_between_thread_and_turn_is_blocked(self):
        with patch.object(plan, "RESOURCE", "http://127.0.0.1:8000/v1"), \
             patch.object(plan, "credentials", return_value={**self.record, "access": "other-fixture"}), \
             self.assertRaisesRegex(BeforeSend, "session_binding_changed"):
            self.provider.run(self.session, self.operation, "fixture-thread", "fixture", Mock())
        self.rpc.call.assert_not_called()
        self.assertIsNone(self.provider.binding)

    def test_stale_credit_proof_stops_before_rpc_despite_valid_local_policy(self):
        self.source.read_bound.return_value = replace(self.policy, credits_disabled=False)
        with patch.object(plan, "RESOURCE", "http://127.0.0.1:8000/v1"), \
             patch.object(plan, "credentials", return_value=self.record), \
             self.assertRaisesRegex(BeforeSend, "bound_plan_policy"):
            self.provider.run(self.session, self.operation, "fixture-thread", "fixture", Mock())
        self.rpc.call.assert_not_called()

    def test_mismatched_route_stops_before_rpc(self):
        with patch.object(plan, "RESOURCE", "http://127.0.0.1:8001/v1"), \
             patch.object(plan, "credentials", return_value=self.record), \
             self.assertRaisesRegex(BeforeSend, "session_binding_changed"):
            self.provider.run(self.session, self.operation, "fixture-thread", "fixture", Mock())
        self.rpc.call.assert_not_called()

    def test_only_numeric_local_fixture_endpoint_is_allowed(self):
        self.assertTrue(plan._loopback_fixture("http://127.0.0.1:8000/v1"))
        for route in ("https://api.openai.com/v1", "http://localhost:8000/v1",
                      "http://user@127.0.0.1:8000/v1", "http://127.0.0.1:8000/v1?q=a",
                      "http://127.0.0.1:65536/v1", "http://127.0.0.1:8000/v2"):
            with self.subTest(route=route):
                self.assertFalse(plan._loopback_fixture(route))


class IsolationConfigurationTests(unittest.TestCase):
    def test_deny_by_default_with_no_network_or_legacy_fallback(self):
        import tomllib
        with tempfile.TemporaryDirectory() as root:
            home = Path(root)
            config = tomllib.loads(sandbox_config(home, (home / "runtime",)))
            self.assertEqual(config["windows"]["sandbox"], "mxc")
            rules = config["permissions"]["polyoffice-offline"]
            self.assertEqual(rules["filesystem"][":root"], "deny")
            self.assertEqual(rules["filesystem"][":workspace_roots"]["."], "read")
            self.assertFalse(rules["network"]["enabled"])
            self.assertIn("--include-managed-config", sandbox_prefix("codex.exe", home))

    def test_input_rejects_hardlink_even_inside_project(self):
        with tempfile.TemporaryDirectory() as root:
            project = Path(root) / "project"
            project.mkdir()
            original = Path(root) / "fixture.txt"
            original.write_text("fixture", encoding="ascii")
            check_input_tree(project)
            try:
                os.link(original, project / "fixture.txt")
            except OSError:
                self.skipTest("Hardlinks unavailable")
            with self.assertRaisesRegex(ValueError, "input_hardlink"):
                check_input_tree(project)

    def test_input_rejects_symlink_without_following(self):
        with tempfile.TemporaryDirectory() as root:
            project = Path(root) / "project"
            project.mkdir()
            original = Path(root) / "fixture.txt"
            original.write_text("fixture", encoding="ascii")
            try:
                (project / "fixture.txt").symlink_to(original)
            except OSError:
                self.skipTest("Symlink permission unavailable")
            with self.assertRaisesRegex(ValueError, "input_reparse_point"):
                check_input_tree(project)

