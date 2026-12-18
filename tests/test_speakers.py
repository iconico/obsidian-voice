"""Pass 1.5 roster: the seating model names people. Cue phrases do not."""

import json
from pathlib import Path

from src.models import MeetingActionItem, MeetingPayload, NoteMetadata, VoiceTranscriptLine
from src.processing.entity_config import (
    CueGroup,
    EntityConfig,
    EntityRoot,
    SpeakerConfig,
    SpeakerProfileRule,
    parse_entity_config,
)
from src.processing.generator import generate_obsidian_note
from src.processing.grounding import GroundingPack
from src.processing.json_repair import repair_json
from src.processing.speakers import (
    ContextDetector,
    SpeakerAssignment,
    SpeakerAttributes,
    SpeakerHint,
    SpeakerResolver,
    calendar_hints,
    fold_assignments,
    resolve_speakers,
)

TEST_PROFILES = (
    SpeakerProfileRule("monologue", expected=1, title_tokens=("memo",)),
    SpeakerProfileRule("phone_call", expected=2),
    SpeakerProfileRule("client_meeting", expected=3),
    SpeakerProfileRule("site_visit", expected=5, prefer_chirp=True, title_tokens=("site visit", "site_visit")),
    SpeakerProfileRule(
        "group_meeting",
        expected=6,
        prefer_chirp=True,
        title_tokens=("all hands", "standup"),
        min_speakers=4,
    ),
)
TEST_CUES = (
    CueGroup("self_id", 0.92, ("I'm {name}", "I am {name}", "my name is {name}", "this is {name}")),
    CueGroup("addressed", 0.84, ("thanks, {name}", "thanks {name}", "hey {name}", "hi {name}", "sorry, {name}")),
    CueGroup(
        "handoff",
        0.8,
        (
            "over to you, {name}",
            "pass it over to you, {name}",
            "hand it over to {name}",
            "pass it over to {name}",
            "over to {name}",
        ),
    ),
    CueGroup("intro", 0.8, ("meeting with {name}", "call with {name}")),
)


def _speakers(**kwargs: object) -> SpeakerConfig:
    kwargs.setdefault("profiles", TEST_PROFILES)
    kwargs.setdefault("cues", TEST_CUES)
    kwargs.setdefault("people_types", ("person",))
    return SpeakerConfig(**kwargs)  # type: ignore[arg-type]


def _config(**kwargs: object) -> EntityConfig:
    speakers = kwargs.pop("speakers", None)
    if speakers is None:
        speakers = _speakers()
    return EntityConfig(speakers=speakers, **kwargs)  # type: ignore[arg-type]


def _meta(title: str = "Call") -> NoteMetadata:
    return NoteMetadata(
        date="2026-09-18",
        title=title,
        source="samsung",
        source_uri="gs://bucket/file.m4a",
    )


def _payload(*pairs: tuple[str, str], entities: list[str] | None = None) -> MeetingPayload:
    return MeetingPayload(
        summary="Talk",
        entities=entities or [],
        transcript=[VoiceTranscriptLine(speaker=speaker, text=text) for speaker, text in pairs],
    )


def _seating_model(
    mapping: dict[str, str],
    capture: dict[str, str] | None = None,
):
    """Model that seats the given raw labels and no-ops the supervisor."""
    body = json.dumps(
        {"speakers": [{"raw_label": raw, "name": name, "confidence": 0.95} for raw, name in mapping.items()]}
    )

    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            system = str(kwargs.get("system", ""))
            if "people supported by the notes" in system:
                if capture is not None:
                    capture["prompt"] = str(kwargs.get("prompt", ""))
                return body
            return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'

    return FakeModel()


def test_calendar_hints_are_the_same_slot():
    hints = calendar_hints(["Nale", " Mark "])
    pack = GroundingPack.empty().with_speaker_hints(hints)
    assert [item.source for item in pack.speaker_hints] == ["calendar", "calendar"]
    assert pack.speaker_hints[0].name == "Nale"


def test_self_id_ignores_im_not_mistaken_and_im_asking_because():
    payload = _payload(
        ("Speaker 1", "I'm good. I'm in room 1. If I'm not mistaken, Bea is here."),
        ("Speaker 2", "I'm asking because you see. My name is Maxim, I am project coordinator."),
        entities=["Pat", "Maxim", "Bea"],
    )
    resolved = resolve_speakers(payload, _meta("Acme vendor discovery"), _config())
    labels = [line.speaker for line in resolved.payload.transcript]
    assert labels == ["Speaker 1", "Speaker 2"]
    assert "not mistaken" not in labels
    assert "asking because" not in labels
    assert "Maxim" not in labels


