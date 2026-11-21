# Record on an iPhone

Two different recordings. **Voice Memos** is the mic in the room: a walk, a meeting, a note after a call. The **Phone** app records a cellular call, in the countries where Apple offers it, and both people hear a notice that recording has started.

Voice Memos will not stay running through a phone call. If the Phone app plays audio, Voice Memos stops. Use the Phone app's own control for a call.

Neither path uploads by itself. Get the audio onto a computer, then send it to Obsidian Voice. Apple's own transcript, when Notes shows one, is separate. This pipeline transcribes the audio file.

## Voice Memos

1. Open **Voice Memos**. It lives in the Utilities folder. Move it to the Home Screen if you record often.
2. Tap the record button. An orange dot means the microphone is on. Tap again to stop.
3. The name is **New Recording**, or a place name if Location Services is on. Tap the recording, tap the name, and type the real title. That title is what you will upload.

For a conversation in a noisy room, open Control Center while Voice Memos is recording, tap **Voice Memos**, and choose **Wide Spectrum** so the other people stay in the file. **Voice Isolation** keeps your voice and strips the room, which is the wrong setting for a meeting.

Voice Memos can sit in the background only while no other app is playing sound.

To have the recording waiting on your Mac, turn on **Voice Memos** in iCloud (Settings, your name, iCloud). The same recording then shows up in Voice Memos on a Mac signed into that Apple Account.

## A phone call

Apple's call recording is for a call with one other person. It is not available in every country. The European Union is one of the gaps. If you do not see the control, check [Apple's feature availability](https://www.apple.com/ios/feature-availability/) and **Settings > Apps > Phone > Audio Call Recording**.

1. Open the **Phone** app and start the call.
2. During the call, tap the more button, then **Call Recording**. On some iOS 18 versions the button is on the call screen itself.
3. Both of you hear an audio notice that the call is being recorded. The notice repeats while the recording runs.
4. Tap stop, or hang up.

The iPhone saves it in the Notes app, in **Call Recordings**. Tap **View Saved Call** on the call screen to open it.

## Get the file off the phone

**Voice Memos.** On a Mac with iCloud Voice Memos, open the Voice Memos app, select the recording, click Share, and save the file. It is an `.m4a`. From the iPhone, open the recording, tap Share, and use **AirDrop** or **Save to Files**.

**A recorded call.** In Notes, open the note in **Call Recordings**, tap the recording, then **Share Audio** or **Save Audio Files**. AirDrop it to a Mac, or save it into iCloud Drive so a Mac or a Windows PC can download it.

Obsidian Voice accepts `.m4a`, `.mp3`, `.ogg`, `.wav`, and `.webm`. If the saved file is one of those, upload it. If it is a movie, pull the audio out the same way as a [Mac screen recording](mac.md#send-it-to-obsidian-voice).

## Send it to Obsidian Voice

On Windows, once the `.m4a` is on disk:

```powershell
.\scripts\upload_voice_desktop.ps1 `
  -LocalPath "$env:USERPROFILE\Downloads\2026-10-28_Your_Meeting_Title.m4a" `
  -Title "Your Meeting Title" `
  -Date "2026-10-28"
```

On a Mac, copy it into the ingest bucket. Use the `INGEST_BUCKET` value from your `.env`. `upload_voice_desktop.ps1` is the Windows helper.

```bash
gcloud storage cp "$HOME/Downloads/2026-10-28_Your_Meeting_Title.m4a" \
  "gs://my-ingest/sources/samsung/raw/2026-10-28_Your_Meeting_Title.m4a"

cd "$VAULT_PATH"
git pull origin main
```

The inbox path comes from `System/Ingest/entities.yaml`. A typical filename is `{date} - Samsung - {title}.md`. More on naming: [Desktop upload](../manual-desktop-upload.md).

To transcribe on the computer instead of uploading:

```bash
python scripts/process_local_voice.py \
  --local "$HOME/Downloads/2026-10-28_Your_Meeting_Title.m4a" \
  --vault-dir "$HOME/path/to/your-vault" \
  --date "2026-10-28" \
  --title "Your Meeting Title" \
  --source "iphone"
```
