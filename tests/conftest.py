"""Pytest defaults so CI and fresh clones do not need a private .env."""

from __future__ import annotations

import os
from unittest.mock import MagicMock

import pytest

os.environ.setdefault("GCP_PROJECT", "your-project-id")
os.environ.setdefault("INGEST_BUCKET", "my-ingest")


@pytest.fixture(autouse=True)
def _no_real_gcs(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Keep unit tests off live GCS when a constructor still calls storage.Client()."""
    client = MagicMock()
    monkeypatch.setattr("google.cloud.storage.Client", lambda *_a, **_k: client)
    return client