def test_self_id_maps_that_speaker():
    payload = _payload(
        ("Speaker 1", "Hi everyone."),
        ("Speaker 2", "Hey everybody. I'm Mark, the new COO."),
        entities=["Mark"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Speaker 2": "Mark"}),
    )
    labels = [line.speaker for line in resolved.payload.transcript]
    assert labels == ["Speaker 1", "Mark"]
    assert resolved.assignments[1].source == "model"


def test_thanks_maps_previous_speaker():
    payload = _payload(
        ("Speaker 1", "Mark, all handed off to you."),
        ("Speaker 2", "Awesome, thanks, Nale."),
        entities=["Nale", "Mark"],
    )
    resolved = resolve_speakers(payload, _meta("Contoso Q3 all hands"), _config())
    assert resolved.payload.transcript[0].speaker == "Speaker 1"
    assert resolved.context.profile == "group_meeting"


def test_handoff_maps_next_speaker():
    payload = _payload(
        ("Speaker 1", "I'll pass it over to you, John."),
        ("Speaker 3", "Yes. Thanks, Nale. About a month and a half in."),
        entities=["Nale", "John"],
    )
    resolved = resolve_speakers(payload, _meta(), _config())
    assert resolved.payload.transcript[1].speaker == "Speaker 3"


def test_empty_cues_do_not_map_english_phrases():
    payload = _payload(("Speaker 1", "Hi, I'm Mark."), entities=["Mark"])
    cfg = EntityConfig(speakers=SpeakerConfig(profiles=TEST_PROFILES, cues=()))
    resolved = resolve_speakers(payload, _meta(), cfg)
    assert resolved.payload.transcript[0].speaker == "Speaker 1"


def test_unnamed_speaker_stays_labeled():
    payload = _payload(
        ("Speaker 1", "Hi, I'm Mark."),
        ("Speaker 2", "Just listening from the back."),
        entities=["Mark"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Speaker 1": "Mark", "Speaker 2": ""}),
    )
    assert resolved.payload.transcript[0].speaker == "Mark"
    assert resolved.payload.transcript[1].speaker == "Speaker 2"
    assert resolved.assignments[1].source == "unmapped"


def test_calendar_name_can_match_without_being_forced():
    payload = _payload(
        ("Speaker 1", "Welcome in."),
        ("Speaker 2", "Thanks, Nale. I'm Mark."),
    )
    hints = calendar_hints(["Nale", "Mark", "Sage"])
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        hints=hints,
        model=_seating_model({"Speaker 1": "Nale", "Speaker 2": "Mark"}),
    )
    assert resolved.payload.transcript[0].speaker == "Nale"
    assert resolved.payload.transcript[1].speaker == "Mark"
    assert all(item.label != "Sage" for item in resolved.assignments)


def test_monologue_uses_recorder_prior():
    cfg = _config(speakers=_speakers(recorder_name="Pat Lee"))
    payload = _payload(("Speaker 1", "Need to remember to email Andrew."))
    resolved = resolve_speakers(
        payload,
        _meta("Home memo"),
        cfg,
        model=_seating_model({"Speaker 1": "Pat Lee"}),
    )
    assert resolved.payload.transcript[0].speaker == "Pat Lee"
    assert resolved.assignments[0].source == "model"


def test_group_meeting_does_not_force_recorder():
    cfg = _config(speakers=_speakers(recorder_name="Pat Lee"))
    payload = _payload(
        ("Speaker 1", "Welcome everyone."),
        ("Speaker 2", "Hello."),
        ("Speaker 3", "Hi."),
        ("Speaker 4", "Hey."),
    )
    resolved = resolve_speakers(payload, _meta("Q3 all hands"), cfg)
    assert {line.speaker for line in resolved.payload.transcript} == {
        "Speaker 1",
        "Speaker 2",
        "Speaker 3",
        "Speaker 4",
    }


def test_links_existing_person_note_and_reads_attributes(tmp_path: Path):
    people = tmp_path / "People"
    people.mkdir()
    (people / "Mark.md").write_text(
        "---\ngender: male\ntone: operational\n---\n# Mark\n",
        encoding="utf-8",
    )
    cfg = _config(entity_roots=(EntityRoot(path="People", entity_type="person"),))
    payload = _payload(("Speaker 1", "I'm Mark."), entities=["Mark"])
    resolved = resolve_speakers(
        payload,
        _meta(),
        cfg,
        tmp_path,
        model=_seating_model({"Speaker 1": "Mark"}),
    )
    row = resolved.assignments[0]
    assert row.person_path == "People/Mark.md"
    assert row.attributes.gender == "male"
    assert row.attributes.tone == "operational"
    assert not (tmp_path / "People" / "Guest.md").exists()


def test_does_not_create_person_file(tmp_path: Path):
    (tmp_path / "People").mkdir()
    cfg = _config(entity_roots=(EntityRoot(path="People", entity_type="person"),))
    payload = _payload(("Speaker 1", "I'm Avery."), entities=["Avery"])
    resolved = resolve_speakers(payload, _meta(), cfg, tmp_path)
    assert resolved.payload.transcript[0].speaker == "Speaker 1"
    assert resolved.assignments[0].person_path is None
    assert list((tmp_path / "People").iterdir()) == []


def test_remaps_action_assignee():
    payload = MeetingPayload(
        summary="Talk",
        entities=["Mark"],
        action_items=[MeetingActionItem(task="Send the deck", assignee="Speaker 1")],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="I'm Mark. I'll send the deck.")],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Speaker 1": "Mark"}),
    )
    assert resolved.payload.action_items[0].assignee == "Mark"


