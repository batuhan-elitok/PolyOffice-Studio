"""Cross-branch checks using only synthetic provider replies and temporary state."""
import unittest

from polyoffice.agent_tools import sha
from polyoffice.live_management import apply
from polyoffice.live_office import LiveOffice
from polyoffice.live_runtime import LiveBlocked
from tests import test_audit_v0997_antigravity as antigravity
from tests import test_live_management as management
from tests.test_agent_tools import review_team
from tests.test_cli_runtime import ACCOUNT, consent


class ResumedCandidateSecurityTests(unittest.TestCase):
    def setUp(self):
        self.fixture = antigravity.SliceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def test_new_consent_cannot_change_paused_jobs_bound_provider_account(self):
        fixture = self.fixture
        job = fixture.candidate()
        runtime, transport, metadata = fixture.scripted(fixture.outputs())
        self.assertEqual(fixture.o.run(job, runtime, consent(6)), "paused")
        fixture.o.close()
        fixture.o = LiveOffice(fixture.path)
        fixture.o.resume(job)
        wrong = consent(1)
        wrong.quota_account_tag = "0" * 64
        self.assertEqual(fixture.o.run(job, runtime, wrong), "paused")
        self.assertEqual(transport.call_count, 6)
        self.assertEqual(metadata.call_count, 12)
        self.assertEqual(fixture.o.steps(job)[-1]["state"], "ready")
        self.assertEqual(wrong.calls, 1)
        fixture.o.resume(job)
        self.assertEqual(fixture.o.run(job, runtime, consent(1)), "completed")
        self.assertEqual(transport.call_count, 7)

    def test_changed_reference_during_slice_pause_disallows_zip_after_resume(self):
        fixture = self.fixture
        workspace = fixture.ws
        workspace.create("p", "reference.py")
        workspace.save("p", "reference.py", "x=1", sha(""))
        job = fixture.o.create("p", ACCOUNT, "two files", review_team(),
                               tool_files={"reference.py": "x=1"}, max_turns=18)
        runtime, transport, _ = fixture.scripted(fixture.outputs())
        self.assertEqual(fixture.o.run(job, runtime, consent(6)), "paused")
        workspace.save("p", "reference.py", "x=2", sha("x=1"))
        fixture.o.close()
        fixture.o = LiveOffice(fixture.path)
        fixture.o.resume(job)
        self.assertEqual(fixture.o.run(job, runtime, consent(1)), "completed")
        self.assertTrue(fixture.o.stage.qa_status(job)["approved"])
        with self.assertRaisesRegex(ValueError, "referansı"):
            fixture.o.stage.export_candidate(job, "p", workspace)
        self.assertFalse(workspace.path("p", "a.py").exists())
        self.assertFalse(workspace.path("p", "b.py").exists())
        self.assertEqual(transport.call_count, 7)


class ManagementSequenceSecurityTests(unittest.TestCase):
    def test_archive_then_create_uses_confirmation_and_is_not_replayed(self):
        fixture = management.ManagementTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        dev = fixture.d.add_role("P", "Developer")
        for role in ("UX", "QA"):
            fixture.d.add_role("P", role)
        before = fixture.d.agents("P")
        job, state = fixture.propose([{"op": "archive_agent", "agent": dev},
                                      {"op": "create_specialist", "role": "Developer", "skill": ""}])
        self.assertEqual(state, "completed")
        plan = fixture.plan(job)
        self.assertEqual(fixture.d.agents("P"), before)
        with self.assertRaises(LiveBlocked):
            apply(fixture.d, fixture.o, "P", job, plan, confirmed=False)
        fixture.apply(job, plan)
        active = fixture.d.agents("P")
        self.assertNotIn(dev, [agent["id"] for agent in active])
        self.assertEqual(sum(agent["role"] == "Developer" for agent in active), 1)
        with self.assertRaises(LiveBlocked):
            fixture.apply(job, plan)
