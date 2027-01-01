import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from job_copilot.core.budget import AiBudget, DailyBudgetReachedError, month_costs
from job_copilot.core.database import open_database

SMALL = "openai/gpt-oss-20b"
LARGE = "openai/gpt-oss-120b"
NOON = datetime(2026, 12, 22, 12).astimezone()


def budget(db: sqlite3.Connection, limit: str = "1", now: datetime = NOON) -> AiBudget:
    return AiBudget(db, Decimal(limit), now=lambda: now)


def test_settling_records_the_actual_cost(db: sqlite3.Connection) -> None:
    ai = budget(db)
    call = ai.reserve(SMALL, "prompt", max_output_tokens=1000)
    assert ai.spent_today() > 0
    ai.settle(call, input_tokens=1_000_000, output_tokens=1_000_000)
    assert ai.spent_today() == Decimal("0.53")


def test_blocks_before_the_limit_is_passed(db: sqlite3.Connection) -> None:
    ai = budget(db)
    ai.settle(ai.reserve(SMALL, "x", 10), input_tokens=5_882_000, output_tokens=0)
    assert ai.spent_today() < 1
    with pytest.raises(DailyBudgetReachedError, match=r"Daily AI limit reached.*\$1\.00") as error:
        ai.reserve(SMALL, "x", 1000)
    assert "midnight" in str(error.value)
    assert ai.spent_today() < 1


def test_own_cost_excludes_other_runs(db: sqlite3.Connection) -> None:
    mine, other = budget(db), budget(db)
    other.settle(other.reserve(SMALL, "x", 10), 1_000_000, 0)
    mine.settle(mine.reserve(SMALL, "x", 10), 100_000, 0)
    mine.release(mine.reserve(SMALL, "x", 10))
    assert mine.spent_here() == Decimal("0.017")
    assert mine.spent_today() == Decimal("0.187")


def test_unfinished_calls_still_count(db: sqlite3.Connection) -> None:
    ai = budget(db, limit="0.001")
    ai.reserve(SMALL, "x", 1500)
    with pytest.raises(DailyBudgetReachedError):
        ai.reserve(SMALL, "x", 1500)


def test_released_calls_do_not_count(db: sqlite3.Connection) -> None:
    ai = budget(db)
    ai.release(ai.reserve(SMALL, "x", 1500))
    assert ai.spent_today() == 0


def test_resets_the_next_day(db: sqlite3.Connection) -> None:
    today = budget(db)
    today.settle(today.reserve(SMALL, "x", 10), 5_882_000, 0)
    tomorrow = budget(db, now=NOON + timedelta(days=1))
    assert tomorrow.spent_today() == 0
    tomorrow.reserve(SMALL, "x", 1000)


def test_unpriced_model_is_refused(db: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="No price"):
        budget(db).reserve("some/new-model", "x", 10)


def test_parallel_calls_cannot_overshoot(db_path: Path) -> None:
    open_database(db_path).close()

    def attempt(_: int) -> bool:
        conn = open_database(db_path)
        try:
            budget(conn, limit="0.005").reserve(SMALL, "x", 2000)
            return True
        except DailyBudgetReachedError:
            return False
        finally:
            conn.close()

    with ThreadPoolExecutor(8) as pool:
        allowed = sum(pool.map(attempt, range(16)))
    conn = open_database(db_path)
    assert 0 < allowed < 16
    assert budget(conn).spent_today() <= Decimal("0.005")
    conn.close()


def test_costs_of_a_month_by_day_and_model(db: sqlite3.Connection) -> None:
    def use(day: datetime, model: str, tokens: int) -> None:
        ai = budget(db, now=day)
        ai.settle(ai.reserve(model, "x", 10), input_tokens=tokens, output_tokens=0)

    use(NOON, SMALL, 1_000_000)
    use(NOON, LARGE, 1_000_000)
    use(NOON + timedelta(days=1), SMALL, 1_000_000)
    use(NOON - timedelta(days=30), SMALL, 2_000_000)
    found = month_costs(db, now=lambda: NOON + timedelta(days=20))  # a month without any use
    assert (found.month, found.total, found.requests) == ("2027-01", 0, 0)
    assert len(found.days) == 31 and found.models == []
    assert found.months == {"2026-11": 0.34, "2026-12": 0.67, "2027-01": 0}

    found = month_costs(db, "2026-12")
    used = [(day.day, day.cost, day.requests) for day in found.days if day.requests]
    assert used == [("2026-12-22", 0.5, 2), ("2026-12-23", 0.17, 1)]
    assert [(m.model, m.cost, m.tokens) for m in found.models] == [
        ("GPT-OSS 20B", 0.34, 2_000_000),
        ("GPT-OSS 120B", 0.33, 1_000_000),
    ]
