"""Parse GCS notifications delivered as CloudEvents or raw JSON."""

from __future__ import annotations

import base64
import json
from pathlib import PurePath
from typing import Any

from .upload import ALLOWED_EXTENSIONS


def parse_gcs_object_event(body: dict[str, Any]) -> tuple[str, str] | None:
    """Extract bucket and object name from an Eventarc or manual test payload."""
    data = body.get("data", body)
    if isinstance(data, str):
        data = json.loads(base64.b64decode(data))
    if not isinstance(data, dict):
        return None

    bucket = data.get("bucket")
    name = data.get("name")
    if not bucket or not name:
        return None
    return str(bucket), str(name)


def should_process_samsung_audio(
    bucket: str,
    blob_name: str,
    *,
    ingest_bucket: str,
    source_prefix: str,
) -> tuple[bool, str]:
    """Return whether this GCS object should trigger Samsung processing."""
    if bucket != ingest_bucket:
        return False, f"bucket mismatch: {bucket}"

    prefix = source_prefix.strip("/")
    raw_prefix = f"{prefix}/raw/"
    if not blob_name.startswith(raw_prefix):
        return False, f"outside samsung raw prefix: {blob_name}"

    if blob_name.endswith("/"):
        return False, "folder placeholder object"

    if PurePath(blob_name).suffix.lower() not in ALLOWED_EXTENSIONS:
        return False, f"unsupported extension: {blob_name}"

    return True, "ok"
