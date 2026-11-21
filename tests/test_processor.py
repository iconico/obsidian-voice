"""Tests for processor dedup logic."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.adapters.samsung.processor import SamsungProcessor
from src.delivery.git_sync import GitSyncError
from src.models import MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.grounding import GroundingPack
from src.processing.ingest_context import IngestContext


@pytest.fixture(autouse=True)
def _offline_grounding(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep processor tests off live Vertex during Pass 1 retrieve."""
    monkeypatch.setattr(
        "src.adapters.samsung.processor.Grounder.from_preflight",
        lambda *_args, **_kwargs: GroundingPack.empty(),
    )


def test_metadata_from_uri_parses_dated_mp3():
    processor = SamsungProcessor()
    meta = processor._metadata_from_uri(
        "gs://my-ingest/sources/samsung/raw/2026-08-04_Acme Inc_site_visit_Bib.mp3",
    )
    assert meta.date == "2026-08-04"
    assert meta.title == "Acme Inc site visit Bib"
    assert meta.source == "samsung"


def test_is_seen_respects_state():
    processor = SamsungProcessor()
    processor._seen_state.load = MagicMock(return_value={"sources/samsung/raw/already.m4a"})

    assert processor._is_seen("sources/samsung/raw/already.m4a") is True
    assert processor._is_seen("sources/samsung/raw/new.m4a") is False


def test_process_skips_seen_blob():
    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = False
    processor._is_seen = MagicMock(return_value=True)
    processor.transcriber = MagicMock()
    processor._try_claim = MagicMock()

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/already.m4a",
    )

    assert result.skipped is True
    assert result.skip_reason == "already_seen"
    processor.transcriber.transcribe_from_gcs.assert_not_called()
    processor._try_claim.assert_not_called()


def test_process_skips_when_claim_unavailable():
    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = False
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=False)
    processor.transcriber = MagicMock()

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/in-progress.m4a",
    )

    assert result.skipped is True
    assert result.skip_reason == "already_claimed"
    processor.transcriber.transcribe_from_gcs.assert_not_called()


def test_process_hallucination_writes_failure_note_and_moves_blob(tmp_path: Path):
    processor = SamsungProcessor(vault_path=tmp_path)
    processor._settings.vault_git_url = ""
    processor._settings.samsung_skip_seen_check = False
    processor._settings.enhance_enabled = False
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._mark_seen = MagicMock()
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._move_to_failed = MagicMock()
    processor._load_ingest_context = MagicMock(
        return_value=IngestContext(
            spelling=("Example Corp", "Acme Corp", "Example Advisory"),
            pass1_synthesis="",
            pass2_synthesis="",
        ),
    )
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = MeetingPayload(
        summary="Fake meeting",
        transcript=[
            VoiceTranscriptLine(speaker="Speaker 1", text="Good morning team."),
            VoiceTranscriptLine(speaker="Speaker 2", text="Example Corp needs an update on Acme Corp."),
            VoiceTranscriptLine(speaker="Speaker 3", text="Example Advisory owns the Austin plan."),
        ],
    )

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-10-09_Acme.m4a",
    )

    assert result.skipped is True
    assert result.skip_reason == "suspected_hallucination"
    assert result.errors == []
    assert result.note_path is not None
    assert result.note_path.is_file()
    note = result.note_path.read_text(encoding="utf-8")
    assert "error_kind: suspected_hallucination" in note
    assert "Good morning team." in note
    assert "ingest-failed" in note
    processor._move_to_failed.assert_called_once()
    processor._mark_seen.assert_not_called()
    processor._write_pending.assert_not_called()
    processor._release_claim.assert_called_once()