def test_site_visit_filename_prefers_chirp_later():
    context = ContextDetector(_speakers()).detect(
        title="Acme Inc site visit Bib",
        payload=_payload(("Speaker 1", "Hi"), ("Speaker 2", "Hey")),
    )
    assert context.profile == "site_visit"
    assert context.prefer_chirp is True


def test_title_tokens_come_from_vault_not_python():
    two = _payload(("Speaker 1", "Hi"), ("Speaker 2", "Hey"))
    bare = ContextDetector().detect(title="Acme Inc site visit Bib", payload=two)
    assert bare.profile == "unknown"
    vault = ContextDetector(_speakers()).detect(title="Acme Inc site visit Bib", payload=two)
    assert vault.profile == "site_visit"


def test_stamp_and_note_frontmatter():
    payload = _payload(("Speaker 1", "I'm Mark."), entities=["Mark"])
    meta = _meta()
    resolved = resolve_speakers(
        payload,
        meta,
        _config(),
        model=_seating_model({"Speaker 1": "Mark"}),
    )
    resolved.stamp(meta)
    md = generate_obsidian_note(resolved.payload, meta)
    assert "recording_profile: monologue" in md
    assert "label: Mark" in md
    assert "speakers:\n- Mark" in md


def test_disabled_skips_remap():
    cfg = EntityConfig(speakers=SpeakerConfig(enabled=False))
    payload = _payload(("Speaker 1", "I'm Mark."), entities=["Mark"])
    resolved = resolve_speakers(payload, _meta(), cfg)
    assert resolved.payload.transcript[0].speaker == "Speaker 1"
    assert resolved.assignments == ()


def test_parse_speakers_yaml():
    cfg = parse_entity_config(
        "speakers:\n  recorder_name: Pat Lee\n  min_confidence: 0.8\n"
        "  known_people:\n    - Jordan Hale\n"
        "  profiles:\n    site_visit:\n      expected: 5\n      prefer_chirp: true\n"
        "      title_tokens:\n        - site visit\n    group_meeting:\n"
        "      expected: 6\n      prefer_chirp: true\n      min_speakers: 4\n"
        "      title_tokens:\n        - all hands\n"
    )
    assert cfg.speakers.recorder_name == "Pat Lee"
    assert cfg.speakers.known_people == ("Jordan Hale",)
    assert cfg.speakers.min_confidence == 0.8
    site = cfg.speakers.rule("site_visit")
    group = cfg.speakers.rule("group_meeting")
    assert site is not None
    assert site.expected == 5
    assert site.prefer_chirp is True
    assert site.title_tokens == ("site visit",)
    assert group is not None
    assert group.min_speakers == 4
    assert cfg.person_roots() == ()


def test_model_fills_attributes_for_unnamed(tmp_path: Path):
    class FakeModel:
        def complete_json(self, **_kwargs: object) -> str:
            return (
                '{"speakers":[{"raw_label":"Speaker 2","name":"","gender":"female",'
                '"tone":"quiet","accent":"","role":"guest","confidence":0.4}]}'
            )

    payload = _payload(
        ("Speaker 1", "I'm Mark."),
        ("Speaker 2", "Just listening."),
        entities=["Mark"],
    )
    resolved = SpeakerResolver(_config(), tmp_path, model=FakeModel()).resolve(
        payload,
        _meta(),
    )
    assert resolved.payload.transcript[1].speaker == "Speaker 2"
    assert resolved.assignments[1].label == "Speaker 2"
    assert resolved.assignments[1].attributes.gender == "female"
    assert resolved.assignments[1].attributes.tone == "quiet"


