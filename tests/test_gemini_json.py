"""Structured JSON calls must not let thinking eat the output cap."""

import pytest
from pydantic import BaseModel

from src.adapters.gemini import GeminiLanguageModel
from src.config.settings import Settings


class _Draft(BaseModel):
    name: str = ""


def _settings() -> Settings:
    return Settings(gcp_project="your-project-id", ingest_bucket="my-ingest")


class _Response:
    def __init__(self, text: str, reason: str = "") -> None:
        self.text = text
        self.candidates = [_Candidate(reason)] if reason else []


class _Candidate:
    def __init__(self, reason: str) -> None:
        self.finish_reason = reason


class _Models:
    def __init__(self, response: _Response) -> None:
        self.response = response
        self.kwargs: dict[str, object] = {}

    def generate_content(self, **kwargs: object) -> _Response:
        self.kwargs = kwargs
        return self.response


class _Client:
    def __init__(self, response: _Response) -> None:
        self.models = _Models(response)


def test_thinking_level_is_sent_and_max_tokens_fails_loud():
    client = _Client(_Response('{"name": "Chris"}', "MAX_TOKENS"))
    model = GeminiLanguageModel(_settings(), client=client)
    with pytest.raises(RuntimeError, match="Truncated JSON output") as raised:
        model.complete_json(
            system="seat",
            prompt="transcript",
            schema=_Draft,
            max_output_tokens=8192,
            thinking_level="minimal",
        )
    assert getattr(raised.value, "partial", "") == '{"name": "Chris"}'
    config = client.models.kwargs["config"]
    assert config.max_output_tokens == 8192
    assert config.thinking_config.thinking_level.value == "MINIMAL"


def test_complete_json_returns_text_when_the_answer_finishes():
    client = _Client(_Response('{"name": "Chris"}', "STOP"))
    model = GeminiLanguageModel(_settings(), client=client)
    text = model.complete_json(
        system="seat",
        prompt="transcript",
        schema=_Draft,
        thinking_level="minimal",
    )
    assert text == '{"name": "Chris"}'
