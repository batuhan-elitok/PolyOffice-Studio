"""One bounded local step. The transaction across apply is for a local mock only."""
from .provider import QuotaReached, Receipt, RecoverableStep
from .store import Store


class Worker:
    def __init__(self, store: Store, provider: RecoverableStep):
        self.store = store
        self.provider = provider

    def _pause(self, pool: str, reset_at: int | None, now: int):
        next_probe = reset_at if reset_at is not None and reset_at > now else now + 30
        self.store.db.execute("INSERT OR REPLACE INTO pool_pause VALUES (?, ?, ?)",
                              (pool, reset_at, next_probe))

    def _can_dispatch(self, pool: str, now: int) -> bool:
        pause = self.store.db.execute("SELECT next_probe FROM pool_pause WHERE pool=?",
                                      (pool,)).fetchone()
        if pause is None:
            return True
        if now < pause["next_probe"]:
            return False
        status = self.provider.availability(pool)
        if status.available is not True:
            self._pause(pool, status.reset_at, now)
            return False
        self.store.db.execute("DELETE FROM pool_pause WHERE pool=?", (pool,))
        return True

    def step(self, project: str, task: str, now: int) -> str:
        with self.store.transaction():
            row = self.store.task(project, task)
            if row["state"] == "completed":
                return "completed"
            if row["state"] in ("ready", "quota_paused"):
                if not self._can_dispatch(row["pool"], now):
                    self.store.transition(task, "quota_paused", now)
                    return "quota_paused"
                self.store.transition(task, "running", now)

        # The intent and its operation ID are durable before touching the next DB.
        # Re-read while holding the local writer lock; another worker may have won.
        with self.store.transaction():
            row = self.store.task(project, task)
            if row["state"] in ("completed", "quota_paused"):
                return row["state"]
            operation, pool = row["operation"], row["pool"]
            receipt = self.provider.receipt(operation)
            if receipt is Receipt.APPLIED:
                state = "completed"
            elif receipt is not Receipt.ABSENT:
                state = "recovering"
            elif not self._can_dispatch(pool, now):
                state = "quota_paused"
            else:
                try:
                    self.provider.apply(pool, operation)
                except QuotaReached as error:
                    self._pause(pool, error.reset_at, now)
                    state = "quota_paused"
                else:
                    state = "completed"
            self.store.transition(task, state, now)
            return state
