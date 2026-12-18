"""Pass 1.5 speaker roster. Calendar later fills the same hint slot."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from ..models import MeetingActionItem, MeetingPayload, NoteMetadata
from .entity_config import EntityConfig, SpeakerConfig
from .json_repair import load_draft
from .prompts import PromptLibrary

if TYPE_CHECKING:
    from ..ports import LanguageModel

logger = logging.getLogger(__name__)

_NAME_MIN_TOKENS = 2
_NAME_MAX_TOKENS = 3
_TWO_SPEAKERS = 2
_TITLE_PERSON_CONFIDENCE = 0.85
_TRUSTED_SOURCES = frozenset({"rag", "vault", "calendar", "recorder"})
_DOSSIER_TURNS = 4
_DOSSIER_MENTIONS = 4
_SUPERVISOR_LINE_CAP = 80
_NOTES_CAP = 6_000
_SPEAKER_OUTPUT_TOKENS = 8192


@dataclass(frozen=True)
class SpeakerAttributes:
    """Heard traits. Empty fields stay unknown."""

    gender: str = ""
    tone: str = ""
    accent: str = ""
    role: str = ""

    def merge(self, other: SpeakerAttributes) -> SpeakerAttributes:
        return SpeakerAttributes(
            gender=self.gender or other.gender,
            tone=self.tone or other.tone,
            accent=self.accent or other.accent,
            role=self.role or other.role,
        )

    def as_dict(self) -> dict[str, str]:
        return {key: value for key, value in self.__dict__.items() if value}


@dataclass(frozen=True)
class SpeakerHint:
    """One candidate name. Calendar, recorder, heard entities, or a vault person."""

    name: str
    source: str
    role: str = ""
    person_path: str | None = None
    attributes: SpeakerAttributes = field(default_factory=SpeakerAttributes)


def calendar_hints(attendees: list[str] | tuple[str, ...]) -> tuple[SpeakerHint, ...]:
    """Phase 8.4 fills this. Same type the resolver already consumes."""
    return tuple(SpeakerHint(name=name.strip(), source="calendar") for name in attendees if name.strip())


@dataclass(frozen=True)
class SpeakerAssignment:
    """One person after resolve. Unnamed speakers keep Speaker N."""

    raw_label: str
    label: str
    confidence: float
    source: str
    person_path: str | None = None
    attributes: SpeakerAttributes = field(default_factory=SpeakerAttributes)
    raw_labels: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        """Remember every raw label, including the one this row was built from."""
        labels = self.raw_labels or (self.raw_label,)
        if self.raw_label not in labels:
            labels = (self.raw_label, *labels)
        object.__setattr__(self, "raw_labels", labels)

    def as_dict(self) -> dict[str, object]:
        data: dict[str, object] = {
            "id": self.raw_label if _generic_label(self.label) else self.label,
            "label": self.label,
            "confidence": self.confidence,
            "source": self.source,
        }
        if self.person_path:
            data["person_path"] = self.person_path
        data.update(self.attributes.as_dict())
        return data


@dataclass(frozen=True)
class RecordingContext:
    """Cheap profile. Chirp bias is stored, not used, until Phase 7b."""

    profile: str = "unknown"
    confidence: float = 0.0
    speakers_expected: int | None = None
    prefer_chirp: bool = False


@dataclass(frozen=True)
class ResolvedSpeakers:
    """Remapped payload plus the roster decisions stamped onto the note."""

    payload: MeetingPayload
    context: RecordingContext
    assignments: tuple[SpeakerAssignment, ...]
    review_notes: tuple[str, ...] = ()

    def stamp(self, metadata: NoteMetadata) -> NoteMetadata:
        metadata.recording_profile = self.context.profile
        metadata.speaker_profiles = [item.as_dict() for item in self.assignments]
        metadata.speaker_review = list(self.review_notes)
        return metadata


class SpeakerRoster:
    """Candidates the resolver may assign. Never invents a CRM file."""

    def __init__(self) -> None:
        self._by_key: dict[str, SpeakerHint] = {}

    def add(self, hint: SpeakerHint) -> None:
        if not hint.name.strip():
            return
        hint = SpeakerHint(
            name=hint.name.strip(),
            source=hint.source,
            role=hint.role,
            person_path=hint.person_path,
            attributes=hint.attributes,
        )
        partner = next((item for item in self._canonical() if _same_person(item.name, hint.name)), None)
        merged = _merge_hints(partner, hint) if partner is not None else hint
        if partner is not None:
            self._drop(partner)
        self._index(merged)

    def extend(self, hints: tuple[SpeakerHint, ...] | list[SpeakerHint]) -> None:
        for hint in hints:
            self.add(hint)

    def names(self) -> tuple[str, ...]:
        return tuple(item.name for item in self._canonical())

    def get(self, name: str) -> SpeakerHint | None:
        return self._by_key.get(name.casefold())

    def match_spoken(self, spoken: str) -> SpeakerHint | None:
        """Exact full name, then a unique first name on the roster."""
        direct = self.get(spoken.strip())
        if direct is not None:
            return direct
        token = spoken.split(maxsplit=1)[0].casefold() if spoken.split() else ""
        hits = [item for item in self._canonical() if _first_token(item.name) == token]
        if len(hits) == 1:
            return hits[0]
        return None

    def link_people(self, vault_root: Path | None, person_roots: tuple[str, ...]) -> None:
        """Exact People filename only. First-name unique match is too guessy."""
        if vault_root is None:
            return
        for hint in self._canonical():
            path = person_note_path(vault_root, person_roots, hint.name)
            if not path:
                continue
            stem = Path(path).stem
            attrs = attributes_from_note(vault_root / path)
            self.add(
                SpeakerHint(
                    name=stem if _same_person(hint.name, stem) else hint.name,
                    source=hint.source,
                    role=hint.role,
                    person_path=path,
                    attributes=hint.attributes.merge(attrs),
                )
            )

    def _canonical(self) -> list[SpeakerHint]:
        found: dict[str, SpeakerHint] = {}
        for item in self._by_key.values():
            found[item.name.casefold()] = item
        return list(found.values())

    def _index(self, hint: SpeakerHint) -> None:
        self._by_key[hint.name.casefold()] = hint
        first = _first_token(hint.name)
        clash = [
            item
            for item in self._canonical()
            if _first_token(item.name) == first and not _same_person(item.name, hint.name)
        ]
        if clash:
            self._by_key.pop(first, None)
            return
        self._by_key[first] = hint

    def _drop(self, hint: SpeakerHint) -> None:
        for key, item in list(self._by_key.items()):
            if item.name.casefold() == hint.name.casefold():
                del self._by_key[key]


class ContextDetector:
    """Filename tokens and counts from the vault. Duration is optional."""

    def __init__(self, speakers: SpeakerConfig | None = None) -> None:
        self.speakers = speakers or SpeakerConfig()

    def detect(
        self,
        *,
        title: str,
        payload: MeetingPayload,
        duration_seconds: float | None = None,
    ) -> RecordingContext:
        labels = unique_labels(payload)
        count = len(labels)
        titled = _profile_from_title(title.casefold(), self.speakers)
        if titled:
            rule = self.speakers.rule(titled)
            confidence = 0.8 if rule is not None and rule.expected == 1 else 0.9
            return _context(titled, confidence, count, self.speakers)
        profile = _profile_from_count(count, duration_seconds, self.speakers)
        return _context(profile, _count_confidence(profile), count, self.speakers)


class SpeakerResolver:
    """Map Speaker N to a roster name. Unnamed labels stay Speaker N."""

    def __init__(
        self,
        config: EntityConfig,
        vault_root: str | Path | None = None,
        *,
        model: LanguageModel | None = None,
    ) -> None:
        self.config = config
        self.speakers = config.speakers
        self.vault_root = Path(vault_root) if vault_root else None
        self.model = model
        self.detector = ContextDetector(config.speakers)
        self.prompts = PromptLibrary()

    def resolve(
        self,
        payload: MeetingPayload,
        metadata: NoteMetadata,
        hints: tuple[SpeakerHint, ...] | list[SpeakerHint] = (),
        notes: str = "",
    ) -> ResolvedSpeakers:
        context = self.detector.detect(title=metadata.title, payload=payload)
        if not self.speakers.enabled:
            return ResolvedSpeakers(payload, context, ())
        roster = self._roster(payload, hints)
        mapped: dict[str, _MapHit] = {}
        extra_attrs: dict[str, SpeakerAttributes] = {}
        review_notes: list[str] = []
        context_notes = notes.strip()[:_NOTES_CAP]
        if self.model is not None:
            mapped, extra_attrs, failed = self._model_map(
                payload,
                roster,
                title=metadata.title,
                notes=context_notes,
            )
            review_notes.extend(failed)
        self._map_named_labels(
            payload,
            roster,
            mapped,
            extra_attrs,
            title=metadata.title,
            notes=context_notes,
        )

        assignments = self._assignments(payload, mapped, extra_attrs)
        line_overrides: dict[int, str] = {}
        if self.model is not None and any(item.source == "unmapped" for item in assignments):
            assignments, line_overrides, audited = self._supervisor_audit(
                payload,
                roster,
                assignments,
            )
            review_notes.extend(audited)
        assignments = fold_assignments(assignments)
        spoken = " ".join(line.text for line in payload.transcript)
        assignments, text_renames = _apply_title_person(
            metadata.title,
            assignments,
            roster,
            self.speakers,
            self.vault_root,
            self.config.person_roots(),
            spoken,
        )
        context = _context_after_fold(metadata.title, len(assignments), context, self.speakers)

        return ResolvedSpeakers(
            self._apply(payload, assignments, line_overrides, text_renames),
            context,
            assignments,
            review_notes=tuple(review_notes),
        )

    def _roster(
        self,
        payload: MeetingPayload,
        hints: tuple[SpeakerHint, ...] | list[SpeakerHint],
    ) -> SpeakerRoster:
        roster = SpeakerRoster()
        roster.extend(hints)
        if self.speakers.recorder_name:
            roster.add(
                SpeakerHint(
                    name=self.speakers.recorder_name,
                    source="recorder",
                    role="recorder",
                )
            )
        for name in self.speakers.known_people:
            roster.add(SpeakerHint(name=name, source="vault"))
        for name in payload.entities:
            cleaned = name.strip()
            if cleaned and not _blocked_by_trusted_first_name(roster, cleaned):
                roster.add(SpeakerHint(name=cleaned, source="heard"))
        if self.speakers.link_people:
            roster.link_people(self.vault_root, self.config.person_roots())
        return roster

    def _model_map(
        self,
        payload: MeetingPayload,
        roster: SpeakerRoster,
        *,
        title: str,
        notes: str,
    ) -> tuple[dict[str, _MapHit], dict[str, SpeakerAttributes], list[str]]:
        extra_attrs: dict[str, SpeakerAttributes] = {}
        haystack = _speaker_haystack(title, notes, payload)
        written = f"{title}\n{notes}".casefold()
        try:
            draft, salvage = load_draft(
                self.model,
                SpeakerResolveDraft,
                label="Speaker model",
                system=(
                    "Assign transcript labels to people supported by the notes, title, or dialogue. "
                    "Unnamed speakers keep their Speaker N label. "
                    "Fill gender/tone/accent/role when the audio text supports it. "
                    "Each of those fields is a few words."
                ),
                prompt=self.prompts.fill(
                    self.prompts.load("speakers"),
                    title=title or "(none)",
                    notes=notes or "(none)",
                    roster=", ".join(roster.names()) or "(none)",
                    transcript=_seating_transcript(payload),
                ),
                temperature=0.0,
                max_output_tokens=_SPEAKER_OUTPUT_TOKENS,
                thinking_level="minimal",
            )
        except Exception as exc:
            logger.exception("Speaker model resolve failed")
            return {}, extra_attrs, [f"Speaker model resolve failed: {exc}"]
        review_notes = [salvage] if salvage else []
        updated: dict[str, _MapHit] = {}
        for row in draft.speakers:
            raw = row.raw_label.strip()
            if not raw:
                continue
            attrs = SpeakerAttributes(
                gender=row.gender.strip(),
                tone=row.tone.strip(),
                accent=row.accent.strip(),
                role=row.role.strip(),
            )
            spoken = row.name.strip()
            hint = roster.match_spoken(spoken) if spoken else None
            if hint is not None and not _roster_hit_grounded(hint, haystack):
                hint = None
            if hint is None and spoken and _looks_like_person_name(spoken) and _name_in_context(spoken, written):
                hint = _adopt(roster, spoken, "notes")
            if hint is None and spoken:
                continue
            if hint is None:
                extra_attrs[raw] = attrs
                continue
            prior = updated.get(raw)
            if prior is not None:
                updated[raw] = _MapHit(
                    replace(prior.hint, attributes=prior.hint.attributes.merge(attrs)),
                    max(prior.confidence, row.confidence),
                    prior.source,
                )
                continue
            if row.confidence < self.speakers.min_confidence:
                extra_attrs[raw] = attrs
                continue
            updated[raw] = _MapHit(
                replace(hint, attributes=hint.attributes.merge(attrs)),
                row.confidence,
                "model",
            )
        return updated, extra_attrs, review_notes

    def _map_named_labels(
        self,
        payload: MeetingPayload,
        roster: SpeakerRoster,
        mapped: dict[str, _MapHit],
        extra_attrs: dict[str, SpeakerAttributes],
        *,
        title: str,
        notes: str,
    ) -> None:
        """Map a raw first name the model left alone onto the one roster person it names.

        Pass 1 sometimes writes ``Nico`` instead of ``Speaker 1``. Seating often skips
        a label that already looks like a name, which left ``Nico`` beside ``Nico Westerdale``.
        """
        haystack = _speaker_haystack(title, notes, payload)
        for label in unique_labels(payload):
            if not label.strip() or label in mapped or _generic_label(label):
                continue
            hint = roster.match_spoken(label)
            if hint is None or not _roster_hit_grounded(hint, haystack):
                continue
            attrs = extra_attrs.get(label, SpeakerAttributes())
            mapped[label] = _MapHit(
                replace(hint, attributes=hint.attributes.merge(attrs)),
                1.0,
                "label",
            )

    def _supervisor_audit(
        self,
        payload: MeetingPayload,
        roster: SpeakerRoster,
        assignments: tuple[SpeakerAssignment, ...],
    ) -> tuple[tuple[SpeakerAssignment, ...], dict[int, str], list[str]]:
        """Pass 1.6: Review the seated transcript for missed Bobs or descriptive labels."""
        try:
            draft, salvage = load_draft(
                self.model,
                ScriptSupervisorDraft,
                label="Script supervisor",
                system="Audit meeting transcript for attribution errors and descriptive labels.",
                prompt=self.prompts.fill(
                    self.prompts.load("supervisor"),
                    recorder=self.speakers.recorder_name or "Unknown",
                    roster=", ".join(roster.names()) or "(none)",
                    mapped="\n".join(f"{a.raw_label} → {a.label}" for a in assignments),
                    transcript=_review_transcript(payload, roster),
                ),
                temperature=0.0,
                max_output_tokens=_SPEAKER_OUTPUT_TOKENS,
                thinking_level="minimal",
            )
        except Exception as exc:
            logger.exception("Script Supervisor audit failed; keeping assignments")
            return assignments, {}, [f"Script supervisor failed: {exc}"]

        # 1. Descriptive labels (refinements)
        refine_map = {r.raw_label: r.new_label for r in draft.refinements}
        new_assignments = []
        for a in assignments:
            if a.raw_label in refine_map:
                new_assignments.append(replace(a, label=refine_map[a.raw_label], source="supervisor"))
            else:
                new_assignments.append(a)

        # 2. Orphans (line-level overrides)
        line_overrides: dict[int, str] = {}
        for o in draft.orphan_assignments:
            hint = roster.match_spoken(o.name)
            if hint:
                for idx in o.line_indices:
                    line_overrides[idx] = hint.name

        review = list(draft.review_notes)
        if salvage:
            review.append(salvage)
        return tuple(new_assignments), line_overrides, review

    def _assignments(
        self,
        payload: MeetingPayload,
        mapped: dict[str, _MapHit],
        extra_attrs: dict[str, SpeakerAttributes] | None = None,
    ) -> tuple[SpeakerAssignment, ...]:
        extras = extra_attrs or {}
        found: list[SpeakerAssignment] = []
        for label in unique_labels(payload):
            hit = mapped.get(label)
            if hit is None:
                found.append(
                    SpeakerAssignment(
                        raw_label=label,
                        label=label,
                        confidence=0.0,
                        source="unmapped",
                        attributes=extras.get(label, SpeakerAttributes()),
                    )
                )
                continue
            found.append(
                SpeakerAssignment(
                    raw_label=label,
                    label=hit.hint.name,
                    confidence=hit.confidence,
                    source=hit.source,
                    person_path=hit.hint.person_path,
                    attributes=hit.hint.attributes,
                )
            )
        return tuple(found)

    def _apply(
        self,
        payload: MeetingPayload,
        assignments: tuple[SpeakerAssignment, ...],
        line_overrides: dict[int, str] | None = None,
        text_renames: dict[str, str] | None = None,
    ) -> MeetingPayload:
        extra = {old: new for old, new in (text_renames or {}).items() if old and old != new}
        rename = {
            raw: item.label
            for item in assignments
            for raw in item.raw_labels
            if raw != item.label
        } | extra
        overrides = line_overrides or {}
        if not rename and not overrides and not extra:
            return payload
        transcript = []
        for i, line in enumerate(payload.transcript):
            speaker = overrides.get(i) or rename.get(line.speaker, line.speaker)
            transcript.append(line.model_copy(update={"speaker": speaker}))
        actions = [
            MeetingActionItem(
                task=_replace_person_mentions(item.task, extra),
                assignee=rename.get(item.assignee, item.assignee) if item.assignee else item.assignee,
            )
            for item in payload.action_items
        ]
        summary = _replace_person_mentions(payload.summary, extra)
        entities = _rename_entities(payload.entities, extra)
        return payload.model_copy(
            update={
                "summary": summary,
                "transcript": transcript,
                "action_items": actions,
                "entities": entities,
            }
        )


class SpeakerResolveDraft(BaseModel):
    """Model output for Pass 1.5. Names must already be on the roster."""

    speakers: list[SpeakerResolveRow] = Field(default_factory=list)


class SpeakerResolveRow(BaseModel):
    raw_label: str = Field(description="Pass 1 label, e.g. Speaker 1")
    name: str = Field(default="", description="Roster name, or empty if unknown")
    gender: str = Field(default="")
    tone: str = Field(default="")
    accent: str = Field(default="")
    role: str = Field(default="")
    confidence: float = Field(default=0.0)


class ScriptSupervisorDraft(BaseModel):
    """Pass 1.6: Review the seated transcript for missed Bobs or descriptive labels."""

    refinements: list[SpeakerRefinement] = Field(
        default_factory=list,
        description="Rewrite Speaker N labels with descriptive names (e.g. Maxim's Daughter)",
    )
    orphan_assignments: list[OrphanAssignment] = Field(
        default_factory=list,
        description="Re-assign lines to unseated roster members based on conversational context",
    )
    review_notes: list[str] = Field(
        default_factory=list,
        description="Issues that require human review (e.g. diarization splits)",
    )


class SpeakerRefinement(BaseModel):
    raw_label: str = Field(description="Pass 1 label, e.g. Speaker 1")
    new_label: str = Field(description="New display label, e.g. Sarah (Walk-in)")
    reason: str = Field(description="Why this change was made")


class OrphanAssignment(BaseModel):
    name: str = Field(description="Roster name that was missed")
    line_indices: list[int] = Field(description="0-indexed line numbers to re-assign")
    reason: str = Field(description="Why these lines belong to this person")


@dataclass(frozen=True)
class _MapHit:
    hint: SpeakerHint
    confidence: float
    source: str


def unique_labels(payload: MeetingPayload) -> tuple[str, ...]:
    seen: list[str] = []
    for line in payload.transcript:
        if line.speaker and line.speaker not in seen:
            seen.append(line.speaker)
    return tuple(seen)


def person_note_path(vault_root: Path, person_roots: tuple[str, ...], name: str) -> str | None:
    """Exact filename stem only. First-name unique match guesses the wrong person."""
    needle = name.casefold()
    exact: list[str] = []
    for root in person_roots:
        folder = vault_root / root
        if not folder.is_dir():
            continue
        for path in folder.glob("*.md"):
            rel = f"{root}/{path.name}".replace("\\", "/")
            if path.stem.casefold() == needle:
                exact.append(rel)
    if len(exact) == 1:
        return exact[0]
    return None


def _first_token(name: str) -> str:
    parts = name.split()
    return parts[0].casefold() if parts else ""


def _speaker_haystack(title: str, notes: str, payload: MeetingPayload) -> str:
    spoken = " ".join(f"{line.speaker} {line.text}" for line in payload.transcript)
    return f"{title}\n{notes}\n{spoken}".casefold()


_SURNAME_TOKEN = 4
_FIRST_TOKEN = 3


def _word_in(token: str, haystack: str) -> bool:
    return re.search(rf"\b{re.escape(token.casefold())}\b", haystack) is not None


def _name_in_context(name: str, haystack: str) -> bool:
    """Full name, or a surname the notes, title, or dialogue actually contain.

    A one-word name shorter than a surname ('It', 'Ed') does not count.
    Match on word boundaries so 'it' inside 'with' is not a person.
    """
    cleaned = " ".join(name.split())
    if not cleaned:
        return False
    parts = cleaned.split()
    if len(parts) == 1 and len(parts[0]) < _SURNAME_TOKEN:
        return False
    folded = cleaned.casefold()
    if re.search(rf"\b{re.escape(folded)}\b", haystack):
        return True
    token = parts[-1]
    if len(token) < _SURNAME_TOKEN:
        return False
    return _word_in(token, haystack)


def _first_name_spoken(name: str, haystack: str) -> bool:
    first = _first_token(name)
    if len(first) < _FIRST_TOKEN:
        return False
    return _word_in(first, haystack)


def _roster_hit_grounded(hint: SpeakerHint, haystack: str) -> bool:
    """Keep a roster pick the tape, the notes, or a trusted first name supports.

    The recorder is always allowed. A name Pass 1 already heard on this tape is
    allowed. A trusted person ('Bob Kolb') is allowed when the tape says that
    first name, even if the surname was misheard.
    """
    if hint.source in {"recorder", "heard"}:
        return True
    if _name_in_context(hint.name, haystack):
        return True
    return hint.source in _TRUSTED_SOURCES and _first_name_spoken(hint.name, haystack)


def _same_person(left: str, right: str) -> bool:
    """'Pat' and 'Pat Lee' are one person. Two Bobs with different last names are not."""
    a, b = left.casefold(), right.casefold()
    if a == b:
        return True
    return a.startswith(f"{b} ") or b.startswith(f"{a} ")


def _blocked_by_trusted_first_name(roster: SpeakerRoster, spoken: str) -> bool:
    """Drop a misheard surname when one vault or RAG person already owns that first name.

    'Bob Cole' does not join the roster beside 'Bob Kolb'. Two trusted Bobs stay ambiguous.
    """
    token = _first_token(spoken)
    if not token:
        return False
    owners = [item for item in roster.names() if _first_token(item) == token and not _same_person(item, spoken)]
    trusted = [item for item in owners if (hint := roster.get(item)) is not None and hint.source in _TRUSTED_SOURCES]
    return len(trusted) == 1


def fold_assignments(rows: tuple[SpeakerAssignment, ...]) -> tuple[SpeakerAssignment, ...]:
    """Collapse rows the roster already treats as one person.

    Tone, accent, role, and path follow ``_merge_hints``: the first non-empty value stays.
    Every raw label is kept so the transcript rename still reaches each line.
    """
    folded: list[SpeakerAssignment] = []
    for row in rows:
        index = next((i for i, kept in enumerate(folded) if _same_person(kept.label, row.label)), None)
        if index is None:
            folded.append(row)
            continue
        kept = folded[index]
        hint = _merge_hints(_assignment_hint(kept), _assignment_hint(row))
        labels = tuple(dict.fromkeys((*kept.raw_labels, *row.raw_labels)))
        folded[index] = SpeakerAssignment(
            raw_label=labels[0],
            label=hint.name,
            confidence=max(kept.confidence, row.confidence),
            source=hint.source,
            person_path=hint.person_path,
            attributes=hint.attributes,
            raw_labels=labels,
        )
    return tuple(folded)


def _assignment_hint(row: SpeakerAssignment) -> SpeakerHint:
    return SpeakerHint(
        name=row.label,
        source=row.source,
        person_path=row.person_path,
        attributes=row.attributes,
    )


def _apply_title_person(
    title: str,
    assignments: tuple[SpeakerAssignment, ...],
    roster: SpeakerRoster,
    speakers: SpeakerConfig,
    vault_root: Path | None,
    person_roots: tuple[str, ...],
    spoken: str,
) -> tuple[tuple[SpeakerAssignment, ...], dict[str, str]]:
    """Name the other party from a person-name title on a two-person call with the recorder."""
    person_name = _person_title_name(title, speakers, vault_root, person_roots, spoken)
    if person_name is None or not speakers.recorder_name or len(assignments) != _TWO_SPEAKERS:
        return assignments, {}
    recorder_idx = next(
        (i for i, item in enumerate(assignments) if _same_person(item.label, speakers.recorder_name)),
        None,
    )
    if recorder_idx is None:
        return assignments, {}
    other_idx = 1 - recorder_idx
    other = assignments[other_idx]
    if _same_person(other.label, speakers.recorder_name) or other.label.casefold() == person_name.casefold():
        return assignments, {}
    title_path = (
        person_note_path(vault_root, person_roots, person_name)
        if vault_root is not None and speakers.link_people
        else None
    )
    if title_path is None and _is_trusted_assignment(other, roster):
        return assignments, {}

    attrs = other.attributes
    if title_path and vault_root is not None:
        attrs = attrs.merge(attributes_from_note(vault_root / title_path))
    updated = SpeakerAssignment(
        raw_label=other.raw_label,
        label=person_name,
        confidence=max(other.confidence, _TITLE_PERSON_CONFIDENCE),
        source="title",
        person_path=title_path or other.person_path,
        attributes=attrs,
        raw_labels=other.raw_labels,
    )
    rows = list(assignments)
    rows[other_idx] = updated
    renames = {other.label: person_name} if other.label != person_name else {}
    return tuple(rows), renames


def _is_trusted_assignment(row: SpeakerAssignment, roster: SpeakerRoster) -> bool:
    if row.person_path:
        return True
    hint = roster.get(row.label)
    return hint is not None and hint.source in _TRUSTED_SOURCES


def _person_title_name(
    title: str,
    speakers: SpeakerConfig,
    vault_root: Path | None,
    person_roots: tuple[str, ...],
    spoken: str,
) -> str | None:
    """Return a title that names a person the recording never says."""
    cleaned = " ".join(title.split())
    blocked = (
        not cleaned
        or (speakers.recorder_name and _same_person(cleaned, speakers.recorder_name))
        or _profile_from_title(cleaned.casefold(), speakers)
    )
    if blocked:
        return None
    if vault_root is not None and person_note_path(vault_root, person_roots, cleaned):
        return cleaned
    parts = cleaned.split()
    looks_like_person = _NAME_MIN_TOKENS <= len(parts) <= _NAME_MAX_TOKENS and all(
        _looks_like_name_token(part) for part in parts
    )
    if not looks_like_person or any(_word_in(part, spoken.casefold()) for part in parts):
        return None
    return cleaned


def _looks_like_name_token(token: str) -> bool:
    if len(token) < _NAME_MIN_TOKENS:
        return False
    segments = re.split(r"[-']", token)
    if any(not seg or not seg.isalpha() for seg in segments):
        return False
    if not any(any(ch.islower() for ch in seg) for seg in segments):
        return False
    return all(_looks_like_name_segment(seg, allow_single=len(segments) > 1) for seg in segments)


def _looks_like_name_segment(segment: str, *, allow_single: bool) -> bool:
    if allow_single and len(segment) == 1 and segment.isupper():
        return True
    return re.fullmatch(r"(?:Mc|Mac)?[A-Z][a-z]+", segment) is not None


def _replace_person_mentions(text: str, renames: dict[str, str]) -> str:
    if not text or not renames:
        return text
    updated = text
    for old, new in renames.items():
        if not old or old == new:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(new)}(?!\w)|(?<!\w){re.escape(old)}(?!\w)")
        updated = pattern.sub(new, updated)
    return updated


def _rename_entities(entities: list[str], renames: dict[str, str]) -> list[str]:
    if not entities or not renames:
        return entities
    lower_map = {old.casefold(): new for old, new in renames.items() if old and old != new}
    if not lower_map:
        return entities
    renamed = [lower_map.get(item.casefold(), item) for item in entities]
    return list(dict.fromkeys(renamed))


def _context_after_fold(
    title: str,
    people: int,
    prior: RecordingContext,
    speakers: SpeakerConfig,
) -> RecordingContext:
    """Keep a title match. Redo a count match from the folded people."""
    if _profile_from_title(title.casefold(), speakers):
        return prior
    profile = _profile_from_count(people, None, speakers)
    return _context(profile, _count_confidence(profile), people, speakers)


def _merge_hints(existing: SpeakerHint, incoming: SpeakerHint) -> SpeakerHint:
    longer = incoming if len(incoming.name) > len(existing.name) else existing
    return SpeakerHint(
        name=longer.name,
        source=longer.source,
        role=existing.role or incoming.role,
        person_path=existing.person_path or incoming.person_path,
        attributes=existing.attributes.merge(incoming.attributes),
    )


def attributes_from_note(path: Path) -> SpeakerAttributes:
    """Read optional gender/tone/accent/role from an existing person note."""
    if not path.is_file():
        return SpeakerAttributes()
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return SpeakerAttributes()
    end = text.find("\n---", 3)
    if end < 0:
        return SpeakerAttributes()
    block = text[3:end]
    values = dict.fromkeys(("gender", "tone", "accent", "role"), "")
    for line in block.splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        key = key.strip().casefold()
        if key in values:
            values[key] = raw.strip().strip("'\"")
    return SpeakerAttributes(**values)


def _context(profile: str, confidence: float, count: int, speakers: SpeakerConfig) -> RecordingContext:
    rule = speakers.rule(profile)
    expected = rule.expected if rule is not None else None
    return RecordingContext(
        profile=profile,
        confidence=confidence,
        speakers_expected=max(expected, count) if expected else count or None,
        prefer_chirp=bool(rule and rule.prefer_chirp),
    )


def _profile_from_title(folded: str, speakers: SpeakerConfig) -> str:
    for rule in speakers.profiles:
        if any(token in folded for token in rule.title_tokens):
            return rule.name
    return ""


def _profile_from_count(count: int, duration_seconds: float | None, speakers: SpeakerConfig) -> str:
    if count <= 1:
        limit = speakers.solo_max_seconds
        if duration_seconds is not None and limit is not None and duration_seconds >= limit:
            return "unknown"
        return speakers.solo_profile() or "unknown"
    exact = [item for item in speakers.profiles if item.expected == count]
    if len(exact) == 1:
        return exact[0].name
    floored = [item for item in speakers.profiles if item.min_speakers is not None and count >= item.min_speakers]
    if len(floored) == 1:
        return floored[0].name
    if floored:
        return max(floored, key=lambda item: item.min_speakers or 0).name
    return "unknown"


def _count_confidence(profile: str) -> float:
    return 0.2 if profile == "unknown" else 0.7


def _looks_like_person_name(name: str) -> bool:
    """Reject 'not mistaken' / 'asking because'. Each token must start with a capital."""
    parts = [part for part in name.split() if part]
    if not parts or len(parts) > _NAME_MAX_TOKENS:
        return False
    return all(part[:1].isupper() and part[1:].isalpha() for part in parts)


def _adopt(roster: SpeakerRoster, name: str, source: str) -> SpeakerHint:
    hint = SpeakerHint(name=name, source=source)
    roster.add(hint)
    return roster.get(name) or hint


def _generic_label(label: str) -> bool:
    return re.fullmatch(r"speaker\s+\d+", label.strip(), flags=re.IGNORECASE) is not None


def _mentions_roster(text: str, tokens: list[str]) -> bool:
    return any(re.search(rf"\b{re.escape(token)}\b", text, re.IGNORECASE) for token in tokens)


def _speaker_dossier(
    payload: MeetingPayload,
    roster: SpeakerRoster,
    mapped: dict[str, _MapHit],
) -> str:
    """Short seating brief. The model does not get the full transcript."""
    summary = payload.summary.strip() or "(none)"
    blocks = [f"Summary:\n{summary}"]
    open_labels = [label for label in unique_labels(payload) if label not in mapped]
    if not open_labels:
        open_labels = list(unique_labels(payload))
    tokens = [token for name in roster.names() if (token := _first_token(name))]
    for label in open_labels:
        turns = [(index, line) for index, line in enumerate(payload.transcript) if line.speaker == label]
        picked: dict[int, str] = {}
        for index, line in turns[:_DOSSIER_TURNS]:
            picked[index] = line.text
        mentions = 0
        for index, line in turns:
            if mentions >= _DOSSIER_MENTIONS:
                break
            if _mentions_roster(line.text, tokens):
                picked.setdefault(index, line.text)
                mentions += 1
        body = "\n".join(f"[{index}] {picked[index]}" for index in sorted(picked))
        blocks.append(f"{label} ({len(turns)} turns):\n{body or '(none)'}")
    return "\n\n".join(blocks)


def _seating_transcript(payload: MeetingPayload) -> str:
    """Return the numbered transcript the seating model reads."""
    return (
        "\n".join(f"[{index}] {line.speaker}: {line.text}" for index, line in enumerate(payload.transcript))
        or "(empty)"
    )


def _review_transcript(payload: MeetingPayload, roster: SpeakerRoster) -> str:
    """Full numbered transcript when short. A long call sends the same dossier shape."""
    lines = payload.transcript
    if len(lines) <= _SUPERVISOR_LINE_CAP:
        return "\n".join(f"[{index}] {line.speaker}: {line.text}" for index, line in enumerate(lines)) or "(empty)"
    return _speaker_dossier(payload, roster, {})


def resolve_speakers(
    payload: MeetingPayload,
    metadata: NoteMetadata,
    config: EntityConfig,
    vault_root: str | Path | None = None,
    hints: tuple[SpeakerHint, ...] | list[SpeakerHint] = (),
    notes: str = "",
    *,
    model: LanguageModel | None = None,
) -> ResolvedSpeakers:
    return SpeakerResolver(config, vault_root, model=model).resolve(
        payload,
        metadata,
        hints,
        notes=notes,
    )
