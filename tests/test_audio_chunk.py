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
    prev = [_line("alpha"), _line("bravo"), _line("charlie")]
    nxt = [_line("bravo"), _line("charlie"), _line("delta")]
    assert overlap_prefix_len(prev, nxt) == 2


def test_overlap_prefix_len_fuzzy_containment():
    prev = [_line("We should follow up with Kevin Rogers tomorrow.")]
    nxt = [_line("follow up with Kevin Rogers tomorrow.")]
    assert overlap_prefix_len(prev, nxt) == 1


_HIRE = (
    "so if you want to wait longer get the hire in and then go with the vendor "
    "because you do not trust the offshore guys"
)
_HIRE_NEXT = (
    "want to wait longer get the hire in and then go with the vendor "
    "because you do not trust the offshore guys as much"
)
_RESUMES = (
    "we should review the resumes over the weekend and talk through the cheaper proposal on monday afternoon"
)
_RESUMES_NEXT = (
    "review the resumes over the weekend and talk through the cheaper proposal on monday afternoon before deciding"
)


def test_stitch_transcripts_drops_overlap():
    first = [_line("one"), _line("two"), _line("three")]
    second = [_line("two"), _line("three"), _line("four")]
    assert [line.text for line in stitch_transcripts([first, second])] == [
        "one",
        "two",
        "three",
        "four",
    ]


