"""Render a MeetingPayload into markdown using a vault or default template."""

from __future__ import annotations

from pathlib import Path

import yaml

from ..models import MeetingPayload, NoteMetadata
from .cues import render_transcript
from .entity_config import (
    DEFAULT_NOTE_FILENAME_TEMPLATE,
    EntityConfig,
    format_note_filename,
)
from .gemini_errors import classify_ingest_error, next_step_for
from .note_template import DEFAULT_NOTE_TEMPLATE_PATH, fill_template, load_note_template


class NoteRenderer:
    """Fill vault-owned templates into inbox markdown."""

    def __init__(
        self,
        vault_root: str | Path | None = None,
        *,
        note_template_path: str = DEFAULT_NOTE_TEMPLATE_PATH,
        template: str | None = None,
        entity_config: EntityConfig | None = None,
    ) -> None:
        self.vault_root = Path(vault_root) if vault_root else None
        self.note_template_path = note_template_path
        self.template = template
        self.entity_config = entity_config or EntityConfig.empty()

    def render(self, payload: MeetingPayload, metadata: NoteMetadata) -> str:
        """Fill the note template. Headings come from the template, not this method."""
        text = (
            self.template
            if self.template is not None
            else load_note_template(self.vault_root, self.note_template_path)
        )
        decisions = self.decisions(payload)
        actions = self.actions(payload)
        values = {
            "frontmatter": yaml.dump(_frontmatter(payload, metadata), sort_keys=False),
            "summary": payload.summary,
            "decisions": decisions,
            "actions": actions,
            "decisions_block": _section("Key Decisions", decisions),
            "actions_block": _section("Action Items", actions),
            "transcript": self.transcript(payload),
        }
        body = fill_template(text, values)
        return body if body.endswith("\n") else f"{body}\n"

    def render_failure(
        self,
        metadata: NoteMetadata,
        exc: Exception,
        *,
        transcript: str = "",
    ) -> str:
        """Build a vault note that explains why ingest failed."""
        kind = classify_ingest_error(exc)
        frontmatter = {
            "type": "voice-note",
            "source": metadata.source,
            "status": "failed",
            "date": metadata.date,
            "title": metadata.title,
            "source_uri": metadata.source_uri,
            "error_kind": kind,
            "tags": ["voice-note", metadata.source, "ingest-failed"],
        }
        if metadata.device:
            frontmatter["device"] = metadata.device

        md = f"---\n{yaml.dump(frontmatter, sort_keys=False)}---\n\n"
        md += "# Ingest failed\n\n"
        md += "The pipeline could not turn this recording into a finished note.\n\n"
        md += f"**Reason:** `{kind}`\n\n"
        md += f"**Error:** {type(exc).__name__}: {exc}\n\n"
        md += "## What to do\n\n"
        md += f"{next_step_for(kind)}\n"
        if transcript.strip():
            md += "\n## Transcript\n\n"
            md += transcript.strip()
            md += "\n"
        return md

    def write(self, payload: MeetingPayload, metadata: NoteMetadata) -> Path:
        """Write note under the vault-owned inbox path."""
        if self.vault_root is None:
            raise ValueError("NoteRenderer.write needs a vault_root")
        rel = self.entity_config.note_rel_path(metadata)
        path = self.vault_root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.render(payload, metadata), encoding="utf-8")
        return path

    @staticmethod
    def transcript(payload: MeetingPayload) -> str:
        return render_transcript(payload)

    @staticmethod
    def decisions(payload: MeetingPayload) -> str:
        if not payload.key_decisions:
            return ""
        return "\n".join(f"- {item}" for item in payload.key_decisions)

    @staticmethod
    def actions(payload: MeetingPayload) -> str:
        if not payload.action_items:
            return ""
        lines = [
            f"- [ ] {item.task}{_assignee_link(item.assignee)}" for item in payload.action_items
        ]
        return "\n".join(lines)


def _assignee_link(name: str | None) -> str:
    """One wikilink. A name the model already linked is not wrapped again."""
    cleaned = (name or "").strip()
    if cleaned.startswith("[[") and cleaned.endswith("]]"):
        cleaned = cleaned[2:-2].strip()
    if not cleaned:
        return ""
    return f" [[{cleaned}]]"


def format_transcript(payload: MeetingPayload) -> str:
    """Speech only. Pass 1b, enhance, and grounding never see pause or line cues."""
    return "\n\n".join(f"**{line.speaker}:** {line.text}" for line in payload.transcript)


def format_decisions(payload: MeetingPayload) -> str:
    return NoteRenderer.decisions(payload)


def format_actions(payload: MeetingPayload) -> str:
    return NoteRenderer.actions(payload)


def generate_obsidian_note(
    payload: MeetingPayload,
    metadata: NoteMetadata,
    *,
    template: str | None = None,
    vault_root: str | Path | None = None,
    note_template_path: str = DEFAULT_NOTE_TEMPLATE_PATH,
) -> str:
    return NoteRenderer(
        vault_root,
        note_template_path=note_template_path,
        template=template,
    ).render(payload, metadata)


def generate_failure_note(
    metadata: NoteMetadata,
    exc: Exception,
    *,
    transcript: str = "",
) -> str:
    return NoteRenderer().render_failure(metadata, exc, transcript=transcript)


def note_filename(
    metadata: NoteMetadata,
    *,
    template: str = DEFAULT_NOTE_FILENAME_TEMPLATE,
) -> str:
    return format_note_filename(metadata, template)


def write_note(
    payload: MeetingPayload,
    metadata: NoteMetadata,
    vault_dir: str | Path,
    *,
    entity_config: EntityConfig | None = None,
    template: str | None = None,
    note_template_path: str = DEFAULT_NOTE_TEMPLATE_PATH,
) -> Path:
    return NoteRenderer(
        vault_dir,
        note_template_path=note_template_path,
        template=template,
        entity_config=entity_config,
    ).write(payload, metadata)


def _frontmatter(payload: MeetingPayload, metadata: NoteMetadata) -> dict[str, object]:
    speakers = sorted({line.speaker for line in payload.transcript})
    data: dict[str, object] = {
        "type": "voice-note",
        "source": metadata.source,
        "status": metadata.status,
        "date": metadata.date,
        "title": metadata.title,
        "source_uri": metadata.source_uri,
        "speakers": speakers,
        "topics": payload.topics,
        "entities": payload.entities,
        "tags": ["voice-note", metadata.source],
    }
    if metadata.device:
        data["device"] = metadata.device
    if metadata.entity_path:
        data["entity_path"] = metadata.entity_path
    if metadata.entity_type:
        data["entity_type"] = metadata.entity_type
    if metadata.entity_confidence is not None:
        data["entity_confidence"] = metadata.entity_confidence
    if metadata.needs_entity_review:
        data["needs_entity_review"] = True
    if metadata.recording_profile:
        data["recording_profile"] = metadata.recording_profile
    if metadata.speaker_profiles:
        data["speaker_profiles"] = metadata.speaker_profiles
    if metadata.speaker_review:
        data["speaker_review"] = metadata.speaker_review
    return data


def _section(title: str, body: str) -> str:
    if not body:
        return ""
    return f"## {title}\n\n{body}\n\n"
