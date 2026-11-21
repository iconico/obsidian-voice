"""Prove ports can be swapped without Vertex, Gemini, or GCS."""

from pathlib import Path
from unittest.mock import MagicMock

from src.adapters.samsung.processor import SamsungProcessor
from src.models import MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.enhance import Enhancer
from src.processing.entity_config import EntityConfig
from src.processing.grounding import Grounder
from src.processing.rag import VaultSnippet


class _FixedRetriever:
    def query(self, text: str) -> list[VaultSnippet]:
        assert text
        return [
            VaultSnippet(
                path="Clients/Acme.md",
                title="Acme",
                text="Acme is the live CRM note.",
            )
        ]


class _FixedModel:
    def complete_json(self, **_kwargs: object) -> str:
        return (
            '{"summary":"Rewrote from the injected model.","key_decisions":[],'
            '"action_items":[],"topics":["contract"]}'
        )


def _settings() -> MagicMock:
    settings = MagicMock()
    settings.ingest_entities_vault_path = "System/Ingest/entities.yaml"
    settings.ingest_system_instructions_path = "System/Ingest/prompts/system_instructions.md"
    settings.vault_rag_data_store = "unused-store"
    settings.vault_rag_location = "global"
    settings.gcp_project_number = ""
    settings.gcp_project = "test"
    settings.enhance_enabled = True
    settings.gemini_model = "unused"
    return settings


def _vault(tmp_path: Path) -> Path:
    clients = tmp_path / "Clients"
    clients.mkdir()
    (clients / "Acme.md").write_text("# Acme\n\nLive note.\n", encoding="utf-8")
    ingest = tmp_path / "System" / "Ingest"
    ingest.mkdir(parents=True)
    ingest.joinpath("entities.yaml").write_text(
        "entity_roots:\n  - path: Clients\n    type: client\n",
        encoding="utf-8",
    )
    return tmp_path


def test_grounder_uses_injected_retriever(tmp_path: Path):
    vault = _vault(tmp_path)
    config = EntityConfig.load(vault)
    grounder = Grounder(vault, _settings(), config, retriever=_FixedRetriever())
    pack = grounder.retrieve("anything", source="test")
    assert pack.match is not None
    assert pack.match.path == "Clients/Acme.md"
    assert pack.snippets[0].text.startswith("Acme")


def test_enhancer_uses_injected_model_and_retriever(tmp_path: Path):
    vault = _vault(tmp_path)
    config = EntityConfig.load(vault)
    settings = _settings()
    grounder = Grounder(vault, settings, config, retriever=_FixedRetriever())
    enhancer = Enhancer(
        vault,
        settings=settings,
        entity_config=config,
        grounder=grounder,
        model=_FixedModel(),
    )
    payload = MeetingPayload(
        summary="Talked about the contract.",
        entities=["Acme"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="local://clip.m4a",
    )
    out, meta = enhancer.run(payload, metadata)
    assert out.summary == "Rewrote from the injected model."
    assert out.transcript == payload.transcript
    assert meta.entity_path == "Clients/Acme.md"


class _MemorySeen:
    def __init__(self, seen: set[str]) -> None:
        self._seen = set(seen)

    def contains(self, item: str) -> bool:
        return item in self._seen

    def load(self) -> set[str]:
        return set(self._seen)

    def save(self, seen: set[str], *, timestamp_field: str = "last_updated") -> None:
        del timestamp_field
        self._seen = set(seen)


class _OpenClaim:
    def try_claim(self, name: str) -> bool:
        del name
        return True

    def release(self, name: str) -> None:
        del name

    def acquire_with_wait(
        self,
        name: str,
        *,
        timeout_seconds: float = 3600.0,
        poll_seconds: float = 2.0,
    ) -> bool:
        del name, timeout_seconds, poll_seconds
        return True


def test_processor_uses_injected_seen_state():
    processor = SamsungProcessor(
        seen_state=_MemorySeen({"sources/samsung/raw/already.m4a"}),
        claim_lock=_OpenClaim(),
    )
    processor._settings.samsung_skip_seen_check = False
    processor.transcriber = MagicMock()

    result = processor.process_gcs_uri("gs://my-ingest/sources/samsung/raw/already.m4a")

    assert result.skipped is True
    assert result.skip_reason == "already_seen"
    processor.transcriber.transcribe_from_gcs.assert_not_called()
