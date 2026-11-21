"""Plaud Cloud API poller — fetch new recordings and archive to GCS."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import requests
from google.cloud import storage  # type: ignore[attr-defined]

from ...config import Settings, get_settings
from ...storage.gcs_state import GcsSeenState

logger = logging.getLogger(__name__)

STATE_FILENAME = "seen_recordings.json"
LIST_ENDPOINT = "/file/simple/web"
TEMP_URL_ENDPOINT = "/file/temp-url"


@dataclass
class RecordingArchive:
    """Metadata for a recording archived to GCS."""

    file_id: str
    file_name: str
    gcs_path: str


@dataclass
class PollResult:
    """Outcome of a single poll cycle."""

    checked: int = 0
    already_seen: int = 0
    archived: list[RecordingArchive] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def new_count(self) -> int:
        return len(self.archived)

    def to_dict(self) -> dict[str, Any]:
        return {
            "checked": self.checked,
            "already_seen": self.already_seen,
            "new_count": self.new_count,
            "archived": [
                {
                    "file_id": r.file_id,
                    "file_name": r.file_name,
                    "gcs_path": r.gcs_path,
                }
                for r in self.archived
            ],
            "errors": self.errors,
        }


class PlaudPoller:
    """Poll Plaud Cloud API and archive new recordings to GCS."""

    def __init__(
        self,
        *,
        bearer_token: str | None = None,
        api_base: str | None = None,
        ingest_bucket: str | None = None,
        source_prefix: str | None = None,
        timeout: int = 60,
        settings: Settings | None = None,
        storage_client: storage.Client | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.api_base = (api_base or cfg.plaud_api_base).rstrip("/")
        self.ingest_bucket_name = ingest_bucket or cfg.ingest_bucket
        prefix = source_prefix or cfg.plaud_ingest_prefix
        self.source_prefix = prefix.strip("/")
        self.raw_prefix = f"{self.source_prefix}/raw"
        state_blob = f"{self.source_prefix}/state/{STATE_FILENAME}"
        self._seen_state = GcsSeenState(
            self.ingest_bucket_name,
            state_blob,
            source_label="plaud",
            save_key="seen_ids",
            load_keys=("seen_ids", "file_ids"),
            storage_client=storage_client,
        )
        self.timeout = timeout
        self._bearer_token = self._normalize_token(
            bearer_token if bearer_token is not None else cfg.plaud_bearer_token
        )
        if not self._bearer_token:
            msg = "PLAUD_BEARER_TOKEN is not set"
            raise ValueError(msg)

        self._storage = storage_client or storage.Client()
        self._session = requests.Session()
        self._session.headers.update({
            "Authorization": f"Bearer {self._bearer_token}",
            "Accept": "application/json",
        })

    @staticmethod
    def _normalize_token(token: str) -> str:
        token = token.strip()
        if token.lower().startswith("bearer "):
            return token[7:].strip()
        return token

    def poll(self) -> PollResult:
        """Check Plaud for new recordings and archive any not yet seen."""
        result = PollResult()
        seen_ids = self._load_seen_ids()

        try:
            recordings = self._list_recordings()
        except Exception as exc:
            logger.exception("Failed to list Plaud recordings")
            result.errors.append(f"list_recordings: {exc}")
            return result

        result.checked = len(recordings)
        logger.info("Plaud returned %d recordings", result.checked)

        for recording in recordings:
            file_id = recording.get("file_id") or recording.get("id")
            if not file_id:
                result.errors.append("Skipped recording with no file_id")
                continue

            if file_id in seen_ids:
                result.already_seen += 1
                continue

            file_name = (
                recording.get("file_name")
                or recording.get("filename")
                or recording.get("name")
                or file_id
            )
            try:
                gcs_path = self._archive_recording(file_id, file_name)
                seen_ids.add(file_id)
                result.archived.append(
                    RecordingArchive(file_id=file_id, file_name=file_name, gcs_path=gcs_path)
                )
                logger.info("Archived %s → %s", file_name, gcs_path)
            except Exception as exc:
                logger.exception("Failed to archive recording %s", file_id)
                result.errors.append(f"{file_id}: {exc}")

        if result.new_count:
            self._save_seen_ids(seen_ids)

        return result

    def _list_recordings(self) -> list[dict[str, Any]]:
        url = f"{self.api_base}{LIST_ENDPOINT}"
        response = self._session.get(url, timeout=self.timeout)
        response.raise_for_status()
        payload = response.json()

        if isinstance(payload, list):
            return payload

        if isinstance(payload, dict):
            for key in ("data_file_list", "file_list"):
                items = payload.get(key)
                if isinstance(items, list):
                    return items

        data = payload.get("data", payload)
        if isinstance(data, dict):
            items = data.get("list") or data.get("files") or data.get("items")
            if isinstance(items, list):
                return items
        if isinstance(data, list):
            return data

        msg = f"Unexpected Plaud list response shape: {list(payload.keys()) if isinstance(payload, dict) else type(payload)}"
        raise ValueError(msg)

    def _get_download_url(self, file_id: str) -> str:
        url = f"{self.api_base}{TEMP_URL_ENDPOINT}/{file_id}"
        response = self._session.get(url, timeout=self.timeout)
        response.raise_for_status()
        payload = response.json()

        for key in ("temp_url", "url", "audio_url"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value

        data = payload.get("data", payload)
        if isinstance(data, dict):
            for key in ("temp_url", "url", "audio_url"):
                value = data.get(key)
                if isinstance(value, str) and value:
                    return value

        msg = f"No download URL in response for file_id={file_id}"
        raise ValueError(msg)

    def _archive_recording(self, file_id: str, file_name: str) -> str:
        download_url = self._get_download_url(file_id)
        audio_response = requests.get(download_url, timeout=self.timeout)
        audio_response.raise_for_status()

        blob_name = f"{self.raw_prefix}/{self._build_blob_name(file_id, file_name)}"
        bucket = self._storage.bucket(self.ingest_bucket_name)
        blob = bucket.blob(blob_name)
        content_type = audio_response.headers.get("Content-Type", "audio/ogg")
        blob.upload_from_string(audio_response.content, content_type=content_type)

        return f"gs://{self.ingest_bucket_name}/{blob_name}"

    @staticmethod
    def _build_blob_name(file_id: str, file_name: str) -> str:
        date_prefix = datetime.now(tz=UTC).strftime("%Y-%m-%d")
        safe_name = re.sub(r"[^\w\- ]+", "_", file_name).strip().replace(" ", "_")
        safe_name = safe_name[:80] or "recording"
        return f"{date_prefix}_{safe_name}_{file_id}.ogg"

    def _load_seen_ids(self) -> set[str]:
        return self._seen_state.load()

    def _save_seen_ids(self, seen_ids: set[str]) -> None:
        self._seen_state.save(seen_ids, timestamp_field="last_poll")
