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
    SpeakerHint,
    SpeakerResolver,
    calendar_hints,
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
        ("Speaker 1", "I'm good. I'm in Spain. If I'm not mistaken, Bob is here."),
        ("Speaker 2", "I'm asking because you see. My name is Maxim, I am project coordinator."),
        entities=["Pat", "Maxim", "Bob"],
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
        ("Speaker 1", "Hey Bob."),
        ("Speaker 2", "Hi mama."),
        ("Speaker 1", "You have a friend behind you."),
        ("Speaker 1", "Yeah, I'm here."),  # This is the orphan Bob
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
    cfg = _config(speakers=_speakers(known_people=("Bob Hale",)))
    payload = _payload(
        ("Speaker 1", "I'll take the high level."),
        ("Speaker 2", "Thanks, Bob."),
        entities=["Bob"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        cfg,
        model=_seating_model({"Speaker 1": "Bob Hale"}),
    )
    assert resolved.payload.transcript[0].speaker == "Bob Hale"


def test_notes_name_beats_unrelated_known_person():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "people supported by the notes" in str(kwargs.get("system", "")):
                return (
                    '{"speakers":['
                    '{"raw_label":"Speaker 1","name":"Nico Westerdale","confidence":0.95},'
                    '{"raw_label":"Speaker 2","name":"Edward Ioffe","confidence":0.9}'
                    "]}"
                )
            return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'

    payload = _payload(
        ("Speaker 1", "Can you share the Jira board?"),
        ("Speaker 2", "Ron hired me to run product. I don't read code."),
    )
    notes = "- **Edward Ioffe** — product manager, Jira\n- **Ron Vogl** — chief executive"
    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale", known_people=("Bob Kolb",)))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(
        payload,
        _meta("eLogger Ed Nico Jira permissions"),
        notes=notes,
    )
    assert [line.speaker for line in resolved.payload.transcript] == [
        "Nico Westerdale",
        "Edward Ioffe",
    ]


def test_known_person_absent_from_notes_is_not_seated():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "people supported by the notes" in str(kwargs.get("system", "")):
                return '{"speakers":[{"raw_label":"Speaker 2","name":"Bob Kolb","confidence":0.9}]}'
            return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'

    payload = _payload(
        ("Speaker 1", "Can you share the Jira board?"),
        ("Speaker 2", "Ron hired me to run product."),
    )
    notes = "- **Edward Ioffe** — product manager, Jira"
    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale", known_people=("Bob Kolb",)))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(
        payload,
        _meta("eLogger Ed Nico Jira permissions"),
        notes=notes,
    )
    assert resolved.payload.transcript[1].speaker == "Speaker 2"


