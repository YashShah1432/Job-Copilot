"""How each AI provider wants to be asked, and how its answers are read.

Every request asks for JSON in a fixed form and for little thinking, since thinking costs as much
as writing.
"""

import re
from collections.abc import Mapping
from typing import Any, NamedTuple

Json = dict[str, Any]


class Question(NamedTuple):
    model: str
    system: str
    user: str
    name: str
    schema: Json
    max_output_tokens: int
    # The first try failed, so think a little more.
    is_retry: bool = False

    @property
    def effort(self) -> str:
        return "medium" if self.is_retry else "low"


class Reply(NamedTuple):
    text: str
    is_complete: bool


class Provider:
    """Requests in OpenAI's format, which others understand too."""

    key = "openai"
    label = "OpenAI"
    key_name = "OPENAI_API_KEY"
    key_page = "https://platform.openai.com/api-keys"
    key_start = "sk-"
    key_pattern = r"sk-(?!ant-)[\w-]{20,}"
    note = ""
    models_url = "https://api.openai.com/v1/models"
    url = "https://api.openai.com/v1/chat/completions"
    # Whether a refused request (error 400) can have cost something.
    charges_refused = False

    def headers(self, api_key: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {api_key}"}

    def address(self, question: Question) -> str:
        del question
        return self.url

    def body(self, question: Question) -> Json:
        return {
            "model": question.model,
            "messages": [
                {"role": "system", "content": question.system},
                {"role": "user", "content": question.user},
            ],
            "max_completion_tokens": question.max_output_tokens,
            "reasoning_effort": question.effort,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": question.name,
                    "strict": True,
                    "schema": question.schema,
                },
            },
        } | self.extras(question)

    def extras(self, question: Question) -> Json:
        del question
        return {"store": False}

    def usage(self, data: Json) -> tuple[int, int]:
        """Input and output tokens, with those spent on thinking."""
        usage = data["usage"]
        return int(usage["prompt_tokens"]), int(usage["completion_tokens"])

    def reply(self, data: Json) -> Reply:
        choice = data["choices"][0]
        is_cut = choice.get("finish_reason") in ("length", "content_filter")
        return Reply(str(choice["message"]["content"]), not is_cut)

    def model_names(self, data: Json) -> set[str]:
        return {str(model["id"]) for model in data["data"]}


class Groq(Provider):
    key = "groq"
    label = "Groq"
    key_name = "GROQ_API_KEY"
    key_page = "https://console.groq.com/keys"
    key_start = "gsk_"
    key_pattern = r"gsk_[A-Za-z0-9]{20,}"
    models_url = "https://api.groq.com/openai/v1/models"
    url = "https://api.groq.com/openai/v1/chat/completions"
    charges_refused = True  # a 400 can follow an answer that did not fit the form

    def extras(self, question: Question) -> Json:
        # The same request mostly fails again, and so does one that only has a higher temperature
        # (6 of 10 tries). With more reasoning, 10 of 10 worked.
        return {"temperature": 0.3 if question.is_retry else 0, "include_reasoning": False}


class Anthropic(Provider):
    key = "anthropic"
    label = "Anthropic"
    key_name = "ANTHROPIC_API_KEY"
    key_page = "https://platform.claude.com/settings/keys"
    key_start = "sk-ant-"
    key_pattern = r"sk-ant-(?!admin)[\w-]{20,}"
    models_url = "https://api.anthropic.com/v1/models?limit=1000"
    url = "https://api.anthropic.com/v1/messages"

    def headers(self, api_key: str) -> dict[str, str]:
        return {"x-api-key": api_key, "anthropic-version": "2026-10-21"}

    def body(self, question: Question) -> Json:
        return {
            "model": question.model,
            "max_tokens": question.max_output_tokens,
            "system": question.system,
            "messages": [{"role": "user", "content": question.user}],
            "output_config": {
                "effort": question.effort,
                "format": {"type": "json_schema", "schema": question.schema},
            },
        }

    def usage(self, data: Json) -> tuple[int, int]:
        usage = data["usage"]
        cached = ("cache_creation_input_tokens", "cache_read_input_tokens")
        read = sum(int(usage.get(name) or 0) for name in ("input_tokens", *cached))
        return read, int(usage["output_tokens"])

    def reply(self, data: Json) -> Reply:
        text = "".join(part["text"] for part in data["content"] if part["type"] == "text")
        return Reply(text, data.get("stop_reason") == "end_turn")


class Google(Provider):
    key = "google"
    label = "Google Gemini"
    key_name = "GEMINI_API_KEY"
    key_page = "https://aistudio.google.com/api-keys"
    key_start = ""
    key_pattern = r"(?!sk-|gsk_)[\w.-]{30,}"
    note = (
        "With a free key, Google may use what is sent to improve its products, and that includes "
        "your resume. With billing turned on, it does not."
    )
    models_url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000"
    url = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"

    def headers(self, api_key: str) -> dict[str, str]:
        return {"x-goog-api-key": api_key}

    def address(self, question: Question) -> str:
        return self.url.format(question.model)

    def body(self, question: Question) -> Json:
        return {
            "systemInstruction": {"parts": [{"text": question.system}]},
            "contents": [{"role": "user", "parts": [{"text": question.user}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseJsonSchema": question.schema,
                "maxOutputTokens": question.max_output_tokens,
                "thinkingConfig": {"thinkingLevel": question.effort.upper()},
            },
        }

    def usage(self, data: Json) -> tuple[int, int]:
        usage = data["usageMetadata"]
        read = int(usage["promptTokenCount"])
        written = sum(
            int(usage.get(name) or 0) for name in ("candidatesTokenCount", "thoughtsTokenCount")
        )
        return read, max(written, int(usage.get("totalTokenCount") or 0) - read)

    def reply(self, data: Json) -> Reply:
        candidate = data["candidates"][0]
        parts = candidate.get("content", {}).get("parts", [])
        text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
        return Reply(text, candidate.get("finishReason") == "STOP")

    def model_names(self, data: Json) -> set[str]:
        return {str(model["name"]).removeprefix("models/") for model in data["models"]}


PROVIDERS: Mapping[str, Provider] = {
    provider.key: provider for provider in (Groq(), Provider(), Anthropic(), Google())
}


def clean_key(provider: Provider, typed: str) -> str | None:
    """The key in what was typed or pasted, or None if it cannot be one of this provider."""
    key = re.sub(r"\s", "", typed).removeprefix(f"{provider.key_name}=").strip("\"'")
    return key if re.fullmatch(provider.key_pattern, key) else None
