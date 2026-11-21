"""Parse multipart and raw-body upload requests from phone automation apps."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import PurePath

from fastapi import HTTPException, Request

from ..config import get_settings


def default_upload_filename() -> str:
    """Fallback name when the client omits a filename."""
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d_%H%M%S")
    return f"{timestamp}_recording.m4a"


def resolve_filename(name: str | None) -> str:
    """Return basename, or a timestamped default when missing."""
    if name and name.strip():
        return PurePath(name.strip()).name
    return default_upload_filename()


async def parse_upload_request(request: Request) -> tuple[bytes, str, str | None, str]:
    """Return file bytes, filename, content type, and source adapter name."""
    settings = get_settings()
    content_type_header = request.headers.get("content-type", "")
    source = request.query_params.get("source") or settings.upload_default_source

    if "multipart/form-data" in content_type_header:
        form = await request.form()
        source_field = form.get("source")
        if isinstance(source_field, str) and source_field.strip():
            source = source_field.strip()

        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(status_code=400, detail="Missing file field")

        filename = resolve_filename(getattr(upload, "filename", None))
        content = await upload.read()
        return content, filename, getattr(upload, "content_type", None), source

    # Some clients POST the file bytes as the entire body.
    content = await request.body()
    filename = resolve_filename(
        request.query_params.get("filename")
        or request.headers.get("x-filename")
        or request.headers.get("x-filename-base")
    )
    mime = content_type_header.split(";", 1)[0].strip() or "application/octet-stream"
    return content, filename, mime, source


def parse_upload_url_query(request: Request) -> tuple[str, str, str | None]:
    """Return filename, source adapter, and optional PUT content type for signed uploads."""
    settings = get_settings()
    source = request.query_params.get("source") or settings.upload_default_source
    filename = resolve_filename(
        request.query_params.get("filename")
        or request.headers.get("x-filename")
        or request.headers.get("x-filename-base")
    )
    content_type = request.query_params.get("content_type")
    return filename, source, content_type
