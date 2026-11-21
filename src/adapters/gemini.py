"""Gemini as a LanguageModel. Swap this file for Claude or Grok."""

from __future__ import annotations

from typing import TYPE_CHECKING

from google import genai
from google.genai import types

if TYPE_CHECKING:
    from pydantic import BaseModel

    from ..config import Settings


def genai_client(settings: Settings) -> genai.Client:
    api_key = settings.gemini_api_key.strip()
    if api_key:
        return genai.Client(api_key=api_key)
    return genai.Client(
        vertexai=True,
        project=settings.gcp_project,
        location=settings.gemini_location,
    )


class GeminiLanguageModel:
    """Pass 2 JSON rewrite via the Gemini API."""

    def __init__(self, settings: Settings, client: object | None = None) -> None:
        self.settings = settings
        self._client = client

    def client(self) -> genai.Client:
        if self._client is None:
            self._client = genai_client(self.settings)
        return self._client

    def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: type[BaseModel],
        temperature: float = 0.0,
        max_output_tokens: int = 4096,
        thinking_level: str | None = None,
    ) -> str:
        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_output_tokens,
            response_mime_type="application/json",
            response_schema=schema,
        )
        if thinking_level:
            # Thoughts share max_output_tokens. A medium think on a long transcript
            # can cut the JSON off mid-string (finish_reason MAX_TOKENS).
            config.thinking_config = types.ThinkingConfig(thinking_level=thinking_level)
        response = self.client().models.generate_content(
            model=self.settings.gemini_model,
            contents=[system, prompt],
            config=config,
        )
        text = response.text or ""
        reason = _finish_reason(response)
        if "MAX_TOKENS" in reason:
            raise TruncatedJsonError(f"Truncated JSON output (finish_reason={reason}, {len(text)} chars)", text)
        if not text:
            raise RuntimeError("Empty model response")
        return text


class TruncatedJsonError(RuntimeError):
    """Visible JSON stopped early. `partial` is the text Gemini did return."""

    def __init__(self, message: str, partial: str) -> None:
        super().__init__(message)
        self.partial = partial


def _finish_reason(response: object) -> str:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        return ""
    reason = getattr(candidates[0], "finish_reason", None)
    return str(reason or "")
