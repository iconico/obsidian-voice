"""Upload raw audio from phone apps to the GCS ingest landing zone."""

from __future__ import annotations

import logging
import re
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import PurePath

import google.auth
import google.auth.transport.requests
from google.cloud import storage  # type: ignore[attr-defined]

from ..config import Settings, get_settings

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 500 * 1024 * 1024  # ~2 hr chunk at 256 kbps with headroom

ALLOWED_EXTENSIONS = {".m4a", ".mp3", ".ogg", ".wav", ".webm"}

EXTENSION_CONTENT_TYPES: dict[str, set[str]] = {
    ".m4a": {"audio/mp4", "audio/x-m4a", "audio/m4a", "video/mp4", "application/octet-stream"},
    ".mp3": {"audio/mpeg", "audio/mp3", "application/octet-stream"},
    ".ogg": {"audio/ogg", "application/ogg", "application/octet-stream"},
    ".wav": {"audio/wav", "audio/x-wav", "application/octet-stream"},
    ".webm": {"audio/webm", "video/webm", "application/octet-stream"},
}

GCS_CONTENT_TYPE: dict[str, str] = {
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".wav": "audio/wav",
    ".webm": "audio/webm",
}


def audio_mime_for_name(name: str) -> str:
    """Return the Gemini/GCS audio mime type for a file or blob name."""
    ext = PurePath(name).suffix.lower()
    return GCS_CONTENT_TYPE.get(ext, "application/octet-stream")


PHONE_PUT_CONTENT_TYPE = "video/mp4"

GCP_METADATA_SA_EMAIL_URL = (
    "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/email"
)


def _fetch_metadata_service_account_email() -> str:
    """Read the runtime service account email from the GCE metadata server."""
    request = urllib.request.Request(
        GCP_METADATA_SA_EMAIL_URL,
        headers={"Metadata-Flavor": "Google"},
    )
    with urllib.request.urlopen(request, timeout=2) as response:
        return response.read().decode().strip()


@dataclass(frozen=True)
class SignedUpload:
    """Signed direct-to-GCS upload instructions for phone clients."""

    upload_url: str
    gcs_uri: str
    content_type: str
    expires_in_seconds: int
    method: str = "PUT"


@dataclass(frozen=True)
class UploadTarget:
    """Resolved ingest destination for one upload."""

    source: str
    ingest_bucket: str
    source_prefix: str

    @property
    def raw_prefix(self) -> str:
        return f"{self.source_prefix.strip('/')}/raw/"


def normalize_source(source: str | None, settings: Settings | None = None) -> str:
    """Return a safe adapter name such as `samsung` or `plaud`."""
    cfg = settings or get_settings()
    value = (source or cfg.upload_default_source).strip().lower()
    if not value or not re.fullmatch(r"[a-z0-9_-]+", value):
        raise ValueError("Invalid source name")
    return value


