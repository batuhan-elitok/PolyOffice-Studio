"""Offline provider with a durable receipt, independent of the office database."""
import sqlite3
from contextlib import closing
from pathlib import Path

from .provider import Availability, QuotaReached, Receipt


class MockProvider:
    def __init__(self, path: Path):
        self.path = path
        self.limits: dict[str, Availability] = {}
        self.unknown_receipts = False
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS effect (operation TEXT PRIMARY KEY, pool TEXT NOT NULL)")

    def availability(self, pool: str) -> Availability:
        return self.limits.get(pool, Availability(True))

    def receipt(self, operation: str) -> Receipt:
        if self.unknown_receipts:
            return Receipt.UNKNOWN
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT 1 FROM effect WHERE operation=?", (operation,)).fetchone()
        return Receipt.APPLIED if row else Receipt.ABSENT

    def apply(self, pool: str, operation: str) -> None:
        limits = self.availability(pool)
        if limits.available is not True:
            raise QuotaReached(limits.reset_at)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO effect VALUES (?, ?) ON CONFLICT(operation) DO NOTHING",
                       (operation, pool))
