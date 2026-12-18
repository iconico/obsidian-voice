"""Gemini native audio transcription from GCS or local files (default: gemini-3.5-flash on Vertex global)."""

from __future__ import annotations

import json
import logging
import shutil
import tempfile
import time
import uuid
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

from google.cloud import storage  # type: ignore[attr-defined]
from google.genai import types
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from google import genai

from ..adapters.gemini import GeminiLanguageModel
from ..config import Settings, get_settings
from ..ingest.upload import GCS_CONTENT_TYPE, audio_mime_for_name
from ..models import MeetingActionItem, MeetingPayload, VoiceTranscriptLine
from .audio_chunk import (
    detect_silences,
    is_truncated_output,
    merge_payloads,
    plan_windows,
    probe_duration_ms,
    split_audio,
)
from .cues import TranscriptConfig, cue_instructions, normalize_cue, shift_start_s
from .generator import format_transcript
from .grounding import GroundingPack
from .prompts import PromptLibrary, fill_prompt, load_prompt

__all__ = [
    "NativeAudioTranscriber",
    "Pass1bDraft",
    "PreflightDraft",
    "TranscriptDraft",
    "load_prompt",
    "prior_speaker_note",
]

logger = logging.getLogger(__name__)

_PRIOR_TURN_LIMIT = 12
try:
    from opentelemetry import trace

    _tracer = trace.get_tracer(__name__)
except ImportError:  # pragma: no cover
    _tracer = None

def prior_speaker_note(
    lines: list[VoiceTranscriptLine],
    *,
    limit: int = _PRIOR_TURN_LIMIT,
) -> str:
    """Speaker labels and the last turns of the previous chunk, for the next prompt."""
    tail = [line for line in lines if line.speaker.strip() and line.text.strip()][-limit:]
    if not tail:
        return ""
    labels: list[str] = []
    for line in tail:
        speaker = line.speaker.strip()
        if speaker not in labels:
            labels.append(speaker)
    rendered = "\n".join(f"{line.speaker.strip()}: {line.text.strip()}" for line in tail)
    return fill_prompt(
        load_prompt("pass1_prior"),
        labels=", ".join(labels),
        lines=rendered,
    )


class PreflightDraft(BaseModel):
    """Cheap first-minute extract. No transcript."""

    has_speech: bool = Field(default=True)
    entities: list[str] = Field(default_factory=list)


class SpeechLine(BaseModel):
    """Pass 1a line when transcript cues are off. Speaker and text only."""

    speaker: str = Field(description="Speaker label, e.g. Speaker 1 or a name if clear")
    text: str = Field(description="What they said")


class CuedSpeechLine(BaseModel):
    """Pass 1a line when transcript cues are on. pause is not a cue."""

    speaker: str = Field(description="Speaker label, e.g. Speaker 1 or a name if clear")
    text: str = Field(description="What they said. Spoken words only, no stage directions.")
    start_s: float = Field(
        default=-1,
        description="Seconds from the start of this clip. Use -1 when unsure.",
    )
    cue: str = Field(
        default="",
        description="Empty, or one allowed mark. Leave empty unless unmistakable. Never pause.",
    )


class TranscriptDraft(BaseModel):
    """Pass 1a: native-audio transcript only."""

    has_speech: bool = Field(
        default=True,
        description="False when audio is silent, empty, corrupt, or unintelligible",
    )
    transcript: list[SpeechLine] = Field(
        default_factory=list,
        description="Full chronological transcript",
    )


class CuedTranscriptDraft(BaseModel):
    """Pass 1a when the vault turned transcript cues on."""

    has_speech: bool = Field(
        default=True,
        description="False when audio is silent, empty, corrupt, or unintelligible",
    )
    transcript: list[CuedSpeechLine] = Field(
        default_factory=list,
        description="Full chronological transcript",
    )


def speech_lines(
    draft: TranscriptDraft | CuedTranscriptDraft,
    markers: tuple[str, ...],
) -> list[VoiceTranscriptLine]:
    """Map a Gemini draft onto stored lines. Unknown cues and pause are dropped."""
    lines: list[VoiceTranscriptLine] = []
    for row in draft.transcript:
        text = _without_embedded_transcript(row.text)
        if text != row.text:
            logger.warning("Dropped a transcript JSON object embedded in a speech line")
            text = text.strip()
            if not text:
                continue
        raw_start = getattr(row, "start_s", None)
        start_s = None if raw_start is None or raw_start < 0 else float(raw_start)
        lines.append(
            VoiceTranscriptLine(
                speaker=row.speaker,
                text=text,
                start_s=start_s,
                cue=normalize_cue(getattr(row, "cue", ""), markers),
            )
        )
    return lines


