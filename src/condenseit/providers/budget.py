"""LLM spend tracking."""

import threading
from datetime import UTC, date, datetime

from condenseit.store.database import ContentStore

_SPEND_SUM_ALL_SQL = (
    "SELECT COALESCE(SUM(amount_usd), 0) FROM spending WHERE recorded_at >= ?"
)
_SPEND_SUM_PROVIDER_SQL = (
    "SELECT COALESCE(SUM(amount_usd), 0) FROM spending"
    " WHERE recorded_at >= ? AND provider = ?"
)
_SPEND_SUM_OPENROUTER_SQL = (
    "SELECT COALESCE(SUM(amount_usd), 0) FROM spending"
    " WHERE recorded_at >= ? AND (provider = ? OR provider IS NULL OR provider = '')"
)


class BudgetTracker:
    def __init__(
        self,
        store: ContentStore,
        daily_limit: float | None,
        monthly_limit: float | None,
        digest_run_id: str = "",
        provider: str = "openrouter",
    ) -> None:
        self.store = store
        self.daily_limit = daily_limit
        self.monthly_limit = monthly_limit
        self.digest_run_id = digest_run_id
        self.provider = provider
        # Serialize all DB access so concurrent summarizer workers don't
        # trigger sqlite3.InterfaceError (SQLITE_MISUSE) on the shared conn.
        self._lock = threading.Lock()

    def _sum_since(self, since: str) -> float:
        with self._lock:
            if not self.provider:
                row = self.store.db.execute(_SPEND_SUM_ALL_SQL, [since]).fetchone()
            elif self.provider == "openrouter":
                row = self.store.db.execute(
                    _SPEND_SUM_OPENROUTER_SQL,
                    [since, self.provider],
                ).fetchone()
            else:
                row = self.store.db.execute(
                    _SPEND_SUM_PROVIDER_SQL,
                    [since, self.provider],
                ).fetchone()
        return float(row[0])

    @property
    def today_spend(self) -> float:
        today = date.today().isoformat()
        return self._sum_since(today)

    @property
    def month_spend(self) -> float:
        month_start = date.today().replace(day=1).isoformat()
        return self._sum_since(month_start)

    def can_spend(self) -> bool:
        if self.daily_limit is not None and self.today_spend >= self.daily_limit:
            return False
        if self.monthly_limit is not None and self.month_spend >= self.monthly_limit:
            return False
        return True

    def record_spend(self, amount: float, model: str = "", tokens: int = 0) -> None:
        with self._lock:
            self.store.db["spending"].insert(
                {
                    "amount_usd": amount,
                    "model": model,
                    "tokens": tokens,
                    "recorded_at": datetime.now(UTC).isoformat(),
                    "digest_run_id": self.digest_run_id,
                    "provider": self.provider,
                },
            )
