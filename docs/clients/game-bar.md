# Record a call with Xbox Game Bar

Use this when the meeting is on your Windows PC (Teams, Meet, Zoom, or a browser) and you want **both sides of the call** on one file. Game Bar records what you hear and what your mic picks up. It does not join the meeting, so there is no bot and no "AI is recording" banner from Obsidian Voice.

Game Bar saves a video file. Obsidian Voice wants the audio. The last section turns that file into a vault note.

## What you get

- **System audio:** the remote side, plus anything else playing through Windows.
- **Your microphone:** whichever input Windows has selected. That is often the laptop mic, not a Bluetooth headset mic, if you split speaker and mic.

Game Bar listens to the Windows audio stack, not the meeting app's processed send path. Teams voice isolation and similar in-app noise suppression do not apply to the mic track Game Bar records. In a cafe or open office, turn on **Voice Focus** (sometimes labeled Voice Clarity) for that mic: **Settings → System → Sound → Input → [device] → Advanced**. A quieter seat helps more than the toggle.

Game Bar records one app window. It will not record the bare desktop or File Explorer. Click the meeting window first so the capture sticks to Teams, Zoom, or the browser.

## One-time setup

1. Press **Windows + I**. Search for `xbox`. Open **Enable Xbox Game Bar** and turn it on. If Game Bar is missing, install **Xbox Game Bar** from the Microsoft Store.
2. Open the meeting app, click inside its window, and press **Windows + G**.
3. Open the gear (**Settings**). Under **General**, turn on **Remember this is a game** for that window. Do this once per app (Teams, Zoom, Edge, Chrome). Without it, Game Bar often refuses to record a call.
4. Still in Game Bar settings, open **Capturing**. Set the audio source to **All** so the file includes your mic, the app, and system sound. **Windows + Alt + M** toggles the mic while a recording is running; leave it on for a call.
5. In Windows, open **Settings → Gaming → Captures** and raise the maximum recording length before a long call. Game Bar stops when it hits that cap.

## Before the call

Set the speaker (headphones are easier than laptop speakers) and the microphone in both places:

- The meeting's pre-join screen.
- **Settings → System → Sound**.

If those two disagree, Game Bar records the Windows devices, and the other person hears whatever the meeting app is sending.

## Record

1. Join the meeting and click the meeting window so it has focus.
2. Press **Windows + Alt + R**. A small timer appears while capture is running. Press **Windows + Alt + R** again to stop.

You can also press **Windows + G** and hit the record button on the Capture widget. **Windows + G** only opens the overlay. It does not start the recording.

The file lands in `%USERPROFILE%\Videos\Captures\` (File Explorer: **Videos → Captures**). The name is the window title plus the date and time, and the extension is `.mp4`.

## Send it to Obsidian Voice

Game Bar's `.mp4` is video. The upload script accepts `.m4a`, `.mp3`, `.ogg`, `.wav`, and `.webm`. Copy the audio track out first. [ffmpeg](https://ffmpeg.org/) needs to be on `PATH`.

```powershell
$src = "$env:USERPROFILE\Videos\Captures\Your Meeting Title 2026-10-28 10-06-47.mp4"
$dst = "$env:USERPROFILE\Videos\Captures\2026-10-28_Your_Meeting_Title.m4a"

ffmpeg -y -i $src -vn -c:a copy $dst
```

If `-c:a copy` fails, re-encode:

```powershell
ffmpeg -y -i $src -vn -c:a aac -b:a 128k $dst
```

Then, from the repo root, with `.env` filled in (`GCP_PROJECT`, `INGEST_BUCKET`, `VAULT_PATH`):

```powershell
.\scripts\upload_voice_desktop.ps1 `
  -LocalPath "$env:USERPROFILE\Videos\Captures\2026-10-28_Your_Meeting_Title.m4a" `
  -Title "Your Meeting Title" `
  -Date "2026-10-28"
```

The script uploads the file, waits for the note, and pulls your vault. The default wait is 10 minutes. For a 30 to 60 minute call, pass `-WaitMinutes 35`, or pull later:

```powershell
cd $env:VAULT_PATH
git pull origin main
```

The inbox path comes from `System/Ingest/entities.yaml`. A typical filename is `{date} - Samsung - {title}.md`. Script details: [Desktop upload](../manual-desktop-upload.md).

To transcribe on this machine instead of uploading:

```powershell
python scripts/process_local_voice.py `
  --local "$env:USERPROFILE\Videos\Captures\2026-10-28_Your_Meeting_Title.m4a" `
  --vault-dir "C:\path\to\your-vault" `
  --date "2026-10-28" `
  --title "Your Meeting Title" `
  --source "gamebar"
```

## If it does not record

| What you see | What to do |
|---|---|
| Gaming features are unavailable, or nothing starts | Click the meeting window, press **Windows + G**, and turn on **Remember this is a game**. The desktop and File Explorer cannot be recorded. |
| You hear them, but your voice is missing | Press **Windows + Alt + M**, or set Game Bar **Capturing** audio to **All**. Confirm the same mic in Windows Sound. |
| The room is loud and Teams noise suppression did nothing | Turn on **Voice Focus** for that input. Game Bar never sees the meeting app's noise filter. |
| The recording stops mid-call | Raise the maximum length under **Settings → Gaming → Captures**, then record again. |
| Upload says it cannot find `gcloud.cmd` | Install the [Google Cloud SDK](https://cloud.google.com/sdk) and put its `bin` folder on `PATH`. See [Desktop upload](../manual-desktop-upload.md). |

More upload and Cloud Run errors: [Troubleshooting](../troubleshooting.md).
