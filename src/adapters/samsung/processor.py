"""Orchestrate GCS audio → Gemini → Obsidian note with dedup state."""

from __future__ import annotations

import argparse
import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dotenv import load_dotenv

from ...adapters.gcs_store import GcsObjectStore
from ...config import Settings, get_settings
from ...delivery.git_sync import VaultGitSync
from ...delivery.local import LocalVaultDelivery
from ...models import MeetingPayload, NoteMetadata
from ...processing.audio_validation import (
    is_test_fixture_path,
    reject_reason_for_blob_size,
    reject_reason_for_payload,
)
from ...processing.enhance import Enhancer
from ...processing.entity_append import EntityAppender
from ...processing.entity_config import EntityConfig
from ...processing.gemini_errors import CONTENT_REJECTION_KINDS, ContentRejectedError
from ...processing.generator import NoteRenderer
from ...processing.grounding import Grounder, GroundingPack
from ...processing.ingest_context import IngestContext
from ...processing.native_audio import NativeAudioTranscriber
from ...processing.speakers import SpeakerResolver
from ...storage.gcs_state import GcsClaimLock, GcsSeenState

if TYPE_CHECKING:
    from google.cloud import storage  # type: ignore[attr-defined]

    from ...ports import ClaimLock, LanguageModel, ObjectStore, Retriever, SeenState, VaultDelivery

logger = logging.getLogger(__name__)
try:
    from opentelemetry import trace

    _tracer = trace.get_tracer(__name__)
except ImportError:  # pragma: no cover
    _tracer = None

STATE_FILENAME = "seen_files.json"
CLAIMS_DIR = "claims"
PENDING_DIR = "pending"
FAILED_DIR = "failed"


@dataclass
class ProcessResult:
    """Outcome of processing one audio blob."""

    gcs_uri: str
    note_path: Path | None = None
    skipped: bool = False
    skip_reason: str | None = None
    payload: MeetingPayload | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class _IngestPasses:
    """Collaborators for retrieve → rewrite → render → append."""

    grounder: Grounder
    speakers: SpeakerResolver
    enhancer: Enhancer
    appender: EntityAppender
    renderer: NoteRenderer


