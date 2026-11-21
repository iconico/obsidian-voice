# Technical Setup & Deployment

This guide covers the one-time GCP infrastructure setup and environment configuration required to run the Obsidian Ingest Pipeline.

---

## GCP One-Time Setup

Use placeholders below (`your-project-id`, `my-ingest`). Replace them with your own project and globally unique bucket names.

### 0. Terraform (recommended)

From `terraform/`:

```powershell
cp terraform.tfvars.example terraform.tfvars
terraform init
terraform apply
```

This creates buckets, Artifact Registry, the ingest service account, IAM, and empty Secret Manager shells. It does not deploy Cloud Run. Details: [terraform/README.md](../terraform/README.md).

If you prefer the CLI, continue with the steps below.

### 1. Artifact Registry

```powershell
gcloud artifacts repositories create my-ingest `
  --repository-format=docker `
  --location=us-east1 `
  --project=your-project-id
```

### 2. Service Account

Create `my-ingest@your-project-id.iam.gserviceaccount.com` with roles:
- Cloud Run Admin
- Cloud Build Editor
- Secret Manager Secret Accessor
- Storage Object Admin (on `my-ingest` and `my-vault-rag`)
- Discovery Engine Editor (Viewer does not include `servingConfigs.search`)

Also grant **Cloud Trace Agent** (`roles/cloudtrace.agent`) so Cloud Run can export OpenTelemetry spans.

Grant the service account permission to **sign GCS upload URLs** (required for `/upload-url`):

```powershell
.\scripts\setup_upload_iam.ps1
```

### 3. GCS Buckets

```powershell
gcloud storage buckets create gs://my-ingest --project=your-project-id --location=us-east1
gcloud storage buckets create gs://my-vault-rag --project=your-project-id --location=us-east1
```

| Bucket | Purpose |
| :--- | :--- |
| `my-ingest` | Shared ingest landing zone — `sources/{adapter}/raw/` |
| `my-vault-rag` | Vault markdown corpus for Vertex AI Search |

### 4. Secret Manager

```powershell
echo -n "Bearer YOUR_TOKEN" | gcloud secrets create plaud-bearer-token --data-file=- --project=your-project-id
echo -n "YOUR_GEMINI_KEY"  | gcloud secrets create gemini-api-key     --data-file=- --project=your-project-id
# Phone upload key: .\scripts\setup_upload_secret.ps1  → upload-api-key secret
```

---

## GitHub Actions Secrets

To enable automated deployment via GitHub Actions, set the following secrets in your repository (**Settings > Secrets and variables > Actions**):

| Secret | Example Value |
| :--- | :--- |
| `INGEST_PIPELINE_GCP_SA_KEY` | JSON key for your service account |
| `GCP_PROJECT_ID` | `your-project-id` |
| `GCP_SERVICE_ACCOUNT` | `my-ingest@your-project-id.iam.gserviceaccount.com` |
| `GIT_USER_EMAIL` | `you@example.com` |
| `INGEST_BUCKET` | `my-ingest-bucket` |
| `VAULT_RAG_GCS_BUCKET` | `my-vault-rag` |
| `VAULT_RAG_DATA_STORE` | Vertex Search data store id (empty = local match only) |
| `VAULT_RAG_LOCATION` | `global` |
| `GCP_PROJECT_NUMBER` | Project number for Discovery Engine paths |
| `VAULT_GIT_URL` | SSH URL of the vault repo Cloud Run pushes to |

---

## Deployment

One script: [`scripts/deploy.ps1`](../scripts/deploy.ps1). It runs Ruff (warnings only), pytest (must pass), then Cloud Build.

```powershell
pip install -r requirements-dev.txt
pre-commit install   # optional; ruff does not block commits
.\scripts\deploy.ps1 -SkipDeploy   # lint + tests
.\scripts\deploy.ps1               # lint + tests + Cloud Build (needs gcloud auth)
```

PRs and pushes run lint + tests. Push to `main` then deploys via [`.github/workflows/deploy.yml`](../.github/workflows/deploy.yml) only after those checks pass.

Create a GitHub Environment named **`production`** (Settings → Environments) and turn on **required reviewers**. The deploy job uses that environment so a push to `main` cannot ship to Cloud Run without approval. Repo secrets still work; you can move deploy secrets onto the environment if you want them off the default Actions secret list.

Cloud Run is **authenticated**. Eventarc and Cloud Scheduler invoke it with a service account that has `roles/run.invoker`. Platform `/health` probes still work. After the first authenticated deploy, run [`scripts/setup_eventarc.sh`](../scripts/setup_eventarc.sh) so the trigger SA can call `/process`. Manual `/process` calls need an identity token (`gcloud auth print-identity-token`).

### Failed-folder alert (optional)

```powershell
.\scripts\setup_failed_alert.ps1 -Project your-project-id
```

Creates a log metric on `Moved failed blob` and an alert policy. Add a notification channel when you want email/SMS.

### Cloud Run Environment

`GCP_PROJECT` and `INGEST_BUCKET` are **required**. `VAULT_GIT_URL` is required on Cloud Run (the process exits at startup if missing). Placeholder `your-project-id` is treated as unset.

| Variable / Secret | Description |
| :--- | :--- |
| `GCP_PROJECT` | Required. Real project ID, not `your-project-id` |
| `INGEST_BUCKET` | Required. GCS landing-zone bucket |
| `VAULT_RAG_GCS_BUCKET` | `my-vault-rag` |
| `VAULT_RAG_DATA_STORE` | Vertex Search data store id. Empty = local matched note only |
| `VAULT_RAG_LOCATION` | `global` |
| `GCP_PROJECT_NUMBER` | Preferred project number for Discovery Engine |
| `ENHANCE_ENABLED` | `true` |
| `APPEND_ENABLED` | `true` |
| `SPEAKER_RESOLVE_ENABLED` | `true` |
| `GEMINI_MODEL` | `gemini-3.5-flash` (see [Gemini model](#gemini-model) below) |
| `GEMINI_LOCATION` | `global` (cheapest Vertex endpoint; 3.x Flash is not in `us-central1`) |
| `GEMINI_API_KEY` | Optional secret: `gemini-api-key` — when set, uses AI Studio instead of Vertex |
| `UPLOAD_API_KEY` | Secret: `upload-api-key` |
| `GITHUB_DEPLOY_KEY` | Secret: `github-deploy-key` (for vault git push) |

---

## Gemini model

Production defaults to **Vertex AI** (`gemini-3.5-flash` on `global`). Local dev can use **AI Studio** by setting `GEMINI_API_KEY`.

| Model | Location | Notes |
| :--- | :--- | :--- |
| `gemini-3.5-flash` | `global` | **Production default.** Better native-audio diarization than Flash-Lite. |
| `gemini-3.5-flash-lite` | `global` | Cheaper 3.x option if cost matters more than turn splitting. |

3.x Flash models (`gemini-3.5-flash` and newer) are not available in single regions such as `us-central1`. Use `global` (cheapest) or `us` / `eu` if you need residency. `us` costs 10% more than `global`.

To override production:
```powershell
gcloud run services update my-ingest --region=us-east1 `
  --update-env-vars="GEMINI_MODEL=gemini-3.5-flash,GEMINI_LOCATION=global"
```