def _draft_embeds_transcript(draft: TranscriptDraft | CuedTranscriptDraft) -> bool:
    """Report whether a line's text contains another transcript object."""
    return any(_embedded_transcript_span(row.text) is not None for row in draft.transcript)


def _without_embedded_transcript(text: str) -> str:
    """Remove a transcript object the model wrote inside a line. Keep the words around it."""
    cleaned = text
    while True:
        span = _embedded_transcript_span(cleaned)
        if span is None:
            return cleaned
        start, end = span
        left = cleaned[:start]
        right = cleaned[end:]
        if left and right and not left[-1].isspace() and not right[0].isspace():
            cleaned = f"{left} {right}"
        else:
            cleaned = left + right


def _embedded_transcript_span(text: str) -> tuple[int, int] | None:
    """Start and end of one `{ "has_speech", "transcript" }` object, including a fence around it."""
    needle = '"has_speech"'
    search = 0
    while True:
        found = text.find(needle, search)
        if found < 0:
            return None
        brace = _object_brace(text, found)
        if brace is None:
            search = found + len(needle)
            continue
        end = _json_object_end(text, brace)
        if end is None:
            search = found + len(needle)
            continue
        try:
            payload = json.loads(text[brace:end])
        except json.JSONDecodeError:
            search = found + len(needle)
            continue
        if not isinstance(payload, dict) or "transcript" not in payload:
            search = found + len(needle)
            continue
        return _opening_fence(text, brace), _closing_fence(text, end)


def _object_brace(text: str, found: int) -> int | None:
    cursor = found
    while cursor > 0 and text[cursor - 1] in " \t\r\n":
        cursor -= 1
    if cursor > 0 and text[cursor - 1] == "{":
        return cursor - 1
    return None


def _json_object_end(text: str, start: int) -> int | None:
    """Index just past the object that begins at start."""
    depth = 0
    in_string = False
    escape = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def _opening_fence(text: str, brace: int) -> int:
    head = text[:brace].rstrip(" \t\r\n")
    if head.endswith("```json"):
        return len(head) - len("```json")
    if head.endswith("```"):
        return len(head) - len("```")
    return brace


def _closing_fence(text: str, end: int) -> int:
    rest = text[end:]
    index = 0
    while index < len(rest) and rest[index] in " \t\r\n":
        index += 1
    if rest.startswith("```", index):
        return end + index + len("```")
    return end


class Pass1bDraft(BaseModel):
    """Pass 1b: notes extracted from the Pass 1a transcript. No audio."""

    summary: str = Field(description="Executive summary of the recording")
    key_decisions: list[str] = Field(default_factory=list)
    action_items: list[MeetingActionItem] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)


