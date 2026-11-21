"""Shared GCS state helpers."""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

from google.api_core import exceptions as gcp_exceptions
from google.cloud import storage  # type: ignore[attr-defined]

logger = logging.getLogger(__name__)

DEFAULT_LOAD_KEYS = ("seen_blobs", "seen_ids", "file_ids")


class GcsSeenState:
    """Default SeenState: JSON blob in GCS."""

    def __init__(
        self,
        bucket_name: str,
        state_blob_path: str,
        *,
        source_label: str,
        save_key: str = "seen_ids",
        load_keys: tuple[str, ...] = DEFAULT_LOAD_KEYS,
        storage_client: storage.Client | None = None,
    ) -> None:
        self.bucket_name = bucket_name
        self.state_blob_path = state_blob_path
        self.source_label = source_label
        self.save_key = save_key
        self.load_keys = load_keys
        self._storage = storage_client or storage.Client()

    def load(self) -> set[str]:
        """Return seen identifiers from GCS, supporting list or dict JSON."""
        bucket = self._storage.bucket(self.bucket_name)
        blob = bucket.blob(self.state_blob_path)
        if not blob.exists():
            return set()

        raw = json.loads(blob.download_as_text())
        if isinstance(raw, list):
            return set(raw)
        if isinstance(raw, dict):
            for key in self.load_keys:
                values = raw.get(key)
                if isinstance(values, list):
                    return set(values)
        return set()

    def contains(self, item: str) -> bool:
        return item in self.load()

    def save(self, seen: set[str], *, timestamp_field: str = "last_updated") -> None:
        """Persist seen identifiers as sorted JSON."""
        bucket = self._storage.bucket(self.bucket_name)
        blob = bucket.blob(self.state_blob_path)
        payload: dict[str, Any] = {
            "source": self.source_label,
            self.save_key: sorted(seen),
            timestamp_field: datetime.now(tz=UTC).isoformat(),
        }
        blob.upload_from_string(json.dumps(payload, indent=2), content_type="application/json")
        logger.info("Updated %s state: %d items", self.source_label, len(seen))

    def add(self, item: str) -> None:
        """Add one item and persist."""
        seen = self.load()
        seen.add(item)
        self.save(seen)


class GcsClaimLock:
    """Default ClaimLock: atomic GCS generation-match."""

    def __init__(
        self,
        bucket_name: str,
        claims_prefix: str,
        *,
        storage_client: storage.Client | None = None,
    ) -> None:
        self.bucket_name = bucket_name
        self.claims_prefix = claims_prefix.strip("/")
        self._storage = storage_client or storage.Client()

    def _claim_blob_path(self, blob_name: str) -> str:
        safe_name = blob_name.replace("/", "__")
        return f"{self.claims_prefix}/{safe_name}.claim"

    def try_claim(self, blob_name: str) -> bool:
        """Atomically claim a blob before expensive work."""
        bucket = self._storage.bucket(self.bucket_name)
        claim = bucket.blob(self._claim_blob_path(blob_name))
        payload = json.dumps(
            {
                "blob": blob_name,
                "claimed_at": datetime.now(tz=UTC).isoformat(),
            }
        )
        try:
            claim.upload_from_string(payload, content_type="application/json", if_generation_match=0)
        except gcp_exceptions.PreconditionFailed:
            return False
        return True

    def release(self, blob_name: str) -> None:
        bucket = self._storage.bucket(self.bucket_name)
        claim = bucket.blob(self._claim_blob_path(blob_name))
        if claim.exists():
            claim.delete()

    def acquire_with_wait(
        self,
        blob_name: str,
        *,
        timeout_seconds: float = 3600.0,
        poll_seconds: float = 2.0,
    ) -> bool:
        """Block until the claim is acquired or timeout_seconds elapses."""
        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            if self.try_claim(blob_name):
                return True
            time.sleep(poll_seconds)
        return False
