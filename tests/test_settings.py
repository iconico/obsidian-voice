"""Settings fail-fast for Cloud Run."""

import pytest

from src.config import Settings


def test_settings_requires_gcp_project_and_bucket():
    settings = Settings(gcp_project="my-project", ingest_bucket="my-ingest")
    assert settings.missing_required(cloud_run=False) == []


def test_placeholder_project_is_missing():
    settings = Settings(gcp_project="your-project-id", ingest_bucket="my-ingest")
    assert "GCP_PROJECT" in settings.missing_required(cloud_run=False)


def test_cloud_run_requires_vault_git_url():
    settings = Settings(gcp_project="my-project", ingest_bucket="my-ingest", vault_git_url="")
    assert "VAULT_GIT_URL" in settings.missing_required(cloud_run=True)


def test_require_runtime_raises(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "my-ingest")
    settings = Settings(gcp_project="your-project-id", ingest_bucket="my-ingest")
    with pytest.raises(ValueError, match="GCP_PROJECT"):
        settings.require_runtime()


def test_skip_seen_defaults_off():
    settings = Settings(gcp_project="my-project", ingest_bucket="my-ingest")
    assert settings.samsung_skip_seen_check is False


def test_empty_project_and_bucket_are_missing():
    settings = Settings(gcp_project="  ", ingest_bucket="")
    missing = settings.missing_required(cloud_run=False)
    assert "GCP_PROJECT" in missing
    assert "INGEST_BUCKET" in missing