class NativeAudioTranscriber:
    """Transcribe audio via Gemini native multimodal input."""

    def __init__(
        self,
        *,
        model_name: str | None = None,
        temperature: float = 0.0,
        max_retries: int = 3,
        retry_delay: float = 2.0,
        settings: Settings | None = None,
        spelling_hints: list[str] | None = None,
        storage_client: storage.Client | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.model_name = model_name or cfg.gemini_model
        self.temperature = temperature
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._settings = cfg
        self._spelling_hints = list(spelling_hints or [])
        self._synthesis_rules = ""
        self._grounding_pack: GroundingPack | None = None
        self._transcript = TranscriptConfig()
        self._storage = storage_client
        self.prompts = PromptLibrary()

    def set_spelling_hints(self, hints: list[str] | tuple[str, ...]) -> None:
        """Replace vault-loaded spelling hints (e.g. after ingest context load)."""
        self._spelling_hints = list(hints)

    def set_synthesis_rules(self, rules: str) -> None:
        """Replace vault-loaded synthesis rules for Pass 1 summary style."""
        self._synthesis_rules = rules.strip()

    def set_transcript_config(self, config: TranscriptConfig) -> None:
        """Vault transcript cues. Off keeps the Gemini schema at speaker and text."""
        self._transcript = config

    def set_grounding_pack(self, pack: GroundingPack | None) -> None:
        """Stuff retrieved notes into the next full Pass 1 listen."""
        self._grounding_pack = pack
        if pack is None:
            return
        self._spelling_hints = list(dict.fromkeys([*self._spelling_hints, *pack.spellings]))

    def extract_preflight_entities(
        self,
        *,
        gcs_uri: str | None = None,
        local_path: Path | None = None,
    ) -> list[str] | None:
        """Names from the first minute. None when the file is shorter than the window."""
        seconds = max(self._settings.audio_preflight_seconds, 1)
        work_dir = Path(tempfile.mkdtemp(prefix="voice-preflight-"))
        uploaded: list[str] = []
        try:
            source_path = local_path
            if source_path is None:
                if not gcs_uri:
                    raise ValueError("Need gcs_uri or local_path")
                source_path = self._download_gcs(gcs_uri, work_dir)
            duration_ms = probe_duration_ms(source_path)
            if duration_ms <= seconds * 1000:
                logger.info(
                    "Audio is %.1fs; skip preflight extract (window %ss)",
                    duration_ms / 1000,
                    seconds,
                )
                return None
            clip = split_audio(source_path, [(0, seconds * 1000)], work_dir / "clip")[0]
            use_vertex = not self._settings.gemini_api_key.strip()
            if use_vertex:
                uploaded = self._upload_chunk_blobs([clip])
                part = self._audio_part(gcs_uri=uploaded[0])
            else:
                part = self._audio_part(local_path=clip)
            draft = self._extract_part(part)
            if not draft.has_speech:
                return []
            return [name.strip() for name in draft.entities if name.strip()]
        except Exception:
            logger.exception("Preflight extract failed; continuing without a pack")
            return []
        finally:
            self._delete_gcs_uris(uploaded)
            shutil.rmtree(work_dir, ignore_errors=True)

    def transcribe_from_gcs(self, gcs_uri: str) -> MeetingPayload:
        """Transcribe audio at a GCS URI, chunking long files automatically."""
        if not gcs_uri.startswith("gs://"):
            msg = f"Expected gs:// URI, got: {gcs_uri}"
            raise ValueError(msg)
        return self._transcribe_source(gcs_uri=gcs_uri)

    def transcribe_from_local(self, path: str | Path) -> MeetingPayload:
        """Transcribe a local file, chunking long files automatically."""
        return self._transcribe_source(local_path=Path(path))

    def _transcribe_source(
        self,
        *,
        gcs_uri: str | None = None,
        local_path: Path | None = None,
    ) -> MeetingPayload:
        work_dir = Path(tempfile.mkdtemp(prefix="voice-chunk-"))
        try:
            source_path = local_path
            if source_path is None:
                if not gcs_uri:
                    raise ValueError("Need gcs_uri or local_path")
                source_path = self._download_gcs(gcs_uri, work_dir)

            duration_ms = probe_duration_ms(source_path)
            max_single_ms = self._settings.audio_single_max_seconds * 1000
            if duration_ms > max_single_ms:
                logger.info(
                    "Audio is %.1f min; chunking (limit %.1f min)",
                    duration_ms / 60000,
                    max_single_ms / 60000,
                )
                payload = self._transcribe_chunked(source_path, work_dir)
            else:
                try:
                    payload = self._transcribe_part(self._audio_part(gcs_uri=gcs_uri, local_path=source_path))
                except RuntimeError as exc:
                    if not is_truncated_output(exc):
                        raise
                    logger.warning("Single-pass output truncated; chunking %s", source_path.name)
                    payload = self._transcribe_chunked(source_path, work_dir)
            payload = self._attach_silences(payload, source_path)
            return self._complete_pass1b(payload)
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def _transcribe_chunked(
        self,
        source_path: Path,
        work_dir: Path,
        chunk_ms: int | None = None,
        prior: str = "",
    ) -> MeetingPayload:
        duration_ms = probe_duration_ms(source_path)
        chunk_ms = chunk_ms or self._settings.audio_chunk_seconds * 1000
        overlap_ms = self._settings.audio_overlap_seconds * 1000
        windows = plan_windows(duration_ms, chunk_ms, overlap_ms)
        if len(windows) <= 1 and duration_ms > overlap_ms * 2:
            forced = max(duration_ms // 2 + overlap_ms, overlap_ms + 1_000)
            windows = plan_windows(duration_ms, min(forced, duration_ms), overlap_ms)
        if len(windows) <= 1:
            payload = self._transcribe_leaf(source_path, prior=prior)
            start_ms = windows[0][0] if windows else 0
            return shift_start_s(payload, start_ms / 1000)

        chunk_dir = work_dir / f"chunks_{chunk_ms}"
        chunk_paths = split_audio(source_path, windows, chunk_dir)
        logger.info("Transcribing %d chunks (%.1f min windows)", len(chunk_paths), chunk_ms / 60000)

        payloads: list[MeetingPayload] = []
        for index, path in enumerate(chunk_paths):
            if prior:
                logger.info("Passing prior speaker labels into the next chunk")
            payload = self._transcribe_leaf_or_split(path, work_dir / path.stem, prior=prior)
            start_ms = windows[index][0] if index < len(windows) else 0
            payload = shift_start_s(payload, start_ms / 1000)
            payloads.append(payload)
            prior = prior_speaker_note(payload.transcript)
        return merge_payloads(payloads)

    def _transcribe_leaf_or_split(self, path: Path, work_dir: Path, *, prior: str = "") -> MeetingPayload:
        """Transcribe one clip; if Gemini truncates JSON, chop it again."""
        try:
            return self._transcribe_leaf(path, prior=prior)
        except RuntimeError as exc:
            if not is_truncated_output(exc) and "truncated" not in str(exc).lower():
                raise
            duration_ms = probe_duration_ms(path)
            min_ms = 3 * 60_000
            if duration_ms <= min_ms:
                raise
            next_ms = max(duration_ms // 2, min_ms)
            logger.warning(
                "Chunk %s truncated (%.1f min); splitting to %.1f min",
                path.name,
                duration_ms / 60000,
                next_ms / 60000,
            )
            return self._transcribe_chunked(path, work_dir, chunk_ms=next_ms, prior=prior)

    def _transcribe_leaf(self, path: Path, *, prior: str = "") -> MeetingPayload:
        use_vertex = not self._settings.gemini_api_key.strip()
        if not use_vertex:
            return self._transcribe_part(self._audio_part(local_path=path), prior=prior)
        uploaded = self._upload_chunk_blobs([path])
        try:
            return self._transcribe_part(self._audio_part(gcs_uri=uploaded[0]), prior=prior)
        finally:
            self._delete_gcs_uris(uploaded)

    def _audio_part(
        self,
        *,
        gcs_uri: str | None = None,
        local_path: Path | None = None,
    ) -> types.Part:
        if gcs_uri:
            mime_type = audio_mime_for_name(gcs_uri)
            return types.Part.from_uri(file_uri=gcs_uri, mime_type=mime_type)
        if local_path is None:
            raise ValueError("Need gcs_uri or local_path")
        mime_type = audio_mime_for_name(local_path.name)
        client = self._make_client()
        logger.info("Uploading local file: %s (%s)", local_path.name, mime_type)
        uploaded = client.files.upload(file=str(local_path), config={"mime_type": mime_type})
        file_uri = uploaded.uri
        if not file_uri:
            msg = f"Gemini file upload returned no URI for {local_path.name}"
            raise RuntimeError(msg)
        return types.Part.from_uri(file_uri=file_uri, mime_type=mime_type)

    def _transcribe_part(self, audio_part: types.Part, *, prior: str = "") -> MeetingPayload:
        prompt = self._build_prompt(prior=prior)
        last_error: Exception | None = None

        for attempt in range(1, self.max_retries + 1):
            try:
                client = self._make_client()
                logger.info("Calling %s (attempt %d/%d)", self.model_name, attempt, self.max_retries)
                schema = self._transcript_schema()
                response = self._generate_content(client, audio_part, prompt, attempt, schema)
                text = response.text
                if not text:
                    raise RuntimeError("Empty response from Gemini")
                draft = schema.model_validate_json(text)
                if attempt < self.max_retries and _draft_embeds_transcript(draft):
                    delay = self.retry_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "A speech line contains a nested transcript — retrying in %.1fs",
                        delay,
                    )
                    time.sleep(delay)
                    continue
                summary = "" if draft.has_speech else "No usable audio detected."
                return MeetingPayload(
                    summary=summary,
                    has_speech=draft.has_speech,
                    transcript=speech_lines(draft, self._transcript.markers),
                )
            except Exception as exc:
                last_error = exc
                if is_truncated_output(exc):
                    raise RuntimeError(f"Transcription truncated: {exc}") from exc
                if attempt < self.max_retries:
                    delay = self.retry_delay * (2 ** (attempt - 1))
                    logger.warning("Transcription failed: %s — retrying in %.1fs", exc, delay)
                    time.sleep(delay)

        raise RuntimeError(f"Transcription failed after {self.max_retries} attempts: {last_error}")

    def _transcript_schema(self) -> type[BaseModel]:
        """Cues off: speaker and text. Cues on: those plus start_s and cue."""
        if self._transcript.cues:
            return CuedTranscriptDraft
        return TranscriptDraft

    def _attach_silences(self, payload: MeetingPayload, source_path: Path) -> MeetingPayload:
        """Measure pauses on the whole file. The model is not asked for their length."""
        config = self._transcript
        if not config.cues or "pause" not in config.markers:
            return payload
        spans = detect_silences(source_path, min_seconds=config.pause_seconds)
        if spans:
            logger.info("Detected %d pauses of at least %ss", len(spans), config.pause_seconds)
        return payload.model_copy(update={"silences": spans, "pause_seconds": config.pause_seconds})

    def _generate_content(self, client, audio_part, prompt: str, attempt: int, schema: type[BaseModel]):
        """Call Gemini; wrap in a span when tracing is available."""
        kwargs = {
            "model": self.model_name,
            "contents": [audio_part, prompt],
            "config": types.GenerateContentConfig(
                temperature=self.temperature,
                max_output_tokens=65536,
                response_mime_type="application/json",
                response_schema=schema,
            ),
        }
        if _tracer is None:
            return client.models.generate_content(**kwargs)
        with _tracer.start_as_current_span("gemini.generate_content") as span:
            span.set_attribute("gemini.model", self.model_name)
            span.set_attribute("gemini.attempt", attempt)
            return client.models.generate_content(**kwargs)

    def _download_gcs(self, gcs_uri: str, work_dir: Path) -> Path:
        bucket_name, blob_name = _split_gcs_uri(gcs_uri)
        dest = work_dir / PurePath(blob_name).name
        logger.info("Downloading %s", gcs_uri)
        blob = self._storage_client().bucket(bucket_name).blob(blob_name)
        blob.download_to_filename(str(dest))
        return dest

    def _upload_chunk_blobs(self, paths: list[Path]) -> list[str]:
        prefix = (
            f"{self._settings.ingest_prefix.strip('/')}/tmp/"  # noqa: S108
            f"{uuid.uuid4().hex}"
        )
        client = self._storage_client()
        bucket = client.bucket(self._settings.ingest_bucket)
        uris: list[str] = []
        for path in paths:
            blob_name = f"{prefix}/{path.name}"
            blob = bucket.blob(blob_name)
            content_type = GCS_CONTENT_TYPE.get(path.suffix.lower(), "application/octet-stream")
            logger.info("Uploading chunk %s", blob_name)
            blob.upload_from_filename(str(path), content_type=content_type)
            uris.append(f"gs://{self._settings.ingest_bucket}/{blob_name}")
        return uris

    def _delete_gcs_uris(self, uris: list[str]) -> None:
        if not uris:
            return
        client = self._storage_client()
        for uri in uris:
            bucket_name, blob_name = _split_gcs_uri(uri)
            try:
                client.bucket(bucket_name).blob(blob_name).delete()
            except Exception:
                logger.warning("Could not delete temp chunk %s", uri, exc_info=True)

    def _storage_client(self) -> storage.Client:
        if self._storage is None:
            self._storage = storage.Client()
        return self._storage

    def _extract_part(self, audio_part: types.Part) -> PreflightDraft:
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                client = self._make_client()
                logger.info(
                    "Preflight extract via %s (attempt %d/%d)",
                    self.model_name,
                    attempt,
                    self.max_retries,
                )
                response = client.models.generate_content(
                    model=self.model_name,
                    contents=[audio_part, self.prompts.load("preflight")],
                    config=types.GenerateContentConfig(
                        temperature=self.temperature,
                        max_output_tokens=1024,
                        response_mime_type="application/json",
                        response_schema=PreflightDraft,
                    ),
                )
                text = response.text
                if not text:
                    raise RuntimeError("Empty preflight response from Gemini")
                return PreflightDraft.model_validate_json(text)
            except Exception as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = self.retry_delay * (2 ** (attempt - 1))
                    logger.warning("Preflight failed: %s — retrying in %.1fs", exc, delay)
                    time.sleep(delay)
        raise RuntimeError(f"Preflight failed after {self.max_retries} attempts: {last_error}")

    def _build_prompt(self, *, prior: str = "") -> str:
        vocabulary = self._load_vocabulary()
        spelling = ""
        if vocabulary:
            spelling = self.prompts.fill(self.prompts.load("pass1_spelling"), vocabulary=", ".join(vocabulary))
        notes = self._format_grounding_notes()
        notes_block = ""
        if notes:
            notes_block = self.prompts.fill(self.prompts.load("pass1_notes"), notes=notes)
        return self.prompts.fill(
            self.prompts.load("pass1"),
            prior=prior,
            spelling=spelling,
            notes=notes_block,
            cues=cue_instructions(self._transcript),
        )

    def _build_pass1b_prompt(self, payload: MeetingPayload) -> str:
        vocabulary = self._load_vocabulary()
        spelling = ""
        if vocabulary:
            spelling = self.prompts.fill(self.prompts.load("pass1_spelling"), vocabulary=", ".join(vocabulary))
        synthesis = ""
        if self._synthesis_rules:
            synthesis = self.prompts.fill(
                self.prompts.load("pass1_synthesis"),
                synthesis=self._synthesis_rules,
            )
        notes = self._format_grounding_notes()
        notes_block = ""
        if notes:
            notes_block = self.prompts.fill(self.prompts.load("pass1_notes"), notes=notes)
        return self.prompts.fill(
            self.prompts.load("pass1b"),
            spelling=spelling,
            synthesis=synthesis,
            notes=notes_block,
            transcript=format_transcript(payload) or "(empty)",
        )

    def _complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: type[BaseModel],
        temperature: float,
        max_output_tokens: int,
    ) -> str:
        return GeminiLanguageModel(self._settings).complete_json(
            system=system,
            prompt=prompt,
            schema=schema,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )

    def _complete_pass1b(self, payload: MeetingPayload) -> MeetingPayload:
        """Pass 1b: extract summary, decisions, actions, and entities from the transcript."""
        if not payload.has_speech:
            summary = payload.summary.strip() or "No usable audio detected."
            return payload.model_copy(update={"summary": summary})
        if not payload.transcript:
            return payload

        prompt = self._build_pass1b_prompt(payload)
        last_error: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                logger.info(
                    "Pass 1b synthesis via %s (attempt %d/%d)",
                    self.model_name,
                    attempt,
                    self.max_retries,
                )
                text = self._complete_json(
                    system="Extract meeting notes from a transcript. Do not invent dialogue.",
                    prompt=prompt,
                    schema=Pass1bDraft,
                    temperature=self.temperature,
                    max_output_tokens=8192,
                )
                draft = Pass1bDraft.model_validate_json(text)
                return payload.model_copy(
                    update={
                        "summary": draft.summary,
                        "key_decisions": draft.key_decisions,
                        "action_items": draft.action_items,
                        "topics": draft.topics,
                        "entities": draft.entities,
                    }
                )
            except Exception as exc:
                last_error = exc
                if attempt < self.max_retries:
                    delay = self.retry_delay * (2 ** (attempt - 1))
                    logger.warning("Pass 1b failed: %s — retrying in %.1fs", exc, delay)
                    time.sleep(delay)
        logger.warning(
            "Pass 1b failed after %s attempts: %s; keeping chunk transcript",
            self.max_retries,
            last_error,
        )
        summary = payload.summary.strip() or "Transcript captured; synthesis pass failed."
        return payload.model_copy(update={"summary": summary})

    def _format_grounding_notes(self) -> str:
        pack = self._grounding_pack
        if pack is None:
            return ""
        snippets = pack.pass1_snippets()
        if not snippets:
            return ""
        return self.prompts.format_snippets(snippets)

    def _load_vocabulary(self) -> list[str]:
        raw = self._settings.vocabulary_hints
        extra = [w.strip() for w in raw.split(",") if w.strip()]
        return list(dict.fromkeys([*self._spelling_hints, *extra]))

    def _make_client(self) -> genai.Client:
        return GeminiLanguageModel(self._settings).client()


def _split_gcs_uri(gcs_uri: str) -> tuple[str, str]:
    if not gcs_uri.startswith("gs://"):
        raise ValueError(f"Expected gs:// URI, got: {gcs_uri}")
    bucket, _, blob = gcs_uri[5:].partition("/")
    if not bucket or not blob:
        raise ValueError(f"Invalid GCS URI: {gcs_uri}")
    return bucket, blob
