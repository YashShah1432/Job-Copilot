import json
import sqlite3
from typing import Any

import httpx2
import pytest

from job_copilot.ai.answer_matcher import AnswerMatcher, same_details
from tests.test_ai_client import Groq, success

SAVED = ["Are you open to relocating?", "Current CTC", "Years of experience in Python"]


def matcher(db: sqlite3.Connection, *matches: dict[str, Any]) -> tuple[AnswerMatcher, Groq]:
    groq = Groq(db, success(json.dumps({"matches": list(matches)})))
    return AnswerMatcher(groq.client), groq


def test_only_certain_and_valid_matches_are_used(db: sqlite3.Connection) -> None:
    new = ["Willing to relocate?", "Expected CTC", "Shift timing?", "Your present CTC"]
    match, groq = matcher(
        db,
        {"new": 0, "saved": 0, "confidence": 0.97},
        {"new": 1, "saved": 1, "confidence": 0.99},  # current is not expected
        {"new": 2, "saved": 0, "confidence": 0.6},
        {"new": 3, "saved": 1, "confidence": 0.9},
        {"new": 9, "saved": 0, "confidence": 1},
        {"new": 2, "saved": 9, "confidence": 1},
        {"new": 2, "saved": None, "confidence": 1},
    )
    assert match(new, SAVED) == {new[0]: SAVED[0], new[3]: SAVED[1]}
    sent: httpx2.Request = groq.requests[0]
    assert "Shift timing?" in json.loads(sent.content)["messages"][1]["content"]
    assert groq.budget.spent_today() > 0


@pytest.mark.parametrize(
    ("one", "other", "same"),
    [
        ("Years of experience in Python", "How many years of Python experience do you have?", True),
        ("Years of experience in Python", "Years of experience in Java", False),
        ("Rate your Python skills", "Rate your Java skills", False),
        ("Can you join in 15 days?", "Can you join in 30 days?", False),
        ("Can you work nights?", "Can you not work nights?", False),
        ("Father's name", "Mother's name", False),
        ("Are you open to relocating?", "Willing to relocate?", True),
        ("Expected CTC", "Expected CTC in lakhs", False),
        ("Expected CTC in LPA", "Expected CTC (lakhs)", True),
        ("Can you work in the US?", "Can you work in Canada?", False),
        ("Can you work in the US?", "Are you able to work in the USA?", True),
        ("Would you like to join us?", "Would you like to join the company?", True),
        ("Seat No.", "Seat number", True),
        ("No relocation", "Relocation", False),
        ("Present salary per year", "Current CTC", True),
        ("Do you need a visa?", "Will you need a visa in the future?", False),
    ],
)
def test_details_that_change_the_answer_must_agree(one: str, other: str, same: bool) -> None:
    assert same_details(one, other) is same
