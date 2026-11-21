"""Tests for phone upload auth and GCS landing."""

from datetime import timedelta
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from src.config import get_settings
from src.ingest.request import default_upload_filename, resolve_filename
from src.ingest.upload import (
    IngestUploadService,
    audio_mime_for_name,
    build_blob_name,
    build_signed_url_kwargs,
    normalize_source,
    sanitize_filename,
)
from src.main import app

client = TestClient(app)


def test_audio_mime_for_name():
    assert audio_mime_for_name("clip.m4a") == "audio/mp4"
    assert audio_mime_for_name("gs://bucket/raw/clip.mp3") == "audio/mpeg"
    assert audio_mime_for_name("notes.ogg") == "audio/ogg"


def test_resolve_filename_uses_timestamp_when_missing():
    assert resolve_filename("Voice 143919.m4a") == "Voice 143919.m4a"
    assert resolve_filename("/storage/emulated/0/Recordings/Voice.m4a") == "Voice.m4a"
    fallback = resolve_filename(None)
    assert fallback.endswith("_recording.m4a")
    assert default_upload_filename() == fallback


def test_normalize_source():
    assert normalize_source("Samsung") == "samsung"
    assert normalize_source("plaud") == "plaud"
    with pytest.raises(ValueError, match="Invalid source"):
        normalize_source("../etc")


def test_source_prefix_for_uses_env(monkeypatch):
    monkeypatch.setenv("PLAUD_INGEST_PREFIX", "sources/plaud-custom")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.source_prefix_for("plaud") == "sources/plaud-custom"
    get_settings.cache_clear()


def test_source_prefix_for_default():
    settings = get_settings()
    assert settings.source_prefix_for("recorder-x") == "sources/recorder-x"


def test_sanitize_filename():
    assert sanitize_filename("Voice 143919.m4a") == "Voice_143919.m4a"
    assert sanitize_filename("/storage/Recordings/Voice 143919.m4a") == "Voice_143919.m4a"


def test_build_blob_name():
    name = build_blob_name("Voice 143919.m4a", source_prefix="sources/samsung")
    assert name.startswith("sources/samsung/raw/")
    assert name.endswith("Voice_143919.m4a")


def test_upload_service_writes_to_gcs():
    storage_client = MagicMock()
    bucket = MagicMock()
    blob = MagicMock()
    storage_client.bucket.return_value = bucket
    bucket.blob.return_value = blob

    service = IngestUploadService(
        source="samsung",
        ingest_bucket="my-ingest",
        storage_client=storage_client,
    )
    gcs_uri = service.upload(b"audio-bytes", filename="test.m4a", content_type="audio/mp4")

    assert gcs_uri.startswith("gs://my-ingest/sources/samsung/raw/")
    blob.upload_from_string.assert_called_once_with(b"audio-bytes", content_type="audio/mp4")


def test_upload_service_resolves_custom_source_prefix(monkeypatch):
    monkeypatch.setenv("RECORDER_X_INGEST_PREFIX", "sources/recorder-x")
    get_settings.cache_clear()
    service = IngestUploadService(source="recorder-x", storage_client=MagicMock())
    assert service.target.source_prefix == "sources/recorder-x"
    get_settings.cache_clear()


def test_upload_service_rejects_non_audio():
    service = IngestUploadService(source="samsung", storage_client=MagicMock())
    with pytest.raises(ValueError, match="Unsupported extension"):
        service.upload(b"x", filename="notes.txt", content_type="text/plain")


def test_upload_service_rejects_bad_mime():
    service = IngestUploadService(source="samsung", storage_client=MagicMock())
    with pytest.raises(ValueError, match="Unsupported content type"):
        service.upload(b"x", filename="test.m4a", content_type="text/plain")


@pytest.fixture
def upload_key(monkeypatch):
    monkeypatch.setenv("UPLOAD_API_KEY", "test-upload-key")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.usefixtures("upload_key")
def test_upload_requires_api_key():
    response = client.post("/upload", files={"file": ("test.m4a", b"audio", "audio/mp4")})
    assert response.status_code == 401


@pytest.mark.usefixtures("upload_key")
def test_upload_rejects_invalid_api_key():
    response = client.post(
        "/upload",
        files={"file": ("test.m4a", b"audio", "audio/mp4")},
        headers={"Authorization": "Bearer wrong-key"},
    )
    assert response.status_code == 401


