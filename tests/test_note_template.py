"""Vault-owned note templates. Python fills placeholders only."""

from pathlib import Path

from src.models import MeetingActionItem, MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.generator import generate_obsidian_note
from src.processing.note_template import fill_template, load_note_template
from src.processing.prompts import load_system_instructions


def _payload() -> MeetingPayload:
    return MeetingPayload(
        summary="Talked about the contract.",
        key_decisions=["Ship Friday"],
        action_items=[MeetingActionItem(task="Send the SOW", assignee="Alex")],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Looks {good}.")],
    )


def _meta() -> NoteMetadata:
    return NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="gs://bucket/acme.m4a",
    )


def test_action_assignee_is_linked_once():
    plain = MeetingPayload(
        summary="Talked about the contract.",
        action_items=[MeetingActionItem(task="Send the SOW", assignee="Alex")],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hi.")],
    )
    linked = plain.model_copy(
        update={"action_items": [MeetingActionItem(task="Send the SOW", assignee="[[Alex]]")]}
    )
    assert "- [ ] Send the SOW [[Alex]]" in generate_obsidian_note(plain, _meta())
    assert "- [ ] Send the SOW [[Alex]]" in generate_obsidian_note(linked, _meta())
    assert "[[[[Alex]]]]" not in generate_obsidian_note(linked, _meta())


def test_default_template_omits_empty_sections():
    payload = MeetingPayload(
        summary="Quiet check-in.",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hi.")],
    )
    md = generate_obsidian_note(payload, _meta())
    assert "# Overview" in md
    assert "Quiet check-in." in md
    assert "## Key Decisions" not in md
    assert "## Action Items" not in md
    assert "# Transcript" in md
    assert "device:" not in md


def test_vault_template_owns_headings(tmp_path: Path):
    vault = tmp_path / "vault"
    path = vault / "System" / "Ingest" / "note.md"
    path.parent.mkdir(parents=True)
    path.write_text(
        "---\n{frontmatter}---\n\n# Brief\n\n{summary}\n\n"
        "## Calls\n\n{decisions}\n\n## Next\n\n{actions}\n\n"
        "# Tape\n\n{transcript}\n",
        encoding="utf-8",
    )
    md = generate_obsidian_note(_payload(), _meta(), vault_root=vault)
    assert "# Brief" in md
    assert "# Overview" not in md
    assert "## Calls" in md
    assert "- Ship Friday" in md
    assert "## Next" in md
    assert "- [ ] Send the SOW [[Alex]]" in md
    assert "# Tape" in md
    assert "Looks {good}." in md


def test_missing_vault_template_uses_repo_default(tmp_path: Path):
    md = generate_obsidian_note(_payload(), _meta(), vault_root=tmp_path / "empty")
    assert "# Overview" in md
    assert "## Key Decisions" in md
    assert "## Action Items" in md


def test_fill_template_keeps_braces_in_values():
    out = fill_template("Body {transcript}", {"transcript": "use {this} literal"})
    assert out == "Body use {this} literal"


def test_empty_template_file_falls_back(tmp_path: Path):
    vault = tmp_path / "vault"
    path = vault / "System" / "Ingest" / "note.md"
    path.parent.mkdir(parents=True)
    path.write_text("   \n", encoding="utf-8")
    text = load_note_template(vault)
    assert "{summary}" in text
    assert "# Overview" in text


def test_vault_system_instructions_override(tmp_path: Path):
    vault = tmp_path / "vault"
    path = vault / "System" / "Ingest" / "prompts" / "system_instructions.md"
    path.parent.mkdir(parents=True)
    path.write_text("Write like a field note.\n", encoding="utf-8")
    assert load_system_instructions(vault) == "Write like a field note."


def test_missing_vault_system_instructions_uses_repo():
    text = load_system_instructions(None)
    assert "wikilink" in text.casefold() or "Ground" in text
