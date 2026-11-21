"""Classify Gemini and ingest failures for vault-visible notes."""

from __future__ import annotations

RATE_LIMIT = "rate_limit"
SAFETY_FILTER = "safety_filter"
MODEL_NOT_FOUND = "model_not_found"
TRUNCATED_OUTPUT = "truncated_output"
EMPTY_RESPONSE = "empty_response"
GIT_DELIVERY = "git_delivery"
SCHEMA_REJECTED = "schema_rejected"
TRANSCRIPTION_FAILED = "transcription_failed"
SUSPECTED_HALLUCINATION = "suspected_hallucination"
EMPTY_TRANSCRIPT = "empty_transcript"
NO_SPEECH = "no_speech_detected"

CONTENT_REJECTION_KINDS = frozenset({SUSPECTED_HALLUCINATION, EMPTY_TRANSCRIPT, NO_SPEECH})

_RETRY_FROM_FAILED = (
    "The audio is in `sources/samsung/failed/`. "
    "Retry with `scripts/retry_failed_voice.ps1`, which moves it back to `raw/` so Eventarc runs it again."
)

_NEXT_STEPS = {
    RATE_LIMIT: "Wait a few minutes, then move the file from `failed/` back to `raw/` so Eventarc retries.",
    SAFETY_FILTER: "Review the recording. If it should be processed, retry after confirming the audio is expected content.",
    MODEL_NOT_FOUND: "Check `GEMINI_MODEL` and `GEMINI_LOCATION` on Cloud Run. See docs/troubleshooting.md.",
    TRUNCATED_OUTPUT: "The clip may be too long for a single pass. Confirm chunking is enabled and retry.",
    EMPTY_RESPONSE: "Gemini returned no JSON. Retry once. If it repeats, check Cloud Logging for safety or quota blocks.",
    GIT_DELIVERY: "Transcription may already be in `pending/`. Fix git credentials or the deploy key, then retry the blob.",
    SCHEMA_REJECTED: "Gemini rejected the response schema (often Pydantic `examples=`). Remove extra JSON Schema keys from MeetingPayload and redeploy.",
    TRANSCRIPTION_FAILED: "See Cloud Logging for the stack trace. Fix the cause, then move the file from `failed/` back to `raw/`.",
    SUSPECTED_HALLUCINATION: (
        "The transcript matched the hallucination heuristic (a generic meeting script). "
        f"{_RETRY_FROM_FAILED} The transcript Gemini produced is below."
    ),
    EMPTY_TRANSCRIPT: f"Gemini returned no transcript lines. {_RETRY_FROM_FAILED}",
    NO_SPEECH: f"Gemini reported no speech in the recording. {_RETRY_FROM_FAILED}",
}


class ContentRejectedError(Exception):
    """Transcript was produced, then a content check refused it. Message is the reason code."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    ((SUSPECTED_HALLUCINATION,), SUSPECTED_HALLUCINATION),
    ((EMPTY_TRANSCRIPT,), EMPTY_TRANSCRIPT),
    ((NO_SPEECH,), NO_SPEECH),
    (("gitsyncerror", "failed to push"), GIT_DELIVERY),
    (("429", "resource exhausted", "resource_exhausted", "rate limit"), RATE_LIMIT),
    (("blocked", "safety", "prohibited"), SAFETY_FILTER),
    (("404", "not_found", "not found"), MODEL_NOT_FOUND),
    (("truncated",), TRUNCATED_OUTPUT),
    (("empty response",), EMPTY_RESPONSE),
    (("extra_forbidden", "extra inputs are not permitted"), SCHEMA_REJECTED),
)


def classify_ingest_error(exc: Exception) -> str:
    """Return a stable error kind from an exception message."""
    text = f"{type(exc).__name__} {exc}".lower()
    for needles, kind in _RULES:
        if any(needle in text for needle in needles):
            return kind
    return TRANSCRIPTION_FAILED


def next_step_for(kind: str) -> str:
    """Return operator guidance for an error kind."""
    return _NEXT_STEPS.get(kind, _NEXT_STEPS[TRANSCRIPTION_FAILED])
