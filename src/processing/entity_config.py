"""Load vault-owned entity roots and RAG exclude lists from YAML."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from ..models import NoteMetadata
from .transcript_config import DEFAULT_MARKERS, TranscriptConfig, canonical_marker

logger = logging.getLogger(__name__)

DEFAULT_INGEST_ENTITIES_PATH = "System/Ingest/entities.yaml"
DEFAULT_INBOX_PATH = "Inbox/Voice Notes"
DEFAULT_NOTE_FILENAME_TEMPLATE = "{date} - {source_title} - {title}.md"
_UNSAFE_FILENAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class EntityRoot:
    """One vault folder the resolver may search, with a vault-owned type label."""

    path: str
    entity_type: str = "note"


@dataclass(frozen=True)
class AppendConfig:
    """Vault-owned write-back. Missing `append:` in YAML means off."""

    enabled: bool = False
    min_confidence: float = 0.85
    heading: str = ""
    last_contact_field: str = "last_contact"
    template_path: str = "System/Ingest/append.md"


@dataclass(frozen=True)
class SpeakerProfileRule:
    """One vault-owned recording profile. Python does not name meeting types."""

    name: str
    expected: int | None = None
    prefer_chirp: bool = False
    title_tokens: tuple[str, ...] = ()
    min_speakers: int | None = None


@dataclass(frozen=True)
class CueGroup:
    """One vault-owned phrase family. `{name}` is the capture."""

    kind: str
    confidence: float = 0.8
    patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class SpeakerConfig:
    """Vault-owned speaker roster priors. Calendar later adds hints, not a second path."""

    enabled: bool = True
    recorder_name: str = ""
    min_confidence: float = 0.7
    default_guest_label: str = "Guest"
    link_people: bool = True
    update_profiles: bool = False
    people_types: tuple[str, ...] = ()
    known_people: tuple[str, ...] = ()
    solo_max_seconds: int | None = None
    profiles: tuple[SpeakerProfileRule, ...] = ()
    cues: tuple[CueGroup, ...] = ()

    def rule(self, name: str) -> SpeakerProfileRule | None:
        return next((item for item in self.profiles if item.name == name), None)

    def solo_profile(self) -> str:
        """Name of the expected-1 profile, if the vault defined one."""
        solo = next((item for item in self.profiles if item.expected == 1), None)
        return solo.name if solo is not None else ""


@dataclass(frozen=True)
class EntityConfig:
    """Allowlists for resolve + RAG. Empty roots means skip entity matching."""

    entity_roots: tuple[EntityRoot, ...] = ()
    rag_exclude: tuple[str, ...] = ()
    match_exclude: tuple[str, ...] = ()
    inbox_path: str = DEFAULT_INBOX_PATH
    note_filename_template: str = DEFAULT_NOTE_FILENAME_TEMPLATE
    create_entities: bool = False
    append: AppendConfig = AppendConfig()
    speakers: SpeakerConfig = SpeakerConfig()
    transcript: TranscriptConfig = field(default_factory=TranscriptConfig)

    def person_roots(self) -> tuple[str, ...]:
        """Vault folders labeled as people. Used to link, never to create."""
        types = {item.casefold() for item in self.speakers.people_types}
        if not types:
            return ()
        return tuple(item.path for item in self.entity_roots if item.entity_type.casefold() in types)

    @staticmethod
    def empty() -> EntityConfig:
        return EntityConfig()

    def format_note_filename(self, metadata: NoteMetadata) -> str:
        """Fill the vault-owned filename template for a voice note."""
        return format_note_filename(metadata, self.note_filename_template)

    def note_rel_path(self, metadata: NoteMetadata) -> Path:
        """Vault-relative path for the new voice note."""
        return Path(self.inbox_path) / self.format_note_filename(metadata)

    @classmethod
    def load(
        cls,
        vault_root: str | Path,
        relative_path: str = DEFAULT_INGEST_ENTITIES_PATH,
    ) -> EntityConfig:
        path = Path(vault_root) / relative_path
        if not path.is_file():
            logger.info("No entity config at %s; skipping entity resolve", path)
            return cls.empty()
        return cls.parse(path.read_text(encoding="utf-8"))

    @classmethod
    def parse(cls, text: str) -> EntityConfig:
        """Parse a vault entities.yaml mapping."""
        parsed = yaml.safe_load(text)
        if not isinstance(parsed, dict):
            logger.warning("Entity config is not a YAML mapping; using empty config")
            return cls.empty()

        roots = _parse_roots(parsed.get("entity_roots"))
        exclude = tuple(_normalize_rel(item) for item in _as_str_list(parsed.get("rag_exclude")))
        match_exclude = tuple(
            _normalize_rel(item) for item in _as_str_list(parsed.get("match_exclude"))
        )
        inbox_path = _parse_inbox_path(parsed)
        template = str(
            parsed.get("note_filename_template") or DEFAULT_NOTE_FILENAME_TEMPLATE
        ).strip() or DEFAULT_NOTE_FILENAME_TEMPLATE
        create = bool(parsed.get("create_entities", False))
        return cls(
            entity_roots=roots,
            rag_exclude=exclude,
            match_exclude=match_exclude,
            inbox_path=inbox_path,
            note_filename_template=template,
            create_entities=create,
            append=_parse_append(parsed.get("append")),
            speakers=_parse_speakers(parsed.get("speakers")),
            transcript=_parse_transcript(parsed.get("transcript")),
        )


def format_note_filename(
    metadata: NoteMetadata,
    template: str = DEFAULT_NOTE_FILENAME_TEMPLATE,
) -> str:
    """Render a note filename from a template. Placeholders: date, source, source_title, title."""
    title = _safe_filename_part(metadata.title)
    source = _safe_filename_part(metadata.source)
    source_title = _safe_filename_part(metadata.source.replace("-", " ").replace("_", " ").title())
    name = template.format(
        date=metadata.date,
        source=source,
        source_title=source_title,
        title=title,
    )
    name = name.strip().replace("\\", "/")
    if "/" in name or name in (".", ".."):
        raise ValueError(f"note_filename_template must be a single file name, got {name!r}")
    if not name.lower().endswith(".md"):
        name = f"{name}.md"
    return name


def load_entity_config(
    vault_root: str | Path,
    relative_path: str = DEFAULT_INGEST_ENTITIES_PATH,
) -> EntityConfig:
    return EntityConfig.load(vault_root, relative_path)


def parse_entity_config(text: str) -> EntityConfig:
    return EntityConfig.parse(text)


def _parse_inbox_path(parsed: dict) -> str:
    """Prefer inbox_path; inbox_folder means Inbox/{folder}."""
    raw_path = parsed.get("inbox_path")
    if raw_path is not None and str(raw_path).strip():
        return _normalize_rel(str(raw_path))
    raw_folder = parsed.get("inbox_folder")
    if raw_folder is not None and str(raw_folder).strip():
        return _normalize_rel(f"Inbox/{str(raw_folder).strip()}")
    return DEFAULT_INBOX_PATH


def _parse_append(value: object) -> AppendConfig:
    if value is True:
        return AppendConfig(enabled=True)
    if not isinstance(value, dict):
        return AppendConfig()
    min_conf = value.get("min_confidence", 0.85)
    try:
        confidence = float(min_conf)
    except (TypeError, ValueError):
        confidence = 0.85
    heading = str(value.get("heading") or "").strip()
    field = str(value.get("last_contact_field") or "last_contact").strip() or "last_contact"
    template = str(value.get("template_path") or "System/Ingest/append.md").strip()
    enabled = bool(value.get("enabled", True))
    return AppendConfig(
        enabled=enabled,
        min_confidence=confidence,
        heading=heading,
        last_contact_field=field,
        template_path=template or "System/Ingest/append.md",
    )


def _parse_transcript(value: object) -> TranscriptConfig:
    """Missing `transcript:` matches a missing `append:`: the feature stays off."""
    if not isinstance(value, dict):
        return TranscriptConfig()
    raw_markers = value.get("markers")
    if raw_markers is None:
        markers = DEFAULT_MARKERS
    else:
        found: list[str] = []
        for item in _as_str_list(raw_markers):
            marker = canonical_marker(item)
            if marker and marker not in found:
                found.append(marker)
        markers = tuple(found)
    return TranscriptConfig(
        cues=bool(value.get("cues", False)),
        pause_seconds=_pause_seconds(value.get("pause_seconds", 8)),
        markers=markers,
    )


def _pause_seconds(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return 8
    try:
        pause = int(value)
    except ValueError:
        return 8
    if pause < 1:
        return 8
    return pause


def _parse_speakers(value: object) -> SpeakerConfig:
    if value is True:
        return SpeakerConfig()
    if value is False:
        return SpeakerConfig(enabled=False)
    if not isinstance(value, dict):
        return SpeakerConfig()
    min_conf = value.get("min_confidence", 0.7)
    try:
        confidence = float(min_conf)
    except (TypeError, ValueError):
        confidence = 0.7
    return SpeakerConfig(
        enabled=bool(value.get("enabled", True)),
        recorder_name=str(value.get("recorder_name") or "").strip(),
        min_confidence=confidence,
        default_guest_label=str(value.get("default_guest_label") or "Guest").strip() or "Guest",
        link_people=bool(value.get("link_people", True)),
        update_profiles=bool(value.get("update_profiles", False)),
        people_types=tuple(item.strip() for item in _as_str_list(value.get("people_types")) if item.strip()),
        known_people=tuple(item.strip() for item in _as_str_list(value.get("known_people")) if item.strip()),
        solo_max_seconds=_as_optional_int(value.get("solo_max_seconds")),
        profiles=_parse_profiles(value.get("profiles")),
        cues=_parse_cues(value.get("cues")),
    )


def _parse_profiles(value: object) -> tuple[SpeakerProfileRule, ...]:
    """Vault map of profile name → expected count, chirp flag, filename tokens."""
    if not isinstance(value, dict):
        return ()
    found: list[SpeakerProfileRule] = []
    for raw_name, raw in value.items():
        name = str(raw_name).strip()
        if not name or not isinstance(raw, dict):
            continue
        tokens = tuple(item.casefold() for item in _as_str_list(raw.get("title_tokens")) if item.strip())
        found.append(
            SpeakerProfileRule(
                name=name,
                expected=_as_optional_int(raw.get("expected")),
                prefer_chirp=bool(raw.get("prefer_chirp", False)),
                title_tokens=tokens,
                min_speakers=_as_optional_int(raw.get("min_speakers")),
            )
        )
    return tuple(found)


def _parse_cues(value: object) -> tuple[CueGroup, ...]:
    """Vault phrase families. Unknown kinds are ignored; empty means no phrase map."""
    if not isinstance(value, dict):
        return ()
    known = {"self_id", "addressed", "handoff", "intro"}
    found: list[CueGroup] = []
    for raw_kind, raw in value.items():
        kind = str(raw_kind).strip()
        if kind not in known:
            continue
        if isinstance(raw, list):
            patterns = tuple(_as_str_list(raw))
            confidence = 0.8
        elif isinstance(raw, dict):
            patterns = tuple(_as_str_list(raw.get("patterns")))
            try:
                confidence = float(raw.get("confidence", 0.8))
            except (TypeError, ValueError):
                confidence = 0.8
        else:
            continue
        if patterns:
            found.append(CueGroup(kind=kind, confidence=confidence, patterns=patterns))
    return tuple(found)


def _as_optional_int(value: object) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_roots(value: object) -> tuple[EntityRoot, ...]:
    if not isinstance(value, list):
        return ()
    roots: list[EntityRoot] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        raw_path = item.get("path")
        if raw_path is None or not str(raw_path).strip():
            continue
        raw_type = item.get("type")
        entity_type = str(raw_type).strip() if raw_type is not None else "note"
        roots.append(
            EntityRoot(
                path=_normalize_rel(str(raw_path)),
                entity_type=entity_type or "note",
            )
        )
    return tuple(roots)


def _as_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    return []


def _normalize_rel(value: str) -> str:
    return value.strip().strip("/").replace("\\", "/")


def _safe_filename_part(value: str) -> str:
    cleaned = _UNSAFE_FILENAME.sub(" ", value).strip()
    return re.sub(r"\s+", " ", cleaned) or "untitled"
