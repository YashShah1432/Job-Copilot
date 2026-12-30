import json
import sqlite3
from typing import Any

import pytest

from job_copilot.ai.answer_reasoner import AnswerReasoner, proven
from job_copilot.core.answers import Known, Unknown
from tests.test_ai_client import Groq, success

SKILLS = Known("Skills the applicant has used", "Python, FastAPI, Docker, REST APIs, SQL")
YEARS = Known("Total years of experience", "1")
PYTHON = Known("Years of experience in Python", "1")
MOVE = Known("Are you open to relocating?", "Yes")
NOTICE = Known("Notice period in days", "45")
CITY = Known("Current city", "Pune")
FACTS = [SKILLS, YEARS, PYTHON, MOVE, CITY]
RANGES = ("Less than 1 year", "1-2 years", "3-5 years", "More than 5 years")


def reasoner(db: sqlite3.Connection, *answers: dict[str, Any]) -> tuple[AnswerReasoner, Groq]:
    groq = Groq(db, success(json.dumps({"answers": list(answers)})))
    return AnswerReasoner(groq.client), groq


def test_only_certain_answers_with_real_facts_are_used(db: sqlite3.Connection) -> None:
    questions = [
        Unknown("Any objection to moving to Chennai?", ("No objection", "I cannot move")),
        Unknown("Do you live in Pune?"),
        Unknown("Do you like tea?"),
        Unknown("Have you used Docker?", ("Yes", "No")),
    ]
    work_out, groq = reasoner(
        db,
        {"question": 0, "answer": "no objection", "facts": [3], "confidence": 0.95},
        {"question": 1, "answer": "Yes", "facts": [4], "confidence": 0.95},
        {"question": 2, "answer": "Yes", "facts": [], "confidence": 1},
        {"question": 2, "answer": "Yes", "facts": [12], "confidence": 1},
        {"question": 3, "answer": "Yes", "facts": [0], "confidence": 0.6},
        {"question": 3, "answer": None, "facts": [0], "confidence": 1},
        {"question": 9, "answer": "Yes", "facts": [0], "confidence": 1},
    )
    assert work_out(questions, FACTS) == {
        questions[0].question: "No objection",
        questions[1].question: "Yes",
    }
    sent = json.loads(json.loads(groq.requests[0].content)["messages"][1]["content"])
    assert sent["questions"][0]["options"] == ["No objection", "I cannot move"]
    assert "options" not in sent["questions"][1]
    assert groq.budget.spent_today() > 0


@pytest.mark.parametrize(
    ("question", "options", "answer", "facts", "expected"),
    [
        # A skill counts only if the facts name it.
        ("Do you have experience with Docker?", (), "Yes", [SKILLS], "Yes"),
        ("Do you have experience with Docker and Kubernetes?", (), "Yes", [SKILLS], None),
        ("Are you familiar with SAP?", ("Yes", "No"), "No", [SKILLS], None),
        ("Have you worked with REST APIs?", ("Yes", "No"), "Yes", [SKILLS], "Yes"),
        # The total says nothing about one skill.
        ("Years of experience in Docker?", (), "1", [YEARS, SKILLS], None),
        ("Python experience", RANGES, "1-2 years", [PYTHON], "1-2 years"),
        ("Python experience", RANGES, "3-5 years", [PYTHON], None),
        ("How many years of experience do you have?", RANGES, "1-2 years", [YEARS], "1-2 years"),
        # Two ranges fit, so none is certain.
        ("Years of experience?", ("0-1", "1-3"), "0-1", [YEARS], None),
        ("Years of experience?", ("0", "1", "2+"), "1", [YEARS], "1"),
        ("Years of experience?", ("Up to 1", "More than 1"), "Up to 1", [YEARS], "Up to 1"),
        ("Years of experience?", ("1+", "3+"), "1+", [YEARS], "1+"),
        ("Experience?", ("0-6 months", "1-2 years"), "1-2 years", [YEARS], "1-2 years"),
        ("Experience?", ("7-12 months", "1-2 years"), "1-2 years", [YEARS], None),
        ("Experience?", ("6 months to 1 year", "1-2 years"), "1-2 years", [YEARS], None),
        ("Notice period?", ("15 days", "1 month"), "1 month", [NOTICE], None),
        ("Notice period?", ("0-15 days", "1-2 months"), "1-2 months", [NOTICE], "1-2 months"),
        # Only the options, or what the user said.
        ("Where do you live?", ("Pune", "Mumbai"), "Delhi", [CITY], None),
        ("Where do you live?", (), "pune", [CITY], "Pune"),
        ("Where do you live?", (), "Pune, near the river", [CITY], None),
        ("Your manager's city?", (), "Pune", [CITY], None),
    ],
)
def test_code_checks_what_the_ai_concludes(
    question: str, options: tuple[str, ...], answer: str, facts: list[Known], expected: str | None
) -> None:
    assert proven(Unknown(question, options), answer, facts) == expected
