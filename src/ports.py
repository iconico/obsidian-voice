"""Extension seams. Domain objects depend on these, not on vendors."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import BaseModel

    from .models import MeetingPayload, NoteMetadata
    from .processing.rag import VaultSnippet


class Retriever(Protocol):
    """Return vault notes for a query. Vertex today; local index later."""

    def query(self, text: str) -> list[VaultSnippet]: ...


class LanguageModel(Protocol):
    """JSON completion for Pass 2. Gemini today; Claude or Grok later."""

    def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: type[BaseModel],
        temperature: float = 0.0,
        max_output_tokens: int = 4096,
        thinking_level: str | None = None,
    ) -> str: ...


class Transcriber(Protocol):
    """Turn a recording URI into a MeetingPayload. Gemini Pass 1a+1b today."""

    def transcribe_from_gcs(self, source: str) -> MeetingPayload: ...

    def extract_preflight_entities(
        self,
        *,
        gcs_uri: str | None = None,
        local_path: Path | None = None,
    ) -> list[str] | None: ...

    def set_spelling_hints(self, hints: list[str] | tuple[str, ...]) -> None: ...

    def set_synthesis_rules(self, rules: str) -> None: ...

    def set_grounding_pack(self, pack: object | None) -> None: ...


class SeenState(Protocol):
    """Dedup set. GCS JSON today; a local file later."""

    def contains(self, item: str) -> bool: ...

    def load(self) -> set[str]: ...

    def save(self, seen: set[str], *, timestamp_field: str = "last_updated") -> None: ...


class ClaimLock(Protocol):
    """Single-writer lock. GCS generation-match today."""

    def try_claim(self, name: str) -> bool: ...

    def release(self, name: str) -> None: ...

    def acquire_with_wait(
        self,
        name: str,
        *,
        timeout_seconds: float = 3600.0,
        poll_seconds: float = 2.0,
    ) -> bool: ...


class ObjectStore(Protocol):
    """Blob store for landing audio and ingest state. GCS today."""

    def size(self, key: str) -> int | None: ...

    def exists(self, key: str) -> bool: ...

    def put_text(self, key: str, text: str, content_type: str) -> None: ...

    def get_text(self, key: str) -> str: ...

    def delete(self, key: str) -> None: ...

    def copy(self, src: str, dest: str) -> None: ...


class VaultDelivery(Protocol):
    """Write the inbox note (and extra patches) into the vault."""

    def vault_root(self) -> Path: ...

    def push_markdown(
        self,
        content: str,
        metadata: NoteMetadata,
        extra_files: dict[str, str] | None = None,
    ) -> Path: ...