---

## Cloud Scheduler (Optional)

To trigger the Plaud poller every 15 minutes:

```powershell
gcloud scheduler jobs create http plaud-poll `
  --location=us-east1 `
  --schedule="*/15 * * * *" `
  --uri="https://YOUR_SERVICE_URL/poll" `
  --http-method=POST `
  --oidc-service-account-email=my-ingest@your-project-id.iam.gserviceaccount.com `
  --project=your-project-id
```

---

## RAG & Vault Context

The pipeline injects vault context via **Vertex AI Search** when `VAULT_RAG_DATA_STORE` is set. Empty means filename resolve + the local matched note only.

### Private Vertex Search app

Create a **new** unstructured Search data store for this vault. Do not reuse a public or blog index.

1. Data store: `GENERIC`, `SOLUTION_TYPE_SEARCH`, `CONTENT_REQUIRED`.
2. Search engine on that store (standard tier is enough).
3. Import the **entire** prefix `gs://YOUR_VAULT_RAG_BUCKET/vault/**` so folders you add later are included on the next import.
4. Set `VAULT_RAG_DATA_STORE` to the data store id (Cloud Run + local `.env`). Discovery Engine paths prefer `GCP_PROJECT_NUMBER`.
5. Keep inbox dumps out of the GCS ingest script, and list inbox under `rag_exclude` so query-time RAG still drops them.

### Pinned Ingest Context (`System/Ingest/Context.md`)

A short markdown file in your vault. `## Spelling` is heard-name hints for Pass 1. `## Pass 1` is tape-only synthesis (no wikilinks, no folders). `## Pass 2` is the vault-grounded rewrite. Vertex Search retrieves situational notes from the Pass 1 summary; this file stays the global spelling/synthesis fallback.

