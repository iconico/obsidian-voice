"""HTTP entrypoint for Cloud Run and Cloud Scheduler."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import Any

import anyio
from fastapi import FastAPI, HTTPException, Request

from .adapters.plaud.poller import PlaudPoller
from .adapters.samsung.processor import SamsungProcessor
from .config import get_settings
from .config.logging_config import setup_logging
from .config.tracing import setup_tracing
from .ingest.auth import verify_upload_api_key
from .ingest.events import parse_gcs_object_event, should_process_samsung_audio
from .ingest.request import parse_upload_request, parse_upload_url_query
from .ingest.response import HealthResponse, ProcessResponse, UploadResponse, UploadUrlResponse
from .ingest.upload import IngestUploadService

setup_logging()
logger = logging.getLogger(__name__)

_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    400: {"description": "Bad request (missing fields, empty body, invalid source)"},
    401: {"description": "Missing or invalid upload API key"},
    500: {"description": "Processing or upstream failure"},
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Fail fast on Cloud Run when required env is missing."""
    if os.environ.get("K_SERVICE"):
        get_settings().require_runtime()
    yield


app = FastAPI(
    title="Obsidian Ingest Pipeline",
    description=(
        "GCS landing zone to Gemini native audio to Obsidian vault notes. "
        "Samsung Eventarc hits `/process`. Phones upload via FolderSync. Desktop may use `/upload-url`."
    ),
    version="1.0.0",
    lifespan=lifespan,
)
setup_tracing(app)


@app.get(
    "/health",
    response_model=HealthResponse,
    summary="Liveness",
    description="Cloud Run startup and liveness probe. Always 200 if the process is up.",
)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        commit=os.environ.get("COMMIT_SHA", ""),
        runtime="cloud" if os.environ.get("K_SERVICE") else "local",
    )


@app.post("/poll", responses=_ERROR_RESPONSES)
def poll() -> dict[str, Any]:
    """Trigger a Plaud poll cycle. Called by Cloud Scheduler."""
    logger.info("Poll endpoint hit")
    try:
        poller = PlaudPoller()
    except ValueError as exc:
        logger.exception("Poller configuration error")
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    result = poller.poll()
    logger.info(
        "Poll complete: checked=%d new=%d errors=%d",
        result.checked,
        result.new_count,
        len(result.errors),
    )

    status = "ok" if not result.errors else "partial"
    return {"status": status, **result.to_dict()}


@app.post(
    "/upload",
    response_model=UploadResponse,
    status_code=200,
    responses=_ERROR_RESPONSES,
    summary="Upload audio (small files)",
)
async def upload_audio(request: Request) -> UploadResponse:
    """Accept multipart or raw-body audio uploads and land in sources/{source}/raw/."""
    verify_upload_api_key(request)

    content, filename, content_type, source = await parse_upload_request(request)
    if not content:
        raise HTTPException(status_code=400, detail="Empty upload")

    try:
        uploader = IngestUploadService(source=source)
        gcs_uri = uploader.upload(
            content,
            filename=filename,
            content_type=content_type,
        )
    except ValueError as exc:
        logger.warning("Upload rejected for %s (%s): %s", filename, source, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Upload failed for %s (%s)", filename, source)
        raise HTTPException(status_code=500, detail="Upload to GCS failed") from exc

    return UploadResponse(
        source=uploader.target.source,
        gcs_path=gcs_uri,
    )


@app.post(
    "/upload-url",
    response_model=UploadUrlResponse,
    responses=_ERROR_RESPONSES,
    summary="Signed GCS PUT URL",
)
async def create_upload_url(request: Request) -> UploadUrlResponse:
    """Return a signed GCS PUT URL for direct phone uploads (no Cloud Run body size limit)."""
    verify_upload_api_key(request)

    filename, source, content_type = parse_upload_url_query(request)
    try:
        uploader = IngestUploadService(source=source)
        signed = uploader.create_signed_upload_url(
            filename=filename,
            content_type=content_type,
        )
    except ValueError as exc:
        logger.warning("Signed upload URL rejected for %s (%s): %s", filename, source, exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Signed upload URL failed for %s (%s)", filename, source)
        raise HTTPException(status_code=500, detail="Signed upload URL generation failed") from exc

    return UploadUrlResponse(
        source=uploader.target.source,
        gcs_path=signed.gcs_uri,
        upload_url=signed.upload_url,
        method="PUT",
        content_type=signed.content_type,
        expires_in_seconds=signed.expires_in_seconds,
    )


@app.post(
    "/process",
    response_model=ProcessResponse,
    responses=_ERROR_RESPONSES,
    summary="Process a GCS object.finalized event",
)
async def process_gcs_event(request: Request) -> ProcessResponse:
    """Handle Eventarc GCS object.finalized notifications for Samsung audio."""
    settings = get_settings()
    body = await request.json()
    parsed = parse_gcs_object_event(body)
    if not parsed:
        logger.warning("Unrecognized GCS event payload: %s", body)
        raise HTTPException(status_code=400, detail="Missing bucket/name in event payload")

    bucket, blob_name = parsed
    should_process, reason = should_process_samsung_audio(
        bucket,
        blob_name,
        ingest_bucket=settings.ingest_bucket,
        source_prefix=settings.samsung_ingest_prefix,
    )
    if not should_process:
        logger.info("Skipping GCS object %s/%s: %s", bucket, blob_name, reason)
        return ProcessResponse(status="skipped", reason=reason, bucket=bucket, name=blob_name)

    gcs_uri = f"gs://{bucket}/{blob_name}"
    logger.info("Processing Samsung audio from GCS event: %s", gcs_uri)
    processor = SamsungProcessor(settings=settings)
    result = await anyio.to_thread.run_sync(processor.process_gcs_uri, gcs_uri)

    if result.skipped:
        return ProcessResponse(
            status="skipped",
            reason=result.skip_reason or "already_seen",
            gcs_uri=gcs_uri,
        )
    if result.errors:
        logger.error("Processing failed for %s: %s", gcs_uri, result.errors)
        raise HTTPException(
            status_code=500,
            detail={"gcs_uri": gcs_uri, "errors": result.errors},
        )

    note = str(result.note_path) if result.note_path else None
    logger.info("Processing complete for %s → %s", gcs_uri, note)
    return ProcessResponse(status="ok", gcs_uri=gcs_uri, note_path=note)


if __name__ == "__main__":
    import uvicorn

    settings = get_settings()
    uvicorn.run("src.main:app", host="0.0.0.0", port=settings.port)