def file_extension(filename: str) -> str:
    ext = PurePath(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        supported = ", ".join(sorted(ALLOWED_EXTENSIONS))
        raise ValueError(f"Unsupported extension {ext or '(none)'}. Allowed: {supported}")
    return ext


def sanitize_filename(name: str) -> str:
    """Return a safe basename preserving a supported audio extension."""
    base = PurePath(name).name.strip()
    if not base:
        raise ValueError("Missing filename")
    ext = file_extension(base)
    stem = PurePath(base).stem
    safe_stem = re.sub(r"[^\w.\-]", "_", stem) or "recording"
    return f"{safe_stem}{ext}"


def resolve_put_content_type(filename: str, content_type: str | None = None) -> str:
    """Return the Content-Type clients must send on the signed PUT request."""
    ext = file_extension(filename)
    if content_type:
        mime = content_type.split(";", 1)[0].strip().lower()
        if mime not in EXTENSION_CONTENT_TYPES[ext]:
            raise ValueError(f"Unsupported content type for {ext}: {mime}")
        return mime
    if ext == ".m4a":
        return PHONE_PUT_CONTENT_TYPE
    return GCS_CONTENT_TYPE[ext]


def resolve_signing_service_account_email(credentials: object) -> str:
    """Return a real SA email; Cloud Run ADC often reports the placeholder `default`."""
    email = getattr(credentials, "service_account_email", None)
    if isinstance(email, str) and email != "default" and "@" in email:
        return email

    resolved = _fetch_metadata_service_account_email()
    if not resolved or "@" not in resolved:
        raise RuntimeError("Could not resolve service account email for signed URL signing")
    return resolved


def build_signed_url_kwargs(
    *,
    expires: timedelta,
    method: str,
    content_type: str,
) -> dict[str, object]:
    """Build kwargs for blob.generate_signed_url on Cloud Run ADC or local SA key."""
    kwargs: dict[str, object] = {
        "version": "v4",
        "expiration": expires,
        "method": method,
        "content_type": content_type,
    }
    credentials, _ = google.auth.default()
    if getattr(credentials, "signer", None) is not None:
        return kwargs

    service_account_email = resolve_signing_service_account_email(credentials)
    if not service_account_email:
        raise RuntimeError(
            "Cannot sign GCS URLs: credentials have no private key or service account email"
        )

    auth_request = google.auth.transport.requests.Request()
    credentials.refresh(auth_request)
    kwargs["service_account_email"] = service_account_email
    kwargs["access_token"] = credentials.token
    return kwargs


def build_blob_name(original_filename: str, *, source_prefix: str) -> str:
    """Build `{source}/raw/{timestamp}_{filename}`."""
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d_%H%M%S")
    safe_name = sanitize_filename(original_filename)
    prefix = source_prefix.strip("/")
    return f"{prefix}/raw/{timestamp}_{safe_name}"


class IngestUploadService:
    """Write authenticated phone uploads to a source adapter raw prefix."""

    def __init__(
        self,
        *,
        source: str | None = None,
        ingest_bucket: str | None = None,
        storage_client: storage.Client | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        adapter = normalize_source(source, cfg)
        self._settings = cfg
        self.target = UploadTarget(
            source=adapter,
            ingest_bucket=ingest_bucket or cfg.ingest_bucket,
            source_prefix=cfg.source_prefix_for(adapter),
        )
        self._storage = storage_client or storage.Client()

    def upload(
        self,
        content: bytes,
        *,
        filename: str,
        content_type: str | None,
    ) -> str:
        """Upload bytes to GCS and return the gs:// URI."""
        if not content:
            raise ValueError("Empty upload")
        if len(content) > MAX_UPLOAD_BYTES:
            raise ValueError(f"File exceeds {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit")

        ext = file_extension(filename)
        mime = (content_type or "application/octet-stream").split(";", 1)[0].strip().lower()
        if mime not in EXTENSION_CONTENT_TYPES[ext]:
            raise ValueError(f"Unsupported content type for {ext}: {mime}")

        blob_name = build_blob_name(filename, source_prefix=self.target.source_prefix)
        bucket = self._storage.bucket(self.target.ingest_bucket)
        blob = bucket.blob(blob_name)
        blob.upload_from_string(content, content_type=GCS_CONTENT_TYPE[ext])

        gcs_uri = f"gs://{self.target.ingest_bucket}/{blob_name}"
        logger.info(
            "Uploaded %s recording to %s (%d bytes)",
            self.target.source,
            gcs_uri,
            len(content),
        )
        return gcs_uri

    def create_signed_upload_url(
        self,
        *,
        filename: str,
        content_type: str | None = None,
        expiration_minutes: int | None = None,
    ) -> SignedUpload:
        """Return a v4 signed PUT URL so phones upload directly to GCS."""
        put_content_type = resolve_put_content_type(filename, content_type)
        blob_name = build_blob_name(filename, source_prefix=self.target.source_prefix)
        expiry_minutes = expiration_minutes or self._settings.upload_signed_url_expiry_minutes
        expires = timedelta(minutes=expiry_minutes)

        bucket = self._storage.bucket(self.target.ingest_bucket)
        blob = bucket.blob(blob_name)
        sign_kwargs = build_signed_url_kwargs(
            expires=expires,
            method="PUT",
            content_type=put_content_type,
        )
        upload_url = blob.generate_signed_url(**sign_kwargs)

        gcs_uri = f"gs://{self.target.ingest_bucket}/{blob_name}"
        logger.info(
            "Issued signed upload URL for %s (%s, expires in %d min)",
            gcs_uri,
            self.target.source,
            expiry_minutes,
        )
        return SignedUpload(
            upload_url=upload_url,
            gcs_uri=gcs_uri,
            content_type=put_content_type,
            expires_in_seconds=int(expires.total_seconds()),
        )
