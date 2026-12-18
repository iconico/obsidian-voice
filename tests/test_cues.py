"""Transcript cues: off by default, measured pauses, marks only at render."""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from src.config import Settings
from src.models import MeetingPayload, SilenceSpan, VoiceTranscriptLine
from src.processing.audio_chunk import detect_silences, parse_silence_log, stitch_transcripts
from src.processing.cues import render_transcript, shift_start_s
from src.processing.entity_config import EntityConfig, parse_entity_config
from src.processing.generator import format_transcript
from src.processing.native_audio import (
    CuedSpeechLine,
    CuedTranscriptDraft,
    NativeAudioTranscriber,
    SpeechLine,
    TranscriptDraft,
    speech_lines,
)
from src.processing.speakers import SpeakerAssignment, SpeakerResolver
from src.processing.transcript_config import DEFAULT_MARKERS, TranscriptConfig


def _nums(start: int, count: int) -> str:
    return " ".join(f"{number:02d}" for number in range(start, start + count))


def _payload(*lines: VoiceTranscriptLine, silences: list[SilenceSpan] | None = None) -> MeetingPayload:
    return MeetingPayload(
        summary="Talk",
        transcript=list(lines),
        silences=silences or [],
        pause_seconds=8,
    )


def _transcriber() -> NativeAudioTranscriber:
    settings = Settings(
        gcp_project="test-project",
        ingest_bucket="my-ingest",
        gemini_api_key="test-key",
    )
    return NativeAudioTranscriber(settings=settings, storage_client=MagicMock())


def _line_properties(model: type[Any]) -> set[str]:
    schema = model.model_json_schema()
    name = next(item for item in schema["$defs"] if item.endswith("SpeechLine"))
    return set(schema["$defs"][name]["properties"])


def test_missing_transcript_block_leaves_cues_off():
    cfg = parse_entity_config("inbox_path: Inbox/Voice Inbox\n")
    assert cfg.transcript.cues is False
    assert cfg.transcript.pause_seconds == 8
    assert cfg.transcript.markers == DEFAULT_MARKERS


def test_transcript_block_parses_the_closed_list():
    cfg = parse_entity_config(
        """
transcript:
  cues: true
  pause_seconds: 8
  markers: [pause, applause, laughs, scoffs, sighs, groans, angry, yells, whispers, voice breaks, cries, gasps, crosstalk, cuts off, aside, sarcastically, hesitates]
"""
    )
    assert cfg.transcript.cues is True
    assert cfg.transcript.pause_seconds == 8
    assert "sarcastically" not in cfg.transcript.markers
    assert "hesitates" not in cfg.transcript.markers
    assert cfg.transcript.markers == DEFAULT_MARKERS


def test_example_vault_leaves_cues_off():
    path = (
        Path(__file__).resolve().parents[1]
        / "examples"
        / "vault-minimal"
        / "System"
        / "Ingest"
        / "entities.yaml"
    )
    cfg = parse_entity_config(path.read_text(encoding="utf-8"))
    assert cfg.transcript.cues is False


def test_cues_off_keeps_the_speaker_text_schema_and_prompt():
    transcriber = _transcriber()
    assert transcriber._transcript_schema() is TranscriptDraft
    assert _line_properties(TranscriptDraft) == {"speaker", "text"}
    prompt = transcriber._build_prompt()
    assert "Leave cue empty" not in prompt
    assert "{cues}" not in prompt


def test_cues_on_adds_start_and_cue_and_only_the_allowed_marks():
    transcriber = _transcriber()
    transcriber.set_transcript_config(TranscriptConfig(cues=True, markers=("pause", "sighs", "laughs")))
    assert transcriber._transcript_schema() is CuedTranscriptDraft
    assert _line_properties(CuedTranscriptDraft) == {"speaker", "text", "start_s", "cue"}
    prompt = transcriber._build_prompt()
    assert "Leave cue empty" in prompt
    assert "sighs" in prompt
    assert "laughs" in prompt
    assert "pause is not a cue" in prompt
    assert "sarcastically" not in prompt