def test_process_no_speech_moves_blob_without_marking_seen(tmp_path: Path):
    processor = SamsungProcessor(vault_path=tmp_path)
    processor._settings.vault_git_url = ""
    processor._settings.samsung_skip_seen_check = False
    processor._settings.enhance_enabled = False
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._mark_seen = MagicMock()
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._move_to_failed = MagicMock()
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = MeetingPayload(
        summary="No usable audio detected.",
        has_speech=False,
        transcript=[],
    )

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-10-09_Silence.m4a",
    )

    assert result.skipped is True
    assert result.skip_reason == "no_speech_detected"
    assert result.errors == []
    assert result.note_path is not None
    note = result.note_path.read_text(encoding="utf-8")
    assert "error_kind: no_speech_detected" in note
    assert "## Transcript" not in note
    processor._move_to_failed.assert_called_once()
    processor._mark_seen.assert_not_called()


def test_process_rejects_small_blob():
    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = False
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100)
    processor.transcriber = MagicMock()

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-08-10_Test.m4a",
    )

    assert result.skipped is True
    assert result.skip_reason == "blob_too_small:100"
    processor.transcriber.transcribe_from_gcs.assert_not_called()
    processor._release_claim.assert_called_once()


def test_process_new_blob(tmp_path: Path):
    processor = SamsungProcessor(vault_path=tmp_path)
    processor._settings.vault_git_url = ""
    processor._settings.samsung_skip_seen_check = False
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._mark_seen = MagicMock()
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._settings.enhance_enabled = False
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = MeetingPayload(
        summary="Test summary",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-08-04_Test.m4a",
    )

    assert result.skipped is False
    assert result.payload is not None
    assert result.note_path is not None
    assert result.note_path.is_file()
    processor._mark_seen.assert_called_once()
    processor._release_claim.assert_called_once()


def test_process_allows_duplicate_when_skip_seen_enabled(tmp_path: Path):
    processor = SamsungProcessor(vault_path=tmp_path)
    processor._settings.vault_git_url = ""
    processor._settings.samsung_skip_seen_check = True
    processor._is_seen = MagicMock(return_value=True)
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._settings.enhance_enabled = False
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = MeetingPayload(
        summary="Again",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello again")],
    )

    result = processor.process_gcs_uri("gs://my-ingest/sources/samsung/raw/already.m4a")

    assert result.skipped is False
    processor._is_seen.assert_not_called()
    assert result.note_path is not None
    assert result.note_path.is_file()


@patch("src.adapters.samsung.processor.VaultGitSync")
def test_process_retries_delivery_from_pending_without_transcribing(mock_git_sync):
    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = False
    processor._settings.vault_git_url = "git@github.com:your-user/your-vault.git"
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._mark_seen = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor.transcriber = MagicMock()
    processor._load_pending = MagicMock(
        return_value=(
            "---\ntitle: Pending\n---\n",
            NoteMetadata(
                date="2026-09-09",
                title="Pending",
                source="samsung",
                source_uri="gs://my-ingest/sources/samsung/raw/pending.m4a",
            ),
        ),
    )
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()
    mock_git_sync.return_value.push_markdown.return_value = Path("/tmp/note.md")
    mock_git_sync.return_value.vault_root.return_value = Path("/tmp/vault")

    result = processor.process_gcs_uri("gs://my-ingest/sources/samsung/raw/pending.m4a")

    assert result.skipped is False
    processor.transcriber.transcribe_from_gcs.assert_not_called()
    processor._write_pending.assert_not_called()
    processor._clear_pending.assert_called_once()
    processor._mark_seen.assert_called_once()


