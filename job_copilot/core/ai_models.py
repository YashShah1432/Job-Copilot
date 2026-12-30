"""The AI models JobCopilot can use, what they cost, and which one each kind of work gets.

There is no task with pictures, voice or embeddings, so there are no models for those.
"""

from collections.abc import Collection
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import NamedTuple

from pydantic import BaseModel

from job_copilot.core.settings import load_settings, save_settings

CHOICES_FILE = "ai_models.json"


class AiTask(StrEnum):
    READ = "read"  # what a job description asks for
    ANSWER = "answer"  # which known answer belongs to a question
    RESUME = "resume"  # which parts of the resume suit a job
    WRITE = "write"  # letters, emails and interview questions


# Input and output tokens of a usual request, measured with gpt-oss from 2026-12-26 on.
USUAL_TOKENS = {
    AiTask.READ: (1_900, 600),
    AiTask.ANSWER: (800, 300),
    AiTask.RESUME: (2_700, 900),
    AiTask.WRITE: (1_500, 600),
}
_EVERYTHING = frozenset(AiTask)


class Price(NamedTuple):
    """US dollars per million tokens. Tokens spent on thinking count as output."""

    input: Decimal
    output: Decimal
    # Longer prompts cost this many times as much, for all tokens of the request.
    long_from: int | None = None
    long_factor: int = 1


@dataclass(frozen=True)
class AiModel:
    id: str
    label: str
    provider: str
    price: Price
    # Used without being chosen by the user. Expensive models never are.
    works_for: frozenset[AiTask] = frozenset()
    # Compared on real requests, so preferred over cheaper ones that were not.
    tested_for: frozenset[AiTask] = frozenset()

    def usual_cost(self, task: AiTask) -> Decimal:
        """Dollars for one usual request."""
        tokens_in, tokens_out = USUAL_TOKENS[task]
        return (tokens_in * self.price.input + tokens_out * self.price.output) / 1_000_000


def _price(tokens_in: str, tokens_out: str, long_from: int | None = None, factor: int = 1) -> Price:
    return Price(Decimal(tokens_in), Decimal(tokens_out), long_from, factor)


_SMALL = frozenset({AiTask.READ, AiTask.ANSWER})
_CAREFUL = frozenset({AiTask.RESUME, AiTask.WRITE})
# Prices from the providers' own pages on 2026-12-30:
# console.groq.com/docs/models, developers.openai.com/api/docs/pricing,
# platform.claude.com/docs/en/about-claude/pricing, aistudio.google.com/docs/pricing
MODELS = {
    model.id: model
    for model in (
        AiModel(
            "openai/gpt-oss-20b", "GPT-OSS 20B", "groq", _price("0.17", "0.36"), _SMALL, _SMALL
        ),
        AiModel(
            "openai/gpt-oss-120b",
            "GPT-OSS 120B",
            "groq",
            _price("0.33", "0.71"),
            _EVERYTHING,
            _CAREFUL,
        ),
        # The output of a long prompt costs 1.5 times as much, so 2 is a little too high.
        AiModel(
            "gpt-6-luna", "GPT-6 Luna", "openai", _price("0.10", "0.50", 272_000, 2), _EVERYTHING
        ),
        AiModel("gpt-6.1-terra", "GPT-6.1 Terra", "openai", _price("1", "5", 272_000, 2)),
        AiModel(
            "claude-haiku-5-5",
            "Claude Haiku 5.5",
            "anthropic",
            _price("0.10", "0.50", 100_000, 5),
            _EVERYTHING,
        ),
        AiModel("claude-sonnet-5-6", "Claude Sonnet 5.6", "anthropic", _price("2", "10")),
        # Google may end it from 2027-05-07 on. The next one is Gemini 3.5 Flash-Lite.
        AiModel(
            "gemini-3.1-flash-lite",
            "Gemini 3.1 Flash-Lite",
            "google",
            _price("0.25", "1.50"),
            _EVERYTHING,
        ),
        AiModel("gemini-3.5-flash-lite", "Gemini 3.5 Flash-Lite", "google", _price("0.30", "2.50")),
        # Half of this until the end of 2026.
        AiModel("gemini-3.8-flash", "Gemini 3.8 Flash", "google", _price("1.50", "7.50")),
    )
}


class _Choices(BaseModel):
    models: dict[AiTask, str] = {}


def load_choices(data_dir: Path) -> dict[AiTask, str]:
    """The models the user picked. Work that is not in it gets the automatic choice."""
    path = data_dir / CHOICES_FILE
    if not path.exists():
        return {}
    chosen = load_settings(path, _Choices).models
    return {task: model for task, model in chosen.items() if model in MODELS}


def save_choice(data_dir: Path, task: AiTask, model_id: str | None) -> None:
    """Without a model, the choice is automatic again."""
    choices = load_choices(data_dir)
    choices.pop(task, None)
    if model_id is not None:
        if model_id not in MODELS:
            raise ValueError("Unknown AI model.")
        choices[task] = model_id
    save_settings(data_dir / CHOICES_FILE, _Choices(models=choices))


def candidates(
    task: AiTask, providers: Collection[str], chosen: str | None = None
) -> list[AiModel]:
    """The models for this work, the first one to use first. The others are for when it fails."""
    usable = [m for m in MODELS.values() if task in m.works_for and m.provider in providers]
    usable.sort(key=lambda model: (task not in model.tested_for, model.usual_cost(task)))
    picked = MODELS.get(chosen or "")
    if picked and picked.provider in providers:
        return [picked, *(model for model in usable if model != picked)]
    return usable