def test_stitch_joins_an_eight_word_overlap():
    spoken = "alpha bravo charlie delta echo foxtrot golf hotel"
    first = [_line(spoken, "Speaker 1")]
    second = [
        _line(f"{spoken} india", "Pat"),
        _line("after the seam the second chunk continues alone", "Pat"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Pat", "Pat"]


def test_stitch_ignores_a_seven_word_overlap():
    spoken = "alpha bravo charlie delta echo foxtrot golf"
    first = [_line(spoken, "Speaker 1")]
    second = [
        _line(spoken, "Bob"),
        _line("later the second chunk keeps going without a long overlap", "Bob"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Bob"]


def test_stitch_joins_real_name_back_across_a_paraphrased_seam():
    first = [
        _line("only the opening belongs to the first chunk", "Speaker 1"),
        _line(_HIRE, "Speaker 1"),
    ]
    second = [
        _line(_HIRE_NEXT, "Pat"),
        _line("this continues only in the second chunk", "Pat"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.text for line in stitched] == [
        "only the opening belongs to the first chunk",
        _HIRE,
        "this continues only in the second chunk",
    ]
    assert {line.speaker for line in stitched} == {"Pat"}


def test_stitch_joins_speaker_chain_across_three_chunks():
    first = [_line(_HIRE, "Speaker 1"), _line("opening stays", "Speaker 1")]
    second = [_line(_HIRE_NEXT, "Pat"), _line(_RESUMES, "Pat")]
    third = [_line(_RESUMES_NEXT, "Speaker 2"), _line("closing stays", "Speaker 2")]
    stitched = stitch_transcripts([first, second, third])
    assert [line.text for line in stitched] == [_HIRE, "opening stays", _RESUMES, "closing stays"]
    assert {line.speaker for line in stitched} == {"Pat"}


def test_stitch_keeps_earliest_generic_label_across_chunks():
    first = [_line(_HIRE, "Speaker 1")]
    second = [_line(_HIRE_NEXT, "Speaker 2"), _line("after the seam", "Speaker 2")]
    stitched = stitch_transcripts([first, second])
    assert [line.text for line in stitched] == [_HIRE, "after the seam"]
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 1"]


def test_stitch_does_not_join_different_real_names():
    first = [_line(_HIRE, "Bob")]
    second = [_line(_HIRE_NEXT, "Robert"), _line("after the seam", "Robert")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Bob", "Robert"]


def test_stitch_joins_across_filler_words():
    spoken = (
        "we should review the resumes over the weekend and talk "
        "through the cheaper proposal on monday"
    )
    mumbled = (
        "we should review the resumes um over the weekend and talk "
        "through the cheaper proposal on monday"
    )
    stitched = stitch_transcripts(
        [
            [_line(spoken, "Speaker 2")],
            [_line(mumbled, "Ron"), _line("after the seam", "Ron")],
        ]
    )
    assert [line.speaker for line in stitched] == ["Ron", "Ron"]


def test_stitch_ignores_short_acknowledgement_when_joining_speakers():
    first = [_line("Yeah.", "Speaker 1"), _line("after", "Speaker 1")]
    second = [_line("Yeah.", "Bob"), _line("later", "Bob")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 1", "Bob", "Bob"]


def test_stitch_does_not_pull_an_unjoined_earlier_speaker_into_a_later_chain():
    opening = "the warehouse tour is only in the opening and nobody repeats this sentence here today"
    first = [_line(opening, "Speaker 2"), _line(_HIRE, "Speaker 1")]
    second = [_line(_HIRE_NEXT, "Pat"), _line(_RESUMES, "Speaker 2")]
    third = [_line(_RESUMES_NEXT, "Robert"), _line("done", "Robert")]
    stitched = stitch_transcripts([first, second, third])
    assert [(line.speaker, line.text) for line in stitched] == [
        ("Speaker 2", opening),
        ("Pat", _HIRE),
        ("Robert", _RESUMES),
        ("Robert", "done"),
    ]


_ACCOUNTING = (
    "maria explains the accounting workflow and how the invoices get matched "
    "to purchase orders each week"
)
_INBOX = (
    "she walks through the email distribution lists and how requests get lost "
    "inside the company inbox"
)
_SCHEDULING = (
    "bob describes the field techs and the scheduling database that still needs "
    "a mobile application for contractors"
)
_SCHEDULING_NEXT = (
    "the field scheduling stays manual until the tech database and the mobile "
    "application for contractors are actually built"
)


def test_stitch_same_label_votes_block_one_mislabeled_line():
    first = [
        _line(_ACCOUNTING, "Maria"),
        _line(_INBOX, "Maria"),
        _line(_SCHEDULING, "Maria"),
    ]
    second = [
        _line(_ACCOUNTING, "Maria"),
        _line(_INBOX, "Maria"),
        _line(_SCHEDULING, "Speaker 1"),
        _line(_SCHEDULING_NEXT, "Speaker 1"),
    ]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Maria", "Maria", "Maria", "Speaker 1"]
    assert stitched[-1].text == _SCHEDULING_NEXT


_WAREHOUSE = (
    "the opening chunk only talks about the warehouse tour and the loading dock schedule today"
)
_INVOICES = (
    "a different voice in the next chunk talks about invoices and the month end close"
)
_HIRING = "second voice covers the hiring plan and the vendor shortlist for monday morning"


def test_stitch_splits_unjoined_copies_of_the_same_speaker_label():
    first = [_line(_WAREHOUSE, "Speaker 1"), _line("then that voice adds a note about the friday pickup window", "Speaker 1")]
    second = [_line(_INVOICES, "Speaker 1")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 1", "Speaker 2"]


def test_stitch_renumbers_around_a_generic_label_already_in_use():
    first = [_line(_WAREHOUSE, "Speaker 1"), _line(_HIRING, "Speaker 2")]
    second = [_line(_INVOICES, "Speaker 1")]
    stitched = stitch_transcripts([first, second])
    assert [line.speaker for line in stitched] == ["Speaker 1", "Speaker 2", "Speaker 3"]


def test_stitch_same_label_overlap_keeps_the_speaker_chain():
    first = [_line(_HIRE, "Speaker 1"), _line("opening stays in the first chunk today", "Speaker 1")]
    second = [_line(_HIRE_NEXT, "Speaker 1"), _line(_RESUMES, "Speaker 1")]
    third = [_line(_RESUMES_NEXT, "Pat"), _line("closing stays", "Pat")]
    stitched = stitch_transcripts([first, second, third])
    assert {line.speaker for line in stitched} == {"Pat"}


def test_stitch_prefers_full_name_when_overlap_matches():
    first = [_line(_HIRE, "Pat"), _line("opening", "Pat")]
    second = [_line(_HIRE_NEXT, "Pat Lee"), _line("later", "Pat Lee")]
    stitched = stitch_transcripts([first, second])
    assert {line.speaker for line in stitched} == {"Pat Lee"}


def test_merge_payloads_uniques_and_stitches():
    left = MeetingPayload(
        summary="First half.",
        key_decisions=["Extend SOW 2"],
        action_items=[MeetingActionItem(task="Ask Kevin", assignee="Pat")],
        topics=["Billing", "SOW"],
        entities=["Acme", "Pat"],
        transcript=[_line("hello"), _line("overlap")],
    )
    right = MeetingPayload(
        summary="Second half.",
        key_decisions=["Extend SOW 2", "Hire VP Eng"],
        action_items=[MeetingActionItem(task="Ask Kevin", assignee="Pat")],
        topics=["SOW", "Hiring"],
        entities=["Pat", "Acme Inc"],
        transcript=[_line("overlap"), _line("goodbye")],
    )
    merged = merge_payloads([left, right])
    assert merged.has_speech is True
    assert merged.summary == "First half.\n\nSecond half."
    assert merged.key_decisions == ["Extend SOW 2", "Hire VP Eng"]
    assert len(merged.action_items) == 1
    assert merged.topics == ["Billing", "SOW", "Hiring"]
    assert merged.entities == ["Acme", "Pat", "Acme Inc"]
    assert [line.text for line in merged.transcript] == ["hello", "overlap", "goodbye"]


def test_merge_payloads_all_silent():
    silent = MeetingPayload(summary="No usable audio detected.", has_speech=False)
    merged = merge_payloads([silent, silent])
    assert merged.has_speech is False
    assert merged.transcript == []


def test_is_truncated_output():
    assert is_truncated_output(ValueError("Invalid JSON: EOF while parsing a string"))
    assert is_truncated_output(RuntimeError("1 validation error json_invalid"))
    assert not is_truncated_output(RuntimeError("403 permission denied"))
