"""HTTP response models for the ingest API."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Liveness payload. Cloud Run probes this path."""

    status: Literal["ok"] = Field(description="Process is up", examples=["ok"])
    commit: str = Field(default="", description="Image COMMIT_SHA, if baked in")
    runtime: Literal["cloud", "local"] = Field(
        description="cloud when K_SERVICE is set",
        examples=["local"],
    )


class UploadResponse(BaseModel):
    """Successful phone upload response."""

    status: Literal["ok"] = Field(default="ok", examples=["ok"])
    source: str = Field(description="Adapter that received the file", examples=["samsung"])
    gcs_path: str = Field(
        description="gs:// URI of the landed object",
        examples=["gs://my-ingest/sources/samsung/raw/2026-09-09_clip.m4a"],
    )


class UploadUrlResponse(BaseModel):
    """Signed GCS PUT URL for direct phone uploads (bypasses Cloud Run 32 MB limit)."""

    status: Literal["ok"] = Field(default="ok", examples=["ok"])
    source: str = Field(examples=["samsung"])
    gcs_path: str = Field(examples=["gs://my-ingest/sources/samsung/raw/clip.m4a"])
    upload_url: str = Field(description="Time-limited signed PUT URL")
    method: Literal["PUT"] = Field(default="PUT")
    content_type: str = Field(examples=["audio/mp4"])
    expires_in_seconds: int = Field(examples=[1800])


class ProcessResponse(BaseModel):
    """Eventarc /process outcome."""

    status: Literal["ok", "skipped"] = Field(examples=["ok"])
    gcs_uri: str | None = Field(default=None, examples=["gs://my-ingest/sources/samsung/raw/clip.m4a"])
    note_path: str | None = Field(default=None, description="Vault path when a note was written")
    reason: str | None = Field(default=None, description="Why the blob was skipped")
    bucket: str | None = None
    name: str | None = None