def test_model_pause_and_unknown_cues_are_dropped():
    draft = CuedTranscriptDraft(
        has_speech=True,
        transcript=[
            CuedSpeechLine(speaker="Person 1", text="01", start_s=1.5, cue="pause"),
            CuedSpeechLine(speaker="Person 1", text="02", start_s=-1, cue="LAUGHS"),
            CuedSpeechLine(speaker="Person 1", text="03", start_s=4, cue="sarcastically"),
        ],
    )
    lines = speech_lines(draft, DEFAULT_MARKERS)
    assert lines[0].cue == ""
    assert lines[0].start_s == 1.5
    assert lines[1].cue == "laughs"
    assert lines[1].start_s is None
    assert lines[2].cue == ""
    plain = TranscriptDraft(
        has_speech=True,
        transcript=[SpeechLine(speaker="Person 1", text="04")],
    )
    assert speech_lines(plain, DEFAULT_MARKERS)[0].start_s is None
    assert speech_lines(plain, DEFAULT_MARKERS)[0].cue == ""


def test_embedded_transcript_json_is_cut_out_of_the_line():
    blob = (
        '{ "has_speech": true, "transcript": ['
        '{ "speaker": "Speaker 1", "text": "inner \\"line\\"", "start_s": 0, "cue": "" }'
        "] }```"
    )
    draft = CuedTranscriptDraft(
        has_speech=True,
        transcript=[
            CuedSpeechLine(speaker="Person 1", text=f"you know, there{blob}of, the network.", start_s=1),
            CuedSpeechLine(speaker="Person 2", text="Next turn.", start_s=2),
        ],
    )
    lines = speech_lines(draft, DEFAULT_MARKERS)
    assert [line.text for line in lines] == ["you know, there of, the network.", "Next turn."]
    assert "has_speech" not in lines[0].text
    assert lines[0].start_s == 1


def test_a_line_that_is_only_transcript_json_is_dropped():
    draft = TranscriptDraft(
        has_speech=True,
        transcript=[
            SpeechLine(speaker="Person 1", text='```json\n{"has_speech": true, "transcript": []}\n```'),
            SpeechLine(speaker="Person 2", text="Still here."),
        ],
    )
    assert [line.text for line in speech_lines(draft, DEFAULT_MARKERS)] == ["Still here."]


def test_the_words_has_speech_stay_when_they_are_not_a_transcript():
    draft = TranscriptDraft(
        has_speech=True,
        transcript=[SpeechLine(speaker="Person 1", text='He said "has_speech" out loud.')],
    )
    assert speech_lines(draft, DEFAULT_MARKERS)[0].text == 'He said "has_speech" out loud.'


def _reply(text: str) -> MagicMock:
    response = MagicMock()
    response.text = json.dumps(
        {"has_speech": True, "transcript": [{"speaker": "Person 1", "text": text}]}
    )
    return response


def test_a_nested_transcript_retries_the_chunk_then_keeps_a_clean_line():
    transcriber = _transcriber()
    transcriber.retry_delay = 0
    transcriber._make_client = MagicMock()
    buried = 'you know, there{ "has_speech": true, "transcript": [] }```of, the network.'
    clean = "you know, there is often no outside connection."
    transcriber._generate_content = MagicMock(side_effect=[_reply(buried), _reply(clean)])
    payload = transcriber._transcribe_part(MagicMock())
    assert payload.transcript[0].text == clean
    assert transcriber._generate_content.call_count == 2


def test_a_nested_transcript_is_cut_out_after_the_last_attempt():
    transcriber = _transcriber()
    transcriber.retry_delay = 0
    transcriber._make_client = MagicMock()
    buried = 'you know, there{ "has_speech": true, "transcript": [] }```of, the network.'
    transcriber._generate_content = MagicMock(return_value=_reply(buried))
    payload = transcriber._transcribe_part(MagicMock())
    assert payload.transcript[0].text == "you know, there of, the network."
    assert "has_speech" not in payload.transcript[0].text
    assert transcriber._generate_content.call_count == transcriber.max_retries


def test_chunk_offset_moves_start_s_onto_the_file_clock():
    payload = _payload(VoiceTranscriptLine(speaker="Person 1", text="01", start_s=2.5, cue="sighs"))
    shifted = shift_start_s(payload, 540)
    assert shifted.transcript[0].start_s == 542.5
    assert shifted.transcript[0].cue == "sighs"
    assert shift_start_s(payload, 0) is payload
    untimed = _payload(VoiceTranscriptLine(speaker="Person 1", text="01"))
    assert shift_start_s(untimed, 10).transcript[0].start_s is None


