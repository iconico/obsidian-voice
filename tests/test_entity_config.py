"""Tests for vault entity config and Vertex entity stamp."""

from pathlib import Path
from unittest.mock import MagicMock

from src.models import MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.enhance import enhance_note
from src.processing.entity_config import EntityConfig, EntityRoot, load_entity_config, parse_entity_config
from src.processing.entity_resolver import attach_entity_metadata, match_from_hits
from src.processing.generator import generate_obsidian_note
from src.processing.rag import VaultSnippet, search_query

SAMPLE_ENTITIES = """\
create_entities: false
inbox_path: "Inbox/Voice Inbox"
note_filename_template: "{date} - {source_title} - {title}.md"
entity_roots:
  - path: Clients
    type: client
  - path: People
    type: person
rag_exclude:
  - Inbox
"""


def _write_acme_vault(tmp_path: Path) -> Path:
    clients = tmp_path / "Clients"
    clients.mkdir()
    (clients / "Acme.md").write_text(
        "---\ncompany: Acme\naliases:\n  - Acme Inc\n---\n\n# Acme\n\nExisting client note.\n",
        encoding="utf-8",
    )
    inbox = tmp_path / "Inbox" / "Voice Inbox"
    inbox.mkdir(parents=True)
    (inbox / "2026-01-01 - Samsung - Call Acme.md").write_text(
        "# Old dump\nShould not be retrieved.\n",
        encoding="utf-8",
    )
    entities = tmp_path / "System" / "Ingest"
    entities.mkdir(parents=True)
    entities.joinpath("entities.yaml").write_text(SAMPLE_ENTITIES, encoding="utf-8")
    return tmp_path


def test_parse_entity_config_sections():
    cfg = parse_entity_config(SAMPLE_ENTITIES)
    assert cfg.entity_roots == (
        EntityRoot(path="Clients", entity_type="client"),
        EntityRoot(path="People", entity_type="person"),
    )
    assert cfg.rag_exclude == ("Inbox",)
    assert cfg.inbox_path == "Inbox/Voice Inbox"
    assert cfg.note_filename_template == "{date} - {source_title} - {title}.md"
    assert cfg.create_entities is False
    assert cfg.transcript.cues is False
    assert cfg.transcript.pause_seconds == 8


def test_inbox_folder_alias_maps_under_inbox():
    cfg = parse_entity_config("inbox_folder: Drops\n")
    assert cfg.inbox_path == "Inbox/Drops"


def test_note_filename_template_custom():
    from src.models import NoteMetadata

    cfg = parse_entity_config(
        'inbox_path: Meetings/Inbox\nnote_filename_template: "{date}_{title}.md"\n'
    )
    meta = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="upload",
        source_uri="gs://x/a.m4a",
    )
    assert cfg.format_note_filename(meta) == "2026-09-13_Call Acme.md"
    assert cfg.note_rel_path(meta).as_posix() == "Meetings/Inbox/2026-09-13_Call Acme.md"


def test_load_missing_entities_returns_empty(tmp_path: Path):
    assert load_entity_config(tmp_path) == EntityConfig.empty()


def test_parse_non_mapping_returns_empty():
    assert parse_entity_config("- just a list\n") == EntityConfig.empty()


def test_entity_type_comes_from_yaml_not_folder_name(tmp_path: Path):
    accounts = tmp_path / "Accounts"
    accounts.mkdir()
    (accounts / "Acme.md").write_text("# Acme\n", encoding="utf-8")
    cfg = EntityConfig(entity_roots=(EntityRoot(path="Accounts", entity_type="client"),))
    hits = [VaultSnippet(path="Accounts/Acme.md", title="Acme", text="# Acme\n")]
    match = match_from_hits(hits, cfg, tmp_path)
    assert match is not None
    assert match.entity_type == "client"


