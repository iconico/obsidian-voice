"""Central configuration via pydantic-settings."""

from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_PLACEHOLDER_PROJECT = "your-project-id"


class Settings(BaseSettings):
    """Load configuration from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    gcp_project: str = Field(description="GCP project ID")
    ingest_bucket: str = Field(description="GCS ingest landing-zone bucket")
    samsung_ingest_prefix: str = "sources/samsung"
    plaud_ingest_prefix: str = "sources/plaud"
    upload_default_source: str = "samsung"
    upload_api_key: str = ""
    upload_signed_url_expiry_minutes: int = 30
    vault_git_url: str = Field(
        default="",
        description="SSH git URL for vault delivery. Required on Cloud Run.",
    )
    vault_git_branch: str = "main"
    vault_path: str = "vault"
    vault_clone_dir: str = "/tmp/your-vault"
    github_deploy_key: str = ""
    git_user_name: str = "Obsidian Ingest"
    git_user_email: str = "your-email@example.com"
    plaud_bearer_token: str = ""
    plaud_api_base: str = "https://api.plaud.ai"
    gemini_model: str = "gemini-3.5-flash"
    gemini_location: str = "global"
    gemini_api_key: str = ""
    vocabulary_hints: str = ""
    ingest_context_vault_path: str = "System/Ingest/Context.md"
    ingest_entities_vault_path: str = "System/Ingest/entities.yaml"
    ingest_note_template_path: str = "System/Ingest/note.md"
    ingest_system_instructions_path: str = "System/Ingest/prompts/system_instructions.md"
    gcp_project_number: str = ""
    vault_rag_data_store: str = ""
    vault_rag_location: str = "global"
    enhance_enabled: bool = True
    append_enabled: bool = True
    speaker_resolve_enabled: bool = True
    samsung_min_audio_bytes: int = 50_000
    samsung_skip_seen_check: bool = False
    git_push_lock_timeout_seconds: float = 3600.0
    git_push_max_attempts: int = 5
    audio_chunk_seconds: int = 10 * 60
    audio_overlap_seconds: int = 60
    audio_single_max_seconds: int = 12 * 60
    audio_preflight_seconds: int = 60
    port: int = 8080

    def missing_required(self, *, cloud_run: bool | None = None) -> list[str]:
        """Return env names that are empty or still placeholders."""
        on_cloud = os.environ.get("K_SERVICE") is not None if cloud_run is None else cloud_run
        missing: list[str] = []
        if not self.gcp_project.strip() or self.gcp_project.strip() == _PLACEHOLDER_PROJECT:
            missing.append("GCP_PROJECT")
        if not self.ingest_bucket.strip():
            missing.append("INGEST_BUCKET")
        if on_cloud and not self.vault_git_url.strip():
            missing.append("VAULT_GIT_URL")
        return missing

    def require_runtime(self) -> None:
        """Fail fast when Cloud Run (or explicit check) is missing critical config."""
        missing = self.missing_required()
        if missing:
            msg = f"Missing required config: {', '.join(missing)}"
            raise ValueError(msg)

    def source_prefix_for(self, name: str) -> str:
        """Map adapter name to GCS prefix, e.g. samsung → sources/samsung."""
        env_key = f"{name.upper().replace('-', '_')}_INGEST_PREFIX"
        override = os.environ.get(env_key)
        if override:
            return override.strip("/")

        known = {
            "samsung": self.samsung_ingest_prefix,
            "plaud": self.plaud_ingest_prefix,
        }
        if name in known:
            return known[name].strip("/")
        return f"sources/{name}"


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
