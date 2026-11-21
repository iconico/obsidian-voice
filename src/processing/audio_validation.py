"""Pre- and post-transcription checks to reject empty or hallucinated audio."""

from __future__ import annotations

from ..models import MeetingPayload

GENERIC_MEETING_OPENERS = (
    "good morning team",
    "good morning everyone",
    "thanks for joining",
    "let's start with an update",
)

GENERIC_SPEAKER_LABELS = frozenset({"Speaker 1", "Speaker 2", "Speaker 3"})

MIN_SPEAKER_LABELS_WITH_OPENER = 3
MIN_VOCAB_HITS_WITH_OPENER = 2
MIN_TRANSCRIPT_LINES_FABRICATED = 6


def reject_reason_for_blob_size(size_bytes: int | None, *, min_bytes: int) -> str | None:
    """Return a skip reason when the GCS object is missing or too small."""
    if size_bytes is None or size_bytes < min_bytes:
        return f"blob_too_small:{size_bytes or 0}"
    return None


def reject_reason_for_payload(
    payload: MeetingPayload,
    *,
    spelling_hints: tuple[str, ...] | list[str] | None = None,
) -> str | None:
    """Return a skip reason when Gemini found no speech or output looks fabricated."""
    if not payload.has_speech:
        return "no_speech_detected"

    if not payload.transcript:
        return "empty_transcript"

    if looks_hallucinated(payload, spelling_hints=spelling_hints):
        return "suspected_hallucination"

    return None


def looks_hallucinated(
    payload: MeetingPayload,
    *,
    spelling_hints: tuple[str, ...] | list[str] | None = None,
) -> bool:
    """Heuristic: generic meeting script stuffed with vault spelling-hint names."""
    combined = " ".join(line.text for line in payload.transcript).lower()
    if not combined.strip():
        return True

    hints = tuple(spelling_hints or ())
    vocab_hits = sum(1 for name in hints if name.lower() in combined)

    speaker_labels = {line.speaker for line in payload.transcript}
    has_generic_opener = any(opener in combined for opener in GENERIC_MEETING_OPENERS)
    if (
        has_generic_opener
        and len(speaker_labels) >= MIN_SPEAKER_LABELS_WITH_OPENER
        and hints
        and vocab_hits >= MIN_VOCAB_HITS_WITH_OPENER
    ):
        return True

    # Speaker 1/2/3 only, no real names, long fabricated meeting
    return bool(
        has_generic_opener
        and speaker_labels.issubset(GENERIC_SPEAKER_LABELS)
        and len(payload.transcript) >= MIN_TRANSCRIPT_LINES_FABRICATED
        and hints
        and vocab_hits >= MIN_VOCAB_HITS_WITH_OPENER
    )


def is_test_fixture_path(gcs_uri: str) -> bool:
    """Allow small fixture files in local/integration tests."""
    return "/fixtures/" in gcs_uri.replace("\\", "/")
