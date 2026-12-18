"""Native audio transcriber chunks long files and falls back on truncated JSON."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from src.config import Settings
from src.models import MeetingPayload, VoiceTranscriptLine
from src.processing.native_audio import (
    NativeAudioTranscriber,
    Pass1bDraft,
    load_prompt,
    prior_speaker_note,
)


def _payload(text: str) -> MeetingPayload:
    return MeetingPayload(
        summary=text,
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text=text)],
    )


def _transcriber() -> NativeAudioTranscriber:
    settings = Settings(
        gcp_project="test-project",
        audio_chunk_seconds=20 * 60,
        audio_overlap_seconds=60,
        audio_single_max_seconds=25 * 60,
        gemini_api_key="test-key",
        ingest_bucket="my-ingest",
        ingest_prefix="sources/voice",
    )
    transcriber = NativeAudioTranscriber(settings=settings, storage_client=MagicMock())
    transcriber._complete_pass1b = lambda payload: payload  # type: ignore[method-assign]
    return transcriber


@patch("src.processing.native_audio.probe_duration_ms", return_value=10 * 60_000)
def test_short_audio_runs_pass1b_after_transcript(mock_probe):
    transcriber = _transcriber()
    transcriber._transcribe_part = MagicMock(return_value=_payload("short"))
    transcriber._audio_part = MagicMock(return_value="part")
    transcriber._complete_pass1b = MagicMock(
        side_effect=lambda payload: payload.model_copy(update={"summary": "from 1b"})
    )

    result = transcriber._transcribe_source(local_path=Path("clip.mp3"))

    assert result.summary == "from 1b"
    transcriber._transcribe_part.assert_called_once()
    transcriber._complete_pass1b.assert_called_once()
    mock_probe.assert_called()


@patch("src.processing.native_audio.split_audio")
@patch("src.processing.native_audio.probe_duration_ms", return_value=72 * 60_000)
def test_long_audio_chunks_and_merges(mock_probe, mock_split, tmp_path):
    transcriber = _transcriber()
    chunk_a = tmp_path / "chunk_00.mp3"
    chunk_b = tmp_path / "chunk_01.mp3"
    chunk_a.write_bytes(b"a")
    chunk_b.write_bytes(b"b")
    mock_split.return_value = [chunk_a, chunk_b]
    transcriber._transcribe_part = MagicMock(
        side_effect=[_payload("hello overlap"), _payload("overlap world")]
    )
    transcriber._audio_part = MagicMock(return_value="part")

    source = tmp_path / "long.mp3"
    source.write_bytes(b"long")
    result = transcriber._transcribe_source(local_path=source)

    assert transcriber._transcribe_part.call_count == 2
    first_call, second_call = transcriber._transcribe_part.call_args_list
    assert first_call.kwargs["prior"] == ""
    assert "Labels already in use: Speaker 1" in second_call.kwargs["prior"]
    assert "Speaker 1: hello overlap" in second_call.kwargs["prior"]
    assert "hello overlap" in result.summary
    assert "overlap world" in result.summary
    mock_probe.assert_called()
    mock_split.assert_called_once()


@patch("src.processing.native_audio.split_audio")
@patch("src.processing.native_audio.probe_duration_ms", return_value=10 * 60_000)
def test_truncated_single_pass_retries_as_chunks(mock_probe, mock_split, tmp_path):
    transcriber = _transcriber()
    chunk_a = tmp_path / "chunk_00.mp3"
    chunk_b = tmp_path / "chunk_01.mp3"
    chunk_a.write_bytes(b"a")
    chunk_b.write_bytes(b"b")
    mock_split.return_value = [chunk_a, chunk_b]
    transcriber._audio_part = MagicMock(return_value="part")
    transcriber._transcribe_part = MagicMock(
        side_effect=[
            RuntimeError("Invalid JSON: EOF while parsing a string"),
            _payload("part a"),
            _payload("part b"),
        ]
    )

    source = tmp_path / "odd.mp3"
    source.write_bytes(b"odd")
    result = transcriber._transcribe_source(local_path=source)

    assert "part a" in result.summary
    assert "part b" in result.summary
    assert transcriber._transcribe_part.call_count == 3
    mock_probe.assert_called()
    mock_split.assert_called_once()


@patch("src.processing.native_audio.probe_duration_ms", return_value=10 * 60_000)
def test_truncated_chunk_splits_again(mock_probe, tmp_path):
    transcriber = _transcriber()
    clip = tmp_path / "chunk_00.mp3"
    clip.write_bytes(b"x")
    smaller = [tmp_path / "chunk_00.mp3", tmp_path / "chunk_01.mp3"]
    for path in smaller:
        path.write_bytes(b"x")
    transcriber._audio_part = MagicMock(return_value="part")
    transcriber._transcribe_part = MagicMock(
        side_effect=[
            RuntimeError("Transcription truncated: json_invalid"),
            _payload("left"),
            _payload("right"),
        ]
    )

    with patch("src.processing.native_audio.split_audio", return_value=smaller):
        result = transcriber._transcribe_leaf_or_split(clip, tmp_path / "sub")

    assert "left" in result.summary
    assert "right" in result.summary
    assert transcriber._transcribe_part.call_count == 3
    mock_probe.assert_called()


def test_pass1_and_preflight_prompts_load_from_markdown():
    pass1 = load_prompt("pass1")
    assert "{spelling}" in pass1
    assert "{prior}" in pass1
    assert "{cues}" in pass1
    assert "has_speech" in pass1
    assert "transcript" in pass1
    assert '{"task"' not in pass1
    pass1b = load_prompt("pass1b")
    assert '{"task"' in pass1b
    assert "{transcript}" in pass1b
    assert "each organization" in pass1b.lower()
    assert "interview" not in pass1b.lower()
    preflight = load_prompt("preflight")
    assert "entities" in preflight
    assert "transcript" in preflight


def test_pass1b_prompt_uses_vault_synthesis_not_sentence_count():
    transcriber = _transcriber()
    transcriber.set_synthesis_rules("Keep the summary to one paragraph.")
    prompt = transcriber._build_pass1b_prompt(_payload("hello"))
    assert "2-4 sentence" not in prompt
    assert "Keep the summary to one paragraph." in prompt
    assert "**Speaker 1:** hello" in prompt


def test_prior_speaker_note_keeps_the_overlap_tail():
    lines = [
        VoiceTranscriptLine(speaker="Person 1", text=f"turn {index}")
        for index in range(20)
    ]
    lines.append(VoiceTranscriptLine(speaker="Person 2", text="line 99"))
    note = prior_speaker_note(lines)
    assert "Person 1: turn 0" not in note
    assert "Person 1: turn 8" not in note
    assert "Person 1: turn 9" in note
    assert "Person 2: line 99" in note
    assert note.index("Labels already in use: Person 1, Person 2") < note.index("Person 1: turn 9")


def test_prior_speaker_note_empty_without_turns():
    assert prior_speaker_note([]) == ""
    assert prior_speaker_note([VoiceTranscriptLine(speaker=" ", text="  ")]) == ""


def test_pass1a_prompt_includes_prior_speaker_labels():
    transcriber = _transcriber()
    note = prior_speaker_note(
        [
            VoiceTranscriptLine(speaker="Person 1", text="line 1"),
            VoiceTranscriptLine(speaker="Person 2", text="line 2"),
        ]
    )
    prompt = transcriber._build_prompt(prior=note)
    assert "Labels already in use: Person 1, Person 2" in prompt
    assert "Person 1: line 1" in prompt
    assert "Do not summarize" in prompt


def test_pass1a_prompt_omits_synthesis_rules():
    transcriber = _transcriber()
    transcriber.set_synthesis_rules("Keep the summary to one paragraph.")
    prompt = transcriber._build_prompt()
    assert "Keep the summary to one paragraph." not in prompt
    assert "Do not summarize" in prompt


def test_complete_pass1b_skips_silent_audio():
    transcriber = NativeAudioTranscriber(
        settings=Settings(gcp_project="test-project", ingest_bucket="my-ingest", gemini_api_key="test-key"),
        storage_client=MagicMock(),
    )
    transcriber._complete_json = MagicMock(side_effect=AssertionError("Pass 1b should not run"))
    silent = MeetingPayload(summary="No usable audio detected.", has_speech=False)
    result = transcriber._complete_pass1b(silent)
    assert result.has_speech is False
    assert result.summary == "No usable audio detected."
    transcriber._complete_json.assert_not_called()


def test_complete_pass1b_fills_notes_from_transcript():
    transcriber = NativeAudioTranscriber(
        settings=Settings(gcp_project="test-project", ingest_bucket="my-ingest", gemini_api_key="test-key"),
        storage_client=MagicMock(),
    )
    draft = Pass1bDraft(
        summary="Catch-up with Pat.",
        key_decisions=["Extend the SOW"],
        action_items=[],
        topics=["SOW"],
        entities=["Pat"],
    )
    transcriber._complete_json = MagicMock(return_value=draft.model_dump_json())
    tape = MeetingPayload(
        summary="",
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Let's extend the SOW with Pat.")],
    )
    result = transcriber._complete_pass1b(tape)
    assert result.summary == "Catch-up with Pat."
    assert result.key_decisions == ["Extend the SOW"]
    assert result.entities == ["Pat"]
    transcriber._complete_json.assert_called_once()
    kwargs = transcriber._complete_json.call_args.kwargs
    assert kwargs["schema"] is Pass1bDraft
    assert "Let's extend the SOW with Pat." in kwargs["prompt"]