@patch("src.adapters.samsung.processor.VaultGitSync")
def test_process_git_failure_keeps_pending_and_does_not_mark_seen(mock_git_sync):
    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = False
    processor._settings.vault_git_url = "git@github.com:your-user/your-vault.git"
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._mark_seen = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = MeetingPayload(
        summary="Test summary",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    processor._settings.enhance_enabled = False
    mock_git_sync.return_value.push_markdown.side_effect = GitSyncError("push failed")
    mock_git_sync.return_value.vault_root.return_value = Path("/tmp/vault")
    processor._move_to_failed = MagicMock()

    result = processor.process_gcs_uri("gs://my-ingest/sources/samsung/raw/new.m4a")

    assert result.errors
    processor._write_pending.assert_called_once()
    processor._clear_pending.assert_not_called()
    processor._mark_seen.assert_not_called()


@patch("src.adapters.samsung.processor.VaultGitSync")
def test_process_transcription_failure_writes_vault_note(mock_git_sync):
    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = False
    processor._settings.vault_git_url = "git@github.com:your-user/your-vault.git"
    processor._is_seen = MagicMock(return_value=False)
    processor._try_claim = MagicMock(return_value=True)
    processor._release_claim = MagicMock()
    processor._mark_seen = MagicMock()
    processor._move_to_failed = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._load_pending = MagicMock(return_value=None)
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
    mock_git_sync.return_value.push_markdown.return_value = Path("/tmp/fail.md")
    mock_git_sync.return_value.vault_root.return_value = Path("/tmp/vault")

    result = processor.process_gcs_uri("gs://my-ingest/sources/samsung/raw/2026-09-09_Standup.m4a")

    assert result.errors
    processor._move_to_failed.assert_called_once()
    content = mock_git_sync.return_value.push_markdown.call_args.args[0]
    assert "Ingest failed" in content
    assert "rate_limit" in content
    processor._move_to_failed.assert_called_once()


@patch("src.adapters.samsung.processor.Enhancer.run")
def test_process_runs_enhance_when_enabled(mock_enhance, tmp_path: Path):
    payload = MeetingPayload(
        summary="Pass 1 dump",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    enhanced = MeetingPayload(
        summary="One narrative about [[Acme]].",
        transcript=payload.transcript,
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/2026-09-13_Call_Acme.m4a",
        entity_path="Clients/Acme.md",
    )
    mock_enhance.return_value = (enhanced, metadata)

    processor = SamsungProcessor(vault_path=tmp_path)
    processor._settings.samsung_skip_seen_check = True
    processor._settings.enhance_enabled = True
    processor._settings.vault_git_url = ""
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = payload

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-09-13_Call_Acme.m4a",
    )

    assert result.skipped is False
    assert result.payload is not None
    assert result.payload.summary == "One narrative about [[Acme]]."
    mock_enhance.assert_called_once()
    assert result.payload.transcript == payload.transcript


@patch("src.adapters.samsung.processor.EntityAppender.apply")
@patch("src.adapters.samsung.processor.VaultGitSync")
@patch("src.adapters.samsung.processor.Enhancer.run")
def test_process_passes_entity_patch_to_git_sync(mock_enhance, mock_git_sync, mock_append):
    payload = MeetingPayload(
        summary="Talked about the contract.",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/2026-09-13_Call_Acme.m4a",
        entity_path="Clients/Acme.md",
        entity_confidence=0.85,
    )
    mock_enhance.return_value = (payload, metadata)
    mock_append.return_value = {"Clients/Acme.md": "# Acme\n\n- catch-up\n"}
    mock_git_sync.return_value.push_markdown.return_value = Path("/tmp/note.md")
    mock_git_sync.return_value.ensure_clone.return_value = Path("/tmp/vault")
    mock_git_sync.return_value.vault_root.return_value = Path("/tmp/vault")

    processor = SamsungProcessor()
    processor._settings.samsung_skip_seen_check = True
    processor._settings.enhance_enabled = True
    processor._settings.append_enabled = True
    processor._settings.vault_git_url = "git@example.com:vault.git"
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor.transcriber = MagicMock()
    processor.transcriber.transcribe_from_gcs.return_value = payload

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-09-13_Call_Acme.m4a",
    )

    assert result.skipped is False
    extras = mock_git_sync.return_value.push_markdown.call_args.kwargs.get("extra_files")
    if extras is None and len(mock_git_sync.return_value.push_markdown.call_args.args) > 2:
        extras = mock_git_sync.return_value.push_markdown.call_args.args[2]
    assert extras == {"Clients/Acme.md": "# Acme\n\n- catch-up\n"}
