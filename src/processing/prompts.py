"""Repo and vault prompt files. Python only fills named placeholders."""

from __future__ import annotations

from pathlib import Path

from .note_template import fill_named
from .rag import VaultSnippet

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"
SYSTEM_INSTRUCTIONS_PATH = PROMPTS_DIR / "system_instructions.md"


class PromptLibrary:
    """Load and fill markdown prompts from the repo, with optional vault overrides."""

    def __init__(self, prompts_dir: Path | None = None) -> None:
        self.prompts_dir = prompts_dir or PROMPTS_DIR

    def load(self, name: str) -> str:
        path = self.prompts_dir / f"{name}.md"
        if not path.is_file():
            raise FileNotFoundError(f"Missing prompt file: {path}")
        return path.read_text(encoding="utf-8")

    def fill(self, template: str, **values: str) -> str:
        return fill_named(template, values)

    def format_snippets(self, snippets: list[VaultSnippet] | tuple[VaultSnippet, ...]) -> str:
        return "\n\n".join(
            f"### {snippet.title} (`{snippet.path}`)\n\n{snippet.text}" for snippet in snippets
        )

    def system_instructions(
        self,
        vault_root: str | Path | None = None,
        relative_path: str = "System/Ingest/prompts/system_instructions.md",
    ) -> str:
        if vault_root:
            path = Path(vault_root) / relative_path
            if path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text
        if SYSTEM_INSTRUCTIONS_PATH.is_file():
            return SYSTEM_INSTRUCTIONS_PATH.read_text(encoding="utf-8")
        return "Ground the rewrite in the transcript and vault snippets. Use [[wikilinks]]."


_LIBRARY = PromptLibrary()


def load_prompt(name: str) -> str:
    return _LIBRARY.load(name)


def fill_prompt(template: str, **values: str) -> str:
    return _LIBRARY.fill(template, **values)


def format_vault_snippets(snippets: list[VaultSnippet] | tuple[VaultSnippet, ...]) -> str:
    return _LIBRARY.format_snippets(snippets)


def load_system_instructions(
    vault_root: str | Path | None = None,
    relative_path: str = "System/Ingest/prompts/system_instructions.md",
) -> str:
    return _LIBRARY.system_instructions(vault_root, relative_path)


def make_gemini_client(settings: object) -> object:
    from ..adapters.gemini import GeminiLanguageModel

    return GeminiLanguageModel(settings).client()  # type: ignore[arg-type]
