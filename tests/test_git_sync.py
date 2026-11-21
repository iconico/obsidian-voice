"""Tests for vault git sync."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from src.delivery.git_sync import GitSyncError, VaultGitSync
from src.models import MeetingPayload, NoteMetadata, VoiceTranscriptLine


def test_write_and_push_commits_note(tmp_path: Path):
    sync = VaultGitSync(
        repo_url="git@github.com:your-user/your-vault.git",
        deploy_key="fake-key",
        clone_dir=tmp_path / "vault",
    )
    sync.ensure_clone = MagicMock(return_value=tmp_path / "vault")  # type: ignore[method-assign]
    sync._run_git = MagicMock()  # type: ignore[method-assign]

    payload = MeetingPayload(
        summary="Summary",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-08-04",
        title="Voice 143919",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/file.m4a",
    )

    note_path = sync.write_and_push(payload, metadata)

    assert note_path.name == "2026-08-04 - Samsung - Voice 143919.md"
    assert note_path.exists()
    sync._run_git.assert_any_call("add", "Inbox/Voice Notes/2026-08-04 - Samsung - Voice 143919.md")
    sync._run_git.assert_any_call("push", "origin", "main")


def test_write_and_push_uses_inbox_from_entities(tmp_path: Path):
    vault = tmp_path / "vault"
    cfg = vault / "System" / "Ingest" / "entities.yaml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text("inbox_path: Meetings/Inbox\n", encoding="utf-8")

    sync = VaultGitSync(
        repo_url="git@github.com:your-user/your-vault.git",
        deploy_key="fake-key",
        clone_dir=vault,
    )
    sync.ensure_clone = MagicMock(return_value=vault)  # type: ignore[method-assign]
    sync._run_git = MagicMock()  # type: ignore[method-assign]

    payload = MeetingPayload(
        summary="Summary",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    metadata = NoteMetadata(
        date="2026-08-04",
        title="Voice 143919",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/file.m4a",
    )

    note_path = sync.write_and_push(payload, metadata)

    assert note_path == vault / "Meetings" / "Inbox" / "2026-08-04 - Samsung - Voice 143919.md"
    sync._run_git.assert_any_call("add", "Meetings/Inbox/2026-08-04 - Samsung - Voice 143919.md")


def test_push_markdown_adds_extra_entity_file(tmp_path: Path):
    vault = tmp_path / "vault"
    (vault / "Clients").mkdir(parents=True)
    (vault / "Clients" / "Acme.md").write_text("# Acme\n", encoding="utf-8")
    (vault / "System" / "Ingest").mkdir(parents=True)
    (vault / "System" / "Ingest" / "entities.yaml").write_text(
        "inbox_path: Inbox/Drops\n",
        encoding="utf-8",
    )

    sync = VaultGitSync(
        repo_url="git@github.com:your-user/your-vault.git",
        deploy_key="fake-key",
        clone_dir=vault,
    )
    sync.ensure_clone = MagicMock(return_value=vault)  # type: ignore[method-assign]
    sync._run_git = MagicMock()  # type: ignore[method-assign]
    sync._has_staged_changes = MagicMock(return_value=True)  # type: ignore[method-assign]

    metadata = NoteMetadata(
        date="2026-09-13",
        title="Call Acme",
        source="samsung",
        source_uri="gs://bucket/x.m4a",
    )
    sync.push_markdown(
        "# Voice\n",
        metadata,
        extra_files={"Clients/Acme.md": "# Acme\n\n- catch-up\n"},
    )

    assert (vault / "Clients" / "Acme.md").read_text(encoding="utf-8") == "# Acme\n\n- catch-up\n"
    sync._run_git.assert_any_call(
        "add",
        "Inbox/Drops/2026-09-13 - Samsung - Call Acme.md",
        "Clients/Acme.md",
    )


def test_write_and_push_requires_repo_url():
    sync = VaultGitSync(repo_url="")
    with pytest.raises(GitSyncError, match="VAULT_GIT_URL"):
        sync.write_and_push(
            MeetingPayload(summary="x", transcript=[]),
            NoteMetadata(date="2026-08-04", title="t", source="samsung", source_uri="gs://x"),
        )


def test_write_and_push_retries_after_non_fast_forward(tmp_path: Path):
    sync = VaultGitSync(
        repo_url="git@github.com:your-user/your-vault.git",
        deploy_key="fake-key",
        clone_dir=tmp_path / "vault",
        push_max_attempts=3,
    )
    sync.ensure_clone = MagicMock(return_value=tmp_path / "vault")  # type: ignore[method-assign]

    push_errors = [
        GitSyncError("git push origin main failed: error: failed to push some refs"),
        None,
    ]

    def fake_run_git(*args: str, cwd: Path | None = None) -> MagicMock:  # noqa: ARG001
        if args[:2] == ("push", "origin"):
            err = push_errors.pop(0)
            if err:
                raise err
        return MagicMock(returncode=0)

    sync._run_git = MagicMock(side_effect=fake_run_git)  # type: ignore[method-assign]
    sync._has_staged_changes = MagicMock(return_value=True)  # type: ignore[method-assign]

    payload = MeetingPayload(summary="Summary", transcript=[])
    metadata = NoteMetadata(
        date="2026-08-04",
        title="Voice 143919",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/file.m4a",
    )

    note_path = sync.write_and_push(payload, metadata)

    assert note_path.exists()
    assert sync.ensure_clone.call_count == 3
    push_calls = [c for c in sync._run_git.call_args_list if c.args[:2] == ("push", "origin")]
    assert len(push_calls) == 2


def test_write_and_push_uses_push_lock(tmp_path: Path):
    lock = MagicMock()
    lock.acquire_with_wait.return_value = True
    sync = VaultGitSync(
        repo_url="git@github.com:your-user/your-vault.git",
        deploy_key="fake-key",
        clone_dir=tmp_path / "vault",
        push_lock=lock,
    )
    sync.ensure_clone = MagicMock(return_value=tmp_path / "vault")  # type: ignore[method-assign]
    sync._push_markdown_with_retries = MagicMock(return_value=tmp_path / "note.md")  # type: ignore[method-assign]

    payload = MeetingPayload(summary="Summary", transcript=[])
    metadata = NoteMetadata(
        date="2026-08-04",
        title="Voice 143919",
        source="samsung",
        source_uri="gs://my-ingest/sources/samsung/raw/file.m4a",
    )

    result = sync.write_and_push(payload, metadata)

    assert result == tmp_path / "note.md"
    lock.acquire_with_wait.assert_called_once_with("vault", timeout_seconds=3600.0)
    lock.release.assert_called_once_with("vault")
