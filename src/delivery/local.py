"""Write notes to a local vault directory. Git delivery is VaultGitSync."""

from __future__ import annotations

import logging
from pathlib import Path

from ..models import NoteMetadata
from ..processing.entity_config import EntityConfig

logger = logging.getLogger(__name__)


class LocalVaultDelivery:
    """Dev and spike path: write markdown under vault_path."""

    def __init__(self, vault_path: str | Path, entity_config: EntityConfig) -> None:
        self._vault = Path(vault_path)
        self._config = entity_config

    def vault_root(self) -> Path:
        return self._vault

    def push_markdown(
        self,
        content: str,
        metadata: NoteMetadata,
        extra_files: dict[str, str] | None = None,
    ) -> Path:
        rel = self._config.note_rel_path(metadata)
        path = self._vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        for raw_rel, text in (extra_files or {}).items():
            dest = self._vault / Path(raw_rel.replace("\\", "/"))
            if not dest.is_file():
                logger.info("Skip extra write; missing %s", raw_rel)
                continue
            dest.write_text(text, encoding="utf-8")
        return path
