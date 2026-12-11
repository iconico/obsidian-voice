"""Split long recordings and stitch overlapping transcripts."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from difflib import SequenceMatcher
from typing import TYPE_CHECKING

from ..models import MeetingActionItem, MeetingPayload, SilenceSpan, VoiceTranscriptLine

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger(__name__)

_MIN_WINDOWS_FOR_TAIL_MERGE = 2
_MIN_STREAM_COPY_BYTES = 1000
_SEAM_LOOKBACK = 60
_MIN_WORD_BLOCK = 8
_MAX_SEAM_MISSES = 10
_MAX_HEAD_GAP = 6
_GENERIC_SPEAKER = re.compile(r"^speaker\s+(\d+)$", re.IGNORECASE)
_FILLER_WORDS = frozenset({"um", "uh", "er", "ah", "hmm"})


def plan_windows(
    duration_ms: int,
    chunk_ms: int,
    overlap_ms: int,
) -> list[tuple[int, int]]:
    """Return [start_ms, end_ms) windows that cover duration with overlap."""
    if duration_ms <= 0:
        return []
    if chunk_ms <= 0:
        raise ValueError("chunk_ms must be positive")
    if overlap_ms < 0 or overlap_ms >= chunk_ms:
        raise ValueError("overlap_ms must be >= 0 and smaller than chunk_ms")
    if duration_ms <= chunk_ms:
        return [(0, duration_ms)]

    step = chunk_ms - overlap_ms
    windows: list[tuple[int, int]] = []
    start = 0
    while start < duration_ms:
        end = min(start + chunk_ms, duration_ms)
        windows.append((start, end))
        if end >= duration_ms:
            break
        start += step

    if len(windows) >= _MIN_WINDOWS_FOR_TAIL_MERGE:
        last_start, last_end = windows[-1]
        if last_end - last_start <= overlap_ms * 2:
            windows.pop()
            prev_start, _ = windows[-1]
            windows[-1] = (prev_start, last_end)
    return windows


def normalize_line(text: str) -> str:
    """Lowercase collapsed whitespace for seam matching."""
    return " ".join(text.lower().split())


def overlap_prefix_len(
    previous: list[VoiceTranscriptLine],
    nxt: list[VoiceTranscriptLine],
    *,
    lookback: int = 16,
) -> int:
    """How many leading lines of nxt duplicate the end of previous."""
    prev_norm = [normalize_line(line.text) for line in previous[-lookback:] if line.text.strip()]
    next_norm = [normalize_line(line.text) for line in nxt[:lookback] if line.text.strip()]
    if not prev_norm or not next_norm:
        return 0

    max_k = min(len(prev_norm), len(next_norm))
    for k in range(max_k, 0, -1):
        if prev_norm[-k:] == next_norm[:k]:
            return k

    if prev_norm[-1] and (
        prev_norm[-1] in next_norm[0] or next_norm[0] in prev_norm[-1]
    ):
        return 1
    return 0


def stitch_transcripts(
    segments: list[list[VoiceTranscriptLine]],
    *,
    lookback: int = _SEAM_LOOKBACK,
) -> list[VoiceTranscriptLine]:
    """Concatenate chunk transcripts, drop each overlapped prefix, and unify speaker labels.

    Labels are per chunk. A fuzzy word match on the overlap joins `(chunk, label)` nodes.
    Same-label matches count, so one mismatched line cannot rename the speaker.
    A later seam extends that chain, so three chunks collapse to one display name.
    A real name wins over `Speaker N`. Two different real names are left alone.
    An unjoined `Speaker N` takes the next free number so two chunks cannot share it.
    """
    if not segments:
        return []

    names = _SpeakerChains()
    for index, segment in enumerate(segments):
        for line in segment:
            if line.speaker:
                names.add(index, line.speaker)

    drops = _seam_drops(segments, names, lookback=lookback)
    names.separate_generic_labels()

    stitched: list[VoiceTranscriptLine] = []
    for index, segment in enumerate(segments):
        for line in segment[drops[index] :]:
            label = names.display(index, line.speaker) if line.speaker else line.speaker
            if label == line.speaker:
                stitched.append(line)
            else:
                stitched.append(line.model_copy(update={"speaker": label}))
    return stitched


def _seam_drops(
    segments: list[list[VoiceTranscriptLine]],
    names: _SpeakerChains,
    *,
    lookback: int,
) -> list[int]:
    drops = [0]
    for index, nxt in enumerate(segments[1:], start=1):
        prev = segments[index - 1]
        pairs = _align_seam(prev, nxt, lookback=lookback)
        drop = pairs[-1][1] + 1 if pairs and pairs[0][1] <= _MAX_HEAD_GAP else 0
        if drop == 0:
            drop = overlap_prefix_len(prev, nxt)
        drops.append(drop)
        for prev_label, next_label in _mutual_label_pairs(prev, nxt, pairs):
            names.union(index - 1, prev_label, index, next_label)
    return drops


def _words(text: str) -> list[str]:
    cleaned: list[str] = []
    for token in normalize_line(text).split():
        word = "".join(ch for ch in token if ch.isalnum() or ch == "'")
        if word and word not in _FILLER_WORDS:
            cleaned.append(word)
    return cleaned


def _word_block(left: str, right: str) -> int:
    """Longest run of the same words. Punctuation is ignored."""
    lw = _words(left)
    rw = _words(right)
    if not lw or not rw:
        return 0
    if lw == rw:
        return len(lw)
    blocks = SequenceMatcher(None, lw, rw).get_matching_blocks()
    return max(block.size for block in blocks)


def _align_seam(
    prev: list[VoiceTranscriptLine],
    nxt: list[VoiceTranscriptLine],
    *,
    lookback: int,
) -> list[tuple[int, int]]:
    """Monotonic (prev_index, next_index) pairs for one chunk overlap."""
    if not prev or not nxt:
        return []
    tail_start = max(0, len(prev) - lookback)
    cursor = tail_start
    pairs: list[tuple[int, int]] = []
    misses = 0
    limit = min(lookback, len(nxt))
    for next_i in range(limit):
        search_from = tail_start if not pairs else cursor
        search_to = len(prev) if not pairs else min(len(prev), cursor + 12)
        found = _best_prev_line(
            prev,
            search_from,
            search_to,
            nxt[next_i].text,
            prefer_late=not pairs,
        )
        if found is None:
            misses += 1
            if pairs and misses >= _MAX_SEAM_MISSES:
                break
            if not pairs and next_i >= _MAX_HEAD_GAP:
                break
            continue
        if not pairs and next_i > _MAX_HEAD_GAP:
            break
        pairs.append((found, next_i))
        cursor = found + 1
        misses = 0
    if pairs and pairs[0][1] > _MAX_HEAD_GAP:
        return []
    return pairs


def _best_prev_line(
    prev: list[VoiceTranscriptLine],
    start: int,
    end: int,
    text: str,
    *,
    prefer_late: bool,
) -> int | None:
    best_index: int | None = None
    best_block = _MIN_WORD_BLOCK - 1
    for index in range(start, end):
        block = _word_block(prev[index].text, text)
        if block < _MIN_WORD_BLOCK:
            continue
        if block > best_block or (prefer_late and block == best_block):
            best_block = block
            best_index = index
    return best_index


def _mutual_label_pairs(
    prev: list[VoiceTranscriptLine],
    nxt: list[VoiceTranscriptLine],
    pairs: list[tuple[int, int]],
) -> list[tuple[str, str]]:
    """Label pairs each side agrees on. A tie or a minority cross-join is left unjoined.

    Same-label overlap lines count. They keep one speaker's chain connected across
    chunks, and they outvote a single line that picked a different label.
    """
    votes: dict[tuple[str, str], int] = {}
    for prev_i, next_i in pairs:
        left = prev[prev_i].speaker.strip()
        right = nxt[next_i].speaker.strip()
        if not left or not right:
            continue
        votes[(left, right)] = votes.get((left, right), 0) + 1

    by_prev: dict[str, list[tuple[str, int]]] = {}
    by_next: dict[str, list[tuple[str, int]]] = {}
    for (left, right), count in votes.items():
        by_prev.setdefault(left, []).append((right, count))
        by_next.setdefault(right, []).append((left, count))

    agreed: list[tuple[str, str]] = []
    for left, options in by_prev.items():
        options.sort(key=lambda item: item[1], reverse=True)
        if not _vote_majority(options):
            continue
        right = options[0][0]
        back = sorted(by_next[right], key=lambda item: item[1], reverse=True)
        if not _vote_majority(back) or back[0][0] != left:
            continue
        agreed.append((left, right))
    return agreed


def _vote_majority(options: list[tuple[str, int]]) -> bool:
    """Winner has more votes than the runner-up and more than half of this label."""
    if not options:
        return False
    winner = options[0][1]
    runner = options[1][1] if len(options) > 1 else 0
    total = sum(count for _, count in options)
    return winner > runner and winner * 2 > total


def _generic_speaker(label: str) -> bool:
    return _speaker_number(label) is not None


def _speaker_number(label: str) -> int | None:
    match = _GENERIC_SPEAKER.match(label.strip())
    if match is None:
        return None
    return int(match.group(1))


def _same_person(left: str, right: str) -> bool:
    a, b = left.casefold(), right.casefold()
    if a == b:
        return True
    return a.startswith(f"{b} ") or b.startswith(f"{a} ")


def _canonical_name(earlier: str, later: str) -> str | None:
    """Pick one display name. None means the labels are different people."""
    if earlier == later or _same_person(earlier, later):
        return earlier if len(earlier) >= len(later) else later
    earlier_generic = _generic_speaker(earlier)
    later_generic = _generic_speaker(later)
    if earlier_generic and later_generic:
        return earlier
    if earlier_generic:
        return later
    if later_generic:
        return earlier
    return None


class _SpeakerChains:
    """Union-find of (chunk_index, label) with a display name on each root."""

    def __init__(self) -> None:
        self._parent: dict[tuple[int, str], tuple[int, str]] = {}
        self._display: dict[tuple[int, str], str] = {}

    def add(self, chunk: int, label: str) -> None:
        key = (chunk, label)
        if key not in self._parent:
            self._parent[key] = key
            self._display[key] = label

    def find(self, chunk: int, label: str) -> tuple[int, str]:
        key = (chunk, label)
        while self._parent[key] != key:
            self._parent[key] = self._parent[self._parent[key]]
            key = self._parent[key]
        return key

    def display(self, chunk: int, label: str) -> str:
        if not label or (chunk, label) not in self._parent:
            return label
        return self._display[self.find(chunk, label)]

    def union(self, earlier_chunk: int, earlier: str, later_chunk: int, later: str) -> None:
        self.add(earlier_chunk, earlier)
        self.add(later_chunk, later)
        left = self.find(earlier_chunk, earlier)
        right = self.find(later_chunk, later)
        if left == right:
            return
        canon = _canonical_name(self._display[left], self._display[right])
        if canon is None:
            logger.info("Speaker seam left %r and %r unjoined", self._display[left], self._display[right])
            return
        self._parent[right] = left
        self._display[left] = canon
        if canon != later or canon != earlier:
            logger.info("Speaker seam joined %r + %r -> %r", earlier, later, canon)

    def separate_generic_labels(self) -> None:
        """Give each unjoined Speaker N root its own number.

        Joined chunks share one root and keep one label. Two chunks that both say
        Speaker 1 and never join would otherwise print as the same person.
        """
        roots: list[tuple[int, str]] = []
        seen: set[tuple[int, str]] = set()
        for key in self._parent:
            root = self.find(*key)
            if root in seen:
                continue
            seen.add(root)
            roots.append(root)
        roots.sort()

        claimed: set[str] = set()
        used_numbers: set[int] = set()
        pending: list[tuple[int, str]] = []
        for root in roots:
            label = self._display[root]
            number = _speaker_number(label)
            if number is None:
                continue
            key = label.casefold()
            if key in claimed:
                pending.append(root)
                continue
            claimed.add(key)
            used_numbers.add(number)

        next_number = 1
        for root in pending:
            while next_number in used_numbers:
                next_number += 1
            original = self._display[root]
            minted = f"Speaker {next_number}"
            self._display[root] = minted
            used_numbers.add(next_number)
            next_number += 1
            logger.info("Speaker label split %r -> %r", original, minted)


def _unique_keep_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        key = normalize_line(value)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(value.strip())
    return out


def merge_payloads(payloads: list[MeetingPayload], *, topic_cap: int = 7) -> MeetingPayload:
    """Merge chunk payloads into one Pass 1 result."""
    spoken = [item for item in payloads if item.has_speech]
    if not spoken:
        return MeetingPayload(
            summary="No usable audio detected.",
            has_speech=False,
        )

    decisions: list[str] = []
    actions: list[MeetingActionItem] = []
    seen_actions: set[tuple[str, str]] = set()
    topics: list[str] = []
    entities: list[str] = []
    for item in spoken:
        decisions.extend(item.key_decisions)
        for action in item.action_items:
            key = (normalize_line(action.task), (action.assignee or "").lower())
            if key in seen_actions:
                continue
            seen_actions.add(key)
            actions.append(action)
        topics.extend(item.topics)
        entities.extend(item.entities)

    summaries = [item.summary.strip() for item in spoken if item.summary.strip()]
    summary = summaries[0] if len(summaries) == 1 else "\n\n".join(summaries)

    return MeetingPayload(
        summary=summary,
        has_speech=True,
        key_decisions=_unique_keep_order(decisions),
        action_items=actions,
        topics=_unique_keep_order(topics)[:topic_cap],
        entities=_unique_keep_order(entities),
        transcript=stitch_transcripts([item.transcript for item in spoken]),
    )


def is_truncated_output(exc: BaseException) -> bool:
    """Return True when Gemini returned cut-off JSON (long-file failure mode)."""
    text = str(exc)
    needles = ("json_invalid", "Invalid JSON", "EOF while parsing", "Unterminated string")
    return any(needle in text for needle in needles)


_SILENCE_NOISE_DB = 35
_SILENCE_START = re.compile(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)")
_SILENCE_END = re.compile(
    r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)\s*\|\s*silence_duration:\s*([0-9]+(?:\.[0-9]+)?)"
)


def parse_silence_log(log: str, *, min_seconds: float) -> list[SilenceSpan]:
    """Pair ffmpeg silencedetect lines. A start without an end is dropped."""
    spans: list[SilenceSpan] = []
    pending: float | None = None
    for line in log.splitlines():
        started = _SILENCE_START.search(line)
        if started and "silence_end" not in line:
            pending = float(started.group(1))
            continue
        ended = _SILENCE_END.search(line)
        if ended is None or pending is None:
            continue
        duration = float(ended.group(2))
        end_s = float(ended.group(1))
        if duration + 1e-6 >= min_seconds:
            spans.append(SilenceSpan(start_s=pending, end_s=end_s))
        pending = None
    return spans


def detect_silences(path: Path, *, min_seconds: float) -> list[SilenceSpan]:
    """Quiet stretches on the whole file. Empty when ffmpeg is missing."""
    try:
        ffmpeg = _tool("ffmpeg")
    except RuntimeError:
        logger.warning("ffmpeg not found; skipping pause detection")
        return []
    duration = max(float(min_seconds), 0.1)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-i",
        str(path),
        "-af",
        f"silencedetect=noise=-{_SILENCE_NOISE_DB}dB:d={duration:g}",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)  # noqa: S603
    return parse_silence_log(proc.stderr or "", min_seconds=min_seconds)


def _tool(name: str) -> str:
    exe = shutil.which(name) or shutil.which(f"{name}.exe")
    if not exe:
        raise RuntimeError(
            f"{name} not found on PATH. Install ffmpeg (Cloud Run image already has it)."
        )
    return exe


def probe_duration_ms(path: Path) -> int:
    """Return audio duration in milliseconds via ffprobe."""
    out = subprocess.check_output(  # noqa: S603
        [
            _tool("ffprobe"),
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    )
    seconds = float(out.strip())
    return int(seconds * 1000)


def split_audio(
    path: Path,
    windows: list[tuple[int, int]],
    out_dir: Path,
) -> list[Path]:
    """Cut `path` into overlapping files. Prefers stream copy, re-encodes if needed."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg = _tool("ffmpeg")
    ext = path.suffix or ".m4a"
    outputs: list[Path] = []
    for index, (start_ms, end_ms) in enumerate(windows):
        dest = out_dir / f"chunk_{index:02d}{ext}"
        start_s = start_ms / 1000
        duration_s = max((end_ms - start_ms) / 1000, 0.1)
        cmd = [
            ffmpeg,
            "-y",
            "-i",
            str(path),
            "-ss",
            f"{start_s:.3f}",
            "-t",
            f"{duration_s:.3f}",
            "-c",
            "copy",
            str(dest),
        ]
        logger.info("Cutting chunk %s (%.1fs + %.1fs)", dest.name, start_s, duration_s)
        copied = subprocess.run(cmd, check=False, capture_output=True, text=True)  # noqa: S603
        if copied.returncode != 0 or not dest.exists() or dest.stat().st_size < _MIN_STREAM_COPY_BYTES:
            encode_cmd = [
                ffmpeg,
                "-y",
                "-i",
                str(path),
                "-ss",
                f"{start_s:.3f}",
                "-t",
                f"{duration_s:.3f}",
                str(dest),
            ]
            logger.warning("Stream copy failed for %s; re-encoding", dest.name)
            subprocess.run(encode_cmd, check=True, capture_output=True, text=True)  # noqa: S603
        outputs.append(dest)
    return outputs