| Env var | Default | Purpose |
| :--- | :--- | :--- |
| `INGEST_CONTEXT_VAULT_PATH` | `System/Ingest/Context.md` | Path relative to vault root |
| `INGEST_ENTITIES_VAULT_PATH` | `System/Ingest/entities.yaml` | Entity roots + RAG exclude lists |
| `INGEST_NOTE_TEMPLATE_PATH` | `System/Ingest/note.md` | Voice-note body; missing file uses `prompts/note.md` |
| `INGEST_SYSTEM_INSTRUCTIONS_PATH` | `System/Ingest/prompts/system_instructions.md` | Optional Pass 2 voice override |
| `ENHANCE_ENABLED` | `true` | Rewrite overview from vault snippets after Pass 1 |
| `APPEND_ENABLED` | `true` | Patch the existing entity note after enhance. Vault must opt in via `append:` in entities.yaml. |
| `SPEAKER_RESOLVE_ENABLED` | `true` | Remap Speaker N after Pass 1. See [speakers.md](speakers.md). |
| `VAULT_RAG_DATA_STORE` | (empty) | Vertex Search data store id; empty uses the local matched note |
| `VAULT_RAG_LOCATION` | `global` | Discovery Engine location |
| `GCP_PROJECT_NUMBER` | (empty) | Preferred project number for Discovery Engine paths |
| `VOCABULARY_HINTS` | (empty) | Comma-separated fallback hints |

Create `System/Ingest/entities.yaml` in your vault. No file means Pass 1 only (no resolve, no append, no speaker remap). Exclude your inbox folder so raw voice dumps are not retrieved as context. Add `append:` to opt in to CRM write-back. Speaker cues and profiles: [speakers.md](speakers.md).

```yaml
create_entities: false
inbox_path: "Inbox/Voice Inbox"
note_filename_template: "{date} - {source_title} - {title}.md"
entity_roots:
  - path: Clients
    type: client
  - path: People
    type: person
append:
  heading: What happened
  min_confidence: 0.85
match_exclude:
  - Chats
speakers:
  recorder_name: ""
  link_people: true
  update_profiles: false
  people_types:
    - person
  known_people: []
  solo_max_seconds: 180
  cues:
    self_id:
      confidence: 0.92
      patterns:
        - "I'm {name}"
        - "my name is {name}"
        - "this is {name}"
    addressed:
      confidence: 0.84
      patterns:
        - "thanks, {name}"
    handoff:
      confidence: 0.8
      patterns:
        - "over to {name}"
        - "over to you, {name}"
  profiles:
    monologue:
      expected: 1
      title_tokens:
        - memo
    phone_call:
      expected: 2
    client_meeting:
      expected: 3
    site_visit:
      expected: 5
      prefer_chirp: true
      title_tokens:
        - site visit
    group_meeting:
      expected: 6
      prefer_chirp: true
      min_speakers: 4
      title_tokens:
        - all hands
        - standup
rag_exclude:
  - Inbox
```

`inbox_path` is the full vault-relative folder for new notes (not forced under `Inbox/`).  
`note_filename_template` placeholders: `{date}`, `{source}`, `{source_title}`, `{title}`.  
Legacy `inbox_folder: Voice Inbox` still means `Inbox/Voice Inbox`.
`match_exclude` drops those paths from `entity_path` (a folder name matches any path segment). A hit under `Clients/Acme/` still resolves to `Clients/Acme/Acme.md` when that hub file exists.
`speakers.recorder_name` is a roster prior (usually the phone owner). Calendar attendees later go on the same `speaker_hints` slot. `link_people` attaches an existing People note path; `update_profiles` stays off so the pipeline does not write attributes back onto People files.
`speakers.profiles` owns meeting types: expected speaker count, Chirp bias, and filename tokens. `cues` owns intro / thanks / handoff phrases (`{name}` is the capture). `people_types` says which `entity_roots` types may link a People note. The engine has no built-in `site_visit` table or English "I'm {name}" list.

When `append:` is present and the entity confidence meets the threshold, the pipeline appends a dated bullet under the named heading, bumps `last_contact` in frontmatter, and wikilinks back to the voice note. Same voice note twice is a no-op. Missing `append:` or `APPEND_ENABLED=false` keeps the pipeline inbox-only.

The bullet template lives at `System/Ingest/append.md` (falls back to `prompts/append.md`):

```markdown
- **{date}**: {highlight} [[{voice_note}]]
```

---

## Success Metrics

| Metric | Target |
| :--- | :--- |
| **Zero-Touch** | No manual file handling between recording and reading the note. |
| **Data Sovereignty** | 100% ownership of raw audio (GCS) and transcripts (Git). |
| **Contextual IQ** | Summaries reference past meetings and project milestones via RAG. |
| **Turnaround** | Note in vault within ~3 minutes of recording ending. |
