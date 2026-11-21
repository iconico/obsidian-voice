# Minimal sample vault

A tiny Obsidian layout to try retrieval and write-back without your real CRM.

## Layout

```text
examples/vault-minimal/
├── System/Ingest/          # Pipeline config (templates, entity roots)
├── Clients/                # Sample CRM notes
└── Voice Inbox/            # Created when you run local scripts (gitignored output)
```

Config lives in `System/Ingest/entities.yaml` (`inbox_path`, `note_filename_template`, entity roots, `speakers:`). Speaker cues and profiles are documented in [docs/speakers.md](../../docs/speakers.md).

## Use with local spike

From the repo root (GCP auth + `.env` required):

```powershell
python scripts/spike_samsung_audio.py `
  --local path\to\your-recording.m4a `
  --vault-dir examples/vault-minimal `
  --title "Acme pricing check-in"
```

Point `--vault-dir` at this folder. Pass 2 will retrieve `Clients/Acme Corp.md` when the recording mentions Acme. Pass 3 appends under **What happened** when confidence meets the threshold in `entities.yaml`.

## Not included

- Real audio (use your own `.m4a` or generate a wiring test tone via `scripts/generate_example_audio.py`)
- Vertex AI Search index (local spike uses vault file hydration; full RAG needs [technical setup](../docs/technical-setup.md))
