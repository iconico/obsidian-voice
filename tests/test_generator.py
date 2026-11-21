"""Tests for Obsidian note generation."""

import json
from pathlib import Path

import pytest

from src.models import MeetingPayload, NoteMetadata
from src.processing.generator import generate_obsidian_note, note_filename

FIXTURE = Path(__file__).parent.parent / "outputs" / "spike_20260804.json"


@pytest.mark.skipif(not FIXTURE.exists(), reason="local spike fixture not present")
def test_generate_obsidian_note_from_spike_fixture():
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    payload = MeetingPayload.model_validate(data["payload"])
    metadata = NoteMetadata(
        date="2026-08-04",
        title="Voice 143919",
        source="samsung",
        source_uri=data["source_uri"],
    )

    md = generate_obsidian_note(payload, metadata)

    assert md.startswith("---\n")
    assert "source: samsung" in md
    assert "# Overview" in md
    assert "# Transcript" in md
    assert "KFC" in md or "kiosk" in md.lower()
    assert len(payload.transcript) > 0


def test_note_filename():
    meta = NoteMetadata(
        date="2026-08-04",
        title="Voice 143919",
        source="samsung",
        source_uri="gs://bucket/file.m4a",
    )
    assert note_filename(meta) == "2026-08-04 - Samsung - Voice 143919.md"
