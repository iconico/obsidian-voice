# Speaker roster

After transcription, one model call remaps `Speaker 1` / `Speaker 2` onto people supported by the recording title, the notes already retrieved, and the transcript. It does not invent surnames or create People notes.

Turn the pass off with `SPEAKER_RESOLVE_ENABLED=false`. Recording profiles and the recorder name live in vault `System/Ingest/entities.yaml` under `speakers:`. A full example is in [examples/vault-minimal/System/Ingest/entities.yaml](../examples/vault-minimal/System/Ingest/entities.yaml).

## How a label gets a name

The seating model reads three things: the recording title, the notes Vertex already retrieved, and the full transcript. Each line is `[index] raw_label: text`. It assigns a raw label to a full name from those notes, the title, or the roster when the dialogue matches that person.

Python then keeps or drops that pick:

- The recorder can always be seated.
- A name Pass 1 already heard on this tape can be seated.
- A trusted person (retrieved notes, the vault, the calendar) can be seated when that first name is actually on the tape, even if the surname was misheard (`Bob Cole` yields to `Bob Kolb`).
- A new name is adopted only when it is written in the notes or the title. "It", "Good", and other short words are not names.
- A global known person who is absent from the notes, the title, and the words spoken is not seated.

The script supervisor runs only when a label is still unmapped. Unsure cases go in `speaker_review`. A failed model call is written there too.

A third-person mention is not a speaker by itself. The same display name on two raw labels is a review note, not a silent drop.

Cue phrases in `entities.yaml` are not applied. "This is it" is not an introduction.

## Roster sources

| Source | What it is |
|--------|------------|
| Calendar hints | Same slot as other priors. Not shipped from a calendar API yet; you can pass names in tests or later adapters. |
| `recorder_name` | Your name. The model may seat you. A solo memo is not forced onto you without that call. |
| `known_people` | Full names you already trust. They are candidates, not a guest list. Someone who is absent from the notes, the title, and the words spoken is not seated. |
| Retrieved notes | People already in the notes Vertex returned: a `People/` filename, `contact_name`, a person alias, or a two-word wikilink on the matched entity note. No extra model call. |
| Heard entities | Names Pass 1 extracted from the tape. Short forms merge into a longer roster name (`Pat` → `Pat Lee`). A misheard surname is dropped when one trusted person already owns that first name (`Bob Cole` yields to `Bob Kolb`). |
| Existing People notes | Exact filename stem only (`People/Pat Lee.md`). A unique first-name file is not used. Files are never created. |

Two people who share a first name stay unmapped until the transcript or a full name breaks the tie.

## Vault keys

```yaml
speakers:
  recorder_name: ""          # your name, or leave empty
  link_people: true          # attach person_path when an exact People file exists
  update_profiles: false     # reserved; do not turn on
  people_types: [person]
  known_people: []           # full names, first + last when you have them
  solo_max_seconds: 180
  profiles:
    monologue:
      expected: 1
      title_tokens: [memo]
    phone_call:
      expected: 2
    group_meeting:
      expected: 6
      min_speakers: 4
      title_tokens: [all hands, standup]
```

Python does not own meeting-type names. Seating is the model, not a phrase list.

## What lands on the note

| Field | Meaning |
|-------|---------|
| `speakers` | Unique labels after remap |
| `recording_profile` | Vault profile name, or `unknown` |
| `speaker_profiles` | Per-label id, display name, confidence, source, optional `person_path` and attributes |
| `speaker_review` | Supervisor notes that need a human look |

Display labels may be a roster person (`Pat Lee`) or a description that is not a CRM file (`Pat's daughter`, `Building manager`).

## Long recordings

Pass 1a chunks overlapping windows and stitches them. Speaker labels are unified across seams when the overlap text matches. Filler words (`um`, `uh`) are ignored for that match. A real name wins over `Speaker N`. Two different real names are not merged.

Before seating, the pipeline runs the same vault search Pass 2 uses (title, summary, heard names) and adds those people to the roster. Two trusted people who share a first name still stay unmapped.

## What this pass does not do

- Voice-print / Chirp diarization
- Calendar attendee fetch (the hint slot is ready; no provider yet)
- Creating or renaming People files
- Treating invalid CRM YAML as a fatal error (unreadable frontmatter is skipped)
