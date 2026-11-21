"""Clone your-obsidian-vault, write voice notes, and push to GitHub."""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import Settings, get_settings
from ..models import MeetingPayload, NoteMetadata
from ..processing.entity_config import EntityConfig
from ..processing.generator import generate_obsidian_note

if TYPE_CHECKING:
    from ..ports import ClaimLock

logger = logging.getLogger(__name__)


class GitSyncError(Exception):
    """Raised when a git operation fails."""


class VaultGitSync:
    """Shallow-clone the vault repo, commit a note, and push to main."""

    def __init__(
        self,
        *,
        repo_url: str | None = None,
        branch: str | None = None,
        deploy_key: str | None = None,
        clone_dir: Path | None = None,
        git_user_name: str | None = None,
        git_user_email: str | None = None,
        push_lock: ClaimLock | None = None,
        push_lock_name: str = "vault",
        push_lock_timeout_seconds: float | None = None,
        push_max_attempts: int | None = None,
        settings: Settings | None = None,
    ) -> None:
        cfg = settings or get_settings()
        self.repo_url = repo_url if repo_url is not None else cfg.vault_git_url
        self.branch = branch or cfg.vault_git_branch
        self.deploy_key = deploy_key if deploy_key is not None else cfg.github_deploy_key
        self.clone_dir = Path(clone_dir or cfg.vault_clone_dir)
        self.git_user_name = git_user_name or cfg.git_user_name
        self.git_user_email = git_user_email or cfg.git_user_email
        self._push_lock = push_lock
        self._push_lock_name = push_lock_name
        self._push_lock_timeout_seconds = (
            push_lock_timeout_seconds
            if push_lock_timeout_seconds is not None
            else cfg.git_push_lock_timeout_seconds
        )
        self._push_max_attempts = (
            push_max_attempts if push_max_attempts is not None else cfg.git_push_max_attempts
        )
        self._settings = cfg
        self._key_file: Path | None = None

    def vault_root(self) -> Path:
        """Cloned vault path. Creates the clone on first use."""
        return self.ensure_clone()

    def write_and_push(self, payload: MeetingPayload, metadata: NoteMetadata) -> Path:
        """Write a note into the cloned vault and push to GitHub."""
        if not self.repo_url:
            msg = "VAULT_GIT_URL is required for git sync"
            raise GitSyncError(msg)
        vault_dir = self.ensure_clone()
        content = generate_obsidian_note(
            payload,
            metadata,
            vault_root=vault_dir,
            note_template_path=self._settings.ingest_note_template_path,
        )
        return self.push_markdown(content, metadata)

    def push_markdown(
        self,
        content: str,
        metadata: NoteMetadata,
        extra_files: dict[str, str] | None = None,
    ) -> Path:
        """Commit pre-rendered markdown into the cloned vault and push to GitHub."""
        if not self.repo_url:
            msg = "VAULT_GIT_URL is required for git sync"
            raise GitSyncError(msg)

        if self._push_lock is None:
            return self._push_markdown_with_retries(content, metadata, extra_files)

        if not self._push_lock.acquire_with_wait(
            self._push_lock_name,
            timeout_seconds=self._push_lock_timeout_seconds,
        ):
            msg = f"Timed out waiting for vault git push lock ({self._push_lock_name})"
            raise GitSyncError(msg)

        try:
            return self._push_markdown_with_retries(content, metadata, extra_files)
        finally:
            self._push_lock.release(self._push_lock_name)

    def _push_markdown_with_retries(
        self,
        content: str,
        metadata: NoteMetadata,
        extra_files: dict[str, str] | None = None,
    ) -> Path:
        """Pull, write, commit, and push with rebase retries on non-fast-forward."""
        extras = extra_files or {}
        for attempt in range(1, self._push_max_attempts + 1):
            vault_dir = self.ensure_clone()
            cfg = EntityConfig.load(vault_dir, self._settings.ingest_entities_vault_path)
            rel_path = cfg.note_rel_path(metadata)
            commit_message = f"ingest: add voice note {rel_path.name}"
            note_path = vault_dir / rel_path
            note_path.parent.mkdir(parents=True, exist_ok=True)
            note_path.write_text(content, encoding="utf-8")

            extra_rels: list[str] = []
            for raw_rel, text in extras.items():
                extra_rel = Path(raw_rel.replace("\\", "/"))
                extra_path = vault_dir / extra_rel
                extra_path.parent.mkdir(parents=True, exist_ok=True)
                extra_path.write_text(text, encoding="utf-8")
                extra_rels.append(extra_rel.as_posix())

            self._run_git("config", "user.name", self.git_user_name)
            self._run_git("config", "user.email", self.git_user_email)
            self._run_git("add", rel_path.as_posix(), *extra_rels)

            if self._has_staged_changes():
                self._run_git("commit", "-m", commit_message)
            elif note_path.read_text(encoding="utf-8") != content:
                msg = f"Vault note exists but content differs: {rel_path.as_posix()}"
                raise GitSyncError(msg)

            try:
                self._run_git("push", "origin", self.branch)
                logger.info("Pushed note to %s: %s", self.repo_url, rel_path)
                return note_path
            except GitSyncError as exc:
                if attempt >= self._push_max_attempts or not self._is_retryable_push_error(exc):
                    raise
                logger.warning(
                    "Vault git push failed (attempt %d/%d), rebasing: %s",
                    attempt,
                    self._push_max_attempts,
                    exc,
                )

        msg = f"Vault git push failed after {self._push_max_attempts} attempts"
        raise GitSyncError(msg)

    def ensure_clone(self) -> Path:
        """Return a local vault checkout, cloning or updating as needed."""
        self._ensure_deploy_key()
        if (self.clone_dir / ".git").is_dir():
            self._run_git("fetch", "origin", self.branch)
            self._run_git("checkout", self.branch)
            self._run_git("pull", "--rebase", "origin", self.branch)
            return self.clone_dir

        self.clone_dir.parent.mkdir(parents=True, exist_ok=True)
        if self.clone_dir.exists():
            msg = f"Clone path exists but is not a git repo: {self.clone_dir}"
            raise GitSyncError(msg)

        self._run_git(
            "clone",
            "--depth",
            "1",
            "--branch",
            self.branch,
            self.repo_url,
            str(self.clone_dir),
            cwd=self.clone_dir.parent,
        )
        return self.clone_dir

    def _ensure_deploy_key(self) -> None:
        if self._key_file or not self.deploy_key:
            return
        key_dir = Path(tempfile.mkdtemp(prefix="vault-git-key-"))
        self._key_file = key_dir / "id_ed25519"
        self._key_file.write_text(self.deploy_key.strip() + "\n", encoding="utf-8")
        self._key_file.chmod(0o600)

    def _has_staged_changes(self) -> bool:
        result = self._git(*("diff", "--cached", "--quiet"), check=False)
        return result.returncode != 0

    @staticmethod
    def _is_retryable_push_error(exc: GitSyncError) -> bool:
        message = str(exc).lower()
        return any(
            token in message
            for token in (
                "failed to push",
                "non-fast-forward",
                "fetch first",
                "rejected",
                "could not read",
            )
        )

    def _run_git(self, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return self._git(*args, cwd=cwd, check=True)

    def _git(
        self,
        *args: str,
        cwd: Path | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        if self._key_file:
            key = self._key_file.as_posix()
            env["GIT_SSH_COMMAND"] = (
                f'ssh -i "{key}" -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null'
            )

        workdir = cwd or self.clone_dir
        result = subprocess.run(  # noqa: S603
            ["git", *args],
            cwd=workdir,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        if check and result.returncode != 0:
            stderr = result.stderr.strip() or result.stdout.strip()
            msg = f"git {' '.join(args)} failed: {stderr}"
            raise GitSyncError(msg)
        return result
