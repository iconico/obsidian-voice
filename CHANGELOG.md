# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versioning follows [SemVer](https://semver.org/).

## [Unreleased]

### Changed

- The shared recording orchestrator is `VoiceProcessor` in `src/processing/voice_processor.py`. It is not a Samsung adapter.
- The shared landing prefix is `sources/voice`. Note titles use the source label `Voice`. Processing guards are `MIN_AUDIO_BYTES` and `SKIP_SEEN_CHECK`.

### Added

- Script supervisor after seating: leftover labels, missed seats, walk-ins, `speaker_review` on the note.
- Overlapping Pass 1a chunks stitch speaker labels across seams (`src/processing/audio_chunk.py`).
- `scripts/retry_failed_voice.ps1` moves a `failed/` object back to `raw/` for Eventarc.
- [docs/speakers.md](docs/speakers.md): vault cues, known people, supervisor rules.
- Vault-owned `inbox_path` and `note_filename_template` in `entities.yaml` (legacy `inbox_folder` still maps to `Inbox/{folder}`).
- [docs/gcp-costs.md](docs/gcp-costs.md): per-meeting estimates from Vertex Flash-Lite rates ($0.30/$2.50 per 1M) and 32 audio tokens/s; Vertex Search General tier 10k free queries/mo.
- Star-ready docs: [docs/examples/](docs/examples/) (sanitized before/after), [examples/vault-minimal/](examples/vault-minimal/), [docs/quickstart-local.md](docs/quickstart-local.md), [docs/assets/social-preview.svg](docs/assets/social-preview.svg).
- README restructure: hook-first, cost table, who-for/not-for, mermaid architecture, tiered quick start.
- **Entity append**: After enhance, the pipeline appends a dated catch-up bullet to the existing CRM note and bumps `last_contact`. Vault opt-in via `append:` in `entities.yaml`. Idempotent (same voice note wikilink skips). Never creates a new entity file.
- `prompts/append.md` and vault `System/Ingest/append.md` bullet template with `{date}`, `{highlight}`, `{voice_note}` placeholders.
- `APPEND_ENABLED` env var + `_APPEND_ENABLED` Cloud Build substitution.
- `AppendConfig` in `entity_config.py` with `min_confidence`, `heading`, `last_contact_field`, `template_path`.
- `git_sync.push_markdown` accepts `extra_files` so the entity patch and voice note land in the same commit.
- Discovery Engine IAM: `roles/discoveryengine.editor` (Viewer does not include `servingConfigs.search`).
- **Speaker roster**: After Pass 1, remap `Speaker N` from a candidate roster (recorder prior, heard names, optional calendar hints). Unnamed speakers stay `Speaker N`. Existing People notes can attach `person_path` and attributes; files are never created. `update_profiles` stays off.

### Changed

- Speaker names can come from the notes Vertex already retrieved (`People/` files, `contact_name`, person aliases, two-word wikilinks on the matched entity). That search runs before seating. A misheard surname loses to the one trusted person with the same first name.
- Seating reads those retrieved notes and the recording title. A person written anywhere in the notes can be seated when the dialogue matches. A global known person who is absent from the notes, the title, and the words spoken is not seated.
- Seating is one model call. It gets the recording title, the notes Vertex already retrieved, and the full transcript. Cue phrases are not applied, so "this is it" cannot become a speaker named It. A new name is adopted only when the notes or the title contain it. A global known person who is absent from the notes, the title, and the words spoken is not seated.
- Speaker seating and the script supervisor use `thinking_level=minimal` and an 8192-token output cap. Gemini counts thoughts against `max_output_tokens`, so the old 2048 cap with medium thinking cut the JSON off mid-string and left every label unmapped. A cut-off response is retried once. If it is still cut off, finished rows are kept and the incomplete row is dropped.
- GitHub Actions: lint/test on every PR; deploy is a separate `production` environment job on `main`.
- Cloud Run deploy uses `--no-allow-unauthenticated`. Eventarc needs `roles/run.invoker` (see `scripts/setup_eventarc.sh`).
- `SKIP_SEEN_CHECK` defaults to `false` (dedupe). Set `true` only when replaying the same blob path.
- Cloud Build sets `SPEAKER_RESOLVE_ENABLED` with the other pass flags.
- Split Pass 1 into **1a** (native-audio transcript only) and **1b** (text extraction of summary, decisions, actions, and entities).
- `prompts/pass1.md`: added negative constraints and turn-separation rules to prevent multi-speaker run-ons in Pass 1 transcript JSON.
- Default `GEMINI_MODEL` is `gemini-3.5-flash` (was `gemini-3.5-flash-lite`) for native-audio diarization.

