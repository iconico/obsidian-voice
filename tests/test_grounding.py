"""Pass 1 grounding pack: recording names, then Vertex. Acme fixtures only."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from src.models import MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.enhance import enhance_note
from src.processing.entity_config import load_entity_config
from src.processing.entity_resolver import match_from_hits
from src.processing.grounding import (
    Grounder,
    GroundingPack,
    build_grounding_pack,
    speaker_hints_from_snippets,
    spellings_from_note,
)
from src.processing.native_audio import NativeAudioTranscriber
from src.processing.rag import VaultSnippet, hydrate_snippet


def _vault(tmp_path: Path) -> Path:
    clients = tmp_path / "Clients"
    clients.mkdir()
    (clients / "Acme.md").write_text(
        "---\ncompany: Acme\ncontact_name: Pat Lee\naliases:\n  - Acme Inc\n---\n\n# Acme\n\nExisting client.\n",
        encoding="utf-8",
    )
    people = tmp_path / "People"
    people.mkdir()
    (people / "Pat.md").write_text("# Pat\n\nWorks at Acme.\n", encoding="utf-8")
    entities = tmp_path / "System" / "Ingest"
    entities.mkdir(parents=True)
    entities.joinpath("entities.yaml").write_text(
        "create_entities: false\ninbox_path: Inbox/Voice Inbox\n"
        "entity_roots:\n  - path: Clients\n    type: client\n"
        "  - path: People\n    type: person\nrag_exclude:\n  - Inbox\n",
        encoding="utf-8",
    )
    return tmp_path


def _settings() -> MagicMock:
    settings = MagicMock()
    settings.vault_rag_data_store = "vault-store"
    settings.vault_rag_location = "global"
    settings.gcp_project_number = ""
    settings.gcp_project = "test"
    settings.ingest_entities_vault_path = "System/Ingest/entities.yaml"
    settings.enhance_enabled = False
    return settings


def test_speaker_hints_come_from_retrieved_notes():
    client = VaultSnippet(
        path="Clients/Acme.md",
        title="Acme",
        text=(
            "---\ncompany: Acme\ncontact_name: Pat Lee\naliases:\n  - Acme Inc\n---\n\n"
            "Call with [[Bob Kolb]] about [[Microsoft Fabric]].\n"
        ),
    )
    person = VaultSnippet(path="People/Jordan Hale.md", title="Jordan Hale", text="# Jordan Hale\n")
    hints = speaker_hints_from_snippets((client, person), match_path="Clients/Acme.md")
    names = {item.name for item in hints}
    assert names == {"Pat Lee", "Bob Kolb", "Microsoft Fabric", "Jordan Hale"}
    assert {item.source for item in hints} == {"rag"}


def test_retrieve_fills_speaker_hints(tmp_path: Path):
    vault = _vault(tmp_path)
    text = (vault / "Clients" / "Acme.md").read_text(encoding="utf-8") + "\n[[Bob Kolb]]\n"
    note = VaultSnippet(path="Clients/Acme.md", title="Acme", text=text, source="vertex")

    def searcher(**_kwargs: object) -> list[VaultSnippet]:
        return [note]

    pack = Grounder(vault, _settings(), load_entity_config(vault), searcher).retrieve(
        "Acme",
        source="preflight",
    )
    assert "Pat Lee" in {item.name for item in pack.speaker_hints}
    assert "Bob Kolb" in {item.name for item in pack.speaker_hints}
    assert "Acme Inc" not in {item.name for item in pack.speaker_hints}


def test_spellings_from_note_uses_frontmatter_fields():
    names = spellings_from_note(
        "Clients/Acme.md",
        "---\ncompany: Acme\ncontact_name: Pat Lee\naliases:\n  - Acme Inc\n---\n",
    )
    assert "Acme" in names
    assert "Pat Lee" in names
    assert "Acme Inc" in names


def test_spellings_from_note_survives_invalid_frontmatter():
    names = spellings_from_note(
        "Clients/Acme.md",
        "---\nfit_good:\n- Oct 2 email locked the first engagement: hire the player/coach.\n"
        "  process, interviews, maybe engages a recruiting firm.\n"
        "  This is the advisory shape (spec + bar-raiser), not interim EM.\n"
        "contact_name: Jordan Hale\n---\n",
    )
    assert names == ("Acme",)


def test_title_does_not_query_vertex(tmp_path: Path):
    vault = _vault(tmp_path)
    queries: list[str] = []

    def searcher(**kwargs: object):
        queries.append(str(kwargs.get("query", "")))
        return [hydrate_snippet("Clients/Acme.md", "Existing client.", vault_root=vault)]

    pack = build_grounding_pack(
        title="Test RAG",
        vault_root=vault,
        entity_config=load_entity_config(vault),
        settings=_settings(),
        extract_entities=lambda: None,
        searcher=searcher,
    )
    assert queries == []
    assert pack.source == "empty"
    assert pack.snippets == ()
    assert pack.match is None
    assert "Test RAG" in pack.spellings


def test_preflight_names_retrieve_without_title_query(tmp_path: Path):
    vault = _vault(tmp_path)
    queries: list[str] = []

    def searcher(**kwargs: object):
        query = str(kwargs.get("query", ""))
        queries.append(query)
        if "Pat" in query:
            return [hydrate_snippet("People/Pat.md", "Works at Acme.", vault_root=vault)]
        return []

    pack = build_grounding_pack(
        title="Call Acme",
        vault_root=vault,
        entity_config=load_entity_config(vault),
        settings=_settings(),
        extract_entities=lambda: ["Pat"],
        searcher=searcher,
    )
    assert queries == ["Pat"]
    assert pack.source == "preflight"
    assert pack.match is not None
    assert pack.match.path == "People/Pat.md"
    assert "Call Acme" in pack.spellings


def test_untitled_uses_preflight_entities(tmp_path: Path):
    vault = _vault(tmp_path)

    def extract() -> list[str]:
        return ["Acme"]

    def searcher(**kwargs: object):
        query = str(kwargs.get("query", ""))
        if "Acme" in query:
            return [hydrate_snippet("Clients/Acme.md", "Existing client.", vault_root=vault)]
        return []

    pack = build_grounding_pack(
        title="Call Untitled",
        vault_root=vault,
        entity_config=load_entity_config(vault),
        settings=_settings(),
        extract_entities=extract,
        searcher=searcher,
    )
    assert pack.source == "preflight"
    assert pack.match is not None
    assert pack.match.path == "Clients/Acme.md"


def test_short_file_extract_none_stays_empty(tmp_path: Path):
    vault = _vault(tmp_path)

    pack = build_grounding_pack(
        title="Voice 143919",
        vault_root=vault,
        entity_config=load_entity_config(vault),
        extra_spellings=("Hint",),
        settings=_settings(),
        extract_entities=lambda: None,
        searcher=lambda **_k: [],
    )
    assert pack.source == "empty"
    assert pack.snippets == ()
    assert "Hint" in pack.spellings
    assert "Voice 143919" in pack.spellings


def test_pass1_prompt_includes_stuffed_note(tmp_path: Path):
    vault = _vault(tmp_path)
    snippet = hydrate_snippet("Clients/Acme.md", "unused", vault_root=vault)
    match = match_from_hits([snippet], load_entity_config(vault), vault)
    pack = GroundingPack(
        snippets=(snippet,),
        spellings=("Acme", "Pat Lee"),
        source="preflight",
        match=match,
    )
    settings = MagicMock()
    settings.gemini_api_key = "test-key"
    settings.gemini_model = "gemini-test"
    settings.vocabulary_hints = ""
    settings.gcp_project = "test"
    settings.gemini_location = "global"
    transcriber = NativeAudioTranscriber(settings=settings, storage_client=MagicMock())
    transcriber.set_grounding_pack(pack)
    prompt = transcriber._build_prompt()
    assert "Spell these names correctly when heard: Acme, Pat Lee" in prompt
    assert "Clients/Acme.md" in prompt
    assert "Existing client." in prompt
    assert "Do not invent dialogue" in prompt


@patch("src.processing.native_audio.probe_duration_ms", return_value=20_000)
def test_preflight_returns_none_for_short_audio(mock_probe):
    settings = MagicMock()
    settings.gemini_api_key = "test-key"
    settings.audio_preflight_seconds = 60
    settings.samsung_ingest_prefix = "sources/samsung"
    settings.ingest_bucket = "my-ingest"
    transcriber = NativeAudioTranscriber(settings=settings, storage_client=MagicMock())
    result = transcriber.extract_preflight_entities(local_path=Path("clip.m4a"))
    assert result is None
    mock_probe.assert_called_once()


def test_enhance_reuses_prior_pack_without_search(tmp_path: Path):
    vault = _vault(tmp_path)
    snippet = hydrate_snippet("Clients/Acme.md", "Existing client.", vault_root=vault)
    match = match_from_hits([snippet], load_entity_config(vault), vault)
    prior = GroundingPack(snippets=(snippet,), source="preflight", match=match)
    payload = MeetingPayload(
        summary="Talked about the contract.",
        entities=["Acme"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Untitled",
        source="samsung",
        source_uri="gs://bucket/x.m4a",
    )

    def boom(**_kwargs: object):
        raise AssertionError("Pass 2 should reuse the stuffed pack")

    _, meta = enhance_note(
        payload,
        metadata,
        vault,
        settings=_settings(),
        prior=prior,
        searcher=boom,
    )
    assert meta.entity_path == "Clients/Acme.md"
    assert meta.needs_entity_review is False


def test_enhance_drops_filename_hits_when_summary_finds_entity(tmp_path: Path):
    vault = _vault(tmp_path)
    jotform = VaultSnippet(
        path="Clients/Other/chat.md",
        title="chat",
        text="Unrelated chat.",
        source="vertex",
    )
    acme = hydrate_snippet("Clients/Acme.md", "Existing client.", vault_root=vault)
    prior = GroundingPack(snippets=(jotform,), source="preflight", match=None)
    payload = MeetingPayload(
        summary="Talked about the contract with Acme.",
        entities=["Acme"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Test RAG",
        source="samsung",
        source_uri="gs://bucket/x.m4a",
    )

    def searcher(**_kwargs: object):
        return [acme]

    _, meta = enhance_note(
        payload,
        metadata,
        vault,
        settings=_settings(),
        prior=prior,
        searcher=searcher,
    )
    assert meta.entity_path == "Clients/Acme.md"
    assert meta.needs_entity_review is False


def test_enhance_queries_again_when_pass1_adds_unknown_name(tmp_path: Path):
    vault = _vault(tmp_path)
    pat = VaultSnippet(path="People/Pat.md", title="Pat", text="Works nearby.", source="vertex")
    acme = hydrate_snippet("Clients/Acme.md", "Existing client.", vault_root=vault)
    prior = GroundingPack(snippets=(pat,), source="preflight", match=None)
    payload = MeetingPayload(
        summary="Talked about the contract.",
        entities=["Acme"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Untitled",
        source="samsung",
        source_uri="gs://bucket/x.m4a",
    )

    def searcher(**_kwargs: object):
        return [acme]

    _, meta = enhance_note(
        payload,
        metadata,
        vault,
        settings=_settings(),
        prior=prior,
        searcher=searcher,
    )
    assert meta.entity_path == "Clients/Acme.md"
