"""Tests for Gemini error classification and failure notes."""

from src.delivery.git_sync import GitSyncError
from src.models import NoteMetadata
from src.processing.gemini_errors import (
    EMPTY_TRANSCRIPT,
    GIT_DELIVERY,
    MODEL_NOT_FOUND,
    NO_SPEECH,
    RATE_LIMIT,
    SAFETY_FILTER,
    SUSPECTED_HALLUCINATION,
    TRUNCATED_OUTPUT,
    ContentRejectedError,
    classify_ingest_error,
)
from src.processing.generator import generate_failure_note


def test_classify_rate_limit():
    assert classify_ingest_error(RuntimeError("429 RESOURCE_EXHAUSTED")) == RATE_LIMIT


def test_classify_model_not_found():
    assert classify_ingest_error(RuntimeError("404 NOT_FOUND for gemini-3.5-flash")) == MODEL_NOT_FOUND


def test_classify_safety():
    assert classify_ingest_error(RuntimeError("response blocked by safety filters")) == SAFETY_FILTER


def test_classify_truncated():
    assert classify_ingest_error(RuntimeError("Transcription truncated: max tokens")) == TRUNCATED_OUTPUT


def test_classify_git():
    assert classify_ingest_error(GitSyncError("push failed")) == GIT_DELIVERY


def test_classify_content_rejections():
    assert classify_ingest_error(ContentRejectedError(SUSPECTED_HALLUCINATION)) == SUSPECTED_HALLUCINATION
    assert classify_ingest_error(ContentRejectedError(EMPTY_TRANSCRIPT)) == EMPTY_TRANSCRIPT
    assert classify_ingest_error(ContentRejectedError(NO_SPEECH)) == NO_SPEECH


def test_generate_failure_note_includes_operator_steps():
    meta = NoteMetadata(
        date="2026-09-09",
        title="Standup (ingest failed)",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/standup.m4a",
        status="failed",
    )
    md = generate_failure_note(meta, RuntimeError("429 RESOURCE_EXHAUSTED"))

    assert "status: failed" in md
    assert "error_kind: rate_limit" in md
    assert "# Ingest failed" in md
    assert "429" in md
    assert "failed/" in md


def test_generate_failure_note_includes_rejected_transcript():
    meta = NoteMetadata(
        date="2026-10-09",
        title="Acme (ingest failed)",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/Acme.m4a",
        status="failed",
    )
    md = generate_failure_note(
        meta,
        ContentRejectedError(SUSPECTED_HALLUCINATION),
        transcript="**Sam Ortiz:** We built this inside the packaging company.",
    )

    assert "error_kind: suspected_hallucination" in md
    assert "retry_failed_voice.ps1" in md
    assert "## Transcript" in md
    assert "Sam Ortiz" in md
