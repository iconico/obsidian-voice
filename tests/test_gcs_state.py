"""Tests for GCS seen-state helpers."""

import json
from unittest.mock import MagicMock, patch

from src.storage.gcs_state import GcsClaimLock, GcsSeenState


def test_gcs_seen_state_loads_list_format():
    blob = MagicMock()
    blob.exists.return_value = True
    blob.download_as_text.return_value = json.dumps(["id-1", "id-2"])

    bucket = MagicMock()
    bucket.blob.return_value = blob
    client = MagicMock()
    client.bucket.return_value = bucket

    state = GcsSeenState("bucket", "state/seen.json", source_label="test", storage_client=client)
    assert state.load() == {"id-1", "id-2"}


def test_gcs_seen_state_loads_dict_format():
    blob = MagicMock()
    blob.exists.return_value = True
    blob.download_as_text.return_value = json.dumps({"seen_ids": ["a", "b"]})

    bucket = MagicMock()
    bucket.blob.return_value = blob
    client = MagicMock()
    client.bucket.return_value = bucket

    state = GcsSeenState(
        "bucket",
        "state/seen.json",
        source_label="plaud",
        save_key="seen_ids",
        load_keys=("seen_ids", "file_ids"),
        storage_client=client,
    )
    assert state.load() == {"a", "b"}


def test_gcs_seen_state_save():
    blob = MagicMock()
    bucket = MagicMock()
    bucket.blob.return_value = blob
    client = MagicMock()
    client.bucket.return_value = bucket

    state = GcsSeenState(
        "bucket",
        "state/seen.json",
        source_label="samsung",
        save_key="seen_blobs",
        storage_client=client,
    )
    state.save({"x", "y"}, timestamp_field="last_processed")

    payload = json.loads(blob.upload_from_string.call_args[0][0])
    assert payload["source"] == "samsung"
    assert payload["seen_blobs"] == ["x", "y"]
    assert "last_processed" in payload


def test_gcs_claim_lock_acquire_with_wait():
    lock = GcsClaimLock("bucket", "state/claims", storage_client=MagicMock())
    with (
        patch.object(lock, "try_claim", side_effect=[False, False, True]) as try_claim,
        patch("src.storage.gcs_state.time.sleep") as sleep,
    ):
        assert lock.acquire_with_wait("blob-a", timeout_seconds=10, poll_seconds=1) is True

    assert try_claim.call_count == 3
    assert sleep.call_count == 2