@patch("src.main.IngestUploadService")
@pytest.mark.usefixtures("upload_key")
def test_upload_success(mock_service_cls):
    target = MagicMock()
    target.source = "samsung"
    service = MagicMock()
    service.target = target
    service.upload.return_value = "gs://my-ingest/sources/samsung/raw/2026-08-06_test.m4a"
    mock_service_cls.return_value = service

    response = client.post(
        "/upload",
        data={"source": "samsung"},
        files={"file": ("test.m4a", b"audio-bytes", "audio/mp4")},
        headers={"Authorization": "Bearer test-upload-key"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["source"] == "samsung"
    assert body["gcs_path"].startswith("gs://my-ingest/")
    mock_service_cls.assert_called_once_with(source="samsung")
    service.upload.assert_called_once()


@patch("src.main.IngestUploadService")
@pytest.mark.usefixtures("upload_key")
def test_upload_success_raw_body(mock_service_cls):
    target = MagicMock()
    target.source = "samsung"
    service = MagicMock()
    service.target = target
    service.upload.return_value = "gs://my-ingest/sources/samsung/raw/2026-08-06_test.m4a"
    mock_service_cls.return_value = service

    response = client.post(
        "/upload?filename=Voice_001.m4a&source=samsung",
        content=b"audio-bytes",
        headers={
            "Authorization": "Bearer test-upload-key",
            "Content-Type": "video/mp4",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    mock_service_cls.assert_called_once_with(source="samsung")
    service.upload.assert_called_once_with(
        b"audio-bytes",
        filename="Voice_001.m4a",
        content_type="video/mp4",
    )


def test_resolve_put_content_type_defaults_to_video_mp4_for_m4a():
    from src.ingest.upload import resolve_put_content_type

    assert resolve_put_content_type("Voice.m4a") == "video/mp4"
    assert resolve_put_content_type("Voice.m4a", "audio/mp4") == "audio/mp4"


def test_build_signed_url_kwargs_uses_access_token_on_cloud_run_adc():
    creds = MagicMock()
    creds.signer = None
    creds.service_account_email = "my-ingest@your-project-id.iam.gserviceaccount.com"
    creds.token = "access-token"

    with patch("src.ingest.upload.google.auth.default", return_value=(creds, "your-project-id")):
        kwargs = build_signed_url_kwargs(
            expires=timedelta(minutes=30),
            method="PUT",
            content_type="video/mp4",
        )

    creds.refresh.assert_called_once()
    assert kwargs["service_account_email"] == "my-ingest@your-project-id.iam.gserviceaccount.com"
    assert kwargs["access_token"] == "access-token"
    assert kwargs["method"] == "PUT"


def test_build_signed_url_kwargs_resolves_default_email_from_metadata():
    creds = MagicMock()
    creds.signer = None
    creds.service_account_email = "default"
    creds.token = "access-token"

    with (
        patch("src.ingest.upload.google.auth.default", return_value=(creds, "your-project-id")),
        patch("src.ingest.upload.urllib.request.urlopen") as mock_urlopen,
    ):
        mock_urlopen.return_value.__enter__.return_value.read.return_value = (
            b"my-ingest@your-project-id.iam.gserviceaccount.com"
        )
        kwargs = build_signed_url_kwargs(
            expires=timedelta(minutes=30),
            method="PUT",
            content_type="video/mp4",
        )

    assert kwargs["service_account_email"] == "my-ingest@your-project-id.iam.gserviceaccount.com"
    assert kwargs["access_token"] == "access-token"


def test_build_signed_url_kwargs_skips_token_when_private_key_present():
    creds = MagicMock()
    creds.signer = MagicMock()

    with patch("src.ingest.upload.google.auth.default", return_value=(creds, "your-project-id")):
        kwargs = build_signed_url_kwargs(
            expires=timedelta(minutes=30),
            method="PUT",
            content_type="video/mp4",
        )

    assert "access_token" not in kwargs
    assert kwargs["content_type"] == "video/mp4"


@patch("src.ingest.upload.google.auth.default")
def test_create_signed_upload_url(mock_default):
    creds = MagicMock()
    creds.signer = MagicMock()
    mock_default.return_value = (creds, "your-project-id")

    storage_client = MagicMock()
    bucket = MagicMock()
    blob = MagicMock()
    blob.generate_signed_url.return_value = "https://storage.googleapis.com/signed"
    storage_client.bucket.return_value = bucket
    bucket.blob.return_value = blob

    service = IngestUploadService(
        source="samsung",
        ingest_bucket="my-ingest",
        storage_client=storage_client,
    )
    signed = service.create_signed_upload_url(filename="Voice.m4a")

    assert signed.upload_url == "https://storage.googleapis.com/signed"
    assert signed.gcs_uri.startswith("gs://my-ingest/sources/samsung/raw/")
    assert signed.content_type == "video/mp4"
    assert signed.method == "PUT"
    blob.generate_signed_url.assert_called_once()
    call_kwargs = blob.generate_signed_url.call_args.kwargs
    assert call_kwargs["method"] == "PUT"
    assert call_kwargs["content_type"] == "video/mp4"


@patch("src.main.IngestUploadService")
@pytest.mark.usefixtures("upload_key")
def test_upload_url_success(mock_service_cls):
    target = MagicMock()
    target.source = "samsung"
    service = MagicMock()
    service.target = target
    service.create_signed_upload_url.return_value = MagicMock(
        upload_url="https://storage.googleapis.com/signed",
        gcs_uri="gs://my-ingest/sources/samsung/raw/test.m4a",
        content_type="video/mp4",
        method="PUT",
        expires_in_seconds=1800,
    )
    mock_service_cls.return_value = service

    response = client.post(
        "/upload-url?filename=Voice.m4a&source=samsung",
        headers={"Authorization": "Bearer test-upload-key"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["upload_url"].startswith("https://")
    assert body["content_type"] == "video/mp4"
    assert body["method"] == "PUT"
    assert body["expires_in_seconds"] == 1800


@pytest.mark.usefixtures("upload_key")
def test_upload_url_requires_api_key():
    response = client.post("/upload-url?filename=Voice.m4a")
    assert response.status_code == 401
