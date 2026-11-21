"""Tests for vault ingest context loader."""

from pathlib import Path

from src.processing.ingest_context import IngestContext, load_ingest_context, parse_ingest_context

SAMPLE_CONTEXT = """\
---
type: ingest-context
---

# Ingest context

## Spelling

- Alpha Corp
- Beta LLC
- Gamma

## Pass 1

Summarize only what was said on the tape.

## Pass 2

Ground claims in the transcript or a vault snippet.
Use [[wikilinks]] when snippets support it.
"""


def test_parse_ingest_context_sections():
    ctx = parse_ingest_context(SAMPLE_CONTEXT)
    assert ctx.spelling == ("Alpha Corp", "Beta LLC", "Gamma")
    assert "on the tape" in ctx.pass1_synthesis
    assert "wikilink" not in ctx.pass1_synthesis.casefold()
    assert "Ground claims" in ctx.pass2_synthesis
    assert "wikilinks" in ctx.pass2_synthesis


def test_parse_empty_sections():
    ctx = parse_ingest_context("# Notes\n\nNo sections here.")
    assert ctx == IngestContext.empty()


def test_unknown_headings_are_ignored():
    ctx = parse_ingest_context(
        "# Ingest\n\n## Spelling hints\n\n- Acme\n\n## Synthesis rules\n\nUse [[wikilinks]].\n"
    )
    assert ctx == IngestContext.empty()


def test_load_from_vault_fixture(tmp_path: Path):
    context_path = tmp_path / "System" / "Ingest" / "Context.md"
    context_path.parent.mkdir(parents=True)
    context_path.write_text(SAMPLE_CONTEXT, encoding="utf-8")

    ctx = load_ingest_context(tmp_path)
    assert ctx.spelling[0] == "Alpha Corp"
    assert ctx.pass1_synthesis
    assert ctx.pass2_synthesis


def test_load_missing_file_returns_empty(tmp_path: Path):
    ctx = load_ingest_context(tmp_path)
    assert ctx == IngestContext.empty()


def test_example_vault_has_separate_pass_sections():
    example = Path(__file__).resolve().parents[1] / "examples" / "vault-minimal"
    ctx = load_ingest_context(example)
    assert "Sarah Chen" in ctx.spelling
    assert "on the tape" in ctx.pass1_synthesis
    assert "wikilink" not in ctx.pass1_synthesis.casefold()
    assert "wikilinks" in ctx.pass2_synthesis.casefold()