def test_pack_merge_keeps_calendar_hints():
    hints = calendar_hints(["Nale"])
    prior = GroundingPack.empty(speaker_hints=hints)
    assert prior.with_speaker_hints(hints).speaker_hints[0].source == "calendar"


def test_supervisor_refines_label_and_assigns_orphans():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            system = str(kwargs.get("system", ""))
            if "people supported by the notes" in system:
                # Seating Chart LLM
                return '{"speakers":[{"raw_label":"Speaker 1","name":"Pat Lee","confidence":0.7}]}'
            if "Audit meeting transcript" in system:
                # Script Supervisor LLM
                return (
                    '{"refinements":[{"raw_label":"Speaker 2","new_label":"Maxim\'s Daughter",'
                    '"reason":"Contextual intro"}],'
                    '"orphan_assignments":[{"name":"Jordan Hale","line_indices":[3],"reason":"Greeting response"}],'
                    '"review_notes":["Check diarization split at line 1"]}'
                )
            return "{}"

    payload = _payload(
        ("Speaker 1", "Line 1."),
        ("Speaker 2", "Hi mama."),
        ("Speaker 1", "You have a friend behind you."),
        ("Speaker 1", "Yeah, I'm here."),
        entities=["Jordan Hale", "Pat Lee"],
    )
    cfg = _config(speakers=_speakers(recorder_name="Pat Lee", known_people=("Jordan Hale",)))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(payload, _meta())

    # Speaker 1 renamed to Pat Lee (seating chart)
    # Speaker 2 renamed to Maxim's Daughter (supervisor refinement)
    # Line 3 (index 3) reassigned to Jordan Hale (supervisor orphan)
    assert resolved.payload.transcript[0].speaker == "Pat Lee"
    assert resolved.payload.transcript[1].speaker == "Maxim's Daughter"
    assert resolved.payload.transcript[3].speaker == "Jordan Hale"
    assert "Check diarization split at line 1" in resolved.review_notes
    assert resolved.assignments[1].source == "supervisor"


