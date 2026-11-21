"""End-to-end integration tests (mocked GCS / Gemini, no real GCP)."""

from pathlib import Path
from unittest.mock import MagicMock

from src.adapters.samsung.processor import SamsungProcessor
from src.config import Settings
from src.ingest.events import should_process_samsung_audio
from src.ingest.upload import IngestUploadService
from src.models import MeetingPayload, VoiceTranscriptLine


def test_upload_to_gcs_event_filter_chain():
    """Upload lands in raw prefix and passes Samsung event filter."""
    storage_client = MagicMock()
    bucket = MagicMock()
    blob = MagicMock()
    storage_client.bucket.return_value = bucket
    bucket.blob.return_value = blob

    settings = Settings(
        gcp_project="test-project",
        ingest_bucket="my-ingest",
        samsung_ingest_prefix="sources/samsung",
        upload_default_source="samsung",
    )
    service = IngestUploadService(
        source="samsung",
        storage_client=storage_client,
        settings=settings,
    )
    gcs_uri = service.upload(b"audio-bytes", filename="Voice_001.m4a", content_type="audio/mp4")

    assert gcs_uri.startswith("gs://my-ingest/sources/samsung/raw/")
    blob_name = gcs_uri.removeprefix("gs://my-ingest/")

    should_process, reason = should_process_samsung_audio(
        "my-ingest",
        blob_name,
        ingest_bucket=settings.ingest_bucket,
        source_prefix=settings.samsung_ingest_prefix,
    )
    assert should_process is True
    assert reason == "ok"
    blob.upload_from_string.assert_called_once()


def test_state_and_plaud_paths_rejected_after_upload_prefix():
    """State blobs and other sources do not trigger Samsung processing."""
    settings = Settings(
        gcp_project="test-project",
        ingest_bucket="my-ingest",
        samsung_ingest_prefix="sources/samsung",
    )

    ok, _ = should_process_samsung_audio(
        "my-ingest",
        "sources/samsung/state/seen_files.json",
        ingest_bucket=settings.ingest_bucket,
        source_prefix=settings.samsung_ingest_prefix,
    )
    assert ok is False

    ok, _ = should_process_samsung_audio(
        "my-ingest",
        "sources/plaud/raw/recording.ogg",
        ingest_bucket=settings.ingest_bucket,
        source_prefix=settings.samsung_ingest_prefix,
    )
    assert ok is False


def test_processor_writes_local_note_without_gemini_or_gcs(tmp_path: Path):
    """Happy path: mocked Gemini + size check → markdown in the vault inbox."""
    storage_client = MagicMock()
    transcriber = MagicMock()
    transcriber.transcribe_from_gcs.return_value = MeetingPayload(
        summary="Site visit covered wiring.",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Looks good.")],
    )
    settings = Settings(
        gcp_project="test-project",
        ingest_bucket="my-ingest",
        vault_path=str(tmp_path),
        vault_git_url="",
        samsung_skip_seen_check=True,
        enhance_enabled=False,
    )
    processor = SamsungProcessor(
        settings=settings,
        transcriber=transcriber,
        storage_client=storage_client,
    )
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._load_pending = MagicMock(return_value=None)
    processor._write_pending = MagicMock()
    processor._clear_pending = MagicMock()

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-09-09_Site_visit.m4a",
    )

    assert result.errors == []
    assert result.skipped is False
    assert result.note_path is not None
    assert result.note_path.exists()
    transcriber.transcribe_from_gcs.assert_called_once()
    processor._write_pending.assert_called_once()
    processor._clear_pending.assert_called_once()


def test_processor_moves_blob_to_failed_on_transcription_error():
    """Gemini failure copies the object to failed/ and writes .error.txt."""
    storage_client = MagicMock()
    bucket = MagicMock()
    source_blob = MagicMock()
    error_blob = MagicMock()
    storage_client.bucket.return_value = bucket
    source_blob.exists.return_value = True

    def _blob(name: str):
        if name.endswith(".error.txt"):
            return error_blob
        return source_blob

    bucket.blob.side_effect = _blob

    transcriber = MagicMock()
    transcriber.transcribe_from_gcs.side_effect = RuntimeError("404 NOT_FOUND")
    settings = Settings(
        gcp_project="test-project",
        ingest_bucket="my-ingest",
        vault_git_url="",
        samsung_skip_seen_check=True,
    )
    processor = SamsungProcessor(
        settings=settings,
        transcriber=transcriber,
        storage_client=storage_client,
    )
    processor._blob_size_bytes = MagicMock(return_value=100_000)
    processor._load_pending = MagicMock(return_value=None)

    result = processor.process_gcs_uri(
        "gs://my-ingest/sources/samsung/raw/2026-09-09_Bad.m4a",
    )

    assert result.errors
    bucket.copy_blob.assert_called_once()
    error_blob.upload_from_string.assert_called_once()
    source_blob.delete.assert_called_once()
