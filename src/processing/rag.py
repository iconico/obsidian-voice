"""Vault snippets and the default Vertex Retriever."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .entity_resolver import path_is_excluded

logger = logging.getLogger(__name__)

MAX_SNIPPET_CHARS = 8_000
MAX_VERTEX_HITS = 5
MAX_QUERY_CHARS = 800
_SOURCE_URL = re.compile(r"SOURCE_URL:\s+/?(.+)", re.IGNORECASE)
_GCS_VAULT = re.compile(r"(?:gs://[^/]+/)?vault/(.+?)(?:\.txt)?$", re.IGNORECASE)
_WIKILINK = re.compile(r"\[\[(?:[^\]|]+\|)?([^\]]+)\]\]")


def strip_wikilinks(text: str) -> str:
    """Plain text for Vertex queries. `[[Note|Ron]]` becomes `Ron`."""
    return _WIKILINK.sub(r"\1", text).strip()


Searcher = Callable[..., list["VaultSnippet"]]


@dataclass(frozen=True)
class VaultSnippet:
    """One chunk of vault text used to ground the enhance pass."""

    path: str
    title: str
    text: str
    source: str = "local"


class VaultSearcher:
    """Default Retriever: Vertex AI Search. Inject another Retriever to replace this."""

    def __init__(
        self,
        *,
        data_store: str = "",
        project: str = "",
        location: str = "global",
        vault_root: str | Path | None = None,
        exclude: tuple[str, ...] = (),
        searcher: Searcher | None = None,
    ) -> None:
        self.data_store = data_store.strip()
        self.project = project
        self.location = location
        self.vault_root = vault_root
        self.exclude = exclude
        self._backend = searcher

    @staticmethod
    def search_query(
        *,
        title: str = "",
        summary: str = "",
        entities: list[str] | tuple[str, ...] = (),
    ) -> str:
        """Natural-language Vertex query. Summary first; names help; title is last resort."""
        parts: list[str] = []
        summary_text = strip_wikilinks(summary)
        if summary_text:
            parts.append(summary_text[:MAX_QUERY_CHARS])
        names = [
            strip_wikilinks(name.strip())
            for name in entities
            if name.strip()
        ]
        name_part = " ".join(dict.fromkeys(names))
        if name_part:
            parts.append(name_part)
        elif not parts:
            title_text = strip_wikilinks(title)
            if title_text:
                parts.append(title_text[:MAX_QUERY_CHARS])
        return " ".join(parts).strip()

    def query(self, text: str) -> list[VaultSnippet]:
        store = self.data_store
        query = text.strip()
        if not store or not query:
            return []
        try:
            run = self._backend or search_vertex
            hits = run(
                query=query,
                data_store=store,
                project=self.project,
                location=self.location,
                vault_root=self.vault_root,
            )
        except Exception:
            logger.exception("Vertex Search failed; no snippets")
            return []
        return _without_excluded(hits, self.exclude)


def search_query(
    *,
    title: str = "",
    summary: str = "",
    entities: list[str] | tuple[str, ...] = (),
) -> str:
    return VaultSearcher.search_query(title=title, summary=summary, entities=entities)


def query_vault(
    *,
    query: str,
    data_store: str = "",
    vault_root: str | Path | None = None,
    exclude: tuple[str, ...] = (),
    project: str = "",
    location: str = "global",
    searcher: Searcher | None = None,
) -> list[VaultSnippet]:
    return VaultSearcher(
        data_store=data_store,
        project=project,
        location=location,
        vault_root=vault_root,
        exclude=exclude,
        searcher=searcher,
    ).query(query)


def serving_config_name(data_store: str, project: str, location: str) -> str:
    """Accept a data store id or a full Discovery Engine resource name."""
    store = data_store.strip().strip("/")
    if "/servingConfigs/" in store:
        return store
    if "/dataStores/" in store:
        return f"{store}/servingConfigs/default_search"
    if not project:
        raise ValueError("Vertex Search needs a project id or number")
    return (
        f"projects/{project}/locations/{location}/collections/default_collection"
        f"/dataStores/{store}/servingConfigs/default_search"
    )


def search_vertex(
    *,
    query: str,
    data_store: str,
    project: str = "",
    location: str = "global",
    vault_root: str | Path | None = None,
) -> list[VaultSnippet]:
    """Query Discovery Engine and map hits to vault-relative snippets."""
    from google.api_core.client_options import ClientOptions
    from google.cloud import discoveryengine_v1 as discoveryengine

    serving = serving_config_name(data_store, project, location)
    options = None
    if location and location != "global":
        options = ClientOptions(api_endpoint=f"{location}-discoveryengine.googleapis.com")
    client = discoveryengine.SearchServiceClient(client_options=options)
    request = discoveryengine.SearchRequest(
        serving_config=serving,
        query=query,
        page_size=MAX_VERTEX_HITS,
        content_search_spec=discoveryengine.SearchRequest.ContentSearchSpec(
            snippet_spec=discoveryengine.SearchRequest.ContentSearchSpec.SnippetSpec(
                return_snippet=True,
            ),
        ),
    )
    snippets: list[VaultSnippet] = []
    for result in client.search(request):
        snippet = snippet_from_vertex_result(result, vault_root=vault_root)
        if snippet is not None:
            snippets.append(snippet)
        if len(snippets) >= MAX_VERTEX_HITS:
            break
    logger.info("Vertex Search returned %d snippet(s) for %r", len(snippets), query)
    return snippets


def snippet_from_vertex_result(
    result: object,
    *,
    vault_root: str | Path | None = None,
) -> VaultSnippet | None:
    """Parse a Discovery Engine SearchResult into a vault snippet."""
    document = getattr(result, "document", None)
    if document is None and isinstance(result, dict):
        document = result.get("document", result)
    if document is None:
        return None

    struct = _as_dict(getattr(document, "derived_struct_data", None))
    if not struct:
        struct = _as_dict(getattr(document, "derivedStructData", None))
    if not struct and isinstance(document, dict):
        struct = _as_dict(document.get("derivedStructData") or document.get("derived_struct_data"))

    text = _extractive_text(struct)
    link = str(struct.get("link") or struct.get("uri") or "")
    name = str(getattr(document, "name", "") or (document.get("name") if isinstance(document, dict) else ""))
    doc_id = str(getattr(document, "id", "") or (document.get("id") if isinstance(document, dict) else ""))
    path = path_from_vertex_fields(link=link, name=name, doc_id=doc_id, text=text)
    if not path:
        return None
    return hydrate_snippet(path, text, vault_root=vault_root, source="vertex")


def path_from_vertex_fields(
    *,
    link: str = "",
    name: str = "",
    doc_id: str = "",
    text: str = "",
) -> str:
    """Turn a GCS uri, SOURCE_URL line, or document id into a vault-relative .md path."""
    for raw in (link, name, doc_id, text):
        if not raw:
            continue
        source_url = _SOURCE_URL.search(raw)
        if source_url:
            return _as_md_path(source_url.group(1))
        gcs = _GCS_VAULT.search(raw.replace("\\", "/"))
        if gcs:
            return _as_md_path(gcs.group(1))
    return ""


def hydrate_snippet(
    path: str,
    text: str,
    *,
    vault_root: str | Path | None = None,
    source: str = "vertex",
) -> VaultSnippet:
    """Prefer the live vault file when present so enhance sees full note text."""
    title = Path(path).stem
    if vault_root:
        local = Path(vault_root) / path
        if local.is_file():
            return VaultSnippet(
                path=path.replace("\\", "/"),
                title=local.stem,
                text=local.read_text(encoding="utf-8")[:MAX_SNIPPET_CHARS],
                source=source,
            )
    return VaultSnippet(
        path=path.replace("\\", "/"),
        title=title,
        text=(text or "")[:MAX_SNIPPET_CHARS],
        source=source,
    )


def _without_excluded(
    hits: list[VaultSnippet],
    exclude: tuple[str, ...],
) -> list[VaultSnippet]:
    ranked: list[VaultSnippet] = []
    seen: set[str] = set()
    for snippet in hits:
        path = snippet.path.replace("\\", "/")
        if path_is_excluded(path, exclude):
            continue
        key = path.casefold()
        if key in seen:
            continue
        seen.add(key)
        ranked.append(snippet)
    return ranked


def _as_md_path(raw: str) -> str:
    path = raw.strip().lstrip("/").replace("\\", "/")
    if path.endswith(".txt"):
        path = path[: -len(".txt")] + ".md"
    if not path.endswith(".md"):
        path = f"{path}.md"
    return path


def _extractive_text(struct: dict[str, object]) -> str:
    snippets = struct.get("snippets")
    if isinstance(snippets, list) and snippets:
        first = snippets[0]
        if isinstance(first, dict) and first.get("snippet"):
            return str(first["snippet"])
        snippet = getattr(first, "snippet", None)
        if snippet:
            return str(snippet)
    for key in ("extractive_answers", "extractive_segments"):
        items = struct.get(key)
        if not isinstance(items, list):
            continue
        chunks: list[str] = []
        for item in items:
            content = item.get("content") if isinstance(item, dict) else getattr(item, "content", None)
            if content:
                chunks.append(str(content))
        if chunks:
            return "\n\n".join(chunks)
    content = struct.get("structContent") or struct.get("content")
    return str(content) if content else ""


def _as_dict(value: object) -> dict[str, object]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if hasattr(value, "items"):
        return dict(value.items())
    return {}
