"""Patch an existing entity note. Never creates a new CRM file."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import yaml

from ..models import MeetingPayload, NoteMetadata
from .entity_config import AppendConfig, EntityConfig
from .note_template import fill_named

logger = logging.getLogger(__name__)

DEFAULT_APPEND_TEMPLATE_PATH = "System/Ingest/append.md"
REPO_APPEND_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "prompts" / "append.md"
_FIRST_SENTENCE = re.compile(r"(.+?[.!?])(?:\s|$)", re.DOTALL)
_OVERVIEW_PARA = re.compile(
    r"^#\s+\S[^\n]*\n+(?P<body>.+?)(?:\n## |\n---|\Z)",
    re.DOTALL | re.MULTILINE,
)


def voice_note_wikilink(metadata: NoteMetadata, config: EntityConfig | None = None) -> str:
    """Inbox note stem used as the backlink."""
    cfg = config or EntityConfig.empty()
    return Path(cfg.format_note_filename(metadata)).stem


def first_sentence(text: str) -> str:
    """One-sentence highlight. Empty input stays empty."""
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        return ""
    match = _FIRST_SENTENCE.match(cleaned)
    return match.group(1).strip() if match else cleaned


def highlight_from_sources(
    payload: MeetingPayload | None,
    voice_note: str = "",
) -> str:
    """Prefer the enhanced summary; fall back to the voice-note overview."""
    if payload is not None and payload.summary.strip():
        return first_sentence(payload.summary)
    return first_sentence(_overview_from_note(voice_note))


def should_append(
    metadata: NoteMetadata,
    config: EntityConfig,
    *,
    enabled: bool = True,
) -> bool:
    """High-confidence existing path only. Review and missing path stay inbox-only."""
    if not enabled or not config.append.enabled:
        return False
    if metadata.needs_entity_review:
        return False
    path = (metadata.entity_path or "").replace("\\", "/").strip()
    if not path:
        return False
    confidence = metadata.entity_confidence
    return not (confidence is None or confidence < config.append.min_confidence)


def load_append_template(
    vault_root: str | Path | None,
    relative_path: str = DEFAULT_APPEND_TEMPLATE_PATH,
) -> str:
    """Vault bullet if present; otherwise the repo default."""
    if vault_root:
        path = Path(vault_root) / relative_path
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if text.strip():
                return text
    if REPO_APPEND_TEMPLATE_PATH.is_file():
        return REPO_APPEND_TEMPLATE_PATH.read_text(encoding="utf-8")
    return "- **{date}**: {highlight} [[{voice_note}]]\n"


def patch_entity_note(
    text: str,
    *,
    date: str,
    highlight: str,
    wikilink: str,
    append: AppendConfig,
    template: str,
) -> str | None:
    """Return patched markdown, or None when the same voice note is already there."""
    if not highlight.strip() or not wikilink.strip():
        return None
    marker = f"[[{wikilink}]]"
    if marker in text:
        return None
    bullet = fill_named(
        template,
        {
            "date": date,
            "highlight": highlight.strip(),
            "voice_note": wikilink,
        },
    ).rstrip()
    front, body = _split_frontmatter(text)
    body = _insert_bullet(body, heading=append.heading, bullet=bullet)
    if front is not None:
        front = _bump_last_contact(front, date, field=append.last_contact_field)
        return f"---\n{front}---\n{body}"
    return body


class EntityAppender:
    """Patch an existing CRM note. Never creates a file."""

    def __init__(
        self,
        vault_root: str | Path,
        config: EntityConfig,
        *,
        enabled: bool = True,
    ) -> None:
        self.vault_root = Path(vault_root)
        self.config = config
        self.enabled = enabled

    def should_apply(self, metadata: NoteMetadata) -> bool:
        return should_append(metadata, self.config, enabled=self.enabled)

    def apply(
        self,
        metadata: NoteMetadata,
        payload: MeetingPayload | None = None,
        voice_note: str = "",
    ) -> dict[str, str]:
        """Patch the live entity file in memory. Empty dict means skip."""
        if not self.should_apply(metadata):
            return {}
        rel = (metadata.entity_path or "").replace("\\", "/").strip()
        path = self.vault_root / rel
        if not path.is_file():
            logger.info("Entity note missing at %s; not creating", rel)
            return {}
        highlight = highlight_from_sources(payload, voice_note)
        if not highlight:
            logger.info("No highlight for %s; skip append", rel)
            return {}
        original = path.read_text(encoding="utf-8")
        wikilink = voice_note_wikilink(metadata, self.config)
        patched = patch_entity_note(
            original,
            date=metadata.date,
            highlight=highlight,
            wikilink=wikilink,
            append=self.config.append,
            template=load_append_template(self.vault_root, self.config.append.template_path),
        )
        if patched is None:
            logger.info("Already appended %s on %s", wikilink, rel)
            return {}
        logger.info("Appending catch-up to %s", rel)
        return {rel: patched}


def apply_entity_append(
    *,
    vault_root: str | Path,
    metadata: NoteMetadata,
    config: EntityConfig,
    payload: MeetingPayload | None = None,
    voice_note: str = "",
    enabled: bool = True,
) -> dict[str, str]:
    return EntityAppender(vault_root, config, enabled=enabled).apply(
        metadata,
        payload,
        voice_note,
    )


def _overview_from_note(text: str) -> str:
    body = text
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            body = text[end + 4 :]
    match = _OVERVIEW_PARA.search(body)
    if not match:
        return ""
    return match.group("body").strip()


def _split_frontmatter(text: str) -> tuple[str | None, str]:
    if not text.startswith("---"):
        return None, text
    end = text.find("\n---", 3)
    if end == -1:
        return None, text
    return text[4:end].lstrip("\n"), text[end + 4 :]


def _bump_last_contact(front: str, date: str, *, field: str) -> str:
    try:
        parsed = yaml.safe_load(front)
    except yaml.YAMLError:
        logger.warning("Leaving last_contact unchanged; frontmatter is not valid YAML")
        return front if front.endswith("\n") else f"{front}\n"
    if not isinstance(parsed, dict):
        return front if front.endswith("\n") else f"{front}\n"
    current = parsed.get(field)
    current_s = str(current).strip() if current is not None else ""
    if current_s and current_s > date:
        return front if front.endswith("\n") else f"{front}\n"
    parsed[field] = date
    dumped = yaml.dump(parsed, sort_keys=False)
    return dumped if dumped.endswith("\n") else f"{dumped}\n"


def _insert_bullet(body: str, *, heading: str, bullet: str) -> str:
    if not heading.strip():
        return f"{body.rstrip()}\n\n{bullet}\n" if body.strip() else f"{bullet}\n"

    marker = f"## {heading.strip()}"
    idx = body.find(marker)
    if idx == -1:
        block = f"\n{marker}\n\n{bullet}\n"
        return body.rstrip() + block if body.strip() else f"{marker}\n\n{bullet}\n"

    line_end = body.find("\n", idx)
    start = line_end + 1 if line_end != -1 else len(body)
    next_heading = body.find("\n## ", start)
    if next_heading == -1:
        section = body[start:].rstrip()
        return f"{body[:start]}{section}\n{bullet}\n" if section else f"{body[:start]}\n{bullet}\n"

    section = body[start:next_heading].rstrip()
    filled = f"{section}\n{bullet}" if section else bullet
    return f"{body[:start]}{filled}\n{body[next_heading:]}"
