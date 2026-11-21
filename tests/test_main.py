"""Tests for Cloud Run HTTP routes."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from src.adapters.samsung.processor import ProcessResult
from src.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["runtime"] == "local"
    assert "commit" in body


@patch("src.main.SamsungProcessor")
def test_process_skips_non_samsung_blob(mock_processor_cls):
    response = client.post(
        "/process",
        json={
            "bucket": "my-ingest",
            "name": "sources/plaud/raw/file.m4a",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "skipped"
    mock_processor_cls.assert_not_called()


@patch("src.main.SamsungProcessor")
def test_process_runs_processor_for_samsung_m4a(mock_processor_cls):
    processor = MagicMock()
    processor.process_gcs_uri.return_value = ProcessResult(
        gcs_uri="gs://my-ingest/sources/samsung/raw/test.m4a",
        note_path=Path("/tmp/note.md"),
    )
    mock_processor_cls.return_value = processor

    response = client.post(
        "/process",
        json={
            "data": {
                "bucket": "my-ingest",
                "name": "sources/samsung/raw/test.m4a",
            },
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    processor.process_gcs_uri.assert_called_once_with("gs://my-ingest/sources/samsung/raw/test.m4a")
