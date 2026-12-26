"""Groq requests with strict JSON answers. Every request goes through the daily budget."""

import json
import os
import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
from dotenv import dotenv_values
from pydantic import BaseModel, SecretStr, ValidationError

from job_copilot.core.budget import AiBudget
from job_copilot.core.vault import VaultError, read_encrypted, write_encrypted

API_URL = "https://api.groq.com/openai/v1/chat/completions"
MODELS_URL = "https://api.groq.com/openai/v1/models"
KEY_FILE = "groq.secret"
ATTEMPTS = 3
# Used after a malformed answer. The same request mostly fails again, and so does one that only has
# a higher temperature (6 of 10 tries). With more reasoning, 10 of 10 worked.
RETRY_CHANGES = {"temperature": 0.3, "reasoning_effort": "medium"}
MAX_WAIT_SECONDS = 60


class AiError(Exception):
    """The AI could not answer. The message is safe to show and never contains the key."""


class InvalidAnswerError(AiError):
    """The model kept failing on this text. Other texts may well work."""


class AiSettings(BaseModel):
    api_key: SecretStr
    model: str = "openai/gpt-oss-20b"
    tailor_model: str = "openai/gpt-oss-120b"


def load_ai_settings(data_dir: Path) -> AiSettings:
    """Read settings from environment variables, then `.env` in the data folder.

    A key saved in the dashboard is the newest choice of the user, so it comes first.
    """
    values = dotenv_values(data_dir / ".env") | os.environ
    names = {
        "api_key": "GROQ_API_KEY",
        "model": "GROQ_MODEL",
        "tailor_model": "GROQ_TAILOR_MODEL",
    }
    found = {field: value for field, name in names.items() if (value := values.get(name))}
    if (data_dir / KEY_FILE).exists():
        try:
            found["api_key"] = read_encrypted(data_dir / KEY_FILE, KEY_FILE).decode()
        except (OSError, VaultError) as error:
            raise AiError("The saved Groq key cannot be read. Enter it again.") from error
    if "api_key" not in found:
        raise AiError(f"GROQ_API_KEY is missing. Add it to {data_dir / '.env'}")
    return AiSettings.model_validate(found)


def save_api_key(data_dir: Path, typed: str, http: httpx2.Client) -> None:
    """Test a key with a free request and save it in encrypted form. It is never shown again."""
    key = re.sub(r"\s", "", typed).removeprefix("GROQ_API_KEY=").strip("\"'")
    if not re.fullmatch(r"gsk_[A-Za-z0-9]{20,}", key):
        raise AiError("That is not a Groq key. It starts with gsk_. Nothing was saved.")
    try:
        status = http.get(MODELS_URL, headers={"Authorization": f"Bearer {key}"}).status_code
    except httpx2.RequestError as error:
        raise AiError("Could not connect to Groq. Nothing was saved.") from error
    if status != 200:
        raise AiError(f"Groq did not accept the key (error {status}). Nothing was saved.")
    write_encrypted(data_dir / KEY_FILE, KEY_FILE, key.encode())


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


class GroqClient:
    def __init__(
        self,
        settings: AiSettings,
        budget: AiBudget,
        http: httpx2.Client,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.settings = settings
        self._budget = budget
        self._http = http
        self._sleep = sleep

    def ask[T: BaseModel](
        self, model: str, system: str, user: str, answer: type[T], max_output_tokens: int
    ) -> T:
        request = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0,
            "max_completion_tokens": max_output_tokens,
            "reasoning_effort": "low",
            "include_reasoning": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": answer.__name__,
                    "strict": True,
                    "schema": strict_schema(answer),
                },
            },
        }
        content = self._send(model, request, max_output_tokens)
        try:
            return answer.model_validate_json(content)
        except ValidationError as error:
            raise InvalidAnswerError("Groq returned an incomplete or invalid answer.") from error

    def _send(self, model: str, request: dict[str, Any], max_output_tokens: int) -> str:
        problem, failure = "", AiError
        for attempt in range(ATTEMPTS):
            wait, failure = 2.0**attempt, AiError
            body = json.dumps(request)
            reservation = self._budget.reserve(model, body, max_output_tokens)
            try:
                response = self._http.post(
                    API_URL,
                    content=body,
                    headers={
                        "Authorization": f"Bearer {self.settings.api_key.get_secret_value()}",
                        "Content-Type": "application/json",
                    },
                )
            except httpx2.ConnectError:
                self._budget.release(reservation)
                problem = "Could not connect to Groq."
            except httpx2.RequestError:
                # Groq may have done the work, so the reserved cost stays counted.
                problem = "The connection to Groq failed."
            else:
                if response.status_code == 200:
                    return self._read(response, reservation)
                # Groq does not charge for rejected requests or server errors. A 400 can follow
                # a failed answer, so that one stays counted.
                if response.status_code != 400:
                    self._budget.release(reservation)
                if response.status_code == 429:
                    problem = "Groq's rate limit was reached."
                    wait = _retry_after(response) or wait
                    if wait > MAX_WAIT_SECONDS:
                        raise AiError(f"{problem} Try again in {wait / 60:.0f} minutes.")
                elif response.status_code >= 500:
                    problem = f"Groq is unavailable (error {response.status_code})."
                elif response.status_code == 401:
                    raise AiError(
                        "Groq rejected the API key. Check GROQ_API_KEY, or enter a new one."
                    )
                else:
                    code, message = _error_details(response)
                    if code != "json_validate_failed":
                        raise AiError(f"Groq refused the request ({code}): {message}")
                    # The model wrote a malformed answer.
                    problem, failure = "Groq could not produce a valid answer.", InvalidAnswerError
                    request = request | RETRY_CHANGES
            if attempt < ATTEMPTS - 1:
                self._sleep(wait)
        raise failure(f"{problem} Gave up after {ATTEMPTS} attempts.")

    def _read(self, response: httpx2.Response, reservation: int) -> str:
        try:
            data = response.json()
            usage = data["usage"]
            self._budget.settle(
                reservation, int(usage["prompt_tokens"]), int(usage["completion_tokens"])
            )
            return str(data["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError, ValueError) as error:
            raise AiError("Groq sent a reply that could not be read.") from error


def _error_details(response: httpx2.Response) -> tuple[str, str]:
    """Groq's error code and message, or the HTTP status if there is none."""
    try:
        error = response.json()["error"]
        return str(error.get("code") or response.status_code), str(error["message"])[:300]
    except (KeyError, TypeError, ValueError, AttributeError):
        return str(response.status_code), "no details given"


def _retry_after(response: httpx2.Response) -> float | None:
    try:
        return max(float(response.headers["retry-after"]), 0)
    except (KeyError, ValueError):
        return None
