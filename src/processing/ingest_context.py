"""Load pinned ingest context from vault-owned markdown."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_INGEST_CONTEXT_PATH = "System/Ingest/Context.md"

_SECTION_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_BULLET_LINE = re.compile(r"^\s*[-*]\s+(.+?)\s*$")

SPELLING_HEADINGS = ("Spelling",)
PASS1_HEADINGS = ("Pass 1",)
PASS2_HEADINGS = ("Pass 2",)


@dataclass(frozen=True)
class IngestContext:
    """Spelling hints plus per-pass synthesis bodies from Context.md."""

    spelling: tuple[str, ...]
    pass1_synthesis: str
    pass2_synthesis: str

    @staticmethod
    def empty() -> IngestContext:
        return IngestContext(spelling=(), pass1_synthesis="", pass2_synthesis="")

    @classmethod
    def load(
        cls,
        vault_root: str | Path,
        relative_path: str = DEFAULT_INGEST_CONTEXT_PATH,
    ) -> IngestContext:
        path = Path(vault_root) / relative_path
        if not path.is_file():
            logger.info("No ingest context at %s; using empty hints", path)
            return cls.empty()
        return cls.parse(path.read_text(encoding="utf-8"))

    @classmethod
    def parse(cls, text: str) -> IngestContext:
        body = strip_frontmatter(text)
        spelling = parse_bullet_section(body, *SPELLING_HEADINGS)
        pass1 = _parse_section_body_any(body, *PASS1_HEADINGS)
        pass2 = _parse_section_body_any(body, *PASS2_HEADINGS)
        return cls(
            spelling=tuple(spelling),
            pass1_synthesis=pass1,
            pass2_synthesis=pass2,
        )


def load_ingest_context(
    vault_root: str | Path,
    relative_path: str = DEFAULT_INGEST_CONTEXT_PATH,
) -> IngestContext:
    return IngestContext.load(vault_root, relative_path)


def parse_ingest_context(text: str) -> IngestContext:
    return IngestContext.parse(text)


def strip_frontmatter(text: str) -> str:
    """Return markdown body after an optional YAML frontmatter block."""
    if not text.startswith("---"):
        return text
    end = text.find("\n---", 3)
    if end == -1:
        return text
    return text[end + 4 :].lstrip("\n")


def _section_spans(body: str) -> list[tuple[str, int, int]]:
    matches = list(_SECTION_HEADING.finditer(body))
    spans: list[tuple[str, int, int]] = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        spans.append((match.group(1).strip(), start, end))
    return spans


def _parse_section_body(body: str, section_name: str) -> str:
    target = section_name.casefold()
    for name, start, end in _section_spans(body):
        if name.casefold() == target:
            return body[start:end].strip()
    return ""


def _parse_section_body_any(body: str, *section_names: str) -> str:
    for name in section_names:
        text = _parse_section_body(body, name)
        if text:
            return text
    return ""


def parse_bullet_section(body: str, *section_names: str) -> list[str]:
    """Return `- item` lines under the first matching `##` section."""
    section_body = _parse_section_body_any(body, *section_names)
    items: list[str] = []
    for line in section_body.splitlines():
        match = _BULLET_LINE.match(line)
        if not match:
            continue
        item = match.group(1).strip()
        if item:
            items.append(item)
    return items
