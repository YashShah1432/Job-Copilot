"""Several AI providers: their formats and prices, which one is asked, and whose key is used."""

import json
import sqlite3
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel, SecretStr

from job_copilot.ai.client import (
    AiClient,
    AiError,
    AiSettings,
    InvalidAnswerError,
    forget_api_key,
    load_ai_settings,
    save_api_key,
)
from job_copilot.ai.providers import PROVIDERS, clean_key
from job_copilot.core.ai_models import (
    CHOICES_FILE,
    MODELS,
    AiTask,
    candidates,
    load_choices,
    save_choice,
)
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError

KEYS = {
    "groq": "gsk_" + "a1" * 15,
    "openai": "sk-proj-" + "b2_-" * 10,
    "anthropic": "sk-ant-api03-" + "c3_-" * 10,
    "google": "AIzaSy" + "d4_-" * 8,
}
HOSTS = {
    "api.groq.com": "groq",
    "api.openai.com": "openai",
    "api.anthropic.com": "anthropic",
    "generativelanguage.googleapis.com": "google",
}
GOOD = '{"word": "ready"}'


class Word(BaseModel):
    word: str


def answer(provider: str, text: str = GOOD, *, is_cut: bool = False) -> httpx2.Response:
    """1,000 tokens in and 500 out, of which 400 were spent on thinking."""
    if provider == "anthropic":
        data: dict[str, Any] = {
            "content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": text}],
            "stop_reason": "max_tokens" if is_cut else "end_turn",
            "usage": {"input_tokens": 900, "cache_read_input_tokens": 100, "output_tokens": 500},
        }
    elif provider == "google":
        parts = [{"text": "Let me think", "thought": True}, {"text": text}]
        data = {
            "candidates": [
                {"content": {"parts": parts}, "finishReason": "MAX_TOKENS" if is_cut else "STOP"}
            ],
            "usageMetadata": {
                "promptTokenCount": 1000,
                "candidatesTokenCount": 100,
                "thoughtsTokenCount": 400,
                "totalTokenCount": 1500,
            },
        }
    else:
        reason = "length" if is_cut else "stop"
        data = {
            "choices": [{"message": {"content": text}, "finish_reason": reason}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
        }
    return httpx2.Response(200, json=data)


def always(reply: httpx2.Response) -> Callable[[str], httpx2.Response]:
    return lambda _: reply


class Providers:
    """All four providers at once. Each request is noted, and answered by `reply`."""

    def __init__(
        self,
        db: sqlite3.Connection,
        reply: Callable[[str], httpx2.Response | Exception] = answer,
        keys: tuple[str, ...] = tuple(KEYS),
        choices: dict[AiTask, str] | None = None,
    ) -> None:
        self.asked: list[str] = []
        self.requests: list[httpx2.Request] = []
        self.told: list[str] = []
        self.reply = reply
        self.budget = AiBudget(db, Decimal(1))
        self.http = httpx2.Client(transport=httpx2.MockTransport(self._answer))
        settings = AiSettings(
            keys={key: SecretStr(KEYS[key]) for key in keys}, choices=choices or {}
        )
        self.client = AiClient(settings, self.budget, self.http, lambda _: None, self.told.append)

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        provider = HOSTS[request.url.host]
        self.requests.append(request)
        self.asked.append(provider)
        reply = self.reply(provider)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def ask(self, task: AiTask = AiTask.READ) -> str:
        return self.client.ask(task, "The rules.", "The text.", Word, 1_000).word


@pytest.mark.parametrize("provider", list(KEYS))
def test_each_provider_is_asked_in_its_own_format(db: sqlite3.Connection, provider: str) -> None:
    ai = Providers(db, keys=(provider,))
    assert ai.ask() == "ready"
    request = ai.requests[0]
    body = json.loads(request.content)
    key = KEYS[provider]
    model = ai.client.model_for(AiTask.READ)
    assert MODELS[model].provider == provider
    # The key is only in a header, never in an address that could end up in a log.
    assert key in "".join(request.headers.values())
    assert key not in str(request.url) + request.content.decode()

    schema: Any
    if provider == "google":
        assert request.url.path == f"/v1beta/models/{model}:generateContent"
        settings = body["generationConfig"]
        assert body["systemInstruction"]["parts"][0]["text"] == "The rules."
        assert (settings["maxOutputTokens"], settings["thinkingConfig"]["thinkingLevel"]) == (
            1_000,
            "LOW",
        )
        schema = settings["responseJsonSchema"]
    elif provider == "anthropic":
        assert request.headers["anthropic-version"] == "2026-10-21"
        assert (body["model"], body["system"], body["max_tokens"]) == (model, "The rules.", 1_000)
        assert body["output_config"]["effort"] == "low"
        assert "temperature" not in body  # refused by this version
        schema = body["output_config"]["format"]["schema"]
    else:
        assert (body["model"], body["max_completion_tokens"]) == (model, 1_000)
        assert body["reasoning_effort"] == "low"
        assert body["response_format"]["json_schema"]["strict"] is True
        assert ("temperature" in body) is (provider == "groq")
        schema = body["response_format"]["json_schema"]["schema"]
    assert schema == {
        "type": "object",
        "properties": {"word": {"type": "string"}},
        "required": ["word"],
        "additionalProperties": False,
    }


@pytest.mark.parametrize("provider", list(KEYS))
def test_thinking_is_counted_as_output(db: sqlite3.Connection, provider: str) -> None:
    ai = Providers(db, keys=(provider,))
    ai.ask()
    price = MODELS[ai.client.model_for(AiTask.READ)].price
    exact = 1000 * price.input + 500 * price.output
    assert ai.budget.spent_today() * 1_000_000 == exact.to_integral_value("ROUND_CEILING")


def test_all_providers_share_one_daily_limit(db: sqlite3.Connection) -> None:
    ai = Providers(db)
    call = ai.budget.reserve("claude-sonnet-5-6", "x", 10)
    ai.budget.settle(call, input_tokens=0, output_tokens=99_990)  # $0.9999 at Anthropic
    with pytest.raises(DailyBudgetReachedError):
        ai.ask()  # at Groq
    assert ai.requests == []


def test_a_very_long_prompt_is_counted_at_its_higher_price(db: sqlite3.Connection) -> None:
    budget = AiBudget(db, Decimal(1))
    for tokens, cost in ((100_000, "0.01"), (100_001, "0.050001")):
        before = budget.spent_today()
        budget.settle(budget.reserve("claude-haiku-5-5", "x", 10), tokens, 0)
        assert budget.spent_today() - before == Decimal(cost)


def test_each_kind_of_work_gets_the_cheapest_tested_model() -> None:
    first = {task: candidates(task, KEYS)[0].id for task in AiTask}
    assert first == {
        AiTask.READ: "openai/gpt-oss-20b",
        AiTask.ANSWER: "openai/gpt-oss-20b",
        AiTask.RESUME: "openai/gpt-oss-120b",
        AiTask.WRITE: "openai/gpt-oss-120b",
    }
    for task in AiTask:
        others = [model for model in candidates(task, KEYS) if task not in model.tested_for]
        assert others == sorted(others, key=lambda model: model.usual_cost(task))


def test_an_expensive_model_is_never_used_without_being_chosen() -> None:
    for task in AiTask:
        for provider in KEYS:
            models = candidates(task, [provider])
            assert models
            assert all(model.usual_cost(task) < Decimal("0.003") for model in models)
    assert candidates(AiTask.WRITE, ["anthropic"], "claude-sonnet-5-6")[0].price.output == 10
    # A model of a provider without a key cannot be used.
    assert candidates(AiTask.WRITE, ["groq"], "claude-sonnet-5-6")[0].provider == "groq"


@pytest.mark.parametrize(
    "problem",
    [
        httpx2.Response(401, json={"error": {"message": "bad key"}}),
        httpx2.Response(429, headers={"retry-after": "3600"}),
        httpx2.Response(503),
        httpx2.ConnectError("down"),
        answer("groq", "not json"),
        answer("groq", is_cut=True),
    ],
)
def test_another_cheap_provider_steps_in(
    db: sqlite3.Connection, problem: httpx2.Response | Exception
) -> None:
    ai = Providers(db, lambda name: problem if name == "groq" else answer(name))
    assert ai.ask() == "ready"
    assert ai.asked[-1] == "openai"
    assert "instead" in ai.told[0]
    assert "Groq" in ai.told[0]


def test_a_provider_that_does_not_work_is_not_asked_first_again(db: sqlite3.Connection) -> None:
    ai = Providers(db, lambda name: httpx2.Response(401) if name == "groq" else answer(name))
    ai.ask()
    ai.ask()
    assert ai.asked.count("groq") == 1
    assert ai.client.model_for(AiTask.RESUME) == "gpt-6-luna"


def test_a_text_no_model_can_handle_does_not_end_the_work(db: sqlite3.Connection) -> None:
    ai = Providers(
        db, lambda name: httpx2.Response(401) if name == "groq" else answer(name, "not json")
    )
    with pytest.raises(InvalidAnswerError):
        ai.ask()


def test_an_account_without_credit_is_named(db: sqlite3.Connection) -> None:
    error = {"error": {"code": "insufficient_quota", "message": "You exceeded your quota."}}
    ai = Providers(db, lambda _: httpx2.Response(429, json=error), keys=("openai",))
    with pytest.raises(AiError, match="Your account at OpenAI has no credit left"):
        ai.ask()
    assert len(ai.asked) == 1
    assert ai.budget.spent_today() == 0


@pytest.mark.parametrize("provider", list(KEYS))
def test_no_error_shows_a_key(db: sqlite3.Connection, provider: str) -> None:
    for status in (400, 401, 403, 404, 500):
        reply = httpx2.Response(status, json={"error": {"message": "no", "type": "wrong"}})
        with pytest.raises(AiError) as raised:
            Providers(db, always(reply), keys=(provider,)).ask()
        assert KEYS[provider] not in str(raised.value)


def test_keys_are_recognised_and_not_mixed_up() -> None:
    for name, provider in PROVIDERS.items():
        assert clean_key(provider, f" {provider.key_name}={KEYS[name]}\n") == KEYS[name]
        for other, key in KEYS.items():
            assert other == name or clean_key(provider, key) is None, (name, other)
    # An administrator's key can do far more than ask questions.
    assert clean_key(PROVIDERS["anthropic"], "sk-ant-admin01-" + "x" * 40) is None


def models_of(provider: str) -> httpx2.Response:
    ids = [model.id for model in MODELS.values() if model.provider == provider]
    if provider == "google":
        return httpx2.Response(200, json={"models": [{"name": f"models/{x}"} for x in ids]})
    return httpx2.Response(200, json={"data": [{"id": x} for x in ids]})


@pytest.mark.parametrize("provider", list(KEYS))
def test_a_key_is_tried_before_it_is_saved(
    db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    works = False

    def reply(name: str) -> httpx2.Response:
        if ai.requests[-1].method == "GET":
            return models_of(name)
        return answer(name) if works else httpx2.Response(403, json={"error": {"message": "no"}})

    ai = Providers(db, reply)
    with pytest.raises(AiError, match="Nothing was saved"):
        save_api_key(data_dir, provider, KEYS[provider], ai.budget, ai.http)
    assert list(data_dir.iterdir()) == []

    works = True
    save_api_key(data_dir, provider, KEYS[provider], ai.budget, ai.http)
    assert KEYS[provider].encode() not in (data_dir / f"{provider}.secret").read_bytes()
    settings = load_ai_settings(data_dir)
    assert settings.keys[provider].get_secret_value() == KEYS[provider]
    assert KEYS[provider] not in repr(settings)
    assert 0 < ai.budget.spent_today() < Decimal("0.002")

    forget_api_key(data_dir, provider)
    with pytest.raises(AiError, match="No AI key"):
        load_ai_settings(data_dir)


def test_a_damaged_key_does_not_stop_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    (tmp_path / "groq.secret").write_bytes(b"damaged")
    with pytest.raises(AiError, match="Groq key cannot be read"):
        load_ai_settings(tmp_path)
    (tmp_path / ".env").write_text(f"OPENAI_API_KEY={KEYS['openai']}\n", encoding="utf-8")
    assert list(load_ai_settings(tmp_path).keys) == ["openai"]


def test_keys_of_other_programs_are_left_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.setenv(name, "of-another-program")
    with pytest.raises(AiError, match="No AI key"):
        load_ai_settings(tmp_path)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=for-jobcopilot\n", encoding="utf-8")
    assert list(load_ai_settings(tmp_path).keys) == ["google"]


def test_the_choice_of_a_model_is_kept_until_it_is_taken_back(tmp_path: Path) -> None:
    assert load_choices(tmp_path) == {}
    save_choice(tmp_path, AiTask.WRITE, "claude-sonnet-5-6")
    save_choice(tmp_path, AiTask.READ, "gpt-6-luna")
    save_choice(tmp_path, AiTask.READ, None)
    assert load_choices(tmp_path) == {AiTask.WRITE: "claude-sonnet-5-6"}
    with pytest.raises(ValueError, match="Unknown"):
        save_choice(tmp_path, AiTask.READ, "some/model")
    # A model that is not offered any more must not stop the work.
    (tmp_path / CHOICES_FILE).write_text('{"models": {"write": "old-model"}}', encoding="utf-8")
    assert load_choices(tmp_path) == {}


def test_a_chosen_model_is_asked_first(db: sqlite3.Connection) -> None:
    ai = Providers(db, choices={AiTask.WRITE: "claude-sonnet-5-6"})
    ai.ask(AiTask.WRITE)
    ai.ask(AiTask.READ)
    assert ai.asked == ["anthropic", "groq"]
    assert json.loads(ai.requests[0].content)["model"] == "claude-sonnet-5-6"
