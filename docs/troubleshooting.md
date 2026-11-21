# Troubleshooting & Lessons Learned

This document captures edge cases, performance limits, and configuration pitfalls discovered during the development and use of the Obsidian Ingest Pipeline.

---

## Performance & Limits

### 32 MB Cloud Run Body Limit
The standard Cloud Run `/upload` endpoint has a **32 MB** body size limit. Most long-form Samsung recordings (30-60 minutes) exceed this, often hitting 40-90 MB. 
- **Solution**: Use **FolderSync** on the phone or **`gcloud storage`** / `upload_voice_desktop.ps1` on the desktop. Those write straight to GCS. Do not POST large `.m4a` files through Cloud Run `/upload`.

---

## Common Issues

### Duplicate Git Commits
If you upload a file to GCS and *then* manually call the `/process` endpoint while an Eventarc trigger is active, you will get two concurrent transcription jobs and two duplicate git commits.
- **Solution**: Rely on Eventarc for production. Only call `/process` manually if you are debugging and have disabled the trigger.

### "Blob Too Small"
The pipeline rejects files under **50 KB** (configurable via `SAMSUNG_MIN_AUDIO_BYTES`). This is to prevent hallucinated meeting notes from empty or corrupted audio files that are sometimes created during phone sync/rename operations.

### Gemini model 404 (upload works, no vault note)
Symptom: Cloud Run logs show `404 NOT_FOUND` for the model.

Cause: The model is not available in that Vertex location. 3.x Flash (`gemini-3.5-flash` and newer) is only on `us`, `eu`, and `global`, not `us-central1`.

Fix: Check [Vertex locations](https://docs.cloud.google.com/gemini-enterprise-agent-platform/resources/locations) and update:

```powershell
gcloud run services update my-ingest --region=us-east1 `
  --update-env-vars="GEMINI_MODEL=gemini-3.5-flash,GEMINI_LOCATION=global"
```

Also update `_GEMINI_MODEL` and `_GEMINI_LOCATION` in `cloudbuild.yaml`. Failed files are moved to `gs://{bucket}/sources/samsung/failed/`.

### Cloud Run `/process` returns 403
Cause: the service is authenticated (`--no-allow-unauthenticated`). Eventarc or your user is missing `roles/run.invoker`.

Fix: re-run `./scripts/setup_eventarc.sh` so the trigger service account can invoke the service. For a manual call, send `Authorization: Bearer $(gcloud auth print-identity-token)` and grant your user `roles/run.invoker`.

### Cloud Run will not start (missing config)
Symptom: new revision never becomes ready; logs show `Missing required config: GCP_PROJECT` (or `INGEST_BUCKET` / `VAULT_GIT_URL`).

Cause: Cloud Run now fails at startup instead of dying mid-transcription. Fix the env vars and redeploy.

### Dead Letter Folder (`failed/`)
If a file fails to process (Gemini error, Git push failure after 5 attempts), it is moved from `raw/` to `failed/` with a corresponding `.error.txt` file. This prevents infinite retry loops.

The processor also tries to push a **failure note** into the vault (`status: failed`, tag `ingest-failed`) so you see the reason in Obsidian, not only in Cloud Logging. Typical `error_kind` values: `rate_limit`, `model_not_found`, `safety_filter`, `truncated_output`, `git_delivery`, `suspected_hallucination`, `empty_transcript`, `no_speech_detected`.

Content rejections (`suspected_hallucination`, `empty_transcript`, `no_speech_detected`) take this same path: failure note (with the transcript, when Gemini produced one) and a move to `failed/`. They return HTTP 200 so Eventarc does not loop. The blob is not marked seen, so moving it back to `raw/` runs it again. Tiny uploads (`blob_too_small`) stay a quiet skip and are left in `raw/`.

To re-process a failed file:

```powershell
.\scripts\retry_failed_voice.ps1 -Name "Acme"
```

That strips the `YYYYMMDD_HHMMSS_` prefix and moves the object back to `raw/`. Eventarc then triggers `/process`. You can also move it by hand with `gcloud storage mv`.

### Invalid CRM frontmatter (`ScannerError` / `could not find expected ':'`)
Symptom: failure note with `error_kind: transcription_failed` and a PyYAML `ScannerError` naming a line in a retrieved vault note.

Cause: unquoted `key: value` inside a YAML list item (a colon in a `fit_good` bullet, for example). Grounding used to abort the whole run before Gemini ran.

Fix: quote those list items in the vault note. Current `main` skips unreadable frontmatter and still transcribes; filename stem remains a spelling hint. Retry with `scripts/retry_failed_voice.ps1`.

### Schema rejected (`examples` / `extra_forbidden`)
Symptom: failure note with `error_kind: schema_rejected` or `transcription_failed` and a Pydantic `Extra inputs are not permitted` error on `properties.*.examples`.

Cause: `MeetingPayload` is sent to Gemini as `response_schema`. The Gemini Schema type allows `example` (singular) only. Pydantic `Field(examples=[...])` emits `examples` and the call dies before audio is transcribed.

Fix: do not put `examples=` on models used as Gemini schemas. Redeploy, then move the blob from `failed/` back to `raw/`.

### Gemini hallucinations on silence
Gemini can still occasionally invent dialogue or meetings if fed a long recording of pure noise or silence.
- **Guard**: `no_speech_detected` and `suspected_hallucination` write an `ingest-failed` note and move the audio to `failed/`.
- Spelling-hint hits alone are not a hallucination. A real meeting that names vault entities is kept.
- If the guard is wrong, the failure note includes the transcript. Retry with `scripts/retry_failed_voice.ps1` after changing the heuristic, or keep the transcript from the note.

### Speaker labels stay `Speaker N` or look wrong
- Group calls do not force `recorder_name` onto Speaker 1. Put full names in `speakers.known_people` and cue phrases in the vault. See [speakers.md](speakers.md).
- People notes attach on an **exact** filename only. `Michael.md` will not bind to `Michael Smith.md`.
- Leftover labels such as `Speaker 1s daughter` need the supervisor pass (Gemini on). Descriptive labels are not CRM files.
- `speaker_review` on the note lists contradictions the supervisor would not silently fix.

---

## Mobile Sync Pitfalls

### FolderSync "Bucket Not Found"
When setting up FolderSync via S3-Compatible mode, ensure:
1. **Server Address** is exactly `storage.googleapis.com`.
2. **Use path-style access** is **ON**.
3. **HMAC Keys** are created for the specific service account running the pipeline.

### Wait Time After Save
Samsung Voice Recorder can take a few seconds to finalize the file after you hit stop. FolderSync's schedule or Instant Sync usually waits long enough; if a sync starts too early, bump the interval.
