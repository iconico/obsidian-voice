# FolderSync: Android Audio Upload to GCS

**Phone upload.** FolderSync one-way syncs Samsung Voice Recorder to GCS. Eventarc then runs Cloud Run. Do not POST recordings through the ingest API.

---

## 1. GCP Setup (One-time)

### Automated Setup
Run the following PowerShell script from your local repository to generate HMAC keys:

```powershell
.\scripts\setup_foldersync_gcs.ps1
```

This script grants `roles/storage.objectCreator` and saves HMAC keys to `.env.foldersync` (gitignored).

### Manual Alternative
Or run the CLI command directly:
```powershell
gcloud storage hmac create my-ingest@your-project-id.iam.gserviceaccount.com --project=your-project-id
```

---

## 2. Configure FolderSync Account (Phone)

1.  Install [FolderSync](https://play.google.com/store/apps/details?id=dk.tacit.android.foldersync.lite) on your Android device.
2.  Go to **Accounts** → **+** → choose **S3 Compatible**.
    *   *Critical: Do NOT use the native "Google Cloud Storage" account type, as it does not support HMAC keys.*
3.  Enter the credentials from `.env.foldersync`:
    *   **Access key ID**: `FOLDERSYNC_GCS_ACCESS_KEY`
    *   **Secret access key**: `FOLDERSYNC_GCS_SECRET`
    *   **Server address**: `storage.googleapis.com/my-ingest`
    *   **Use path-style access**: **ON** (Required for GCS)
    *   **Region**: `us-east1`

---

## 3. Configure the Folder Pair

| Setting | Value |
| :--- | :--- |
| **Sync type** | **To remote** (One-way upload) |
| **Local folder** | `/storage/emulated/0/Recordings/Voice recorder/` |
| **Remote folder** | `sources/samsung/raw` |
| **Schedule** | Every 15 minutes (or Instant Sync if Premium) |
| **Connection** | Wi‑Fi only (Recommended) |
| **Filter** (Premium) | `*.m4a`, `*.meta.json` |

---

## 4. Optional sidecars

Location tagging is not shipped. FolderSync can still upload a `{file-name}.meta.json` next to the audio if you add one later; the pipeline ignores unknown sidecars.

---

## 5. Verify & Security

1.  **Sync**: Tap **Sync** in FolderSync.
2.  **Verify**: Check GCS:
    ```powershell
    gcloud storage ls gs://my-ingest/sources/samsung/raw/
    ```
3.  **Security**: HMAC keys are like passwords. Store them only in `.env.foldersync` or a password manager. Rotate if exposed:
    ```powershell
    gcloud storage hmac delete ACCESS_KEY_ID --project=your-project-id
    ```
