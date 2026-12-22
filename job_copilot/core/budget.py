"""Hard daily limit on AI spending.

Every AI request must reserve its worst-case cost first, then settle the real cost. Reservations
count as spent, so parallel requests or a crash cannot push spending past the limit.
"""

import sqlite3
from collections.abc import Callable
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from typing import NamedTuple

from job_copilot.core.database import transaction, utc_text

MICRO = 1_000_000
# Allowance for tokens the provider adds around the prompt.
PROMPT_OVERHEAD_TOKENS = 1_000


class Price(NamedTuple):
    """US dollars per million tokens."""

    input: Decimal
    output: Decimal


# From https://console.groq.com/docs/models on 2026-12-22.
PRICES = {
    "openai/gpt-oss-20b": Price(Decimal("0.17"), Decimal("0.36")),
    "openai/gpt-oss-120b": Price(Decimal("0.33"), Decimal("0.71")),
}


class DailyBudgetReachedError(Exception):
    """The next request could pass today's limit."""


def _local_now() -> datetime:
    return datetime.now().astimezone()


def _cost_micro_usd(model: str, input_tokens: int, output_tokens: int) -> int:
    price = PRICES.get(model)
    if price is None:
        raise ValueError(f"No price is set for {model!r}, so its cost cannot be limited.")
    # Dollars per million tokens equals micro-dollars per token.
    cost = input_tokens * price.input + output_tokens * price.output
    return int(cost.to_integral_value(ROUND_CEILING))


class AiBudget:
    def __init__(
        self,
        conn: sqlite3.Connection,
        daily_limit_usd: Decimal,
        now: Callable[[], datetime] = _local_now,
    ) -> None:
        self._conn = conn
        self.daily_limit_usd = daily_limit_usd
        self._now = now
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
