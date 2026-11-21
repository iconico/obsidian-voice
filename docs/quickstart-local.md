# Quickstart: process one recording locally

Try the pipeline on a single `.m4a` before you deploy Cloud Run, Eventarc, and FolderSync.

**Time:** ~30 minutes if you already have a GCP project with Vertex AI enabled.  
**Cost:** One recording is usually pennies. See [GCP cost estimates](gcp-costs.md).

---

## Prerequisites

- Python 3.11+
- [Google Cloud SDK](https://cloud.google.com/sdk) authenticated: `gcloud auth application-default login`
- A GCP project with Vertex AI API enabled
- One voice memo (`.m4a` or `.wav`)

---

## 1. Clone and install

```powershell
git clone https://github.com/iconico/obsidian-voice.git
cd obsidian-voice
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
cp .env.example .env
```

Edit `.env`:

```env
GCP_PROJECT=your-project-id
GEMINI_MODEL=gemini-3.5-flash
GEMINI_LOCATION=global
```

---

## 2. See the target output (no GCP yet)

Browse [example output](examples/README.md) for sanitized before/after notes.    
Clone the sample vault: [examples/vault-minimal/](../examples/vault-minimal/).

---

## 3. Run the spike CLI

Uses the same Gemini native-audio path as production, writing markdown to disk.

```powershell
python scripts/spike_samsung_audio.py `
  --local C:\path\to\your-recording.m4a `
  --vault-dir examples/vault-minimal `
  --title "Acme pricing check-in" `
  --output-dir outputs
```

Check `outputs/` for the generated note. If the recording mentions **Acme Corp** and confidence is high enough, Pass 3 can append to `examples/vault-minimal/Clients/Acme Corp.md` when you run the full processor path on Cloud Run. The spike CLI focuses on transcription + vault-grounded summary.

To print JSON instead of writing files:

```powershell
python scripts/spike_samsung_audio.py --local your.m4a --no-vault
```

---

## 4. Wiring test (no speech)

Prove upload paths without burning Gemini tokens:

```powershell
python scripts/generate_example_audio.py
```

Upload the tone to GCS only if you already have a bucket (see [technical setup](technical-setup.md)).

---

## Next steps

| Goal | Guide |
|------|--------|
| Phone auto-sync + git push | [FolderSync setup](foldersync-setup.md) then [technical setup](technical-setup.md) |
| Bulk desktop upload | [Manual desktop upload](manual-desktop-upload.md) |
| Full production deploy | [Technical setup & deployment](technical-setup.md) |

---

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `403` / permission denied on Vertex | Enable Vertex AI API; confirm `gcloud auth application-default login` uses the right project |
| Empty grounding / no wikilinks | Use `--vault-dir examples/vault-minimal` and mention client names from `Clients/` |
| Schema / `examples` error | Redeploy latest main; see [troubleshooting](troubleshooting.md) |
