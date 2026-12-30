"""AI requests with strict JSON answers. Every request goes through the daily budget."""

import contextlib
import json
import os
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import httpx2
from dotenv import dotenv_values
from pydantic import BaseModel, SecretStr, ValidationError

from job_copilot.ai.providers import PROVIDERS, Provider, Question, clean_key
from job_copilot.core.ai_models import (
    AiModel,
    AiTask,
    candidates,
    load_choices,
)
from job_copilot.core.budget import AiBudget
from job_copilot.core.vault import VaultError, read_encrypted, write_encrypted

ATTEMPTS = 3
MAX_WAIT_SECONDS = 60


class AiError(Exception):
    """The AI could not answer. The message is safe to show and never contains a key."""


class InvalidAnswerError(AiError):
    """The model kept failing on this text. Other texts may well work."""


class AiSettings(BaseModel):
    """The keys the user gave to JobCopilot, and the models they picked."""

    keys: dict[str, SecretStr]
    choices: dict[AiTask, str] = {}

    def models(self, task: AiTask) -> list[AiModel]:
        return candidates(task, self.keys, self.choices.get(task))


def key_file(provider: str) -> str:
    return f"{provider}.secret"


def saved_keys(data_dir: Path) -> dict[str, SecretStr]:
    """The keys from the dashboard, then those from `.env` in the data folder.

    Only Groq's is also taken from the environment. Keys of other providers may lie there for other
    programs of the user, and JobCopilot must not spend from those. A damaged file counts as no key,
    so that it does not stop the other providers.
    """
    values = dotenv_values(data_dir / ".env")
    groq = PROVIDERS["groq"].key_name
    values = {**values, groq: os.environ.get(groq) or values.get(groq)}
    keys = {}
    for provider in PROVIDERS.values():
        path = data_dir / key_file(provider.key)
        if path.exists():
            with contextlib.suppress(OSError, VaultError):
                keys[provider.key] = SecretStr(read_encrypted(path, path.name).decode())
        elif value := values.get(provider.key_name):
            keys[provider.key] = SecretStr(value)
    return keys


def load_ai_settings(data_dir: Path) -> AiSettings:
    keys = saved_keys(data_dir)
    if not keys:
        for provider in PROVIDERS.values():
            if (data_dir / key_file(provider.key)).exists():
                raise AiError(f"The saved {provider.label} key cannot be read. Enter it again.")
        raise AiError("No AI key is saved yet. Add one on the Accounts page of the dashboard.")
    return AiSettings(keys=keys, choices=load_choices(data_dir))


def save_api_key(
    data_dir: Path, provider_key: str, typed: str, budget: AiBudget, http: httpx2.Client
) -> None:
    """Try a key and save it in encrypted form. It is never shown again.

    First a free request, then a tiny real one, which also shows whether the account has credit.
    """
    provider = PROVIDERS[provider_key]
    key = clean_key(provider, typed)
    if key is None:
        start = f" It starts with {provider.key_start}." if provider.key_start else ""
        raise AiError(f"That is not a key of {provider.label}.{start} Nothing was saved.")
    try:
        response = http.get(provider.models_url, headers=provider.headers(key))
    except httpx2.RequestError as error:
        raise AiError(f"Could not connect to {provider.label}. Nothing was saved.") from error
    if response.status_code != 200:
        raise AiError(
            f"{provider.label} did not accept the key (error {response.status_code}). "
            "Nothing was saved."
        )
    model = candidates(AiTask.READ, [provider.key])[0]
    try:
        if model.id not in provider.model_names(response.json()):
            raise AiError(f"This key cannot use {model.label}. Nothing was saved.")
    except (KeyError, TypeError, ValueError) as error:
        raise AiError(f"{provider.label} sent an answer that could not be read.") from error
    client = AiClient(AiSettings(keys={provider.key: SecretStr(key)}), budget, http)
    try:
        client.ask(AiTask.READ, "Copy the word from the text.", "ready", _Word, 1_000)
    except AiError as error:
        raise AiError(f"{error} Nothing was saved.") from error
    path = data_dir / key_file(provider.key)
    write_encrypted(path, path.name, key.encode())


class _Word(BaseModel):
    word: str


