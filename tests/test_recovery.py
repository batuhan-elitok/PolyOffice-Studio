import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from polyoffice.mock import MockProvider
from polyoffice.provider import Availability
from polyoffice.store import Store
from polyoffice.worker import Worker


class Recovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db_path = self.root / "office.sqlite"
        self.effect_path = self.root / "effects.sqlite"
        self.store = Store(self.db_path)
        self.addCleanup(lambda: self.store.close())
        self.provider = MockProvider(self.effect_path)
        self.worker = Worker(self.store, self.provider)
        self.task = self.store.submit("project", "A", 0)

    def reopen(self):
        self.store.close()
        self.store = Store(self.db_path)
        self.provider = MockProvider(self.effect_path)
        self.worker = Worker(self.store, self.provider)

    def effects(self):
        with closing(sqlite3.connect(self.effect_path)) as db:
            return db.execute("SELECT count(*) FROM effect").fetchone()[0]

    def test_quota_survives_restart_and_checks_access_after_reset(self):
        self.provider.limits["A"] = Availability(False, 20)
        self.assertEqual(self.worker.step("project", self.task, 1), "quota_paused")
        self.reopen()
        self.assertEqual(self.worker.step("project", self.task, 19), "quota_paused")
        self.provider.limits["A"] = Availability(None)
        self.assertEqual(self.worker.step("project", self.task, 20), "quota_paused")
        self.provider.limits["A"] = Availability(True)
        self.assertEqual(self.worker.step("project", self.task, 49), "quota_paused")
        self.assertEqual(self.effects(), 0)
        self.assertEqual(self.worker.step("project", self.task, 50), "completed")
        self.assertEqual(self.worker.step("project", self.task, 51), "completed")
        self.assertEqual(self.effects(), 1)

    def test_unknown_reset_pool_isolation_and_no_fallback(self):
        peer = self.store.submit("project", "A", 0)
        other = self.store.submit("project", "B", 0)
        self.provider.limits["A"] = Availability(False)
        self.worker.step("project", self.task, 1)
        pause = self.store.db.execute("SELECT * FROM pool_pause").fetchone()
        self.assertIsNone(pause["reset_at"])
        self.assertEqual(pause["next_probe"], 31)
        self.provider.limits.clear()
        with patch.object(self.provider, "availability", side_effect=AssertionError), \
             patch.object(self.provider, "receipt", side_effect=AssertionError):
            self.assertEqual(self.worker.step("project", peer, 2), "quota_paused")
        self.assertEqual(self.worker.step("project", other, 2), "completed")
        self.assertEqual(self.effects(), 1)
        self.assertEqual(self.store.task("project", peer)["pool"], "A")

    def test_process_exit_after_provider_commit(self):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "tests.test_recovery", str(self.root), self.task],
            cwd=Path(__file__).resolve().parents[1], timeout=15, check=False)
        self.assertEqual(result.returncode, 73)
        self.reopen()
        self.assertEqual(self.effects(), 1)
        self.assertEqual(self.store.task("project", self.task)["state"], "running")
        self.provider.unknown_receipts = True
        self.assertEqual(self.worker.step("project", self.task, 2), "recovering")
        self.provider.unknown_receipts = False
        def unexpected_apply(*args):
            self.fail("A confirmed effect must not be submitted again")
        self.provider.apply = unexpected_apply
        self.assertEqual(self.worker.step("project", self.task, 3), "completed")
        self.assertEqual(self.effects(), 1)
        history = self.store.db.execute("SELECT state FROM event ORDER BY seq")
        self.assertEqual([row[0] for row in history], ["ready", "running", "recovering", "completed"])

    def test_two_workers_race_at_reset(self):
        self.provider.limits["A"] = Availability(False, 2)
        self.worker.step("project", self.task, 1)
        self.provider.limits.clear()
        barrier = Barrier(2)
        calls = []
        apply = self.provider.apply
        def record(pool, operation):
            calls.append(operation)
            apply(pool, operation)
        self.provider.apply = record
        def run(_):
            with closing(Store(self.db_path)) as store:
                barrier.wait(timeout=5)
                return Worker(store, self.provider).step("project", self.task, 2)
        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(list(workers.map(run, range(2))), ["completed", "completed"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.effects(), 1)

    def test_cross_project_step_rejected(self):
        with self.assertRaises(LookupError):
            self.worker.step("other", self.task, 0)
        self.assertEqual(self.effects(), 0)
        self.assertEqual(self.store.task("project", self.task)["state"], "ready")

    def test_future_schema_rejected(self):
        self.store.db.execute("PRAGMA user_version=99")
        with self.assertRaises(ValueError):
            Store(self.db_path)
        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0], 99)

    def test_restore_checkpoint_from_online_backup(self):
        self.provider.limits["A"] = Availability(False, 10)
        self.worker.step("project", self.task, 1)
        backup = self.root / "restored.sqlite"
        with closing(sqlite3.connect(backup)) as snapshot:
            self.store.db.backup(snapshot)
        self.provider.limits.clear()
        self.worker.step("project", self.task, 10)
        with closing(Store(backup)) as restored:
            self.assertEqual(restored.task("project", self.task)["state"], "quota_paused")
            with patch.object(self.provider, "apply", side_effect=AssertionError):
                self.assertEqual(Worker(restored, self.provider).step("project", self.task, 11),
                                 "completed")
        self.assertEqual(self.effects(), 1)


if __name__ == "__main__":
    # A real child exits between commits; the parent keeps the two database files.
    root, task = Path(sys.argv[1]), sys.argv[2]
    class CrashingMock(MockProvider):
        def apply(self, pool, operation):
            super().apply(pool, operation)
            os._exit(73)
    Worker(Store(root / "office.sqlite"), CrashingMock(root / "effects.sqlite")).step("project", task, 1)
