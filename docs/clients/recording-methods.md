# Recording methods

Ways to capture audio and send it through the same ingest path: **GCS → Cloud Run (Gemini) → git push → your vault**. Pick the method that matches how you were in the meeting.

More methods will be added here over time.

| Method | Best for | Guide |
|--------|----------|--------|
| **Samsung Voice Recorder + FolderSync** | Phone memos, walk-and-talk, no laptop | [FolderSync setup](../foldersync-setup.md) |
| **Xbox Game Bar (Windows)** | Teams, Meet, Zoom in the browser; capture **PC audio + your mic** without a meeting bot | [Game Bar](game-bar.md) |
| **Mac** | A meeting on the Mac, or a voice note at the desk | [Mac](mac.md) |
| **iPhone** | Voice Memos in the room, or a Phone app call recording | [iPhone](iphone.md) |
| **Desktop upload (any supported audio)** | Exports from other apps, bulk files, `.m4a` / `.wav` already on disk | [Manual desktop upload](../manual-desktop-upload.md) |
| *Coming soon* | Additional capture workflows | — |

Supported upload extensions for the desktop script: `.m4a`, `.mp3`, `.ogg`, `.wav`, `.webm`. Game Bar saves `.mp4`; the [Game Bar guide](game-bar.md) remuxes that to `.m4a` before upload.

---

## Xbox Game Bar (Windows)

Full steps, including the "remember this is a game" setting and the MP4 to M4A remux: [Record a call with Xbox Game Bar](game-bar.md).

---

## Mac

Meetings and desk recordings: [Record on a Mac](mac.md).

---

## iPhone

Voice Memos, and Phone app call recording where Apple offers it: [Record on an iPhone](iphone.md).

---

## Samsung Voice Recorder (phone)

Background sync from Android; no PC step. See [FolderSync setup](../foldersync-setup.md).

---

## Manual desktop upload (generic)

Any supported audio file on disk, same GCS → Eventarc → vault path. See [Manual desktop upload](../manual-desktop-upload.md).