def test_misheard_surname_yields_to_rag_hint():
    payload = _payload(
        ("Bob Cole", "I'll take the high level."),
        ("Cody Ogiden", "Thanks."),
        entities=["Bob Cole", "Cody Ogiden"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        hints=(SpeakerHint(name="Bob Kolb", source="rag"),),
        model=_seating_model({"Bob Cole": "Bob Kolb", "Cody Ogiden": "Cody Ogiden"}),
    )
    assert resolved.payload.transcript[0].speaker == "Bob Kolb"
    assert resolved.payload.transcript[1].speaker == "Cody Ogiden"


def test_ambiguous_first_name_stays_unmapped():
    cfg = _config(speakers=_speakers(known_people=("Bob Hale",)))
    payload = _payload(
        ("Speaker 1", "I'll take the high level."),
        ("Speaker 2", "Thanks, Bob."),
        entities=["Bob"],
    )
    resolved = resolve_speakers(payload, _meta(), cfg, hints=calendar_hints(["Bob Waghorne"]))
    assert resolved.payload.transcript[0].speaker == "Speaker 1"


def test_first_name_does_not_link_unique_people_file(tmp_path: Path):
    people = tmp_path / "People"
    people.mkdir()
    (people / "Michael Scappa.md").write_text("# Michael Scappa\n", encoding="utf-8")
    cfg = _config(entity_roots=(EntityRoot(path="People", entity_type="person"),))
    payload = _payload(("Speaker 1", "I'm Michael."), entities=["Michael"])
    resolved = resolve_speakers(
        payload,
        _meta(),
        cfg,
        tmp_path,
        model=_seating_model({"Speaker 1": "Michael"}),
    )
    assert resolved.payload.transcript[0].speaker == "Michael"
    assert resolved.assignments[0].person_path is None


def test_hi_comma_on_the_opening_seats_the_next_speaker():
    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale"))
    payload = _payload(
        ("Speaker 1", "Hi, Ron."),
        ("Speaker 2", "Hi."),
        entities=["Ron Vogl"],
    )
    resolved = resolve_speakers(
        payload,
        _meta("ELogger kickoff"),
        cfg,
        model=_seating_model({"Speaker 1": "Nico Westerdale", "Speaker 2": "Ron Vogl"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == [
        "Nico Westerdale",
        "Ron Vogl",
    ]
    assert resolved.assignments[1].source == "model"
    assert resolved.assignments[0].source == "model"


def test_split_labels_from_a_kickoff_intro_share_full_names():
    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale"))
    payload = _payload(
        ("Speaker 1", "Kickoff call meeting with Ron from eLogger."),
        ("Speaker 1", "Hi, Ron."),
        ("Speaker 2", "Hi."),
        ("Ron", "There's lots of toxic problems."),
        ("Nico", "Okay. Well, thank you for the trust."),
        entities=["Ron Vogl", "Nico Westerdale", "Andrew", "Jane"],
    )
    resolved = resolve_speakers(
        payload,
        _meta("ELogger kickoff"),
        cfg,
        model=_seating_model(
            {
                "Speaker 1": "Nico Westerdale",
                "Speaker 2": "Ron Vogl",
                "Ron": "Ron Vogl",
                "Nico": "Nico Westerdale",
            }
        ),
    )
    assert {line.speaker for line in resolved.payload.transcript} == {
        "Nico Westerdale",
        "Ron Vogl",
    }
    assert any("more than one label" in note for note in resolved.review_notes)


def test_label_that_is_already_a_name_adopts_the_roster_form():
    payload = _payload(
        ("Ron", "The company is about 25 years old."),
        ("Nico", "Mhm."),
        entities=["Ron Vogl", "Nico Westerdale"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Ron": "Ron Vogl", "Nico": "Nico Westerdale"}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == ["Ron Vogl", "Nico Westerdale"]
    assert resolved.assignments[0].source == "model"


def test_raw_first_name_uses_the_roster_when_the_model_skips_it():
    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale", known_people=("Bob Kolb",)))
    payload = _payload(
        ("Nico", "I'll send the notes."),
        ("Bob", "Sounds good."),
        ("Speaker 1", "Yeah."),
    )
    resolved = resolve_speakers(
        payload,
        _meta("Bob Maria"),
        cfg,
        model=_seating_model({"Speaker 1": ""}),
    )
    assert [line.speaker for line in resolved.payload.transcript] == [
        "Nico Westerdale",
        "Bob Kolb",
        "Speaker 1",
    ]
    nico = next(item for item in resolved.assignments if item.raw_label == "Nico")
    bob = next(item for item in resolved.assignments if item.raw_label == "Bob")
    assert nico.source == "label"
    assert nico.confidence == 1.0
    assert bob.label == "Bob Kolb"
    assert bob.source == "label"


def test_raw_first_name_stays_when_two_people_share_it():
    cfg = _config(speakers=_speakers(known_people=("Bob Hale", "Bob Waghorne")))
    payload = _payload(("Bob", "I'll take the high level."))
    resolved = resolve_speakers(payload, _meta(), cfg, model=_seating_model({}))
    assert resolved.payload.transcript[0].speaker == "Bob"
    assert resolved.assignments[0].source == "unmapped"


def test_shared_name_note_includes_a_label_that_already_matches():
    payload = _payload(
        ("Speaker 2", "The inbox loses the request."),
        ("Maria", "We can triage that mailbox."),
        entities=["Maria"],
    )
    resolved = resolve_speakers(
        payload,
        _meta(),
        _config(),
        model=_seating_model({"Speaker 2": "Maria", "Maria": "Maria"}),
    )
    assert "Maria is on more than one label (Speaker 2, Maria)." in resolved.review_notes


def test_shared_name_note_follows_the_supervisor():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            system = str(kwargs.get("system", ""))
            if "people supported by the notes" in system:
                return '{"speakers":[{"raw_label":"Speaker 1","name":"Nico Westerdale","confidence":0.95}]}'
            return (
                '{"refinements":[{"raw_label":"Speaker 3","new_label":"Nico Westerdale","reason":"same voice"}],'
                '"orphan_assignments":[],"review_notes":[]}'
            )

    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale"))
    payload = _payload(
        ("Speaker 1", "I'll send the notes."),
        ("Speaker 3", "Thanks."),
    )
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(payload, _meta())
    assert resolved.payload.transcript[1].speaker == "Nico Westerdale"
    assert "Nico Westerdale is on more than one label (Speaker 1, Speaker 3)." in resolved.review_notes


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
            return '{"speakers":[{"raw_label":"Speaker 1","name":"Chris","confidence":0.95}]}'

    model = FakeModel()
    payload = _payload(("Speaker 1", "Hey Chris."), entities=["Chris"])
    resolved = SpeakerResolver(_config(), model=model).resolve(payload, _meta("Chris elogger"))
    assert model.seating_calls == 2
    assert resolved.payload.transcript[0].speaker == "Chris"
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
        _meta("Darnell Brown and Nico Westerdale"),
        _config(speakers=_speakers(recorder_name="Nico Westerdale")),
        notes="Darnell and Nico talked with the team about the plan.",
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
        '{"speakers":[{"raw_label":"Speaker 1","name":"Nico Westerdale","confidence":0.95},'
        '{"raw_label":"Speaker 2","name":"Ch'
    )
    assert repaired is not None
    assert "Nico Westerdale" in repaired
    assert "Speaker 2" not in repaired


def test_repair_returns_none_when_the_first_row_is_cut_off():
    assert repair_json('{"speakers":[{"raw_label":"Speaker 1","name":"Ni') is None


def test_cut_off_seating_keeps_the_finished_name():
    class FakeModel:
        def complete_json(self, **kwargs: object) -> str:
            if "Audit meeting transcript" in str(kwargs.get("system", "")):
                return '{"refinements":[],"orphan_assignments":[],"review_notes":[]}'
            return (
                '{"speakers":[{"raw_label":"Speaker 1","name":"Nico Westerdale","confidence":0.95},'
                '{"raw_label":"Speaker 2","name":"Ch'
            )

    payload = _payload(("Speaker 1", "Hello Chris."), ("Speaker 2", "Hey."))
    cfg = _config(speakers=_speakers(recorder_name="Nico Westerdale"))
    resolved = SpeakerResolver(cfg, model=FakeModel()).resolve(payload, _meta("Chris elogger"))
    assert resolved.payload.transcript[0].speaker == "Nico Westerdale"
    assert resolved.payload.transcript[1].speaker == "Speaker 2"
    assert any("Kept the finished rows" in note for note in resolved.review_notes)
