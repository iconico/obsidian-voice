"""Stamp entity_path from Vertex hits. Does not walk the vault to guess names."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..models import NoteMetadata
from .entity_config import EntityConfig


@dataclass(frozen=True)
class EntityMatch:
    """One vault note taken from a retrieve hit."""

    path: str
    name: str
    entity_type: str
    confidence: float


class EntityResolver:
    """Pick the CRM hub note from retrieve hits. Chats and side files do not win."""

    def __init__(self, config: EntityConfig, vault_root: str | Path | None = None) -> None:
        self.config = config
        self.vault_root = Path(vault_root) if vault_root else None

    def match(self, hits: list[object]) -> EntityMatch | None:
        """First hub under entity_roots, else first allowed hit, in rank order."""
        if not self.config.entity_roots:
            return None
        found: list[EntityMatch] = []
        for hit in hits:
            path = str(getattr(hit, "path", "") or "").replace("\\", "/")
            if not path:
                continue
            entity_root = next(
                (item for item in self.config.entity_roots if path_under_root(path, item.path)),
                None,
            )
            if entity_root is None:
                continue
            resolved = self._hub_path(path, entity_root.path)
            if path_is_excluded(resolved, self.config.match_exclude):
                continue
            found.append(
                EntityMatch(
                    path=resolved,
                    name=Path(resolved).stem,
                    entity_type=entity_root.entity_type,
                    confidence=0.85,
                )
            )
        if not found:
            return None
        hubs = [item for item in found if self._is_hub(item.path)]
        if hubs:
            return hubs[0]
        return found[0]

    def _hub_path(self, path: str, root_path: str) -> str:
        """If this hit sits in an entity folder that has a same-named hub note, use that."""
        folder, nested = _folder_and_nested(path, root_path)
        if not folder or not nested:
            return path
        hub = f"{root_path}/{folder}/{folder}.md"
        if self.vault_root is not None and (self.vault_root / hub).is_file():
            return hub.replace("\\", "/")
        return path

    def _is_hub(self, path: str) -> bool:
        root = next(
            (item.path for item in self.config.entity_roots if path_under_root(path, item.path)),
            "",
        )
        if not root:
            return False
        folder, nested = _folder_and_nested(path, root)
        if not folder:
            return False
        if not nested:
            return True
        filename, *deeper = nested
        return not deeper and Path(filename).stem.casefold() == folder.casefold()

    def stamp(self, metadata: NoteMetadata, match: EntityMatch | None) -> NoteMetadata:
        return self.apply_match(
            metadata,
            match,
            roots_configured=bool(self.config.entity_roots),
        )

    @staticmethod
    def apply_match(
        metadata: NoteMetadata,
        match: EntityMatch | None,
        *,
        roots_configured: bool,
    ) -> NoteMetadata:
        """Stamp resolve results onto note metadata. Does not create files."""
        if match is None:
            metadata.entity_path = None
            metadata.entity_type = None
            metadata.entity_confidence = None
            metadata.needs_entity_review = roots_configured
            return metadata
        metadata.entity_path = match.path
        metadata.entity_type = match.entity_type
        metadata.entity_confidence = match.confidence
        metadata.needs_entity_review = False
        return metadata


def _folder_and_nested(path: str, root_path: str) -> tuple[str, list[str]]:
    """First folder under the entity root, plus anything after it."""
    rel = path[len(root_path) :].replace("\\", "/").strip("/")
    parts = [part for part in rel.split("/") if part]
    if not parts:
        return "", []
    return parts[0], parts[1:]


def path_under_root(rel_path: str, root_path: str) -> bool:
    """When rel_path is the root folder or a file under it."""
    rel = rel_path.replace("\\", "/").strip("/")
    prefix = root_path.replace("\\", "/").strip("/")
    if not prefix:
        return False
    return rel == prefix or rel.startswith(f"{prefix}/")


def path_is_excluded(rel_path: str, excludes: tuple[str, ...]) -> bool:
    """Prefix match, or a single path segment (e.g. Chats)."""
    rel = rel_path.replace("\\", "/").strip("/")
    parts = rel.split("/")
    for raw in excludes:
        prefix = raw.replace("\\", "/").strip("/")
        if not prefix:
            continue
        if "/" not in prefix and prefix in parts:
            return True
        if rel == prefix or rel.startswith(f"{prefix}/"):
            return True
    return False


def match_from_hits(
    hits: list[object],
    config: EntityConfig,
    vault_root: str | Path | None = None,
) -> EntityMatch | None:
    return EntityResolver(config, vault_root).match(hits)


def attach_entity_metadata(
    metadata: NoteMetadata,
    match: EntityMatch | None,
    *,
    roots_configured: bool,
) -> NoteMetadata:
    return EntityResolver.apply_match(metadata, match, roots_configured=roots_configured)
