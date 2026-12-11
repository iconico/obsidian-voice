"""Optional transcript marks. Seating and stitching still see speaker and text only."""

from __future__ import annotations

from ..models import MeetingPayload, SilenceSpan, VoiceTranscriptLine
from .prompts import fill_prompt, load_prompt
from .transcript_config import DEFAULT_MARKERS, TranscriptConfig, normalize_cue

__all__ = [
    "DEFAULT_MARKERS",
    "TranscriptConfig",
    "cue_instructions",
    "normalize_cue",
    "render_transcript",
    "shift_start_s",
]

_STANDALONE = frozenset({"applause"})


def cue_instructions(config: TranscriptConfig) -> str:
    """Prompt snippet for Pass 1a. Empty when cues are off."""
    if not config.cues:
        return ""
    markers = [item for item in config.markers if item != "pause"]
    return fill_prompt(load_prompt("pass1_cues"), markers=", ".join(markers))


def shift_start_s(payload: MeetingPayload, offset_s: float) -> MeetingPayload:
    """Move clip-relative start_s onto the whole-file clock. Lines without a time stay put."""
    if offset_s == 0:
        return payload
    shifted: list[VoiceTranscriptLine] = []
    changed = False
    for line in payload.transcript:
        if line.start_s is None:
            shifted.append(line)
            continue
        changed = True
        shifted.append(line.model_copy(update={"start_s": line.start_s + offset_s}))
    if not changed:
        return payload
    return payload.model_copy(update={"transcript": shifted})


def render_transcript(payload: MeetingPayload) -> str:
    """Note body. Line cues prefix the words. Pauses and applause are their own paragraphs."""
    lines = payload.transcript
    slots = _pause_slots(lines, payload.silences, payload.pause_seconds)
    if not slots and all(not line.cue.strip() for line in lines):
        return "\n\n".join(f"**{line.speaker}:** {line.text}" for line in lines)
    blocks: list[str] = []
    for index, line in enumerate(lines):
        blocks.extend(slots.get(index, ()))
        blocks.extend(_speech_blocks(line))
    blocks.extend(slots.get(len(lines), ()))
    return "\n\n".join(blocks)


def _speech_blocks(line: VoiceTranscriptLine) -> list[str]:
    cue = normalize_cue(line.cue, DEFAULT_MARKERS)
    speech = f"**{line.speaker}:** {line.text}"
    if not cue:
        return [speech]
    if cue in _STANDALONE:
        return [f"*{cue}*", speech]
    body = f"*{cue}* {line.text}" if line.text else f"*{cue}*"
    return [f"**{line.speaker}:** {body}"]


def _pause_slots(
    lines: list[VoiceTranscriptLine],
    silences: list[SilenceSpan],
    pause_seconds: float,
) -> dict[int, list[str]]:
    """Index of the speech line a pause should precede. Missing or backwards times yield nothing."""
    if not silences or pause_seconds <= 0:
        return {}
    if any(line.start_s is None for line in lines):
        return {}
    times = [float(line.start_s) for line in lines if line.start_s is not None]
    if any(times[index] < times[index - 1] for index in range(1, len(times))):
        return {}
    found: dict[int, list[str]] = {}
    for span in silences:
        duration = span.end_s - span.start_s
        if duration + 1e-6 < pause_seconds:
            continue
        slot = _slot_for_silence(times, span.start_s, span.end_s)
        if slot is None:
            continue
        seconds = max(1, int(duration + 0.5))
        found.setdefault(slot, []).append(f"*pause, {seconds}s*")
    return found


def _slot_for_silence(times: list[float], start: float, end: float) -> int | None:
    """Where a silence sits on the speech clock. None when the two clocks disagree."""
    for index, stamp in enumerate(times):
        if stamp + 1e-3 < end:
            continue
        previous = times[index - 1] if index else None
        if previous is None or previous <= start + 1e-3:
            return index
        return None
    if times and times[-1] <= start + 1e-3:
        return len(times)
    return None