def test_short_heard_name_promotes_to_recorder_full_name():
    cfg = _config(speakers=_speakers(recorder_name="Pat Lee"))
    payload = _payload(
        ("Speaker 1", "Okay, cool."),
        ("Speaker 2", "Hey Pat."),
        entities=["Pat"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        cfg,
        model=_seating_model({"Speaker 1": "Pat Lee"}),
    )
    assert resolved.payload.transcript[0].speaker == "Pat Lee"


def test_known_people_promotes_first_name():
    cfg = _config(speakers=_speakers(known_people=("Bea Three",)))
    payload = _payload(
        ("Speaker 1", "Line 1."),
        ("Speaker 2", "Thanks, Bea."),
        entities=["Bea"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        cfg,
        model=_seating_model({"Speaker 1": "Bea Three"}),
    )
    assert resolved.payload.transcript[0].speaker == "Bea Three"


def test_notes_name_beats_unrelated_known_person():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "people supported by the notes" in str(kwargs.get("system", "")):
                return (
                    '{"speakers":['
                    '{"raw_label":"Speaker 1","name":"Ada One","confidence":0.95},'
                    '{"raw_label":"Speaker 2","name":"Dee Six","confidence":0.9}'
                    "]}"
                )
            return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'

    payload = _payload(
        ("Speaker 1", "Can you share board 1?"),
        ("Speaker 2", "Cal hired me to run item 1. I do not read code."),
    )
    notes = "- **Dee Six**, role 1, tool 1\n- **Cal Five**, role 2"
    cfg = _config(speakers=_speakers(recorder_name="Ada One", known_people=("Bea Two",)))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(
        payload,
        _meta("Client 1 Dee Ada tool 1"),
        notes=notes,
    )
    assert [line.speaker for line in resolved.payload.transcript] == [
        "Ada One",
        "Dee Six",
    ]


def test_known_person_absent_from_notes_is_not_seated():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "people supported by the notes" in str(kwargs.get("system", "")):
                return '{"speakers":[{"raw_label":"Speaker 2","name":"Bea Two","confidence":0.9}]}'
            return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'

    payload = _payload(
        ("Speaker 1", "Can you share board 1?"),
        ("Speaker 2", "Cal hired me to run item 1."),
    )
    notes = "- **Dee Six**, role 1, tool 1"
    cfg = _config(speakers=_speakers(recorder_name="Ada One", known_people=("Bea Two",)))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(
        payload,
        _meta("Client 1 Dee Ada tool 1"),
        notes=notes,
    )
    assert resolved.payload.transcript[1].speaker == "Speaker 2"


def test_misheard_surname_yields_to_rag_hint():
    payload = _payload(
        ("Bea Nine", "Line 1."),
        ("Eve Seven", "Line 2."),
        entities=["Bea Nine", "Eve Seven"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        hints=(SpeakerHint(name="Bea Two", source="rag"),),
        model=_seating_model({"Bea Nine": "Bea Two", "Eve Seven": "Eve Seven"}),
    )
    assert resolved.payload.transcript[0].speaker == "Bea Two"
    assert resolved.payload.transcript[1].speaker == "Eve Seven"


def test_ambiguous_first_name_stays_unmapped():
    cfg = _config(speakers=_speakers(known_people=("Bea Three",)))
    payload = _payload(
        ("Speaker 1", "Line 1."),
        ("Speaker 2", "Thanks, Bea."),
        entities=["Bea"],
    )
    resolved = resolve_speakers(payload, _meta(), cfg, hints=calendar_hints(["Bea Four"]))
    assert resolved.payload.transcript[0].speaker == "Speaker 1"


def test_first_name_does_not_link_unique_people_file(tmp_path: Path):
    people = tmp_path / "People"
    people.mkdir()
    (people / "Fay Eight.md").write_text("# Fay Eight\n", encoding="utf-8")
    cfg = _config(entity_roots=(EntityRoot(path="People", entity_type="person"),))
    payload = _payload(("Speaker 1", "I'm Fay."), entities=["Fay"])
    resolved = resolve_speakers(
        payload,
        _meta(),
        cfg,
        tmp_path,
        model=_seating_model({"Speaker 1": "Fay"}),
    )
    assert resolved.payload.transcript[0].speaker == "Fay"
    assert resolved.assignments[0].person_path is None


def test_hi_comma_on_the_opening_seats_the_next_speaker():
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    payload = _payload(
        ("Speaker 1", "Hi, Cal."),
        ("Speaker 2", "Hi."),
        entities=["Cal Five"],
    )
    resolved = resolve_speakers(
        payload,
        _meta("Call 1"),
        cfg,
        model=_seating_model({"Speaker 1": "Ada One", "Speaker 2": "Cal Five"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == [
        "Ada One",
        "Cal Five",
    ]
    assert resolved.assignments[1].source == "model"
    assert resolved.assignments[0].source == "model"


def test_split_labels_from_a_kickoff_intro_share_full_names():
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    payload = _payload(
        ("Speaker 1", "Call 1 with Cal from Client 1."),
        ("Speaker 1", "Hi, Cal."),
        ("Speaker 2", "Hi."),
        ("Cal", "Line 4."),
        ("Ada", "Line 5."),
        entities=["Cal Five", "Ada One", "Person 8", "Person 9"],
    )
    resolved = resolve_speakers(
        payload,
        _meta("Call 1"),
        cfg,
        model=_seating_model(
            {
                "Speaker 1": "Ada One",
                "Speaker 2": "Cal Five",
                "Cal": "Cal Five",
                "Ada": "Ada One",
            }
        ),
    )
    assert {line.speaker for line in resolved.payload.transcript} == {
        "Ada One",
        "Cal Five",
    }
    assert [item.as_dict()["id"] for item in resolved.assignments] == ["Ada One", "Cal Five"]
    assert resolved.review_notes == ()


def test_label_that_is_already_a_name_adopts_the_roster_form():
    payload = _payload(
        ("Cal", "Line 1."),
        ("Ada", "Line 2."),
        entities=["Cal Five", "Ada One"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Cal": "Cal Five", "Ada": "Ada One"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == ["Cal Five", "Ada One"]
    assert resolved.assignments[0].source == "model"


def test_raw_first_name_uses_the_roster_when_the_model_skips_it():
    cfg = _config(speakers=_speakers(recorder_name="Ada One", known_people=("Bea Two",)))
    payload = _payload(
        ("Ada", "Line 1."),
        ("Bea", "Line 2."),
        ("Speaker 1", "03"),
    )
    resolved = resolve_speakers(
        payload,
        _meta("Call 1"),
        cfg,
        model=_seating_model({"Speaker 1": ""}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == [
        "Ada One",
        "Bea Two",
        "Speaker 1",
    ]
    ada = next(item for item in resolved.assignments if item.raw_label == "Ada")
    bea = next(item for item in resolved.assignments if item.raw_label == "Bea")
    assert ada.source == "label"
    assert ada.confidence == 1.0
    assert bea.label == "Bea Two"
    assert bea.source == "label"


def test_raw_first_name_stays_when_two_people_share_it():
    cfg = _config(speakers=_speakers(known_people=("Bea Three", "Bea Four")))
    payload = _payload(("Bea", "Line 1."))
    resolved = resolve_speakers(payload, _meta(), cfg, model=_seating_model({}))
    assert resolved.payload.transcript[0].speaker == "Bea"
    assert resolved.assignments[0].source == "unmapped"


def test_shared_labels_fold_into_one_profile():
    payload = _payload(
        ("Speaker 2", "Line 1."),
        ("Gia", "Line 2."),
        entities=["Gia"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Speaker 2": "Gia", "Gia": "Gia"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == ["Gia", "Gia"]
    assert len(resolved.assignments) == 1
    assert resolved.assignments[0].raw_labels == ("Speaker 2", "Gia")
    assert resolved.assignments[0].as_dict()["id"] == "Gia"
    assert resolved.review_notes == ()


def test_shared_name_note_follows_the_supervisor():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            system = str(kwargs.get("system", ""))
            if "people supported by the notes" in system:
                return '{"speakers":[{"raw_label":"Speaker 1","name":"Ada One","confidence":0.95}]}'
            return (
                '{"refinements":[{"raw_label":"Speaker 3","new_label":"Ada One","reason":"same voice"}],'
                '"orphan_assignments":[],"review_notes":[]}'
            )

    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    payload = _payload(
        ("Speaker 1", "Line 1."),
        ("Speaker 3", "Line 2."),
    )
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(payload, _meta())
    assert [line.speaker for line in resolved.payload.transcript] == ["Ada One", "Ada One"]
    assert len(resolved.assignments) == 1
    assert resolved.assignments[0].raw_labels == ("Speaker 1", "Speaker 3")
    assert resolved.assignments[0].as_dict()["id"] == "Ada One"
    assert resolved.review_notes == ()


def test_fold_keeps_the_first_tone_and_fills_a_blank():
    seated = SpeakerAssignment(
        raw_label="Speaker 1",
        label="Ada One",
        confidence=0.95,
        source="model",
        attributes=SpeakerAttributes(gender="female", tone="warm", accent="British", role="Host"),
    )
    later = SpeakerAssignment(
        raw_label="Speaker 3",
        label="Ada One",
        confidence=0.8,
        source="supervisor",
        attributes=SpeakerAttributes(tone="brisk"),
    )
    short = SpeakerAssignment(
        raw_label="Ada",
        label="Ada",
        confidence=0.5,
        source="label",
        person_path="People/Ada One.md",
    )
    other = SpeakerAssignment(
        raw_label="Speaker 2",
        label="Bea Two",
        confidence=0.9,
        source="model",
        attributes=SpeakerAttributes(tone="plain"),
    )
    cousin = SpeakerAssignment(
        raw_label="Speaker 4",
        label="Ada Three",
        confidence=0.9,
        source="model",
    )
    folded = fold_assignments((seated, later, short, other, cousin))
    assert [item.label for item in folded] == ["Ada One", "Bea Two", "Ada Three"]
    ada = folded[0]
    assert ada.raw_labels == ("Speaker 1", "Speaker 3", "Ada")
    assert ada.attributes.tone == "warm"
    assert ada.attributes.gender == "female"
    assert ada.attributes.accent == "British"
    assert ada.attributes.role == "Host"
    assert ada.confidence == 0.95
    assert ada.person_path == "People/Ada One.md"
    assert ada.as_dict()["id"] == "Ada One"


def test_recording_profile_counts_people_after_the_fold():
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    payload = _payload(
        ("Speaker 1", "Ada One speaking."),
        ("Speaker 2", "Bea Two speaking."),
        ("Speaker 3", "Ada One again."),
        ("Speaker 4", "Bea Two again."),
        entities=["Ada One", "Bea Two"],
    )
    resolved = resolve_speakers(
        payload,
        _meta("Call 1"),
        cfg,
        model=_seating_model(
            {
                "Speaker 1": "Ada One",
                "Speaker 2": "Bea Two",
                "Speaker 3": "Ada One",
                "Speaker 4": "Bea Two",
            }
        ),
    )
    assert [item.as_dict()["id"] for item in resolved.assignments] == ["Ada One", "Bea Two"]
    assert resolved.context.profile == "phone_call"
    assert resolved.review_notes == ()


def test_seating_model_reads_the_full_transcript():
    seen: dict[str, str] = {}
    payload = MeetingPayload(
        summary="A short brief.",
        transcript=[
            VoiceTranscriptLine(speaker="Speaker 1", text="One."),
            VoiceTranscriptLine(speaker="Speaker 1", text="Two."),
            VoiceTranscriptLine(speaker="Speaker 1", text="Three."),
            VoiceTranscriptLine(speaker="Speaker 1", text="Four."),
            VoiceTranscriptLine(speaker="Speaker 1", text="Five."),
            VoiceTranscriptLine(speaker="Speaker 1", text="UNIQUE_TAIL_MARKER"),
        ],
    )
    SpeakerResolver(_config(), model=_seating_model({"Speaker 1": ""}, seen)).resolve(payload, _meta())
    prompt = seen["prompt"]
    assert "UNIQUE_TAIL_MARKER" in prompt
    assert "[5] Speaker 1: UNIQUE_TAIL_MARKER" in prompt


def test_model_failure_is_written_on_the_note():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "people supported by the notes" in str(kwargs.get("system", "")):
                raise RuntimeError("truncated output")
            return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'

    payload = _payload(("Speaker 1", "Hello."), ("Speaker 2", "Hello."))
    resolved = SpeakerResolver(_config(), model=FakeModel()).resolve(payload, _meta())
    assert any("Speaker model resolve failed: truncated output" in note for note in resolved.review_notes)
    assert resolved.payload.transcript[0].speaker == "Speaker 1"


def test_cut_off_speaker_json_is_retried_once():
    class FakeModel:
        def __init__(self) -> None:
            self.seating_calls = 0

        def complete_json(self, **kwargs: object) -> str:
            system = str(kwargs.get("system", ""))
            assert kwargs.get("thinking_level") == "minimal"
            assert kwargs.get("max_output_tokens") == 8192
            if "Audit meeting transcript" in system:
                return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'
            self.seating_calls += 1
            if self.seating_calls == 1:
                raise RuntimeError("Invalid JSON: EOF while parsing a string at line 10")
            return '{"speakers":[{"raw_label":"Speaker 1","name":"Ivy Eleven","confidence":0.95}]}'

    model = FakeModel()
    payload = _payload(("Speaker 1", "Line 1."), entities=["Ivy Eleven"])
    resolved = SpeakerResolver(_config(), model=model).resolve(payload, _meta("Call 1"))
    assert model.seating_calls == 2
    assert resolved.payload.transcript[0].speaker == "Ivy Eleven"
    assert resolved.review_notes == ()


def test_pronouns_and_common_words_not_adopted_as_speaker_names():
    payload = _payload(
        ("Speaker 1", "This is it, we are ready."),
        ("Speaker 2", "I am good, let's start."),
    )
    resolved = resolve_speakers(payload, _meta(), _config())
    speakers = {line.speaker for line in resolved.payload.transcript}
    assert "It" not in speakers
    assert "Good" not in speakers


def test_model_does_not_adopt_it_from_this_is_it():
    payload = _payload(("Speaker 1", "This is it, we are ready."))
    resolved = resolve_speakers(
        payload,
        _meta("Hal Ten and Ada One"),
        _config(speakers=_speakers(recorder_name="Ada One")),
        notes="Hal and Ada talked about item 1.",
        model=_seating_model({"Speaker 1": "It"}),
    )
    assert resolved.payload.transcript[0].speaker == "Speaker 1"


def test_supervisor_skips_a_fully_seated_transcript():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "Audit meeting transcript" in str(kwargs.get("system", "")):
                raise AssertionError("supervisor should not run")
            return '{"speakers":[{"raw_label":"Speaker 1","name":"Mark","confidence":0.95}]}'

    payload = _payload(("Speaker 1", "I'm Mark."), entities=["Mark"])
    resolved = SpeakerResolver(_config(), model=FakeModel()).resolve(payload, _meta())
    assert resolved.payload.transcript[0].speaker == "Mark"
    assert resolved.review_notes == ()


def test_exact_people_file_uses_full_stem(tmp_path: Path):
    people = tmp_path / "People"
    people.mkdir()
    (people / "Pat Lee.md").write_text(
        "---\ngender: male\n---\n# Pat Lee\n",
        encoding="utf-8",
    )
    cfg = _config(
        speakers=_speakers(recorder_name="Pat Lee"),
        entity_roots=(EntityRoot(path="People", entity_type="person"),),
    )
    payload = _payload(("Speaker 1", "Need to remember to email Andrew."))
    resolved = resolve_speakers(
        payload,
        _meta("Home memo"),
        cfg,
        tmp_path,
        model=_seating_model({"Speaker 1": "Pat Lee"}),
    )
    assert resolved.payload.transcript[0].speaker == "Pat Lee"
    assert resolved.assignments[0].person_path == "People/Pat Lee.md"


def test_repair_keeps_finished_speaker_rows_and_drops_the_cut_off_one():
    repaired = repair_json(
        '{"speakers":[{"raw_label":"Speaker 1","name":"Ada One","confidence":0.95},'
        '{"raw_label":"Speaker 2","name":"Iv'
    )
    assert repaired is not None
    assert "Ada One" in repaired
    assert "Speaker 2" not in repaired


def test_repair_returns_none_when_the_first_row_is_cut_off():
    assert repair_json('{"speakers":[{"raw_label":"Speaker 1","name":"Ad') is None


def test_cut_off_seating_keeps_the_finished_name():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "Audit meeting transcript" in str(kwargs.get("system", "")):
                return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'
            return (
                '{"speakers":[{"raw_label":"Speaker 1","name":"Ada One","confidence":0.95},'
                '{"raw_label":"Speaker 2","name":"Iv'
            )

    payload = _payload(("Speaker 1", "Line 1."), ("Speaker 2", "Line 2."))
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(payload, _meta("Call 1"))
    assert resolved.payload.transcript[0].speaker == "Ada One"
    assert resolved.payload.transcript[1].speaker == "Speaker 2"
    assert any("Kept the finished rows" in note for note in resolved.review_notes)


def test_person_title_replaces_a_misheard_name_on_a_two_person_call():
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    payload = MeetingPayload(
        summary="Ada One spoke with Cal about Cal's plan.",
        entities=["Cal", "Org One"],
        action_items=[MeetingActionItem(task="Send follow-up notes for Cal.", assignee="Cal")],
        transcript=[
            VoiceTranscriptLine(speaker="Speaker 1", text="Hello, Cal?"),
            VoiceTranscriptLine(speaker="Speaker 2", text="Hi Ada."),
        ],
    )
    resolved = resolve_speakers(
        payload,
        _meta("Bea Two"),
        cfg,
        model=_seating_model({"Speaker 1": "Ada One", "Speaker 2": "Cal"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == ["Ada One", "Bea Two"]
    assert resolved.payload.transcript[0].text == "Hello, Cal?"
    assert resolved.payload.summary == "Ada One spoke with Bea Two about Bea Two's plan."
    assert resolved.payload.action_items[0].task == "Send follow-up notes for Bea Two."
    assert resolved.payload.action_items[0].assignee == "Bea Two"
    assert resolved.payload.entities == ["Bea Two", "Org One"]
    assert resolved.assignments[1].label == "Bea Two"
    assert resolved.assignments[1].source == "title"


def test_meeting_title_does_not_rename_a_speaker():
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    for title in (
        "Weekly Sync",
        "OrgOne Hiring",
        "Image Audit Engineering",
        "Test RAG",
        "Cal OrgTwo",
    ):
        payload = _payload(
            ("Speaker 1", f"Hello, Cal. This conversation is the {title}."),
            ("Speaker 2", "Hi Ada."),
            entities=["Cal"],
        )
        resolved = resolve_speakers(
            payload,
            _meta(title),
            cfg,
            model=_seating_model({"Speaker 1": "Ada One", "Speaker 2": "Cal"}),
        )
        assert resolved.payload.transcript[1].speaker == "Cal", title


def test_person_title_does_not_overwrite_a_trusted_vault_speaker():
    cfg = _config(speakers=_speakers(recorder_name="Ada One", known_people=("Cal Five",)))
    payload = _payload(
        ("Speaker 1", "Hello, Cal."),
        ("Speaker 2", "Hi Ada."),
    )
    resolved = resolve_speakers(
        payload,
        _meta("Bea Two"),
        cfg,
        model=_seating_model({"Speaker 1": "Ada One", "Speaker 2": "Cal Five"}),
    )
    assert resolved.payload.transcript[1].speaker == "Cal Five"


def test_person_title_does_not_fire_for_three_speakers():
    cfg = _config(speakers=_speakers(recorder_name="Ada One"))
    payload = _payload(
        ("Speaker 1", "Hi Cal and Dee."),
        ("Speaker 2", "Hello."),
        ("Speaker 3", "Hey."),
        entities=["Cal", "Dee"],
    )
    resolved = resolve_speakers(
        payload,
        _meta("Bea Two"),
        cfg,
        model=_seating_model({"Speaker 1": "Ada One", "Speaker 2": "Cal", "Speaker 3": "Dee"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == ["Ada One", "Cal", "Dee"]