def test_enhance_payload_keeps_transcript():
    from unittest.mock import MagicMock

    from src.processing.enhance import enhance_payload
    from src.processing.rag import VaultSnippet

    payload = MeetingPayload(
        summary="One. Two. One again.",
        key_decisions=["Old decision"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Keep me")],
    )
    snippets = [VaultSnippet(path="Clients/Acme.md", title="Acme", text="Existing client note.")]
    client = MagicMock()
    client.models.generate_content.return_value = MagicMock(
        text='{"summary":"Talked about [[Acme]].","key_decisions":["Ship it"],"action_items":[],"topics":["contract"]}'
    )
    settings = MagicMock()
    settings.gemini_model = "gemini-test"
    out = enhance_payload(payload, snippets, client=client, settings=settings)
    assert out.summary == "Talked about [[Acme]]."
    assert out.transcript == payload.transcript
    schema = client.models.generate_content.call_args.kwargs["config"].response_schema
    assert schema.__name__ == "EnhanceDraft"


def test_enhance_without_match_does_not_call_model(tmp_path: Path):
    payload = MeetingPayload(
        summary="One. Two. One again.",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Unknown Chat",
        source="samsung",
        source_uri="gs://bucket/unknown.m4a",
    )
    out, meta = enhance_note(payload, metadata, tmp_path)
    assert out.summary == payload.summary
    assert out.transcript == payload.transcript
    assert meta.needs_entity_review is False
    assert meta.entity_path is None


def test_attach_entity_and_generator_frontmatter(tmp_path: Path):
    vault = _write_acme_vault(tmp_path)
    match = match_from_hits(
        [VaultSnippet(path="Clients/Acme.md", title="Acme", text="Existing client note.")],
        load_entity_config(vault),
        vault,
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="gs://bucket/acme.m4a",
    )
    attach_entity_metadata(metadata, match, roots_configured=True)
    payload = MeetingPayload(
        summary="Talked about the contract.",
        entities=["Acme"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Looks good.")],
    )
    md = generate_obsidian_note(payload, metadata)
    assert "entity_path: Clients/Acme.md" in md
    assert "entity_type: client" in md
    assert "entities:" in md
    assert "Acme" in md
    assert payload.transcript[0].text in md


def _enhance_settings() -> MagicMock:
    settings = MagicMock()
    settings.ingest_entities_vault_path = "System/Ingest/entities.yaml"
    settings.vault_rag_data_store = ""
    settings.vault_rag_location = "global"
    settings.gcp_project_number = ""
    settings.gcp_project = "test"
    settings.enhance_enabled = False
    return settings


def test_enhance_without_data_store_does_not_guess_filename(tmp_path: Path):
    vault = _write_acme_vault(tmp_path)
    payload = MeetingPayload(
        summary="Talked about the contract.",
        entities=["Acme"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="gs://bucket/acme.m4a",
    )
    _, meta = enhance_note(payload, metadata, vault, settings=_enhance_settings())
    assert meta.entity_path is None
    assert meta.needs_entity_review is True


def test_match_from_hits_first_entity_root(tmp_path: Path):
    vault = _write_acme_vault(tmp_path)
    people = vault / "People"
    people.mkdir(exist_ok=True)
    (people / "Ron.md").write_text("# Ron\n\nA person note.\n", encoding="utf-8")
    hits = [
        VaultSnippet(path="People/Ron.md", title="Ron", text="A person note.", source="vertex"),
        VaultSnippet(path="Clients/Acme.md", title="Acme", text="Existing client note.", source="vertex"),
    ]
    match = match_from_hits(hits, load_entity_config(vault), vault)
    assert match is not None
    assert match.path == "People/Ron.md"
    assert match.entity_type == "person"


def test_enhance_vertex_beats_local_ron_stem(tmp_path: Path):
    vault = _write_acme_vault(tmp_path)
    (vault / "People").mkdir(exist_ok=True)
    (vault / "People" / "Ron.md").write_text("# Ron\n\nA person note.\n", encoding="utf-8")
    payload = MeetingPayload(
        summary="Talked to Ron last week about the contract.",
        entities=["Ron"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Untitled",
        source="samsung",
        source_uri="gs://bucket/untitled.m4a",
    )
    settings = _enhance_settings()
    settings.vault_rag_data_store = "vault-store"

    def fake_search(**kwargs: object):
        assert "Talked to Ron last week" in str(kwargs.get("query", ""))
        return [
            VaultSnippet(
                path="Clients/Acme.md",
                title="Acme",
                text="Existing client note.",
                source="vertex",
            ),
            VaultSnippet(path="People/Ron.md", title="Ron", text="A person note.", source="vertex"),
        ]

    _, meta = enhance_note(
        payload,
        metadata,
        vault,
        settings=settings,
        searcher=fake_search,
    )
    assert meta.entity_path == "Clients/Acme.md"
    assert meta.entity_type == "client"
    assert meta.needs_entity_review is False


def test_search_query_prefers_summary():
    assert "Talked to Ron last week" in search_query(
        title="Call Untitled",
        summary="Talked to Ron last week.",
    )


def test_match_prefers_folder_hub_over_chat(tmp_path: Path):
    clients = tmp_path / "Clients" / "Acme"
    chats = clients / "Chats"
    chats.mkdir(parents=True)
    (clients / "Acme.md").write_text("# Acme\n\nThe CRM note.\n", encoding="utf-8")
    (chats / "what are acme values.md").write_text("# values chat\n", encoding="utf-8")
    (clients / "2026-09-16-planning.md").write_text("# planning\n", encoding="utf-8")
    cfg = EntityConfig(
        entity_roots=(EntityRoot(path="Clients", entity_type="client"),),
        match_exclude=("Chats",),
    )
    hits = [
        VaultSnippet(
            path="Clients/Acme/Chats/what are acme values.md",
            title="what are acme values",
            text="values chat",
        ),
        VaultSnippet(
            path="Clients/Acme/2026-09-16-planning.md",
            title="planning",
            text="planning",
        ),
    ]
    match = match_from_hits(hits, cfg, tmp_path)
    assert match is not None
    assert match.path == "Clients/Acme/Acme.md"
    assert match.name == "Acme"
    assert match.entity_type == "client"


def test_match_promotes_excluded_chat_to_hub(tmp_path: Path):
    clients = tmp_path / "Clients" / "Acme"
    chats = clients / "Chats"
    chats.mkdir(parents=True)
    (clients / "Acme.md").write_text("# Acme\n", encoding="utf-8")
    (chats / "values.md").write_text("# values\n", encoding="utf-8")
    cfg = EntityConfig(
        entity_roots=(EntityRoot(path="Clients", entity_type="client"),),
        match_exclude=("Chats",),
    )
    hits = [
        VaultSnippet(path="Clients/Acme/Chats/values.md", title="values", text="chat"),
    ]
    match = match_from_hits(hits, cfg, tmp_path)
    assert match is not None
    assert match.path == "Clients/Acme/Acme.md"


def test_match_skips_chat_when_no_hub_exists(tmp_path: Path):
    chats = tmp_path / "Clients" / "Acme" / "Chats"
    chats.mkdir(parents=True)
    (chats / "values.md").write_text("# values\n", encoding="utf-8")
    cfg = EntityConfig(
        entity_roots=(EntityRoot(path="Clients", entity_type="client"),),
        match_exclude=("Chats",),
    )
    hits = [
        VaultSnippet(path="Clients/Acme/Chats/values.md", title="values", text="chat"),
    ]
    assert match_from_hits(hits, cfg, tmp_path) is None


def test_parse_match_exclude():
    cfg = parse_entity_config("match_exclude:\n  - Chats\n  - Clients/Archive\n")
    assert cfg.match_exclude == ("Chats", "Clients/Archive")


def test_match_keeps_nested_note_when_no_hub_file(tmp_path: Path):
    note = tmp_path / "Opportunities" / "1. considering"
    note.mkdir(parents=True)
    (note / "AcmeDeal.md").write_text("# AcmeDeal\n", encoding="utf-8")
    cfg = EntityConfig(entity_roots=(EntityRoot(path="Opportunities", entity_type="opportunity"),))
    hits = [
        VaultSnippet(
            path="Opportunities/1. considering/AcmeDeal.md",
            title="AcmeDeal",
            text="deal",
        ),
    ]
    match = match_from_hits(hits, cfg, tmp_path)
    assert match is not None
    assert match.path == "Opportunities/1. considering/AcmeDeal.md"


