"""Tests for overlapping audio windows and transcript stitch."""

from itertools import pairwise

from src.models import MeetingActionItem, MeetingPayload, VoiceTranscriptLine
from src.processing.audio_chunk import (
    is_truncated_output,
    merge_payloads,
    overlap_prefix_len,
    plan_windows,
    stitch_transcripts,
)


def _line(text: str, speaker: str = "Speaker 1") -> VoiceTranscriptLine:
    return VoiceTranscriptLine(speaker=speaker, text=text)


def _nums(start: int, count: int) -> str:
    return " ".join(f"{number:02d}" for number in range(start, start + count))


# Shared runs are long enough to cross the seam. Neighboring blocks do not share 8 words.
_BLOCK = _nums(1, 20)
_BLOCK_NEXT = _nums(4, 18)
_BLOCK_B = _nums(30, 16)
_BLOCK_B_NEXT = _nums(32, 16)


def test_plan_windows_short_file_is_one_window():
    assert plan_windows(10 * 60_000, 20 * 60_000, 60_000) == [(0, 10 * 60_000)]


def test_plan_windows_covers_with_overlap():
    chunk = 20 * 60_000
    overlap = 60_000
    duration = 72 * 60_000
    windows = plan_windows(duration, chunk, overlap)
    assert windows[0] == (0, chunk)
    assert windows[1][0] == chunk - overlap
    assert windows[-1][1] == duration
    for prev, nxt in pairwise(windows):
        assert nxt[0] < prev[1]
        assert nxt[0] == prev[0] + (chunk - overlap) or nxt[1] == duration


def test_plan_windows_merges_tiny_tail():
    windows = plan_windows(20 * 60_000 + 30_000, 20 * 60_000, 60_000)
    assert len(windows) == 1
    assert windows[0] == (0, 20 * 60_000 + 30_000)


def test_overlap_prefix_len_exact_seam():
    prev = [_line("01"), _line("02"), _line("03")]
    nxt = [_line("02"), _line("03"), _line("04")]
    assert overlap_prefix_len(prev, nxt) == 2


def test_overlap_prefix_len_fuzzy_containment():
    prev = [_line(_nums(1, 9))]
    nxt = [_line(_nums(4, 6))]
    assert overlap_prefix_len(prev, nxt) == 1


def test_stitch_transcripts_drops_overlap():
    first = [_line("01"), _line("02"), _line("03")]
    second = [_line("02"), _line("03"), _line("04")]
    assert [line.text for line in stitch_transcripts([first, second])] == [
        "01",
        "02",
        "03",
        "04",
    ]


