"""Pydantic models for Gemini native audio and Obsidian notes.

Do not put `examples=` on models passed to Gemini as `response_schema`.
google-genai Schema allows `example` (singular) only; Pydantic emits `examples`
and the API rejects the whole call (`extra_forbidden`).
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class VoiceTranscriptLine(BaseModel):
    """Speaker-attributed line from native audio transcription."""

    speaker: str = Field(description="Speaker label, e.g. Speaker 1 or a name if clear")
    text: str = Field(description="What they said")
    start_s: float | None = Field(
        default=None,
        description="Seconds from the start of the whole recording. Empty unless transcript cues are on.",
    )
    cue: str = Field(
        default="",
        description="One allowed mark, such as laughs. Empty unless transcript cues are on.",
    )


class SilenceSpan(BaseModel):
    """A measured quiet stretch. Times are seconds from the start of the file."""

    start_s: float
    end_s: float


class MeetingActionItem(BaseModel):
    """One follow-up from the recording."""

    task: str = Field(description="What needs to happen")
    assignee: str | None = Field(default=None, description="Who owns it, if named")


class MeetingPayload(BaseModel):
    """Structured Pass 1 output: 1a transcript plus 1b notes."""

    summary: str = Field(description="Executive summary of the recording")
    has_speech: bool = Field(
        default=True,
        description="False when audio is silent, empty, corrupt, or unintelligible",
    )
    key_decisions: list[str] = Field(
        default_factory=list,
        description="Decisions stated in the recording",
    )
    action_items: list[MeetingActionItem] = Field(
        default_factory=list,
        description="Follow-ups with optional assignees",
    )
    topics: list[str] = Field(default_factory=list, description="3-7 topic tags")
    entities: list[str] = Field(
        default_factory=list,
        description="People, company, and product names heard (proper nouns, not topic tags)",
    )
    transcript: list[VoiceTranscriptLine] = Field(
        default_factory=list,
        description="Full chronological transcript",
    )
    silences: list[SilenceSpan] = Field(
        default_factory=list,
        description="Quiet stretches measured on the file. Not sent to the transcript model.",
    )
    pause_seconds: int = Field(
        default=8,
        description="Minimum silence that the note may mark as a pause.",
    )


class NoteMetadata(BaseModel):
    """Metadata for Obsidian note generation. Not sent to Gemini."""

    date: str = Field(description="ISO date of the recording")
    title: str = Field(description="Note title from the filename")
    source: str = Field(default="voice", description="Recorder label used in the note filename")
    source_uri: str = Field(description="gs:// URI of the raw audio")
    device: str | None = Field(default=None, description="Recorder device label")
    status: str = Field(default="processed", description="Note processing status")
    entity_path: str | None = Field(default=None, description="Vault-relative path of the matched entity note")
    entity_type: str | None = Field(default=None, description="Vault-owned type from entities.yaml")
    entity_confidence: float | None = Field(default=None, description="Resolver confidence 0-1")
    needs_entity_review: bool = Field(default=False, description="True when no single entity match")
    recording_profile: str | None = Field(
        default=None,
        description="Vault speakers.profiles name, or unknown",
    )
    speaker_profiles: list[dict[str, object]] = Field(
        default_factory=list,
        description="Pass 1.5 roster rows: id, label, attributes, optional person_path",
    )
    speaker_review: list[str] = Field(
        default_factory=list,
        description="Editorial notes from Script Supervisor pass",
    )
