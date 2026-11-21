# Desktop Manual Upload Guide

Use this workflow to upload audio files from your PC (e.g., meeting recordings, exports from other apps) and process them through the full server-side pipeline.

**Recording on Windows with Xbox Game Bar?** Game Bar saves `.mp4`; remux to `.m4a` first, then use this script. Full walkthrough: [Recording methods (clients)](clients/recording-methods.md#xbox-game-bar-windows).

---

## Quick Start (Recommended)

Run the PowerShell helper from the root of the repository. It handles the upload, waits for the server, and pulls the note.

```powershell
.\scripts\upload_voice_desktop.ps1 -LocalPath "C:\path\to\recording.m4a" -Title "Client Review"
```

### Script Parameter Reference

| Parameter | Default | Purpose |
| :--- | :--- | :--- |
| `-LocalPath` | (Required) | Path to the audio file (`.m4a`, `.mp3`, `.wav`, etc.) |
| `-Title` | file stem | Note title. Underscores in the filename become spaces in the title. |
| `-Date` | today | Format: `YYYY-MM-DD`. Drives blob name and note metadata. |
| `-VaultDir` | `$env:VAULT_PATH` | Path to your local vault clone for the `git pull` step. |
| `-Bucket` | `$env:INGEST_BUCKET` | GCS ingest bucket. |
| `-GcpProject` | `$env:GCP_PROJECT` | GCP project id. |

| `-Bucket` | `my-ingest` | Target GCS ingest bucket. |
| `-WaitMinutes` | `10` | Max time to poll for the remote commit. |
| `-NoPull` | off | Upload only; skip the local `git pull`. |
| `-ForceProcess`| off | Manually POST to `/process`. **Skip if Eventarc is active.** |

---

## The Workflow

The pipeline parses the filename to determine the note's date and title.

```text
Local Audio -> GCS (gcloud storage) -> Eventarc Trigger -> Cloud Run (Gemini) -> Git Push -> Local Git Pull
```

### Manual Steps (Without the Script)

If you prefer to run the steps yourself:

1.  **Upload to GCS**:
    ```powershell
    $Date = Get-Date -Format "yyyy-MM-dd"
    $Title = "My_Meeting"
    gcloud storage cp "recording.m4a" "gs://my-ingest/sources/samsung/raw/${Date}_${Title}.m4a"
    ```
2.  **Wait**: Cloud Run transcribes with Gemini (1-5 mins depending on length).
3.  **Fetch & Pull**:
    ```powershell
    cd $env:VAULT_PATH
    git fetch origin main
    git log origin/main --oneline -5  # Check for "ingest: add voice note..."
    git pull origin main
    ```

---

## When to use which path

| Path | Use when |
| :--- | :--- |
| **`upload_voice_desktop.ps1`** | Primary desktop path; production notes in vault via git. |
| **FolderSync** | Mobile recordings. Writes straight to `gs://…/sources/samsung/raw/`. |
| **`process_local_voice.py`** | Dev/spike only; skip git push; need manual prompt injection. |
| **`processor --gcs-uri ...`** | Local CLI testing; writes to `VAULT_PATH`, not git. |

---

## After the note lands (CRM linking)

Transcription lands under `inbox_path` from `entities.yaml` (default `Inbox/Voice Notes`). When Pass 3 is enabled and confidence meets the vault threshold, the pipeline appends a catch-up bullet to the matched entity note and bumps `last_contact`. Low-confidence matches stay in the inbox.

---

## Troubleshooting

-   **413 Payload Too Large**: Cloud Run `/upload` hits a 32MB limit. Long Samsung recordings (40-90MB) **must** use `gcloud storage` or the signed URLs from `/upload-url`.
-   **Duplicate Commits**: Do not call `/process` manually if Eventarc is active.
-   **Blob naming**: Always use `YYYY-MM-DD_Title.m4a`. Avoid phone-style timestamp prefixes (e.g., `2026-08-10_192249_...`) as they make for ugly note titles.