class SamsungProcessor:
    """Orchestrate one recording through the pass ports. Defaults are GCS + Gemini."""

    def __init__(
        self,
        *,
        ingest_bucket: str | None = None,
        source_prefix: str | None = None,
        vault_path: str | Path | None = None,
        transcriber: NativeAudioTranscriber | None = None,
        settings: Settings | None = None,
        storage_client: storage.Client | None = None,
        store: ObjectStore | None = None,
        seen_state: SeenState | None = None,
        claim_lock: ClaimLock | None = None,
        push_lock: ClaimLock | None = None,
        retriever: Retriever | None = None,
        model: LanguageModel | None = None,
        delivery: VaultDelivery | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self._settings = cfg
        self.ingest_bucket = ingest_bucket or cfg.ingest_bucket
        prefix = source_prefix or cfg.samsung_ingest_prefix
        self.source_prefix = prefix.strip("/")
        state_blob = f"{self.source_prefix}/state/{STATE_FILENAME}"
        self._seen_state = seen_state or GcsSeenState(
            self.ingest_bucket,
            state_blob,
            source_label="samsung",
            save_key="seen_blobs",
            storage_client=storage_client,
        )
        self._claim_lock = claim_lock or GcsClaimLock(
            self.ingest_bucket,
            f"{self.source_prefix}/state/{CLAIMS_DIR}",
            storage_client=storage_client,
        )
        self._git_push_lock = push_lock or GcsClaimLock(
            self.ingest_bucket,
            f"{self.source_prefix}/state/git-push",
            storage_client=storage_client,
        )
        self.vault_path = Path(vault_path or cfg.vault_path)
        self.transcriber = transcriber or NativeAudioTranscriber(settings=cfg)
        self._store = store or GcsObjectStore(self.ingest_bucket, storage_client)
        self._retriever = retriever
        self._model = model
        self._delivery = delivery
        self._ingest_context: IngestContext | None = None
        self._entity_config: EntityConfig | None = None
        self._grounding_pack: GroundingPack | None = None

    def process_gcs_uri(self, gcs_uri: str, *, force: bool = False) -> ProcessResult:
        """Process a single gs:// URI end-to-end."""
        if _tracer is None:
            return self._process_gcs_uri(gcs_uri, force=force)
        with _tracer.start_as_current_span("samsung.process") as span:
            span.set_attribute("gcs.uri", gcs_uri)
            result = self._process_gcs_uri(gcs_uri, force=force)
            if result.skipped:
                span.set_attribute("process.skipped", "true")
                span.set_attribute("process.skip_reason", result.skip_reason or "")
            if result.errors:
                span.set_attribute("process.errors", "; ".join(result.errors))
            return result

    def _process_gcs_uri(self, gcs_uri: str, *, force: bool = False) -> ProcessResult:
        """Process a single gs:// URI end-to-end (no span wrapper)."""
        result = ProcessResult(gcs_uri=gcs_uri)
        blob_name = self._blob_name_from_uri(gcs_uri)
        skip_seen = force or self._settings.samsung_skip_seen_check

        if not skip_seen and self._is_seen(blob_name):
            logger.info("Already processed: %s", blob_name)
            result.skipped = True
            result.skip_reason = "already_seen"
            return result

        claimed = skip_seen or self._try_claim(blob_name)
        if not claimed:
            logger.info("Already claimed or processing elsewhere: %s", blob_name)
            result.skipped = True
            result.skip_reason = "already_claimed"
            return result

        try:
            self._process_claimed_uri(gcs_uri, blob_name, skip_seen=skip_seen, result=result)
        except Exception as exc:
            logger.exception("Failed to process %s", gcs_uri)
            result.errors.append(str(exc))
            self._deliver_failure_note(gcs_uri, exc)
            self._move_to_failed(blob_name, exc)
        finally:
            if not skip_seen:
                self._release_claim(blob_name)

        return result

    def _process_claimed_uri(
        self,
        gcs_uri: str,
        blob_name: str,
        *,
        skip_seen: bool,
        result: ProcessResult,
    ) -> None:
        """Transcribe or retry pending delivery after a claim is held."""
        if not is_test_fixture_path(gcs_uri):
            size_reason = reject_reason_for_blob_size(
                self._blob_size_bytes(blob_name),
                min_bytes=self._settings.samsung_min_audio_bytes,
            )
            if size_reason:
                logger.warning("Rejecting %s: %s", gcs_uri, size_reason)
                result.skipped = True
                result.skip_reason = size_reason
                return

        metadata = self._metadata_from_uri(gcs_uri)
        passes = self._passes()
        pending = self._load_pending(blob_name)
        if pending:
            content, metadata = pending
            logger.info("Retrying vault delivery from pending note: %s", blob_name)
            result.payload = None
        else:
            ingest_ctx = self._load_ingest_context()
            self.transcriber.set_spelling_hints(ingest_ctx.spelling)
            self.transcriber.set_synthesis_rules(ingest_ctx.pass1_synthesis)
            self._grounding_pack = self._prepare_grounding(gcs_uri, metadata, passes.grounder)
            self.transcriber.set_grounding_pack(self._grounding_pack)

            payload = self.transcriber.transcribe_from_gcs(gcs_uri)
            content_reason = reject_reason_for_payload(
                payload,
                spelling_hints=ingest_ctx.spelling,
            )
            if content_reason:
                logger.warning("Rejecting %s after transcription: %s", gcs_uri, content_reason)
                result.payload = payload
                if content_reason in CONTENT_REJECTION_KINDS:
                    rejected = ContentRejectedError(content_reason)
                    result.note_path = self._deliver_failure_note(
                        gcs_uri,
                        rejected,
                        transcript=NoteRenderer.transcript(payload),
                    )
                    self._move_to_failed(blob_name, rejected)
                result.skipped = True
                result.skip_reason = content_reason
                return

            result.payload = payload
            payload = self._refresh_grounding(payload, metadata, passes)
            result.payload = payload
            payload, metadata = self._maybe_resolve_speakers(payload, metadata, passes.speakers)
            result.payload = payload
            payload, metadata = self._maybe_enhance(payload, metadata, passes.enhancer)
            result.payload = payload
            content = passes.renderer.render(payload, metadata)
            self._write_pending(blob_name, content, metadata)

        extra_files = passes.appender.apply(metadata, result.payload, content)
        note_path = self._deliver_note(content, metadata, extra_files=extra_files)
        result.note_path = note_path
        self._clear_pending(blob_name)
        if not skip_seen:
            self._mark_seen(blob_name)
        logger.info("Wrote note: %s", note_path)

    def _blob_size_bytes(self, blob_name: str) -> int | None:
        """Return object size in bytes, or None when missing."""
        return self._store.size(blob_name)

    def _deliver_note(
        self,
        content: str,
        metadata: NoteMetadata,
        *,
        extra_files: dict[str, str] | None = None,
    ) -> Path:
        """Push via the configured VaultDelivery."""
        return self._vault_delivery().push_markdown(
            content,
            metadata,
            extra_files=extra_files or {},
        )

    def _load_ingest_context(self) -> IngestContext:
        """Load pinned vault context; cache for the lifetime of this processor."""
        if self._ingest_context is not None:
            return self._ingest_context
        vault_root = self._vault_root()
        self._ingest_context = IngestContext.load(
            vault_root,
            self._settings.ingest_context_vault_path,
        )
        return self._ingest_context

    def _load_entity_config(self) -> EntityConfig:
        if self._entity_config is not None:
            return self._entity_config
        root = self._delivery.vault_root() if self._delivery is not None else self.vault_path
        if self._delivery is None and self._settings.vault_git_url:
            root = VaultGitSync(settings=self._settings).ensure_clone()
        self._entity_config = EntityConfig.load(
            root,
            self._settings.ingest_entities_vault_path,
        )
        return self._entity_config

    def _passes(self) -> _IngestPasses:
        """Build retrieve / rewrite / render / append objects that share one vault."""
        vault = self._vault_root()
        config = self._load_entity_config()
        grounder = Grounder(vault, self._settings, config, retriever=self._retriever)
        model = self._shared_model()
        return _IngestPasses(
            grounder=grounder,
            speakers=SpeakerResolver(config, vault, model=model),
            enhancer=Enhancer(
                vault,
                settings=self._settings,
                ingest_context=self._load_ingest_context(),
                entity_config=config,
                grounder=grounder,
                model=model,
            ),
            appender=EntityAppender(
                vault,
                config,
                enabled=self._settings.append_enabled,
            ),
            renderer=NoteRenderer(
                vault,
                note_template_path=self._settings.ingest_note_template_path,
            ),
        )

    def _shared_model(self) -> LanguageModel | None:
        """One Gemini client for Pass 1.5 + Pass 2. Tests with enhance off stay offline."""
        if self._model is not None:
            return self._model
        if not self._settings.enhance_enabled:
            return None
        from ...adapters.gemini import GeminiLanguageModel

        self._model = GeminiLanguageModel(self._settings)
        return self._model

    def _refresh_grounding(
        self,
        payload: MeetingPayload,
        metadata: NoteMetadata,
        passes: _IngestPasses,
    ) -> MeetingPayload:
        """Pass 1 summary retrieval before speaker names. Same search Pass 2 already runs."""
        grounder = passes.enhancer.grounder
        heard = grounder.heard_entities(payload, self._load_ingest_context().spelling)
        payload = payload.model_copy(update={"entities": heard})
        prior = self._grounding_pack or GroundingPack.empty()
        self._grounding_pack = grounder.merge_pass1(
            prior,
            title=metadata.title,
            summary=payload.summary,
            entities=heard,
        )
        return payload

    def _maybe_resolve_speakers(
        self,
        payload: MeetingPayload,
        metadata: NoteMetadata,
        resolver: SpeakerResolver,
    ) -> tuple[MeetingPayload, NoteMetadata]:
        """Remap Speaker N before Pass 2. Calendar hints live on the grounding pack."""
        if not self._settings.speaker_resolve_enabled:
            return payload, metadata
        pack = self._grounding_pack
        hints = pack.speaker_hints if pack is not None else ()
        notes = ""
        if pack is not None:
            notes = "\n\n".join(f"{item.path}\n{item.text}" for item in pack.snippets)
        resolved = resolver.resolve(payload, metadata, hints, notes=notes)
        resolved.stamp(metadata)
        return resolved.payload, metadata

    def _maybe_enhance(
        self,
        payload: MeetingPayload,
        metadata: NoteMetadata,
        enhancer: Enhancer,
    ) -> tuple[MeetingPayload, NoteMetadata]:
        """Resolve an existing entity and optionally rewrite the overview."""
        if not self._settings.enhance_enabled:
            pack = self._grounding_pack
            if pack is not None:
                enhancer.grounder.resolver.stamp(metadata, pack.match)
            return payload, metadata
        return enhancer.run(payload, metadata, self._grounding_pack)

    def _prepare_grounding(
        self,
        gcs_uri: str,
        metadata: NoteMetadata,
        grounder: Grounder,
    ) -> GroundingPack:
        """60s name extract → Vertex. Filename is not a retrieve query."""
        ingest_ctx = self._load_ingest_context()
        return grounder.from_preflight(
            metadata.title,
            extra_spellings=ingest_ctx.spelling,
            extract_entities=lambda: self.transcriber.extract_preflight_entities(gcs_uri=gcs_uri),
        )

    def _vault_delivery(self) -> VaultDelivery:
        if self._delivery is not None:
            return self._delivery
        if self._settings.vault_git_url:
            self._delivery = VaultGitSync(
                settings=self._settings,
                push_lock=self._git_push_lock,
            )
        else:
            if self._entity_config is None:
                self._entity_config = EntityConfig.load(
                    self.vault_path,
                    self._settings.ingest_entities_vault_path,
                )
            self._delivery = LocalVaultDelivery(self.vault_path, self._entity_config)
        return self._delivery

    def _vault_root(self) -> Path:
        """Local vault path for dev; git clone on Cloud Run."""
        return self._vault_delivery().vault_root()

    def _pending_paths(self, blob_name: str) -> tuple[str, str]:
        safe_name = blob_name.replace("/", "__")
        base = f"{self.source_prefix}/{PENDING_DIR}/{safe_name}"
        return f"{base}.md", f"{base}.meta.json"

    def _write_pending(self, blob_name: str, content: str, metadata: NoteMetadata) -> None:
        md_blob, meta_blob = self._pending_paths(blob_name)
        self._store.put_text(md_blob, content, "text/markdown; charset=utf-8")
        self._store.put_text(
            meta_blob,
            metadata.model_dump_json(indent=2),
            "application/json",
        )
        logger.info("Saved pending note %s/%s", self.ingest_bucket, md_blob)

    def _load_pending(self, blob_name: str) -> tuple[str, NoteMetadata] | None:
        md_blob, meta_blob = self._pending_paths(blob_name)
        if not self._store.exists(md_blob) or not self._store.exists(meta_blob):
            return None
        return self._store.get_text(md_blob), NoteMetadata.model_validate_json(
            self._store.get_text(meta_blob)
        )

    def _clear_pending(self, blob_name: str) -> None:
        for path in self._pending_paths(blob_name):
            self._store.delete(path)

    def _blob_name_from_uri(self, gcs_uri: str) -> str:
        prefix = f"gs://{self.ingest_bucket}/"
        if not gcs_uri.startswith(prefix):
            msg = f"URI not in bucket {self.ingest_bucket}: {gcs_uri}"
            raise ValueError(msg)
        return gcs_uri[len(prefix) :]

    def _metadata_from_uri(self, gcs_uri: str) -> NoteMetadata:
        blob_name = self._blob_name_from_uri(gcs_uri)
        filename = Path(blob_name).name
        match = re.match(
            r"(\d{4}-\d{2}-\d{2})_(.+)\.(?:m4a|mp3|ogg|wav|webm)$",
            filename,
            re.IGNORECASE,
        )
        if match:
            date_str, title_raw = match.groups()
            title = title_raw.replace("_", " ")
        else:
            date_str = datetime.now(tz=UTC).strftime("%Y-%m-%d")
            title = Path(filename).stem

        return NoteMetadata(
            date=date_str,
            title=title,
            source="samsung",
            source_uri=gcs_uri,
        )

    def _is_seen(self, blob_name: str) -> bool:
        return self._seen_state.contains(blob_name)

    def _try_claim(self, blob_name: str) -> bool:
        return self._claim_lock.try_claim(blob_name)

    def _release_claim(self, blob_name: str) -> None:
        self._claim_lock.release(blob_name)

    def _mark_seen(self, blob_name: str) -> None:
        seen = self._seen_state.load()
        seen.add(blob_name)
        self._seen_state.save(seen, timestamp_field="last_processed")

    def _deliver_failure_note(
        self,
        gcs_uri: str,
        exc: Exception,
        *,
        transcript: str = "",
    ) -> Path | None:
        """Best-effort vault note so a Gemini or delivery failure is visible in Obsidian."""
        try:
            metadata = self._metadata_from_uri(gcs_uri)
            metadata.status = "failed"
            metadata.title = f"{metadata.title} (ingest failed)"
            content = NoteRenderer().render_failure(metadata, exc, transcript=transcript)
            path = self._deliver_note(content, metadata)
            logger.info("Wrote failure note: %s", path)
        except Exception:
            logger.exception("Could not write failure note for %s", gcs_uri)
            return None
        else:
            return path

    def _move_to_failed(self, blob_name: str, exc: Exception) -> None:
        """Move the raw audio blob to a failed directory and save the error message."""
        try:
            if not self._store.exists(blob_name):
                return

            safe_name = Path(blob_name).name
            timestamp = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M%S")
            target_path = f"{self.source_prefix}/{FAILED_DIR}/{timestamp}_{safe_name}"
            self._store.copy(blob_name, target_path)
            self._store.put_text(
                f"{target_path}.error.txt",
                (
                    f"Error processing {blob_name}\nTimestamp: {timestamp}\n"
                    f"Exception: {exc!r}\n\nStack trace captured in Cloud Logging."
                ),
                "text/plain",
            )
            self._store.delete(blob_name)
            logger.info("Moved failed blob %s to %s", blob_name, target_path)
        except Exception:
            logger.exception("Failed to move blob to failed directory: %s", blob_name)

def main() -> int:
    from ...config.logging_config import setup_logging
    setup_logging()
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")

    parser = argparse.ArgumentParser(description="Process Samsung audio from GCS")
    parser.add_argument("--gcs-uri", required=True, help="gs://bucket/path/to/file.m4a")
    parser.add_argument("--force", action="store_true", help="Reprocess even if seen")
    args = parser.parse_args()

    processor = SamsungProcessor()
    result = processor.process_gcs_uri(args.gcs_uri, force=args.force)

    if result.skipped:
        print(f"Skipped ({result.skip_reason or 'already seen'}): {args.gcs_uri}")
        if result.note_path:
            print(f"Failure note: {result.note_path.as_posix()}")
        return 0
    if result.errors:
        print(f"Errors: {result.errors}")
        return 1
    if result.note_path:
        print(f"Note: {result.note_path.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