def forget_api_key(data_dir: Path, provider_key: str) -> None:
    """Delete a key that was saved in the dashboard."""
    (data_dir / key_file(PROVIDERS[provider_key].key)).unlink(missing_ok=True)


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema in the form strict mode needs: no references, every property required."""
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def convert(node: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in node:
            return convert(definitions[node["$ref"].rsplit("/", 1)[-1]])
        result: dict[str, Any] = {key: node[key] for key in ("type", "enum") if key in node}
        if "anyOf" in node:
            result["anyOf"] = [convert(option) for option in node["anyOf"]]
        if "items" in node:
            result["items"] = convert(node["items"])
        if "properties" in node:
            result["properties"] = {k: convert(v) for k, v in node["properties"].items()}
            result["required"] = list(node["properties"])
            result["additionalProperties"] = False
        return result

    return convert(schema)


class AiClient:
    def __init__(
        self,
        settings: AiSettings,
        budget: AiBudget,
        http: httpx2.Client,
        sleep: Callable[[float], None] = time.sleep,
        tell: Callable[[str], None] = lambda _: None,
    ) -> None:
        self.settings = settings
        self._budget = budget
        self._http = http
        self._sleep = sleep
        self._tell = tell
        self._failed: set[str] = set()

    def model_for(self, task: AiTask) -> str:
        """The model that is asked first for this kind of work."""
        return next((model.id for model in self._models(task)), "")

    def _models(self, task: AiTask) -> list[AiModel]:
        """One model of each provider. A provider that did not work is asked last from then on."""
        first: dict[str, AiModel] = {}
        for model in self.settings.models(task):
            first.setdefault(model.provider, model)
        return sorted(first.values(), key=lambda model: model.provider in self._failed)

    def ask[T: BaseModel](
        self, task: AiTask, system: str, user: str, answer: type[T], max_output_tokens: int
    ) -> T:
        """Ask the model for this kind of work. If it fails, a cheap one elsewhere is asked."""
        models = self._models(task)
        if not models:
            raise AiError("None of the saved AI keys can be used for this.")
        schema = strict_schema(answer)
        problems: list[AiError] = []
        for number, model in enumerate(models):
            question = Question(model.id, system, user, answer.__name__, schema, max_output_tokens)
            provider = PROVIDERS[model.provider]
            try:
                return self._answer(provider, question, answer)
            except AiError as error:
                problems.append(error)
                if not isinstance(error, InvalidAnswerError):
                    self._failed.add(provider.key)
                if number + 1 < len(models):
                    self._tell(f"{error} Asking {models[number + 1].label} instead.")
        # One text that no model can handle must not end the work on the others.
        raise next((e for e in problems if isinstance(e, InvalidAnswerError)), problems[0])

    def _answer[T: BaseModel](self, provider: Provider, question: Question, answer: type[T]) -> T:
        content = self._send(provider, question)
        try:
            return answer.model_validate_json(content)
        except ValidationError as error:
            raise InvalidAnswerError(
                f"{provider.label} returned an incomplete or invalid answer."
            ) from error

    def _send(self, provider: Provider, question: Question) -> str:
        name, key = provider.label, self.settings.keys[provider.key].get_secret_value()
        problem, failure = "", AiError
        for attempt in range(ATTEMPTS):
            wait, failure = 2.0**attempt, AiError
            body = json.dumps(provider.body(question))
            reservation = self._budget.reserve(question.model, body, question.max_output_tokens)
            try:
                response = self._http.post(
                    provider.address(question),
                    content=body,
                    headers=provider.headers(key) | {"Content-Type": "application/json"},
                )
            except httpx2.ConnectError:
                self._budget.release(reservation)
                problem = f"Could not connect to {name}."
            except httpx2.RequestError:
                # The work may have been done, so the reserved cost stays counted.
                problem = f"The connection to {name} failed."
            else:
                status = response.status_code
                if status == 200:
                    return self._read(provider, response, reservation)
                # Rejected requests and server errors cost nothing.
                if status != 400 or not provider.charges_refused:
                    self._budget.release(reservation)
                code, message = _error_details(response)
                if status == 429:
                    if code == "insufficient_quota":
                        raise AiError(f"Your account at {name} has no credit left.")
                    problem = f"{name}'s rate limit was reached."
                    wait = _retry_after(response) or wait
                    if wait > MAX_WAIT_SECONDS:
                        raise AiError(f"{problem} Try again in {wait / 60:.0f} minutes.")
                elif status >= 500:
                    problem = f"{name} is unavailable (error {status})."
                elif status == 401:
                    raise AiError(f"{name} rejected the API key. Enter a new one.")
                elif code == "json_validate_failed":  # the model wrote a malformed answer
                    problem = f"{name} could not produce a valid answer."
                    failure = InvalidAnswerError
                    question = question._replace(is_retry=True)
                else:
                    raise AiError(f"{name} refused the request ({code}): {message}")
            if attempt < ATTEMPTS - 1:
                self._sleep(wait)
        raise failure(f"{problem} Gave up after {ATTEMPTS} attempts.")

    def _read(self, provider: Provider, response: httpx2.Response, reservation: int) -> str:
        try:
            data = response.json()
            self._budget.settle(reservation, *provider.usage(data))
            reply = provider.reply(data)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            raise AiError(f"{provider.label} sent a reply that could not be read.") from error
        if not reply.is_complete:
            raise InvalidAnswerError(f"{provider.label} did not finish its answer.")
        return reply.text


def _error_details(response: httpx2.Response) -> tuple[str, str]:
    """The provider's error code and message, or the HTTP status if there is none."""
    try:
        error: Mapping[str, Any] = response.json()["error"]
        code = error.get("code") or error.get("type") or response.status_code
        return str(code), str(error["message"])[:300]
    except (KeyError, TypeError, ValueError, AttributeError):
        return str(response.status_code), "no details given"


def _retry_after(response: httpx2.Response) -> float | None:
    try:
        return max(float(response.headers["retry-after"]), 0)
    except (KeyError, ValueError):
        return None
