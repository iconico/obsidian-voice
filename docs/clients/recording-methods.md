# Recording methods

Ways to capture audio and send it through the same ingest path: **GCS → Cloud Run (Gemini) → git push → your vault**. Pick the method that matches how you were in the meeting.

More methods will be added here over time.

| Method | Best for | Guide |
|--------|----------|--------|
| **Samsung Voice Recorder + FolderSync** | Phone memos, walk-and-talk, no laptop | [FolderSync setup](../foldersync-setup.md) |
| **Xbox Game Bar (Windows)** | Teams, Meet, Zoom in the browser; capture **PC audio + your mic** without a meeting bot | [Game Bar (below)](#xbox-game-bar-windows) |
| **Desktop upload (any supported audio)** | Exports from other apps, bulk files, `.m4a` / `.wav` already on disk | [Manual desktop upload](../manual-desktop-upload.md) |
| *Coming soon* | Additional capture workflows | — |

Supported upload extensions for the desktop script: `.m4a`, `.mp3`, `.ogg`, `.wav`, `.webm`. Game Bar saves **`.mp4`**; remux to `.m4a` once before upload (see below).

---

## Xbox Game Bar (Windows)

Use this when you are on a **PC call** (browser or desktop app) and want a local recording that includes **both sides of the conversation**, with **no third-party notetaker** joining the meeting and no vendor “AI is recording” banner from this pipeline.

### What Game Bar captures

- **System / loopback audio**: what you hear (remote participants, ringtones, etc.).
- **Your microphone**: whatever Windows has selected as the input device (often the laptop mic array, not Bluetooth headset mic, if you split speaker/mic for quality).

Game Bar reads the **Windows audio stack**, not the meeting app’s processed send path. **Teams “voice isolation” and similar in-app noise suppression do not apply** to the mic track Game Bar records. For cafe or open offices, use **Windows input enhancements** (e.g. **Voice Clarity**, **Voice Focus**) on your chosen mic under **Settings → System → Sound → Input → [device] → Advanced**, and favor a quieter seat or mic aimed away from the room.

### Before the call

1. **Sound devices**: Set the correct **speaker** (e.g. headphones) and **microphone** in the meeting pre-join screen and in Windows Sound settings.
2. **GCP desktop tools** (one-time per machine): [Google Cloud SDK](https://cloud.google.com/sdk), authenticated with the account that can write to your ingest bucket (`gcloud auth login`). Set project: `gcloud config set project YOUR_PROJECT`.
3. **Repo env**: In `obsidian-voice`, copy `.env.example` → `.env` with `GCP_PROJECT`, `INGEST_BUCKET`, and `VAULT_PATH` (local clone of your vault).

If `upload_voice_desktop.ps1` cannot find `gcloud`, prepend the SDK `bin` folder to `PATH` for that session (common on Windows):

```powershell
$env:Path = "C:\Program Files (x86)\Google\Cloud SDK\google-cloud-sdk\bin;" + $env:Path
```

(Adjust if your SDK installs under `Program Files` without `(x86)`.)

### Record the call

1. Join the meeting.
2. Open Game Bar: **Win + G** (install/update Xbox Game Bar from Microsoft Store if needed).
3. Confirm **audio** is on (mic + system sound as offered in the capture UI).
4. **Start / stop recording**: **Win + Alt + R** (toggle). A small capture indicator shows while recording.
5. Files land under:

   `%USERPROFILE%\Videos\Captures\`

   Typical name: `{Window title} {date time}.mp4`.

Recording does **not** inject a bot into the call; it is local capture only.

### Process after the call

#### 1. Remux MP4 → M4A

The desktop upload helper accepts audio containers, not Game Bar’s `.mp4` video file as-is. Copy the audio track without re-encoding when possible:

```powershell
$src = "C:\Users\YOU\Videos\Captures\Your_Meeting_Title 2026-10-28 10-06-47.mp4"
$dst = "C:\Users\YOU\Videos\Captures\2026-10-28_Your_Meeting_Title.m4a"

ffmpeg -y -i $src -vn -c:a copy $dst
```

If `-c:a copy` fails:

```powershell
ffmpeg -y -i $src -vn -c:a aac -b:a 128k $dst
```

Requires [ffmpeg](https://ffmpeg.org/) on `PATH`.

#### 2. Upload and wait for the vault note

From the repo root, with `.env` loaded or variables set:

```powershell
cd C:\path\to\obsidian-voice
.\scripts\upload_voice_desktop.ps1 `
  -LocalPath "C:\Users\YOU\Videos\Captures\2026-10-28_Your_Meeting_Title.m4a" `
  -Title "Your Meeting Title" `
  -Date "2026-10-28"
```

The script uploads via `gcloud storage` (no Cloud Run 32 MB body limit), waits for the server commit, and `git pull`s your vault. Default wait is 10 minutes; for **long calls (30–60+ min)**, use `-WaitMinutes 35` or pull manually later:

```powershell
cd $env:VAULT_PATH
git fetch origin main
git pull origin main
```

Blob naming convention: `YYYY-MM-DD_Title_With_Underscores.m4a` under `sources/samsung/raw/` in your ingest bucket. Details: [Manual desktop upload](../manual-desktop-upload.md).

#### 3. Find the note

Inbox path comes from your vault’s `System/Ingest/entities.yaml` (`inbox_folder` / `inbox_path`). Default-style filename:

`{date} - Samsung - {title}.md`

Example: `2026-10-28 - Samsung - Darnell Brown Smart Screening summary.md`.

Pass 3 may append a catch-up bullet to a matched client/opportunity note when confidence is high enough.

### Local-only alternative (no upload)

For dev or when Cloud Run is unavailable, transcribe straight into the vault clone (no git push):

```powershell
python scripts/process_local_voice.py `
  --local "C:\path\to\recording.m4a" `
  --vault-dir "C:\path\to\nico-vault" `
  --date "2026-10-28" `
  --title "Your Meeting Title" `
  --source "gamebar"
```

See [Quickstart (local)](../quickstart-local.md).

### Troubleshooting (Game Bar)

| Issue | What to try |
|--------|-------------|
| Upload script: “Could not find gcloud.cmd” | Add Cloud SDK `bin` to `PATH` (see above). |
| `Reauthentication failed` | `gcloud auth login` with your ingest GCP account. |
| `403` on upload | Active gcloud account must have `storage.objects.create` on the ingest bucket (not a work account without access). |
| Huge cafe noise on recording | Windows **Voice Focus** on input; quieter location; laptop mic vs Bluetooth HFP mic tradeoff. |
| Timed out waiting for note | Long audio needs more Gemini time; `git pull` again or check Cloud Run logs for your Cloud Run service. |

More: [Troubleshooting](../troubleshooting.md).

---

## Samsung Voice Recorder (phone)

Background sync from Android; no PC step. See [FolderSync setup](../foldersync-setup.md).

---

## Manual desktop upload (generic)

Any supported audio file on disk, same GCS → Eventarc → vault path. See [Manual desktop upload](../manual-desktop-upload.md).
