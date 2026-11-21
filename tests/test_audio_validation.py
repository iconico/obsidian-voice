"""Tests for audio validation heuristics."""

from src.models import MeetingPayload, VoiceTranscriptLine
from src.processing.audio_validation import (
    looks_hallucinated,
    reject_reason_for_blob_size,
    reject_reason_for_payload,
)


def test_reject_tiny_blob():
    assert reject_reason_for_blob_size(0, min_bytes=50_000) == "blob_too_small:0"
    assert reject_reason_for_blob_size(49_999, min_bytes=50_000) == "blob_too_small:49999"
    assert reject_reason_for_blob_size(50_000, min_bytes=50_000) is None


def test_reject_no_speech():
    payload = MeetingPayload(summary="No usable audio detected.", has_speech=False, transcript=[])
    assert reject_reason_for_payload(payload) == "no_speech_detected"


def test_reject_hallucinated_meeting():
    spelling_hints = (
        "Example Corp",
        "Acme Corp",
        "Other Client A",
        "Example Advisory",
        "Northwind",
        "Other Client B",
        "Austin",
    )
    lines = [
        VoiceTranscriptLine(speaker="Speaker 1", text="Good morning team."),
        VoiceTranscriptLine(
            speaker="Speaker 2",
            text="Example Corp and Other Client A need updates for Acme Corp and Other Client B.",
        ),
        VoiceTranscriptLine(
            speaker="Speaker 3",
            text="Example Advisory and Northwind are on the Austin plan.",
        ),
    ]
    payload = MeetingPayload(summary="Fake meeting", transcript=lines)
    assert looks_hallucinated(payload, spelling_hints=spelling_hints) is True
    assert (
        reject_reason_for_payload(payload, spelling_hints=spelling_hints)
        == "suspected_hallucination"
    )


def test_accepts_real_meeting_that_hits_vault_names():
    """Spelling-hint hits are the point of grounding. They are not a hallucination."""
    spelling_hints = (
        "Northwind",
        "Contoso",
        "Jordan Hale",
        "Acme",
        "Example Advisory",
    )
    lines = [
        VoiceTranscriptLine(
            speaker="Jordan Hale",
            text="We built Northwind inside Contoso and want a fractional CTO to help scale it.",
        ),
        VoiceTranscriptLine(
            speaker="Pat Lee",
            text="The closest live parallel is Acme. Example Advisory is advisory hours, not an embed.",
        ),
    ]
    payload = MeetingPayload(summary="Northwind screen", transcript=lines)
    assert looks_hallucinated(payload, spelling_hints=spelling_hints) is False
    assert reject_reason_for_payload(payload, spelling_hints=spelling_hints) is None


def test_accepts_realistic_short_clip():
    payload = MeetingPayload(
        summary="Test clip",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="We are testing number seven.")],
    )
    assert reject_reason_for_payload(payload) is None
