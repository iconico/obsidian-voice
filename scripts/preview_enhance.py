"""Re-run Pass 2 enhance on an existing voice note. Writes a sibling preview file."""

from __future__ import annotations

import argparse
import logging
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from dotenv import load_dotenv
from google import genai
from google.oauth2.credentials import Credentials

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import get_settings  # noqa: E402
from src.models import MeetingActionItem, MeetingPayload, NoteMetadata, VoiceTranscriptLine  # noqa: E402
from src.processing.enhance import enhance_note  # noqa: E402
from src.processing.generator import generate_obsidian_note  # noqa: E402
from src.processing.ingest_context import load_ingest_context, strip_frontmatter  # noqa: E402

logger = logging.getLogger(__name__)

_TRANSCRIPT_LINE = re.compile(r"^\*\*(.+?):\*\*\s*(.*)$")
_ACTION = re.compile(r"^[-*]\s+\[[ xX]\]\s+(.+?)(?:\s+\[\[(.+?)\]\])?\s*$")
_BULLET = re.compile(r"^[-*]\s+(.+?)\s*$")


def parse_voice_note(text: str) -> tuple[MeetingPayload, NoteMetadata]:
    """Rebuild Pass 1 payload + metadata from a generated voice note."""
    if not text.startswith("---"):
        raise ValueError("Note is missing YAML frontmatter")
    end = text.find("\n---", 3)
    if end == -1:
        raise ValueError("Note frontmatter is not closed")
    meta_raw = yaml.safe_load(text[3:end].strip())
    if not isinstance(meta_raw, dict):
        raise TypeError("Note frontmatter is not a mapping")

    body = strip_frontmatter(text)
    overview, decisions, actions, transcript = _split_body(body)
    payload = MeetingPayload(
        summary=overview.strip(),
        key_decisions=decisions,
        action_items=actions,
        topics=list(meta_raw.get("topics") or []),
        entities=list(meta_raw.get("entities") or []),
        transcript=transcript,
        has_speech=bool(transcript),
    )
    metadata = NoteMetadata(
        date=str(meta_raw.get("date") or ""),
        title=str(meta_raw.get("title") or ""),
        source=str(meta_raw.get("source") or "samsung"),
        source_uri=str(meta_raw.get("source_uri") or ""),
        device=meta_raw.get("device"),
        status=str(meta_raw.get("status") or "processed"),
    )
    return payload, metadata


@dataclass
class _BodyParts:
    overview: list[str] = field(default_factory=list)
    decisions: list[str] = field(default_factory=list)
    actions: list[MeetingActionItem] = field(default_factory=list)
    transcript: list[VoiceTranscriptLine] = field(default_factory=list)


def _split_body(
    body: str,
) -> tuple[str, list[str], list[MeetingActionItem], list[VoiceTranscriptLine]]:
    parts = _BodyParts()
    section = "overview"
    for raw in body.splitlines():
        kind = _heading_kind(raw.strip())
        if kind:
            section = kind
            continue
        if raw.strip() == "---":
            continue
        _consume_section_line(section, raw, parts)
    return "\n".join(parts.overview).strip(), parts.decisions, parts.actions, parts.transcript


def _consume_section_line(section: str, raw: str, parts: _BodyParts) -> None:
    if section == "overview":
        parts.overview.append(raw)
        return
    if section == "decisions":
        match = _BULLET.match(raw)
        if match:
            parts.decisions.append(match.group(1).strip())
        return
    if section == "actions":
        match = _ACTION.match(raw)
        if match:
            parts.actions.append(MeetingActionItem(task=match.group(1).strip(), assignee=match.group(2)))
        return
    match = _TRANSCRIPT_LINE.match(raw)
    if match:
        parts.transcript.append(
            VoiceTranscriptLine(speaker=match.group(1).strip(), text=match.group(2).strip())
        )


def _heading_kind(line: str) -> str | None:
    """Map a markdown heading to a body section. Vaults may rename headings."""
    stripped = line.strip()
    if not stripped.startswith("#"):
        return None
    hashes = len(stripped) - len(stripped.lstrip("#"))
    title = stripped.lstrip("#").strip().casefold()
    if "transcript" in title:
        return "transcript"
    if "action" in title:
        return "actions"
    if "decision" in title:
        return "decisions"
    if hashes == 1:
        return "overview"
    return None


def preview_path(source: Path) -> Path:
    return source.with_name(f"{source.stem}.enhance-preview.md")


def _gcloud_bin() -> str:
    found = shutil.which("gcloud.cmd") or shutil.which("gcloud")
    if not found:
        raise FileNotFoundError("gcloud is not on PATH")
    return found


def _ensure_adc() -> None:
    """Vertex Search uses Application Default Credentials. Refresh if the token is dead."""
    gcloud = _gcloud_bin()
    check = subprocess.run(  # noqa: S603
        [gcloud, "auth", "application-default", "print-access-token"],
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode == 0 and check.stdout.strip():
        logger.info("ADC token is valid")
        return
    logger.warning("ADC is missing or expired; running gcloud auth application-default login")
    subprocess.check_call([gcloud, "auth", "application-default", "login"])  # noqa: S603


def _vertex_client(project: str, location: str) -> genai.Client:
    """Local preview uses the gcloud user on PATH, not a baked-in SDK path."""
    token = subprocess.check_output(  # noqa: S603
        [_gcloud_bin(), "auth", "print-access-token"],
        text=True,
    ).strip()
    return genai.Client(
        vertexai=True,
        project=project,
        location=location,
        credentials=Credentials(token=token, quota_project_id=project),
    )


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description="Preview Pass 2 enhance without overwriting")
    parser.add_argument("note", type=Path)
    parser.add_argument("--vault-dir", type=Path)
    args = parser.parse_args()

    settings = get_settings()
    _ensure_adc()
    vault = args.vault_dir or Path(settings.vault_path)
    note_path = args.note
    payload, metadata = parse_voice_note(note_path.read_text(encoding="utf-8"))
    logger.info(
        "Parsed %s: title=%r decisions=%d actions=%d transcript=%d",
        note_path.name,
        metadata.title,
        len(payload.key_decisions),
        len(payload.action_items),
        len(payload.transcript),
    )

    original_summary = payload.summary
    enhanced, meta = enhance_note(
        payload,
        metadata,
        vault,
        settings=settings,
        ingest_context=load_ingest_context(vault, settings.ingest_context_vault_path),
        client=_vertex_client(settings.gcp_project, settings.gemini_location),
    )
    if enhanced.summary == original_summary:
        logger.error("Enhance did not rewrite the overview; not writing a preview")
        return 1
    out = preview_path(note_path)
    out.write_text(
        generate_obsidian_note(
            enhanced,
            meta,
            vault_root=vault,
            note_template_path=settings.ingest_note_template_path,
        ),
        encoding="utf-8",
    )
    logger.info(
        "Wrote %s entity_path=%s entity_type=%s confidence=%s",
        out.name,
        meta.entity_path,
        meta.entity_type,
        meta.entity_confidence,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