def test_seven_second_gap_stays_unmarked_and_nine_second_gap_is_a_pause():
    log = """
[silencedetect] silence_start: 1.0
[silencedetect] silence_end: 8.0 | silence_duration: 7.0
[silencedetect] silence_start: 20.0
[silencedetect] silence_end: 29.0 | silence_duration: 9.0
silence_start: 40
"""
    spans = parse_silence_log(log, min_seconds=8)
    assert [(span.start_s, span.end_s) for span in spans] == [(20.0, 29.0)]
    rendered = render_transcript(
        _payload(
            VoiceTranscriptLine(speaker="Person 1", text="01", start_s=0),
            VoiceTranscriptLine(speaker="Person 1", text="02", start_s=10),
            VoiceTranscriptLine(speaker="Person 1", text="03", start_s=30),
            silences=spans,
        )
    )
    assert rendered == "**Person 1:** 01\n\n**Person 1:** 02\n\n*pause, 9s*\n\n**Person 1:** 03"


def test_missing_or_backwards_times_invent_no_pause():
    silence = [SilenceSpan(start_s=1, end_s=12)]
    missing = _payload(
        VoiceTranscriptLine(speaker="Person 1", text="01", start_s=0),
        VoiceTranscriptLine(speaker="Person 1", text="02"),
        silences=silence,
    )
    backwards = _payload(
        VoiceTranscriptLine(speaker="Person 1", text="01", start_s=20),
        VoiceTranscriptLine(speaker="Person 1", text="02", start_s=1),
        silences=silence,
    )
    assert "pause" not in render_transcript(missing)
    assert "pause" not in render_transcript(backwards)


def test_line_cues_render_outside_the_words_stitch_compares():
    shared = _nums(1, 12)
    first = [
        VoiceTranscriptLine(speaker="Person 1", text=shared, cue="laughs", start_s=1),
        VoiceTranscriptLine(speaker="Person 1", text=_nums(40, 8), start_s=5),
    ]
    second = [
        VoiceTranscriptLine(speaker="Person 1", text=shared, cue="angry", start_s=40),
        VoiceTranscriptLine(speaker="Person 2", text=_nums(60, 8), start_s=50),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.text for line in stitched].count(shared) == 1
    assert all("laughs" not in line.text and "angry" not in line.text and "*" not in line.text for line in stitched)
    kept = next(line for line in stitched if line.text == shared)
    assert kept.cue == "laughs"
    note = render_transcript(_payload(*stitched))
    plain = format_transcript(_payload(*stitched))
    assert "*laughs*" in note
    assert "*angry*" not in note
    assert "laughs" not in plain
    assert "angry" not in plain


def test_applause_is_its_own_line():
    rendered = render_transcript(
        _payload(VoiceTranscriptLine(speaker="Person 1", text="01 02", cue="applause"))
    )
    assert rendered == "*applause*\n\n**Person 1:** 01 02"


def test_seating_keeps_cue_and_time():
    payload = _payload(VoiceTranscriptLine(speaker="Speaker 1", text="01 02", start_s=3.5, cue="sighs"))
    renamed = SpeakerResolver(EntityConfig(), None)._apply(
        payload,
        (SpeakerAssignment(raw_label="Speaker 1", label="Person 1", confidence=1, source="label"),),
    )
    line = renamed.transcript[0]
    assert line.speaker == "Person 1"
    assert line.start_s == 3.5
    assert line.cue == "sighs"
    assert "*sighs*" in render_transcript(renamed)
    assert "sighs" not in format_transcript(renamed)


def test_detect_silences_asks_ffmpeg_for_the_vault_minimum(tmp_path: Path, monkeypatch):
    clip = tmp_path / "clip.m4a"
    clip.write_bytes(b"x")
    seen: dict[str, list[str]] = {}

    def fake_run(cmd: list[str], **_kwargs: object) -> object:
        seen["cmd"] = cmd

        class Proc:
            returncode = 0
            stderr = "silence_start: 1\nsilence_end: 10 | silence_duration: 9\n"
            stdout = ""

        return Proc()

    monkeypatch.setattr("src.processing.audio_chunk._tool", lambda name: name)
    monkeypatch.setattr("src.processing.audio_chunk.subprocess.run", fake_run)
    spans = detect_silences(clip, min_seconds=8)
    assert "silencedetect=noise=-35dB:d=8" in seen["cmd"]
    assert spans[0].start_s == 1
    assert spans[0].end_s == 10
