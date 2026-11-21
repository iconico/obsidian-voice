"""Tests for GCS event parsing and filtering."""

from src.ingest.events import parse_gcs_object_event, should_process_samsung_audio


def test_parse_cloudevent_payload():
    body = {
        "specversion": "1.0",
        "type": "google.cloud.storage.object.v1.finalized",
        "data": {
            "bucket": "my-ingest",
            "name": "sources/samsung/raw/2026-08-04_Voice_143919.m4a",
        },
    }

    assert parse_gcs_object_event(body) == (
        "my-ingest",
        "sources/samsung/raw/2026-08-04_Voice_143919.m4a",
    )


def test_parse_manual_payload():
    body = {
        "bucket": "my-ingest",
        "name": "sources/samsung/raw/test.m4a",
    }

    assert parse_gcs_object_event(body) == ("my-ingest", "sources/samsung/raw/test.m4a")


def test_should_process_samsung_audio_accepts_raw_m4a():
    ok, reason = should_process_samsung_audio(
        "my-ingest",
        "sources/samsung/raw/file.m4a",
        ingest_bucket="my-ingest",
        source_prefix="sources/samsung",
    )
    assert ok is True
    assert reason == "ok"


def test_should_process_samsung_audio_accepts_raw_mp3():
    ok, reason = should_process_samsung_audio(
        "my-ingest",
        "sources/samsung/raw/2026-08-04_Acme Corp.mp3",
        ingest_bucket="my-ingest",
        source_prefix="sources/samsung",
    )
    assert ok is True
    assert reason == "ok"


def test_should_process_samsung_audio_rejects_state_and_plaud():
    ok, _ = should_process_samsung_audio(
        "my-ingest",
        "sources/samsung/state/seen_files.json",
        ingest_bucket="my-ingest",
        source_prefix="sources/samsung",
    )
    assert ok is False

    ok, _ = should_process_samsung_audio(
        "my-ingest",
        "sources/plaud/raw/file.m4a",
        ingest_bucket="my-ingest",
        source_prefix="sources/samsung",
    )
    assert ok is False
