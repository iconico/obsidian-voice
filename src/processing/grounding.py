"""Retrieve vault notes before Pass 1. Vertex picks files; Python hydrates them."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import yaml

from ..config import Settings, get_settings
from ..models import MeetingPayload
from ..ports import Retriever
from .entity_config import EntityConfig
from .entity_resolver import EntityMatch, EntityResolver
from .generator import format_transcript
from .rag import Searcher, VaultSearcher, VaultSnippet, strip_wikilinks
from .speakers import SpeakerHint, _looks_like_person_name

logger = logging.getLogger(__name__)

PASS1_NOTE_CAP = 2
MIN_HEARD_WORD_LEN = 3
SPELLING_FIELDS = ("aliases", "company", "contact_name")
_ORG_TAILS = frozenset({"inc", "llc", "ltd", "corp", "group", "company"})
_PERSON_WIKILINK = re.compile(r"\[\[([A-Z][a-z]+ [A-Z][a-z]+)\]\]")
_MAX_SPEAKER_HINTS = 24
ExtractEntities = Callable[[], list[str] | None]


@dataclass(frozen=True)
class GroundingPack:
    """Notes and spellings to stuff into Pass 1, then reuse in Pass 2."""

    snippets: tuple[VaultSnippet, ...] = ()
    spellings: tuple[str, ...] = ()
    source: str = "empty"
    match: EntityMatch | None = None
    speaker_hints: tuple[SpeakerHint, ...] = ()

    @staticmethod
    def empty(
        spellings: tuple[str, ...] = (),
        speaker_hints: tuple[SpeakerHint, ...] = (),
    ) -> GroundingPack:
        return GroundingPack(spellings=spellings, source="empty", speaker_hints=speaker_hints)

    def with_speaker_hints(self, hints: tuple[SpeakerHint, ...] | list[SpeakerHint]) -> GroundingPack:
        """Calendar (and other priors) land here. Resolver reads this slot."""
        return GroundingPack(
            snippets=self.snippets,
            spellings=self.spellings,
            source=self.source,
            match=self.match,
            speaker_hints=tuple(hints),
        )

    def pass1_snippets(self) -> tuple[VaultSnippet, ...]:
        """At most two notes, resolved entity first."""
        if self.match is None:
            return self.snippets[:PASS1_NOTE_CAP]
        primary = [item for item in self.snippets if item.path == self.match.path]
        rest = [item for item in self.snippets if item.path != self.match.path]
        return tuple((primary + rest)[:PASS1_NOTE_CAP])


class Grounder:
    """Retrieve and merge vault notes for Pass 1 stuffing and Pass 2 rewrite."""

    def __init__(
        self,
        vault_root: str | Path,
        settings: Settings,
        entity_config: EntityConfig,
        searcher: Searcher | None = None,
        *,
        retriever: Retriever | None = None,
    ) -> None:
        self.vault_root = Path(vault_root)
        self.settings = settings
        self.entity_config = entity_config
        self.resolver = EntityResolver(entity_config, vault_root)
        self.searcher = retriever or VaultSearcher(
            data_store=settings.vault_rag_data_store.strip(),
            project=settings.gcp_project_number.strip() or settings.gcp_project,
            location=settings.vault_rag_location,
            vault_root=vault_root,
            exclude=entity_config.rag_exclude,
            searcher=searcher,
        )

    def retrieve(
        self,
        query: str,
        *,
        source: str,
        extra_spellings: tuple[str, ...] = (),
    ) -> GroundingPack:
        snippets = tuple(self.searcher.query(query))
        match = self.resolver.match(list(snippets))
        spellings = unique_spellings([*extra_spellings, *spellings_from_snippets(snippets)])
        return GroundingPack(
            snippets=snippets,
            spellings=spellings,
            source=source if snippets else "empty",
            match=match,
            speaker_hints=speaker_hints_from_snippets(
                snippets,
                match_path=match.path if match else None,
            ),
        )

    def from_preflight(
        self,
        title: str,
        extra_spellings: tuple[str, ...] = (),
        extract_entities: ExtractEntities | None = None,
    ) -> GroundingPack:
        extras = unique_spellings([*extra_spellings, title])
        if extract_entities is None:
            return GroundingPack.empty(extras)
        names = _as_name_list(extract_entities())
        if names is None:
            logger.info("Preflight skipped (short file or no extract)")
            return GroundingPack.empty(extras)
        if not names:
            return GroundingPack.empty(extras)
        pack = self.retrieve(
            VaultSearcher.search_query(entities=names),
            source="preflight",
            extra_spellings=unique_spellings([*extras, *names]),
        )
        logger.info(
            "Grounding from preflight names %s → %d snippet(s) match=%s",
            names,
            len(pack.snippets),
            pack.match.path if pack.match else None,
        )
        return pack

    def merge_pass1(
        self,
        prior: GroundingPack,
        *,
        title: str,
        summary: str,
        entities: list[str],
    ) -> GroundingPack:
        hints = [name.strip() for name in entities if name.strip()]
        if prior.snippets and not missing_entity_hints(hints, prior.snippets):
            return prior
        extra = self.retrieve(
            VaultSearcher.search_query(title=title, summary=summary, entities=hints),
            source="pass1",
            extra_spellings=prior.spellings,
        )
        if not extra.snippets:
            return prior
        combined = _merge_snippets(extra.snippets, prior.snippets)
        match = extra.match or prior.match
        return GroundingPack(
            snippets=combined,
            spellings=unique_spellings([*prior.spellings, *extra.spellings]),
            source=extra.source if extra.match else prior.source,
            match=match,
            speaker_hints=_merge_speaker_hints(prior.speaker_hints, extra.speaker_hints),
        )

    @staticmethod
    def heard_from(
        payload: MeetingPayload,
        spelling_hints: tuple[str, ...] | list[str] = (),
    ) -> list[str]:
        """Drop spelling-hint leaks; keep Pass 1 names that were actually heard."""
        haystack = _spoken_text(payload)
        hints = tuple(spelling_hints or ())
        kept: list[str] = []
        seen: set[str] = set()
        for raw in payload.entities:
            name = raw.strip()
            if not name:
                continue
            key = name.casefold()
            if key in seen:
                continue
            if _is_spelling_hint(name, hints) and not _name_heard(name, haystack):
                continue
            kept.append(name)
            seen.add(key)
        return kept

    def heard_entities(
        self,
        payload: MeetingPayload,
        spelling_hints: tuple[str, ...] | list[str] = (),
    ) -> list[str]:
        return self.heard_from(payload, spelling_hints)


def retrieve_pack(
    *,
    query: str,
    source: str,
    vault_root: str | Path,
    settings: Settings,
    entity_config: EntityConfig,
    extra_spellings: tuple[str, ...] = (),
    searcher: Searcher | None = None,
    retriever: Retriever | None = None,
) -> GroundingPack:
    return Grounder(vault_root, settings, entity_config, searcher, retriever=retriever).retrieve(
        query,
        source=source,
        extra_spellings=extra_spellings,
    )


def build_grounding_pack(
    *,
    title: str,
    vault_root: str | Path,
    entity_config: EntityConfig,
    extra_spellings: tuple[str, ...] = (),
    settings: Settings | None = None,
    extract_entities: ExtractEntities | None = None,
    searcher: Searcher | None = None,
    retriever: Retriever | None = None,
) -> GroundingPack:
    cfg = settings or get_settings()
    return Grounder(vault_root, cfg, entity_config, searcher, retriever=retriever).from_preflight(
        title,
        extra_spellings=extra_spellings,
        extract_entities=extract_entities,
    )


def merge_pack_with_pass1(
    prior: GroundingPack,
    *,
    title: str,
    summary: str,
    entities: list[str],
    vault_root: str | Path,
    settings: Settings,
    entity_config: EntityConfig,
    searcher: Searcher | None = None,
    retriever: Retriever | None = None,
) -> GroundingPack:
    return Grounder(vault_root, settings, entity_config, searcher, retriever=retriever).merge_pass1(
        prior,
        title=title,
        summary=summary,
        entities=entities,
    )


def entities_for_retrieval(
    payload: MeetingPayload,
    *,
    spelling_hints: tuple[str, ...] | list[str] = (),
) -> list[str]:
    return Grounder.heard_from(payload, spelling_hints)


def _spoken_text(payload: MeetingPayload) -> str:
    transcript = strip_wikilinks(format_transcript(payload))
    summary = strip_wikilinks(payload.summary)
    return f"{transcript}\n{summary}".casefold()


def _is_spelling_hint(name: str, hints: tuple[str, ...]) -> bool:
    key = name.casefold()
    for hint in hints:
        token = hint.strip().casefold()
        if not token:
            continue
        if key == token or key in token or token in key:
            return True
    return False


def _name_heard(name: str, haystack: str) -> bool:
    key = name.casefold()
    if key in haystack:
        return True
    words = [word for word in key.split() if len(word) >= MIN_HEARD_WORD_LEN]
    return any(word in haystack for word in words)


def speaker_hints_from_snippets(
    snippets: tuple[VaultSnippet, ...] | list[VaultSnippet],
    *,
    match_path: str | None = None,
) -> tuple[SpeakerHint, ...]:
    """People already in the retrieved notes. No model call."""
    matched = (match_path or "").replace("\\", "/").casefold()
    names = [name for snippet in snippets for name in _hint_names(snippet, matched=matched)]
    hints: list[SpeakerHint] = []
    seen: set[str] = set()
    for raw in names:
        name = " ".join(raw.split())
        key = name.casefold()
        if not _looks_like_person_name(name) or key in seen:
            continue
        seen.add(key)
        hints.append(SpeakerHint(name=name, source="rag"))
        if len(hints) >= _MAX_SPEAKER_HINTS:
            break
    return tuple(hints)


def _hint_names(snippet: VaultSnippet, *, matched: str) -> list[str]:
    path = snippet.path.replace("\\", "/")
    names: list[str] = []
    if "people" in {part.casefold() for part in Path(path).parts}:
        names.append(Path(path).stem)
    parsed = _frontmatter_map(snippet.text)
    contact = str(parsed.get("contact_name") or "").strip()
    if contact:
        names.append(contact)
    company = str(parsed.get("company") or "").strip().casefold()
    for alias in _as_str_list(parsed.get("aliases")):
        tail = alias.split()[-1].casefold() if alias.split() else ""
        if alias.casefold() != company and tail not in _ORG_TAILS:
            names.append(alias)
    if matched and path.casefold() == matched:
        names.extend(_PERSON_WIKILINK.findall(snippet.text))
    return names


def _merge_speaker_hints(
    first: tuple[SpeakerHint, ...] | list[SpeakerHint],
    second: tuple[SpeakerHint, ...] | list[SpeakerHint],
) -> tuple[SpeakerHint, ...]:
    seen: set[str] = set()
    out: list[SpeakerHint] = []
    for hint in (*first, *second):
        key = hint.name.casefold()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(hint)
    return tuple(out)


def spellings_from_snippets(snippets: tuple[VaultSnippet, ...] | list[VaultSnippet]) -> list[str]:
    names: list[str] = []
    for snippet in snippets:
        names.extend(spellings_from_note(snippet.path, snippet.text))
    return names


def spellings_from_note(path: str, text: str) -> list[str]:
    """Title plus vault frontmatter aliases / company / contact_name."""
    names = [Path(path).stem]
    parsed = _frontmatter_map(text)
    for key in SPELLING_FIELDS:
        names.extend(_as_str_list(parsed.get(key)))
    return unique_spellings(names)


def missing_entity_hints(
    entities: list[str],
    snippets: tuple[VaultSnippet, ...] | list[VaultSnippet],
) -> bool:
    """When a Pass 1 name does not appear in the stuffed notes."""
    haystack = " ".join(
        f"{snippet.path} {snippet.title} {snippet.text}" for snippet in snippets
    ).casefold()
    for name in entities:
        token = name.strip().casefold()
        if token and token not in haystack:
            return True
    return False


def unique_spellings(values: list[str] | tuple[str, ...]) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in values:
        name = raw.strip()
        key = " ".join(name.casefold().split())
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(name)
    return tuple(out)


def _as_name_list(value: object) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def _merge_snippets(
    first: tuple[VaultSnippet, ...],
    second: tuple[VaultSnippet, ...],
) -> tuple[VaultSnippet, ...]:
    seen: set[str] = set()
    out: list[VaultSnippet] = []
    for snippet in (*first, *second):
        key = snippet.path.replace("\\", "/").casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(snippet)
    return tuple(out)


def _frontmatter_map(text: str) -> dict[str, object]:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    try:
        parsed = yaml.safe_load(text[3:end])
    except yaml.YAMLError:
        logger.warning("Skipping unreadable frontmatter")
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _as_str_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []
