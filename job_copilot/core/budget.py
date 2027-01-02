"""Hard daily limit on AI spending.

Every AI request must reserve its worst-case cost first, then settle the real cost. Reservations
count as spent, so parallel requests or a crash cannot push spending past the limit.
"""

import sqlite3
from calendar import monthrange
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_CEILING, Decimal

from job_copilot.core.ai_models import MODELS
from job_copilot.core.database import transaction, utc_text

MICRO = 1_000_000
# Allowance for tokens the provider adds around the prompt.
PROMPT_OVERHEAD_TOKENS = 1_000


@dataclass(frozen=True)
class DayCost:
    day: str
    cost: float
    requests: int


@dataclass(frozen=True)
class ModelCost:
    model: str
    cost: float
    requests: int
    tokens: int


@dataclass(frozen=True)
class MonthCosts:
    """What the AI cost in one calendar month, in dollars."""

    month: str  # "2027-01"
    total: float
    requests: int
    days: list[DayCost]  # every day of the month
    models: list[ModelCost]  # the most expensive first
    months: dict[str, float]  # the total of every month with any use, and of this one


def month_costs(
    conn: sqlite3.Connection, month: str | None = None, now: Callable[[], datetime] | None = None
) -> MonthCosts:
    """The costs of a month by day and by model. Without a month, those of the current one."""
    current = (now or _local_now)().strftime("%Y-%m")
    month = month or current
    year, number = datetime.strptime(month, "%Y-%m").timetuple()[:2]
    month = f"{year:04}-{number:02}"
    by_day = {
        row["day"]: row
        for row in conn.execute(
            "SELECT day, SUM(cost_micro_usd) AS cost, COUNT(*) AS requests FROM ai_usage"
            " WHERE day LIKE ? GROUP BY day",
            (f"{month}-%",),
        )
    }
    days = []
    for n in range(1, monthrange(year, number)[1] + 1):
        row = by_day.get(f"{month}-{n:02}")
        days.append(
            DayCost(f"{month}-{n:02}", row["cost"] / MICRO, row["requests"])
            if row
            else DayCost(f"{month}-{n:02}", 0, 0)
        )
    models = [
        ModelCost(
            known.label if (known := MODELS.get(row["model"])) else row["model"],
            row["cost"] / MICRO,
            row["requests"],
            row["tokens"],
        )
        for row in conn.execute(
            "SELECT model, SUM(cost_micro_usd) AS cost, COUNT(*) AS requests,"
            " SUM(COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)) AS tokens"
            " FROM ai_usage WHERE day LIKE ? GROUP BY model ORDER BY cost DESC, model",
            (f"{month}-%",),
        )
    ]
    months = {
        row["month"]: row["cost"] / MICRO
        for row in conn.execute(
            "SELECT substr(day, 1, 7) AS month, SUM(cost_micro_usd) AS cost FROM ai_usage"
            " GROUP BY month ORDER BY month"
        )
    }
    months = dict(sorted(({current: 0.0, month: 0.0} | months).items()))
    requests = sum(day.requests for day in days)
    return MonthCosts(month, months[month], requests, days, models, months)


class DailyBudgetReachedError(Exception):
    """The next request could pass today's limit."""


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _cost_micro_usd(model: str, input_tokens: int, output_tokens: int) -> int:
    known = MODELS.get(model)
    if known is None:
        raise ValueError(f"No price is set for {model!r}, so its cost cannot be limited.")
    price = known.price
    # Dollars per million tokens equals micro-dollars per token.
    cost = input_tokens * price.input + output_tokens * price.output
    if price.long_from is not None and input_tokens > price.long_from:
        cost *= price.long_factor
    return int(cost.to_integral_value(ROUND_CEILING))


class AiBudget:
    def __init__(
        self,
        conn: sqlite3.Connection,
        daily_limit_usd: Decimal,
        now: Callable[[], datetime] = _local_now,
        on_reached: Callable[[str], None] = lambda _: None,
    ) -> None:
        """`on_reached` is told once, in words, when a request has to be refused."""
        self._conn = conn
        self.daily_limit_usd = daily_limit_usd
        self._now = now
        self._on_reached = on_reached
        self._was_reached = False
        self._own_costs: dict[int, int] = {}

    def spent_today(self) -> Decimal:
        """Dollars spent today (local time), including requests still running."""
        row = self._conn.execute(
            "SELECT COALESCE(SUM(cost_micro_usd), 0) FROM ai_usage WHERE day = ?", (self._today(),)
        ).fetchone()
        return Decimal(row[0]) / MICRO

    def spent_here(self) -> Decimal:
        """Dollars spent through this object only, not by other runs at the same time."""
        return Decimal(sum(self._own_costs.values())) / MICRO

    def reserve(self, model: str, prompt: str, max_output_tokens: int) -> int:
        """Set aside the most this request can cost, or raise DailyBudgetReachedError."""
        # A token is at least one byte, so the byte count can never be too low.
        max_input_tokens = len(prompt.encode()) + PROMPT_OVERHEAD_TOKENS
        cost = _cost_micro_usd(model, max_input_tokens, max_output_tokens)
        with transaction(self._conn):
            spent = self.spent_today()
            if spent + Decimal(cost) / MICRO > self.daily_limit_usd:
                if not self._was_reached:
                    self._was_reached = True
                    self._on_reached(
                        f"${spent:.2f} of ${self.daily_limit_usd:.2f} is used. Jobs are checked"
                        " again after midnight."
                    )
                raise DailyBudgetReachedError(
                    f"Daily AI limit reached: ${spent:.4f} of ${self.daily_limit_usd:.2f} used, "
                    f"and the next request could cost ${Decimal(cost) / MICRO:.4f}. "
                    "It resets at midnight."
                )
            cursor = self._conn.execute(
                "INSERT INTO ai_usage (day, model, cost_micro_usd, created_at) VALUES (?, ?, ?, ?)",
                (self._today(), model, cost, utc_text(self._now())),
            )
        if cursor.lastrowid is None:
            raise RuntimeError("SQLite returned no row ID.")
        self._own_costs[cursor.lastrowid] = cost
        return cursor.lastrowid

    def settle(self, reservation: int, input_tokens: int, output_tokens: int) -> None:
        """Replace the reserved amount with the cost of the tokens actually used."""
        with transaction(self._conn):
            row = self._conn.execute(
                "SELECT model FROM ai_usage WHERE id = ?", (reservation,)
            ).fetchone()
            if row is None:
                raise KeyError(reservation)
            cost = _cost_micro_usd(row["model"], input_tokens, output_tokens)
            self._conn.execute(
                """UPDATE ai_usage SET input_tokens = ?, output_tokens = ?, cost_micro_usd = ?
                   WHERE id = ?""",
                (input_tokens, output_tokens, cost, reservation),
            )
        self._own_costs[reservation] = cost

    def release(self, reservation: int) -> None:
        """Cancel a reservation. Only for requests the provider rejected without charging."""
        self._conn.execute(
            "DELETE FROM ai_usage WHERE id = ? AND input_tokens IS NULL", (reservation,)
        )
        self._own_costs.pop(reservation, None)

    def _today(self) -> str:
        return self._now().date().isoformat()
