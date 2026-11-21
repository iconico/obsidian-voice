"""Tests for Vertex vault snippet retrieve."""

from pathlib import Path

from src.processing.rag import (
    hydrate_snippet,
    path_from_vertex_fields,
    query_vault,
    search_query,
    serving_config_name,
    snippet_from_vertex_result,
)


def test_empty_data_store_returns_nothing():
    snippets = query_vault(query="Talked to Ron last week.", data_store="")
    assert snippets == []


def test_search_query_uses_summary_not_token_bag():
    query = search_query(
        title="Call Untitled",
        summary="Talked to Ron last week about the contract.",
        entities=["Ron"],
    )
    assert "Talked to Ron last week" in query
    assert "Untitled" not in query


def test_vertex_hits_keep_rank_and_skip_inbox(tmp_path: Path):
    related = tmp_path / "People" / "Pat.md"
    related.parent.mkdir(parents=True)
    related.write_text("# Pat\n\nWorks at Acme.\n", encoding="utf-8")
    (tmp_path / "Clients").mkdir()
    (tmp_path / "Clients" / "Acme.md").write_text("# Acme\n", encoding="utf-8")

    def fake_search(**kwargs: object):
        assert "Talked to Ron" in str(kwargs.get("query", ""))
        return [
            hydrate_snippet("Inbox/Voice Inbox/old.md", "Old dump", vault_root=tmp_path),
            hydrate_snippet("People/Pat.md", "Works at Acme", vault_root=tmp_path),
            hydrate_snippet("Clients/Acme.md", "duplicate", vault_root=tmp_path),
        ]

    snippets = query_vault(
        query="Talked to Ron last week about Acme.",
        data_store="vault-store",
        vault_root=tmp_path,
        exclude=("Inbox",),
        searcher=fake_search,
    )
    assert [s.path for s in snippets] == ["People/Pat.md", "Clients/Acme.md"]
    assert snippets[0].source == "vertex"
    assert "Works at Acme" in snippets[0].text


def test_vertex_without_local_match_still_returns_hits(tmp_path: Path):
    note = tmp_path / "Clients" / "Acme.md"
    note.parent.mkdir(parents=True)
    note.write_text("# Acme\n", encoding="utf-8")

    def fake_search(**_kwargs: object):
        return [hydrate_snippet("Clients/Acme.md", "hit", vault_root=tmp_path)]

    snippets = query_vault(
        query="acme",
        data_store="vault-store",
        vault_root=tmp_path,
        searcher=fake_search,
    )
    assert snippets[0].path == "Clients/Acme.md"


def test_vertex_failure_returns_nothing():
    def boom(**_kwargs: object):
        raise RuntimeError("nope")

    snippets = query_vault(query="acme", data_store="vault-store", searcher=boom)
    assert snippets == []


def test_path_from_vertex_fields():
    assert (
        path_from_vertex_fields(link="gs://bucket/vault/Clients/Acme.txt")
        == "Clients/Acme.md"
    )
    assert (
        path_from_vertex_fields(text="SOURCE_URL: /People/Pat.md\ncompany: Pat")
        == "People/Pat.md"
    )


def test_snippet_from_vertex_result_dict():
    result = {
        "document": {
            "derivedStructData": {
                "link": "gs://bucket/vault/Clients/Acme.txt",
                "snippets": [{"snippet": "Existing client note."}],
            }
        }
    }
    snippet = snippet_from_vertex_result(result)
    assert snippet is not None
    assert snippet.path == "Clients/Acme.md"
    assert snippet.source == "vertex"
    assert "Existing client note" in snippet.text


def test_serving_config_name_accepts_id_or_resource():
    assert serving_config_name("my-store", "123", "global").endswith(
        "/dataStores/my-store/servingConfigs/default_search"
    )
    assert (
        serving_config_name(
            "projects/123/locations/global/collections/default_collection/dataStores/my-store",
            "",
            "global",
        )
        == "projects/123/locations/global/collections/default_collection/dataStores/my-store/servingConfigs/default_search"
    )
