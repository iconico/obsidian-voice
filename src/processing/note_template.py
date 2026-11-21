"""Load a vault-owned note body template. Python only fills placeholders."""

from __future__ import annotations

import logging
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_NOTE_TEMPLATE_PATH = "System/Ingest/note.md"
REPO_NOTE_TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "prompts" / "note.md"

PLACEHOLDERS = (
    "frontmatter",
    "summary",
    "decisions",
    "actions",
    "decisions_block",
    "actions_block",
    "transcript",
)


def default_note_template() -> str:
    """Built-in layout when the vault has no note.md."""
    if REPO_NOTE_TEMPLATE_PATH.is_file():
        return REPO_NOTE_TEMPLATE_PATH.read_text(encoding="utf-8")
    return (
        "---\n{frontmatter}---\n\n# Overview\n\n{summary}\n\n"
        "{decisions_block}{actions_block}---\n\n# Transcript\n\n{transcript}\n"
    )


def load_note_template(
    vault_root: str | Path | None,
    relative_path: str = DEFAULT_NOTE_TEMPLATE_PATH,
) -> str:
    """Vault template if present; otherwise the repo default."""
    if vault_root:
        path = Path(vault_root) / relative_path
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            if text.strip():
                return text
            logger.warning("Empty note template at %s; using default", path)
    return default_note_template()


def fill_template(template: str, values: dict[str, str]) -> str:
    """Replace {name} placeholders. Extra braces in values are literal."""
    return fill_named(template, {key: values.get(key, "") for key in PLACEHOLDERS})


def fill_named(template: str, values: dict[str, str]) -> str:
    """Replace only the given {name} placeholders."""
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", value)
    return out
