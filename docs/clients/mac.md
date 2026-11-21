# Record on a Mac

Use this for a meeting on the Mac (Teams, Meet, Zoom, or FaceTime) or a voice note at your desk. The Mac records locally. Nothing joins the call, so there is no bot and no "AI is recording" banner from Obsidian Voice.

A meeting recording is a movie. Obsidian Voice wants the audio. The last section pulls the audio out and uploads it.

Check the macOS version first: Apple menu, **About This Mac**. System audio (the other people's voices, even with headphones on) is a macOS 27 Golden Gate feature. On macOS 26 and earlier, the built-in recorder only hears a microphone.

## What you get

- **macOS 27 or later:** **Include System Audio** records what the Mac is playing. Also choose a microphone, or your own voice is missing. Headphones are the better setup here. With speakers, the mic hears the call a second time and the remote side can sound doubled.
- **macOS 26 and earlier:** a microphone only. With headphones or AirPods, the other people are not in the file. With speakers, the mic hears a muddy copy of them plus the room.
- **In the room, not on a call:** QuickTime's audio recording is your mic, and the file is already `.m4a`.

## Record a meeting

1. Join the meeting.
2. Press **Shift-Command-5**. The Screenshot toolbar opens. The first time, macOS asks you to allow screen recording. Allow it, or the record button does nothing.
3. Choose **Record Entire Screen**. On macOS Tahoe 26 or later you can choose **Record Selected Window** and click the meeting window instead.
4. Click **Options**.
   - Choose your microphone.
   - On macOS 27 or later, also choose **Include System Audio**.
   - On macOS Tahoe 26 or later, choose **SDR (Most Compatible)** so the movie is H.264.
   - Set **Save to** if you do not want the file on the Desktop.
5. Click **Record**. To stop, click the Stop button in the menu bar, or press **Command-Control-Esc**.

The movie is saved where **Save to** says. The default is the Desktop, and the extension is `.mov`.

QuickTime Player's **File > New Screen Recording** (Control-Command-N) opens this same toolbar on current macOS. If it opens QuickTime's own Screen Recording window instead, the arrow next to Record only offers a microphone.

## Record in the room

Use this when everyone is in the same place and you only need the microphone.

1. Open **QuickTime Player**.
2. Choose **File > New Audio Recording**.
3. Click the arrow next to the record button. Pick the microphone, and set the quality to **High** or **Maximum**.
4. Click record, then click it again to stop.
5. QuickTime opens the recording. Choose **File > Save** and keep the `.m4a` extension.

Put the Mac where people are talking. The orange microphone indicator stays on while this is running.

## Send it to Obsidian Voice

An `.m4a` from QuickTime can upload as it is. A `.mov` from a screen recording cannot. Copy the audio track out with [ffmpeg](https://ffmpeg.org/).

```bash
src="$HOME/Desktop/Screen Recording 2026-10-28 at 10.06.47.mov"
dst="$HOME/Desktop/2026-10-28_Your_Meeting_Title.m4a"

ffmpeg -y -i "$src" -vn -c:a copy "$dst"
```

If `-c:a copy` fails:

```bash
ffmpeg -y -i "$src" -vn -c:a aac -b:a 128k "$dst"
```

Upload with the [Google Cloud SDK](https://cloud.google.com/sdk). `upload_voice_desktop.ps1` is the Windows helper. On a Mac, copy the file into the ingest bucket yourself. Use the `INGEST_BUCKET` value from your `.env`.

```bash
gcloud storage cp "$dst" \
  "gs://my-ingest/sources/samsung/raw/2026-10-28_Your_Meeting_Title.m4a"
```

Then pull the vault. A short memo is often ready in a few minutes. A long call can take longer.

```bash
cd "$VAULT_PATH"
git pull origin main
```

The inbox path comes from `System/Ingest/entities.yaml`. A typical filename is `{date} - Samsung - {title}.md`. Naming and the Windows script: [Desktop upload](../manual-desktop-upload.md).

To transcribe on this Mac instead of uploading:

```bash
python scripts/process_local_voice.py \
  --local "$HOME/Desktop/2026-10-28_Your_Meeting_Title.m4a" \
  --vault-dir "$HOME/path/to/your-vault" \
  --date "2026-10-28" \
  --title "Your Meeting Title" \
  --source "mac"
```

## If the other people are missing

| What you hear on playback | What to do |
|---|---|
| Only you, and you were on headphones | You are on macOS 26 or earlier, or **Include System Audio** was off. On macOS 27, record again with that option and a microphone. |
| Only you, and the Mac was on speakers | The mic never heard the room. Move the Mac closer, or raise the speaker volume and record again. |
| Their voices are doubled | Speakers plus **Include System Audio** plus the mic. Wear headphones for the next one. |
| No recording at all | Allow Screenshot or QuickTime under **System Settings > Privacy & Security > Screen & System Audio Recording**. |