def test_stitch_joins_an_eight_word_overlap():
    spoken = _nums(1, 8)
    first = [_line(spoken, "Speaker 1")]
    second = [
        _line(f"{spoken} 09", "Person 1"),
        _line(_nums(40, 8), "Person 1"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Person 1", "Person 1"]


def test_stitch_ignores_a_seven_word_overlap():
    spoken = _nums(1, 7)
    first = [_line(spoken, "Speaker 1")]
    second = [
        _line(spoken, "Person 2"),
        _line(_nums(40, 9), "Person 2"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Person 2"]


def test_stitch_joins_real_name_back_across_a_paraphrased_seam():
    first = [
        _line(_nums(80, 8), "Speaker 1"),
        _line(_BLOCK, "Speaker 1"),
    ]
    second = [
        _line(_BLOCK_NEXT, "Person 1"),
        _line(_nums(70, 7), "Person 1"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.text for line in stitched] == [
        _nums(80, 8),
        _BLOCK,
        _nums(70, 7),
    ]
    assert {line.speaker for line in stitched} == {"Person 1"}


def test_stitch_joins_speaker_chain_across_three_chunks():
    first = [_line(_BLOCK, "Speaker 1"), _line(_nums(90, 2), "Speaker 1")]
    second = [_line(_BLOCK_NEXT, "Person 1"), _line(_BLOCK_B, "Person 1")]
    third = [_line(_BLOCK_B_NEXT, "Speaker 2"), _line(_nums(92, 2), "Speaker 2")]
    stitched = stitch_transcripts([first, second, third])
    assert [line.text for line in stitched] == [_BLOCK, _nums(90, 2), _BLOCK_B, _nums(92, 2)]
    assert {line.speaker for line in stitched} == {"Person 1"}


def test_stitch_keeps_earliest_generic_label_across_chunks():
    first = [_line(_BLOCK, "Speaker 1")]
    second = [_line(_BLOCK_NEXT, "Speaker 2"), _line(_nums(61, 3), "Speaker 2")]
    stitched = stitch_transcripts([first, second])
    assert [line.text for line in stitched] == [_BLOCK, _nums(61, 3)]
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 1"]


def test_stitch_does_not_join_different_real_names():
    first = [_line(_BLOCK, "Person 2")]
    second = [_line(_BLOCK_NEXT, "Person 3"), _line(_nums(61, 3), "Person 3")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Person 2", "Person 3"]


def test_stitch_joins_across_filler_words():
    words = _nums(50, 16).split()
    spoken = " ".join(words)
    mumbled = " ".join([*words[:8], "um", *words[8:]])
    stitched = stitch_transcripts(
        [
            [_line(spoken, "Speaker 2")],
            [_line(mumbled, "Person 4"), _line(_nums(61, 3), "Person 4")],
        ]
    )
    assert [line.speaker for line in stitched] == ["Person 4", "Person 4"]


def test_stitch_ignores_short_acknowledgement_when_joining_speakers():
    first = [_line("01", "Speaker 1"), _line("02", "Speaker 1")]
    second = [_line("01", "Person 2"), _line("03", "Person 2")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 1", "Person 2", "Person 2"]


def test_stitch_does_not_pull_an_unjoined_earlier_speaker_into_a_later_chain():
    opening = _nums(80, 12)
    first = [_line(opening, "Speaker 2"), _line(_BLOCK, "Speaker 1")]
    second = [_line(_BLOCK_NEXT, "Person 1"), _line(_BLOCK_B, "Speaker 2")]
    third = [_line(_BLOCK_B_NEXT, "Person 3"), _line("60", "Person 3")]
    stitched = stitch_transcripts([first, second, third])
    assert [(line.speaker, line.text) for line in stitched] == [
        ("Speaker 2", opening),
        ("Person 1", _BLOCK),
        ("Person 3", _BLOCK_B),
        ("Person 3", "60"),
    ]


def test_stitch_same_label_votes_block_one_mislabeled_line():
    line_a = _nums(100, 12)
    line_b = _nums(120, 12)
    line_c = _nums(140, 12)
    line_d = _nums(160, 12)
    first = [
        _line(line_a, "Person 1"),
        _line(line_b, "Person 1"),
        _line(line_c, "Person 1"),
    ]
    second = [
        _line(line_a, "Person 1"),
        _line(line_b, "Person 1"),
        _line(line_c, "Speaker 1"),
        _line(line_d, "Speaker 1"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Person 1", "Person 1", "Person 1", "Speaker 1"]
    assert stitched[-1].text == line_d


def test_stitch_splits_unjoined_copies_of_the_same_speaker_label():
    first = [_line(_nums(200, 12), "Speaker 1"), _line(_nums(220, 11), "Speaker 1")]
    second = [_line(_nums(240, 12), "Speaker 1")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 1", "Speaker 2"]


def test_stitch_renumbers_around_a_generic_label_already_in_use():
    first = [_line(_nums(200, 12), "Speaker 1"), _line(_nums(260, 12), "Speaker 2")]
    second = [_line(_nums(240, 12), "Speaker 1")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 2", "Speaker 3"]


def test_stitch_same_label_overlap_keeps_the_speaker_chain():
    first = [_line(_BLOCK, "Speaker 1"), _line(_nums(90, 6), "Speaker 1")]
    second = [_line(_BLOCK_NEXT, "Speaker 1"), _line(_BLOCK_B, "Speaker 1")]
    third = [_line(_BLOCK_B_NEXT, "Person 1"), _line(_nums(92, 2), "Person 1")]
    stitched = stitch_transcripts([first, second, third])
    assert {line.speaker for line in stitched} == {"Person 1"}


def test_stitch_prefers_full_name_when_overlap_matches():
    first = [_line(_BLOCK, "Person 1"), _line(_nums(90, 2), "Person 1")]
    second = [_line(_BLOCK_NEXT, "Person 1 Lee"), _line(_nums(92, 2), "Person 1 Lee")]
    stitched = stitch_transcripts([first, second])
    assert {line.speaker for line in stitched} == {"Person 1 Lee"}


def test_merge_payloads_uniques_and_stitches():
    left = MeetingPayload(
        summary="Part 1.",
        key_decisions=["Decision 1"],
        action_items=[MeetingActionItem(task="Task 1", assignee="Person 1")],
        topics=["Topic 1", "Topic 2"],
        entities=["Entity 1", "Person 1"],
        transcript=[_line("01"), _line("02")],
    )
    right = MeetingPayload(
        summary="Part 2.",
        key_decisions=["Decision 1", "Decision 2"],
        action_items=[MeetingActionItem(task="Task 1", assignee="Person 1")],
        topics=["Topic 2", "Topic 3"],
        entities=["Person 1", "Entity 2"],
        transcript=[_line("02"), _line("03")],
    )
    merged = merge_payloads([left, right])
    assert merged.has_speech is True
    assert merged.summary == "Part 1.\n\nPart 2."
    assert merged.key_decisions == ["Decision 1", "Decision 2"]
    assert len(merged.action_items) == 1
    assert merged.topics == ["Topic 1", "Topic 2", "Topic 3"]
    assert merged.entities == ["Entity 1", "Person 1", "Entity 2"]
    assert [line.text for line in merged.transcript] == ["01", "02", "03"]


def test_merge_payloads_all_silent():
    silent = MeetingPayload(summary="No usable audio detected.", has_speech=False)
    merged = merge_payloads([silent, silent])
    assert merged.has_speech is False
    assert merged.transcript == []


def test_is_truncated_output():
    assert is_truncated_output(ValueError("Invalid JSON: EOF while parsing a string"))
    assert is_truncated_output(RuntimeError("1 validation error json_invalid"))
    assert not is_truncated_output(RuntimeError("403 permission denied"))