- Desktop upload helper and docs use `gcloud storage` instead of `gsutil` (Google drops bundled `gsutil` after March 2027).
- Unreadable CRM frontmatter is skipped instead of aborting ingest.
- Recording profiles, phrase cues, people-root types, and the solo duration gate live in vault `speakers:`, not in Python.
- Entity resolve prefers the folder hub (`Clients/Acme/Acme.md`) over chats or side notes. Vault `match_exclude` (e.g. `Chats`) never becomes `entity_path`.
- Ports in `src/ports.py`: `Retriever`, `LanguageModel`, `Transcriber`, `ObjectStore`, `SeenState`, `ClaimLock`, `VaultDelivery`. GCS, Vertex, Gemini, and git are default adapters, not the framework.
- Pass pipeline is object-based: `PromptLibrary`, `VaultSearcher`, `Grounder`, `Enhancer`, `NoteRenderer`, `EntityAppender`, `EntityResolver`. `VoiceProcessor` composes one shared set per run. Module functions remain as thin aliases for tests and scripts.
- Shared prompt helpers live on `PromptLibrary`. Pass 2 user prompt is `prompts/enhance.md`.
- `Context.md` is now per-pass: `## Pass 1` (tape only) and `## Pass 2` (vault rewrite). The line-filter that stripped wikilink rules from a shared Synthesis block is gone.
- Local scripts (`process_local_voice.py`, `spike_samsung_audio.py`, `upload_voice_desktop.ps1`) read project/vault settings from `.env` instead of hardcoded personal paths.
- Default Pass 2 system prompt is neutral (override in vault `system_instructions.md`).
- Default inbox path is `Inbox/Voice Notes` (no emoji).
- License changed from GPLv3 to [FSL-1.1-ALv2](LICENSE) (Fair Source). Self-host and contribute freely; competing commercial hosted services require a [commercial license](COMMERCIAL.md). Each version becomes Apache 2.0 two years after release.
- **Filename is a spelling hint only**: `build_grounding_pack` no longer queries Vertex with the title. Retrieval comes from names heard in the recording (preflight) or the Pass 1 summary (Pass 2). This fixed the "Test RAG" filename returning unrelated hits.
- `merge_pack_with_pass1` re-queries when Pass 1 names are missing from the stuffed notes.
- Terraform `main.tf` updated from `discoveryengine.viewer` to `discoveryengine.editor`.
- Public-repo governance: `CONTRIBUTING.md`, `SECURITY.md`, issue and PR templates.
- Lint and test live in the existing `CI & Deploy` workflow (no second Actions run).
- Pre-commit hook and Dev Container for local development.
- Terraform module for GCS buckets, Artifact Registry, the ingest service account, and Secret Manager shells.
- Vault-visible failure notes when Gemini or delivery fails, instead of logs-only errors.
- Safe example fixture generator (`scripts/generate_example_audio.py`).
- README license badge and footer match `LICENSE`.
- Deploy workflow no longer treats lint as optional.
- Voice-note headings and Pass 2 voice load from the vault when present (`System/Ingest/note.md`, optional `system_instructions.md`). Missing files keep the repo defaults.
- Pass 1 can stuff retrieved vault notes (preflight names or Pass 1 summary) so transcript spellings come from the live CRM note.

## [1.0.0] - 2026-09-09

### Added

- Samsung GCS ingest path with Eventarc, Gemini native audio, and Git vault delivery.
- FolderSync HMAC setup and desktop `gsutil` upload helper.
- Dedup, claim locks, pending notes, and `failed/` dead-letter handling.
