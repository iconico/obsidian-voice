"""Pass 2: rewrite overview / decisions / actions using vault snippets."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

from ..adapters.gemini import GeminiLanguageModel
from ..config import Settings, get_settings
from ..models import MeetingActionItem, MeetingPayload, NoteMetadata
from ..ports import LanguageModel, Retriever
from .entity_config import EntityConfig
from .generator import format_transcript
from .grounding import Grounder, GroundingPack
from .ingest_context import IngestContext
from .prompts import PromptLibrary
from .rag import Searcher, VaultSnippet

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)


class EnhanceDraft(BaseModel):
    """Pass 2 rewrite fields. Transcript is never returned by the model."""

    summary: str = Field(description="Executive summary of the recording")
    key_decisions: list[str] = Field(default_factory=list)
    action_items: list[MeetingActionItem] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)


class Enhancer:
    """Retrieve the CRM note, stamp entity_path, optionally rewrite the overview."""

    def __init__(
        self,
        vault_root: str | Path,
        *,
        settings: Settings | None = None,
        ingest_context: IngestContext | None = None,
        entity_config: EntityConfig | None = None,
        client: object | None = None,
        searcher: Searcher | None = None,
        grounder: Grounder | None = None,
        model: LanguageModel | None = None,
        retriever: Retriever | None = None,
    ) -> None:
        self.vault_root = vault_root
        self.settings = settings or get_settings()
        self.ingest_context = ingest_context or IngestContext.empty()
        self.entity_config = entity_config or (
            grounder.entity_config
            if grounder is not None
            else EntityConfig.load(vault_root, self.settings.ingest_entities_vault_path)
        )
        self.model = model or GeminiLanguageModel(self.settings, client=client)
        self.prompts = PromptLibrary()
        self.grounder = grounder or Grounder(
            vault_root,
            self.settings,
            self.entity_config,
            searcher,
            retriever=retriever,
        )

    def run(
        self,
        payload: MeetingPayload,
        metadata: NoteMetadata,
        prior: GroundingPack | None = None,
    ) -> tuple[MeetingPayload, NoteMetadata]:
        heard = self.grounder.heard_entities(payload, self.ingest_context.spelling)
        payload = payload.model_copy(update={"entities": heard})
        pack = self.grounder.merge_pass1(
            prior or GroundingPack.empty(),
            title=metadata.title,
            summary=payload.summary,
            entities=heard,
        )
        self.grounder.resolver.stamp(metadata, pack.match)
        snippets = list(pack.snippets)
        if not self.settings.enhance_enabled or not snippets:
            return payload, metadata
        label = f"[[{pack.match.name}]] ({pack.match.path})" if pack.match else ""
        try:
            payload = self.rewrite(
                payload,
                snippets,
                synthesis=self.ingest_context.pass2_synthesis,
                entity_label=label,
            )
        except Exception:
            logger.exception("Enhance failed; keeping Pass 1 overview")
        return payload, metadata

    def rewrite(
        self,
        payload: MeetingPayload,
        snippets: list[VaultSnippet],
        *,
        synthesis: str = "",
        entity_label: str = "",
    ) -> MeetingPayload:
        if not snippets:
            return payload
        prompt = self.prompts.fill(
            self.prompts.load("enhance"),
            synthesis=synthesis.strip() or "(none)",
            entity_label=entity_label or "(none)",
            snippets=self.prompts.format_snippets(snippets),
            payload_json=payload.model_dump_json(
                indent=2,
                exclude={"transcript", "has_speech", "silences", "pause_seconds"},
            ),
            transcript=format_transcript(payload) or "(empty)",
        )
        system = self.prompts.system_instructions(
            self.vault_root,
            self.settings.ingest_system_instructions_path,
        )
        text = self.model.complete_json(
            system=system,
            prompt=prompt,
            schema=EnhanceDraft,
            temperature=0.0,
            max_output_tokens=4096,
        )
        draft = EnhanceDraft.model_validate_json(text)
        return payload.model_copy(
            update={
                "summary": draft.summary,
                "key_decisions": draft.key_decisions,
                "action_items": draft.action_items,
                "topics": draft.topics,
            }
        )


def enhance_payload(
    payload: MeetingPayload,
    snippets: list[VaultSnippet],
    *,
    synthesis: str = "",
    entity_label: str = "",
    settings: Settings | None = None,
    client: object | None = None,
    vault_root: str | Path | None = None,
    model: LanguageModel | None = None,
) -> MeetingPayload:
    return Enhancer(
        vault_root or "",
        settings=settings,
        client=client,
        model=model,
    ).rewrite(payload, snippets, synthesis=synthesis, entity_label=entity_label)


def enhance_note(
    payload: MeetingPayload,
    metadata: NoteMetadata,
    vault_root: str | Path,
    *,
    settings: Settings | None = None,
    ingest_context: IngestContext | None = None,
    entity_config: EntityConfig | None = None,
    client: object | None = None,
    searcher: Searcher | None = None,
    prior: GroundingPack | None = None,
    grounder: Grounder | None = None,
    model: LanguageModel | None = None,
    retriever: Retriever | None = None,
) -> tuple[MeetingPayload, NoteMetadata]:
    return Enhancer(
        vault_root,
        settings=settings,
        ingest_context=ingest_context,
        entity_config=entity_config,
        client=client,
        searcher=searcher,
        grounder=grounder,
        model=model,
        retriever=retriever,
    ).run(payload, metadata, prior)
