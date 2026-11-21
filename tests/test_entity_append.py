"""Append catch-up to an existing Acme note. Never create files."""

from pathlib import Path

from src.models import MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.entity_append import (
    apply_entity_append,
    first_sentence,
    highlight_from_sources,
    patch_entity_note,
    should_append,
    voice_note_wikilink,
)
from src.processing.entity_config import AppendConfig, EntityConfig, EntityRoot, parse_entity_config


def _metadata(**overrides: object) -> NoteMetadata:
    data: dict[str, object] = {
        "date": "2026-09-13",
        "title": "Call Acme",
        "source": "samsung",
        "source_uri": "gs://bucket/x.m4a",
        "entity_path": "Clients/Acme.md",
        "entity_type": "client",
        "entity_confidence": 0.85,
    }
    data.update(overrides)
    return NoteMetadata(**data)  # type: ignore[arg-type]


def _append_config(**overrides: object) -> EntityConfig:
    append = AppendConfig(enabled=True, heading="What happened", **overrides)
    return EntityConfig(
        entity_roots=(EntityRoot(path="Clients", entity_type="client"),),
        append=append,
    )


def _acme_note() -> str:
    return (
        "---\ncompany: Acme\nlast_contact: 2026-09-01\n---\n\n"
        "# Acme\n\nExisting client.\n\n"
        "## What happened\n\n"
        "- **2026-09-01**: Intro call.\n\n"
        "## Other\n\nKeep this.\n"
    )


def test_first_sentence_stops_at_period():
    text = (
        "Talked with [[Acme]] about the contract this week. "
        "Also mentioned 255 installs."
    )
    assert first_sentence(text) == "Talked with [[Acme]] about the contract this week."


def test_highlight_falls_back_to_voice_overview():
    note = "---\ntitle: x\n---\n\n# Overview\n\nOne line about Acme.\n\n## Key Decisions\n\n- Stay.\n"
    assert highlight_from_sources(None, note) == "One line about Acme."


def test_should_append_requires_opt_in_and_confidence():
    cfg = _append_config()
    assert should_append(_metadata(), cfg) is True
    assert should_append(_metadata(entity_confidence=0.84), cfg) is False
    assert should_append(_metadata(entity_path=None), cfg) is False
    assert should_append(_metadata(needs_entity_review=True), cfg) is False
    assert should_append(_metadata(), EntityConfig()) is False
    assert should_append(_metadata(), cfg, enabled=False) is False


def test_patch_inserts_under_heading_and_bumps_last_contact():
    patched = patch_entity_note(
        _acme_note(),
        date="2026-09-13",
        highlight="Talked about the contract.",
        wikilink="2026-09-13 - Samsung - Call Acme",
        append=AppendConfig(enabled=True, heading="What happened"),
        template="- **{date}**: {highlight} [[{voice_note}]]\n",
    )
    assert patched is not None
    assert "last_contact: '2026-09-13'" in patched or "last_contact: 2026-09-13" in patched
    assert "- **2026-09-13**: Talked about the contract. [[2026-09-13 - Samsung - Call Acme]]" in patched
    assert patched.index("2026-09-13") < patched.index("## Other")
    assert "Keep this." in patched


def test_patch_is_idempotent_for_same_voice_note():
    first = patch_entity_note(
        _acme_note(),
        date="2026-09-13",
        highlight="Talked about the contract.",
        wikilink="2026-09-13 - Samsung - Call Acme",
        append=AppendConfig(enabled=True, heading="What happened"),
        template="- **{date}**: {highlight} [[{voice_note}]]\n",
    )
    assert first is not None
    second = patch_entity_note(
        first,
        date="2026-09-13",
        highlight="Talked about the contract.",
        wikilink="2026-09-13 - Samsung - Call Acme",
        append=AppendConfig(enabled=True, heading="What happened"),
        template="- **{date}**: {highlight} [[{voice_note}]]\n",
    )
    assert second is None


def test_patch_does_not_rewind_last_contact():
    patched = patch_entity_note(
        _acme_note().replace("last_contact: 2026-09-01", "last_contact: 2026-09-20"),
        date="2026-09-13",
        highlight="Talked about the contract.",
        wikilink="2026-09-13 - Samsung - Call Acme",
        append=AppendConfig(enabled=True, heading="What happened"),
        template="- **{date}**: {highlight} [[{voice_note}]]\n",
    )
    assert patched is not None
    assert "last_contact: '2026-09-20'" in patched or "last_contact: 2026-09-20" in patched


def test_apply_does_not_create_missing_entity(tmp_path: Path):
    (tmp_path / "System" / "Ingest").mkdir(parents=True)
    files = apply_entity_append(
        vault_root=tmp_path,
        metadata=_metadata(),
        config=_append_config(),
        payload=MeetingPayload(
            summary="Talked about the contract.",
            transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hi")],
        ),
    )
    assert files == {}
    assert not (tmp_path / "Clients" / "Acme.md").exists()


def test_apply_patches_existing_acme(tmp_path: Path):
    clients = tmp_path / "Clients"
    clients.mkdir()
    (clients / "Acme.md").write_text(_acme_note(), encoding="utf-8")
    files = apply_entity_append(
        vault_root=tmp_path,
        metadata=_metadata(),
        config=_append_config(),
        payload=MeetingPayload(
            summary="Talked about the contract this week. Extra vault facts stay out.",
            transcript=[],
        ),
    )
    rel = "Clients/Acme.md"
    assert rel in files
    assert "Talked about the contract this week." in files[rel]
    assert "Extra vault facts stay out." not in files[rel]
    assert voice_note_wikilink(_metadata()) in files[rel]


def test_parse_append_opt_in():
    cfg = parse_entity_config(
        "create_entities: false\nappend:\n  heading: What happened\n  min_confidence: 0.85\n"
    )
    assert cfg.append.enabled is True
    assert cfg.append.heading == "What happened"
    assert parse_entity_config("create_entities: false\n").append.enabled is False
