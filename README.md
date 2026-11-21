# Obsidian Voice

**Your CRM is already in Obsidian.** Obsidian Voice listens to your voice memos, retrieves the right vault note, writes a structured inbox entry, and appends the catch-up back onto your client file.

[![CI](https://github.com/iconico/obsidian-voice/actions/workflows/deploy.yml/badge.svg)](https://github.com/iconico/obsidian-voice/actions/workflows/deploy.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![License: FSL-1.1-ALv2](https://img.shields.io/badge/license-FSL--1.1--ALv2-blue.svg)](LICENSE)
[![Tests: 203](https://img.shields.io/badge/tests-203%20passed-brightgreen.svg)](tests/)

[Quickstart (local)](docs/quickstart-local.md) · [Recording methods](docs/clients/recording-methods.md) · [Xbox Game Bar](docs/clients/game-bar.md) · [See example output](docs/examples/) · [Full deploy](docs/technical-setup.md)

<!-- Uncomment when demo.gif exists: ![Demo: voice memo to vault write-back](docs/assets/demo.gif) -->

---

## See it work

**You record:** a client call, 1:1, or post-meeting voice memo, from a Samsung phone, Xbox Game Bar, a Mac, an iPhone, or a file you already have

| Step | Result |
|------|--------|
| Pass 1 + 2 | [Voice inbox note](docs/examples/sample-voice-note-output.md) with summary, actions, transcript |
| Pass 3 | [Acme Corp note](docs/examples/sample-entity-after.md) gets a dated catch-up bullet; `last_contact` bumps |

Compare [before](docs/examples/sample-entity-before.md) → [after](docs/examples/sample-entity-after.md). All sanitized; no real client data.

Try the sample vault: [examples/vault-minimal/](examples/vault-minimal/).

---

## Who this is for

- Obsidian users who **record meetings** (meetings, calls, in-person, site visits) and want structured notes without a second app
- People comparing this to **Granola, Plaud, Otter, Fireflies, Fathom, Read.ai, or Krisp** but who want summaries in *their* vault with **no monthly SaaS fee** (pay-per-use GCP only)
- Teams and solos who already track clients and projects in Obsidian and want **write-back** to those notes after a meeting
- Anyone who wants **data sovereignty**: raw audio in your GCS, markdown in your Git repo

---

## Cost

**No monthly SaaS fee.** You pay GCP for usage. Full breakdown: **[GCP cost estimates](docs/gcp-costs.md)**.

| | Obsidian Voice | Typical meeting SaaS |
|--|-----------------|----------------------|
| **Software fee** | $0/mo | ~$10–20/mo per seat (Granola, Otter, Fireflies, Plaud cloud, etc.) |
| **Per 30-min meeting** | ~$0.08–0.13 (Gemini + infra) | Included in subscription |
| **Fixed GCP baseline** | ~$0–2/mo idle infra; Vertex Search usually **$0** on [General tier](docs/gcp-costs.md#vertex-ai-search-how-this-is-actually-billed) (10k free queries + 10 GiB/mo) | N/A (their cloud) |

Variable cost scales with how long your recordings are. Gemini transcription is the main cost. Short memos are pennies; a 30-minute call is usually **about $0.10** on the default Flash model. See [docs/gcp-costs.md](docs/gcp-costs.md) for Search math and monthly scenarios.

---

## Why this beats the commercial options

Granola, Otter, Fireflies, and Plaud search *their* meetings. They paste a summary into a database they own. You still copy the good bits into your own notes by hand, or MCP into *their* database.

Obsidian Voice does the opposite. It retrieves the note you already keep, rewrites the voice drop against those facts, and appends the catch-up back onto the same file. No second meeting database. No subscription.

|                         | Obsidian Voice                                                                                      | Granola                                 | Plaud                              |
| ----------------------- | --------------------------------------------------------------------------------------------------- | --------------------------------------- | ---------------------------------- |
| **Data ownership**      | Raw audio in your GCS, markdown in your Git repo. Delete the cloud and keep everything.             | Cloud-hosted transcripts. Export = CSV. | Cloud-hosted. MCP Salesforce push. |
| **Retrieval target**    | Your vault: opportunities, clients, people, network notes. The CRM you already run the business on. | Their meeting database.                 | Their recording index.             |
| **Write-back**          | Appends a dated catch-up to the entity note, bumps `last_contact`, wikilinks back.                  | Nothing; you copy/paste.                | Pushes a row into Salesforce.      |
| **Transcript fidelity** | Gemini listens to the raw audio, no STT step. Spelling comes from the vault note it retrieved.      | STT then summarize.                     | STT then summarize.                |
| **Cost model**          | Pay-per-use GCP. No SaaS subscription. [Estimates](docs/gcp-costs.md).                              | ~$19/mo per seat.                       | Hardware + ~$10/mo cloud.          |
| **Extensibility**       | Fair Source (FSL-1.1-ALv2). Fork, self-host, contribute. Becomes Apache 2.0 after two years.        | Closed platform.                        | Closed platform.                   |

---

## Features

- **Native Multimodal AI**: Gemini 3.5 Flash processes audio directly on Vertex (no lossy speech-to-text step).
- **Vault-Grounded Retrieval**: Vertex AI Search finds the notes you already have. The enhanced overview cites real facts from your CRM, not hallucinated company stats.
- **CRM Write-Back**: High-confidence entity matches auto-append a catch-up bullet and bump `last_contact`. Low confidence stays in the inbox for triage.
- **Vault-Owned Configuration**: Note templates, append bullets, entity roots, and spelling hints all live in your vault, not in the Python code.
- **Speaker roster**: Remap `Speaker N` from vault cues, known people, and an editorial review pass. Unnamed labels stay `Speaker N`. See [docs/speakers.md](docs/speakers.md).
- **Long recordings**: Overlapping chunks, then a stitch that unifies speaker labels across seams.
- **Automatic Wikilinking**: Mentioned entities link to your vault (`[[Acme Corp]]`, `[[Sarah Chen]]`).
- **Event-Driven Cloud Run**: GCS Eventarc triggers processing. No polling, no cron.
- **Atomic Git Delivery**: SSH push with concurrency locking and rebase retries. Two recordings at the same time do not clobber each other.
- **Several recorders, one pipeline**: Samsung Voice Recorder via FolderSync, Xbox Game Bar, a Mac, an iPhone (Voice Memos or a Phone call recording), or a file already on disk. After the audio is in GCS, the passes are the same. See [Recording methods](docs/clients/recording-methods.md).
- **Desktop tools**: PowerShell helpers for Windows uploads, vault sync, and failed-blob retry. Mac and iPhone files upload with `gcloud storage cp`.
- **Idempotent**: Same recording processed twice does not duplicate the note or the entity append.
- **203 tests**: Processors, grounding, speakers, chunk stitch, git sync, upload paths.

---

## Architecture

```mermaid
flowchart LR
  subgraph source [Sources]
    Samsung[Samsung Voice Recorder]
    GameBar[Xbox Game Bar]
    Mac[Mac]
    iPhone[iPhone]
    File[File already on disk]
  end
  subgraph ingest [Ingest]
    Upload[Upload]
    GCS[(GCS bucket)]
  end
  subgraph process [Process]
    CR[Cloud Run FastAPI]
    Gemini[Gemini 3.5 Flash]
    Vertex[Vertex AI Search]
  end
  subgraph deliver [Deliver]
    Git[GitHub vault repo]
    Obs[Obsidian]
  end
  Samsung -->|FolderSync| GCS
  GameBar --> Upload
  Mac --> Upload
  iPhone --> Upload
  File --> Upload
  Upload --> GCS
  GCS -->|Eventarc| CR
  CR --> Gemini
  CR --> Vertex
  Gemini --> CR
  Vertex --> CR
  CR -->|SSH push| Git
  Git -->|pull| Obs
```

**Ports and default adapters (swap any adapter without touching the pass objects):**

```mermaid
flowchart LR
  SP[SamsungProcessor]
  OS[ObjectStore]
  SS[SeenState]
  CL[ClaimLock]
  TR[Transcriber]
  RT[Retriever]
  LM[LanguageModel]
  VD[VaultDelivery]
  GR[Grounder]
  SR[SpeakerResolver]
  EN[Enhancer]
  NR[NoteRenderer]
  EA[EntityAppender]
  SP --> OS
  SP --> SS
  SP --> CL
  SP --> TR
  SP --> GR
  SP --> SR
  SP --> EN
  SP --> NR
  SP --> EA
  SP --> VD
  GR --> RT
  SR --> LM
  EN --> LM
  EN --> GR
```

Every source in the diagram above is handled by `SamsungProcessor` once the object is in GCS. Default adapters: `GcsObjectStore`, `GcsSeenState`, `GcsClaimLock`, `NativeAudioTranscriber`, `VaultSearcher` (Vertex), `GeminiLanguageModel`, `VaultGitSync` / `LocalVaultDelivery`. Ports live in `src/ports.py`. Git and GCS are options.

**Pipeline Gemini calls:**

| Pass          | What happens                                                                                                                     |
| ------------- | -------------------------------------------------------------------------------------------------------------------------------- |
| **Preflight** | Extract names from the first 60s (short clips skip this).                                                                        |
| **Pass 1a**   | Native-audio transcript only. Vault notes stuffed for spelling. Chunked listen; no summary in this call.                         |
| **Pass 1b**   | Text-only notes from the stitched transcript: summary, decisions, actions, topics, entities.                                     |
| **Pass 1.5**  | Speaker roster + script supervisor. Remap labels; leftover junk and missed seats get an editorial pass.                          |
| **Pass 2**    | Rewrite the overview using the transcript summary + Vertex snippets. Stamp `entity_path`.                                        |
| **Pass 3**    | Append a catch-up bullet to the entity note. Bump `last_contact`.                                                                |

---

## Quick start

Pick your path:

| Tier | Time | Guide |
|------|------|--------|
| **See the output** | 2 min | [docs/examples/](docs/examples/) |
| **Process one file locally** | ~30 min | [docs/quickstart-local.md](docs/quickstart-local.md) |
| **Full zero-touch pipeline** | Half day | [docs/technical-setup.md](docs/technical-setup.md) + [FolderSync](docs/foldersync-setup.md) |

Production path:

1. **Deploy infrastructure**: [Technical setup](docs/technical-setup.md) (Terraform recommended). Local: `.\scripts\deploy.ps1`.
2. **Pick a recorder**: [Samsung + FolderSync](docs/foldersync-setup.md), [Xbox Game Bar](docs/clients/game-bar.md), [Mac](docs/clients/mac.md), [iPhone](docs/clients/iphone.md), or [a file you already have](docs/manual-desktop-upload.md).
3. **Record and read**: Within a few minutes of the audio landing in GCS, the summary and transcript show up in your vault. High-confidence matches update the CRM note.

---

## Recording methods

Capture workflows live in **[docs/clients/recording-methods.md](docs/clients/recording-methods.md)**. Same pipeline for all of them; only the **source device** changes.

| Method | Typical use |
|--------|-------------|
| [Samsung + FolderSync](docs/foldersync-setup.md) | Phone voice memos, zero-touch sync |
| [Xbox Game Bar (Windows)](docs/clients/game-bar.md) | Teams / Meet / Zoom on PC: system audio + mic, no meeting bot |
| [Mac](docs/clients/mac.md) | A meeting on the Mac, or a voice note at the desk |
| [iPhone](docs/clients/iphone.md) | Voice Memos in the room, or a Phone app call recording |
| [Desktop upload](docs/manual-desktop-upload.md) | Files already on disk (`.m4a`, `.wav`, …) |

**PC calls (Game Bar), short version:** click the meeting window, press **Win + Alt + R**, then follow [Record a call with Xbox Game Bar](docs/clients/game-bar.md). The file lands in `%USERPROFILE%\Videos\Captures\` as `.mp4`. Remux it to `.m4a` and upload with `upload_voice_desktop.ps1`.

**Mac:** [Record on a Mac](docs/clients/mac.md). **iPhone:** [Record on an iPhone](docs/clients/iphone.md).

More methods will be added to the clients doc over time.

---

## Tech stack

| Component         | Technology                                                 |
| ----------------- | ---------------------------------------------------------- |
| **Vault**         | [Obsidian](https://obsidian.md/) + Git                     |
| **Cloud**         | Google Cloud Platform (GCP)                                |
| **LLM**           | Gemini 3.5 Flash on Vertex (multimodal + Vertex AI Search) |
| **Compute**       | Cloud Run (Serverless Python 3.11)                         |
| **Storage**       | Google Cloud Storage (GCS)                                 |
| **Orchestration** | Eventarc (GCS Trigger) + Cloud Scheduler                   |
| **Quality**       | Ruff, Pytest, mypy, OpenTelemetry (Cloud Trace)            |

---

## Project structure

```text
.
├── src/
│   ├── main.py              # FastAPI entrypoint (/process, /health, /upload-url)
│   ├── adapters/            # Source Logic: Samsung, Plaud (Backburner)
│   ├── processing/          # AI Logic: Native audio & Markdown generation
│   ├── delivery/            # Hand-off: SSH Git sync to Obsidian
│   └── storage/             # State: GCS deduplication & locking
├── examples/vault-minimal/  # Sample CRM vault for local spikes
├── docs/examples/           # Sanitized before/after output
├── scripts/                 # Deploy, desktop upload, failed-blob retry
├── prompts/                 # Pass 1 / preflight / Pass 2 prompts + default note.md + append.md
├── terraform/               # GCS, IAM, Artifact Registry, Secret Manager shells
├── docs/                    # Deep Dives: FolderSync, Technical Setup, Manual Desktop
│   └── clients/             # Game Bar, Mac, iPhone, recording index
└── tests/                   # Robust test suite for processors and audio logic
```

---

## Roadmap

| Feature                            | Status    | Details                                                                                                |
| ---------------------------------- | --------- | ------------------------------------------------------------------------------------------------------ |
| **Pass 1: Native Audio**           | ✅ Shipped | Chunking + Gemini 1a transcript (audio) then 1b notes (text). No STT intermediate.                     |
| **Vault Git Delivery**             | ✅ Shipped | Atomic SSH push with concurrency locking and rebase retries.                                           |
| **Desktop Upload**                 | ✅ Shipped | `upload_voice_desktop.ps1` for bulk PC recordings.                                                     |
| **Vault-Owned Templates**          | ✅ Shipped | Note body, prompts, and system instructions loaded from vault. Missing files use repo defaults.        |
| **Vertex-First Retrieval**         | ✅ Shipped | Summary query to Vertex AI Search. Hydrate live `.md` files. No filename walk, no stem-token guessing. |
| **Pass 2: Vault-Grounded Enhance** | ✅ Shipped | Rewrite overview using retrieved snippets. Wikilink entities.                                          |
| **Pass 3: Entity Append**          | ✅ Shipped | Append catch-up to the existing CRM note. Bump `last_contact`. Idempotent.                             |
| **Speaker roster**                 | ✅ Shipped | Vault cues, known people, People-file attach, script supervisor. See [docs/speakers.md](docs/speakers.md). |
| **Voice-print diarization**        | Later     | Optional Chirp / voice library for rooms the roster cannot name.                                       |
| **Calendar attendees**             | Later     | Fill the same speaker-hint slot from a calendar adapter.                                               |
| **Location stamp**                 | Later     | Tag home vs site visit from a location source.                                                         |

---

## Deep dives and guides

- [GCP cost estimates](docs/gcp-costs.md): per-meeting and monthly ballparks vs meeting SaaS.
- [Quickstart: one recording locally](docs/quickstart-local.md): try Gemini + vault grounding before full deploy.
- [Example output](docs/examples/): sanitized inbox note and CRM write-back.
- [Minimal sample vault](examples/vault-minimal/): fake clients for local spikes.
- [Technical setup and deployment](docs/technical-setup.md): one-time GCP infrastructure, Terraform, and GitHub secrets.
- [Recording methods](docs/clients/recording-methods.md): Samsung, Game Bar, Mac, iPhone, and desktop upload.
- [FolderSync (Android)](docs/foldersync-setup.md): background sync for Samsung Voice Recorder.
- [Xbox Game Bar](docs/clients/game-bar.md), [Mac](docs/clients/mac.md), [iPhone](docs/clients/iphone.md): record on those devices, then upload.
- [Manual desktop upload](docs/manual-desktop-upload.md): bulk PC uploads via PowerShell.
- [Speaker roster](docs/speakers.md): cues, known people, supervisor pass, note fields.
- [Troubleshooting](docs/troubleshooting.md): GCS, Gemini, failed/, and sync issues.
- [Plaud adapter (backburner)](docs/plaud-adapter.md): unofficial API integration details.
- [Contributing](CONTRIBUTING.md): local setup, lint, tests, PR rules.
- [Commercial use](COMMERCIAL.md): self-host vs competing hosted services.
- [Security](SECURITY.md): how to report vulnerabilities privately.
- [Changelog](CHANGELOG.md): shipped vs unreleased changes.

---

## Vault configuration

Everything that shapes the output lives in your vault, not in Python:

| Vault file                                     | Purpose                                                               |
| ---------------------------------------------- | --------------------------------------------------------------------- |
| `System/Ingest/Context.md`                     | Spelling hints plus separate Pass 1 and Pass 2 synthesis rules.       |
| `System/Ingest/entities.yaml`                  | Entity roots, inbox path, append rules, `match_exclude`, speaker cues and profiles. |
| `System/Ingest/note.md`                        | Voice-note body template (`{summary}`, `{transcript}`, etc.).         |
| `System/Ingest/append.md`                      | Catch-up bullet template (`{date}`, `{highlight}`, `{voice_note}`).   |
| `System/Ingest/prompts/system_instructions.md` | Optional Pass 2 system prompt override.                               |

Missing any of these? The pipeline keeps working with repo defaults. No vault file is required for Pass 1.

---

## Attribution and inspiration

This pipeline draws from and is inspired by these open-source blueprints:

- **Core Orchestration**: Inspired by [DevDizzle/whisper-multimodal-pipeline](https://github.com/DevDizzle/whisper-multimodal-pipeline).
- **Prompts**: Strategic distillations adapted from [CopperSunDev/brasstranscripts-ai-prompts](https://github.com/CopperSunDev/brasstranscripts-ai-prompts) ([BrassTranscripts](https://brasstranscripts.com/)).
- **Infrastructure**: Cloud Run / Terraform deployment patterns; see also [iconico/linkedin-ai-persona-server](https://github.com/iconico/linkedin-ai-persona-server).

---

## License

[FSL-1.1-ALv2](LICENSE) (Fair Source). Self-host, fork, and contribute freely. Competing commercial hosted services require a [commercial license](COMMERCIAL.md). Each version becomes [Apache 2.0](http://www.apache.org/licenses/LICENSE-2.0) two years after release. Built for private use, refined for the community.
