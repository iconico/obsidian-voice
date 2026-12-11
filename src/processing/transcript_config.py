"""Vault transcript cue list. No prompt or render imports, so entity config can load it."""

from __future__ import annotations

from dataclasses import dataclass

# Closed list. pause is measured, not taken from the model. sarcastically and hesitates stay out.
DEFAULT_MARKERS: tuple[str, ...] = (
    "pause",
    "applause",
    "laughs",
    "scoffs",
    "sighs",
    "groans",
    "angry",
    "yells",
    "whispers",
    "voice breaks",
    "cries",
    "gasps",
    "crosstalk",
    "cuts off",
    "aside",
)
_CANONICAL = {marker.casefold(): marker for marker in DEFAULT_MARKERS}


@dataclass(frozen=True)
class TranscriptConfig:
    """Vault `transcript:` block. A missing key means cues stay off."""

    cues: bool = False
    pause_seconds: int = 8
    markers: tuple[str, ...] = DEFAULT_MARKERS


def canonical_marker(raw: str) -> str:
    """Return the closed-list spelling, or empty when the name is not allowed."""
    return _CANONICAL.get(" ".join(raw.strip().casefold().split()), "")


def normalize_cue(raw: str, allowed: tuple[str, ...] | frozenset[str]) -> str:
    """Keep one allowed line mark. pause is never a model cue."""
    marker = canonical_marker(raw)
    if not marker or marker == "pause":
        return ""
    allowed_set = {item.casefold() for item in allowed}
    if marker.casefold() not in allowed_set:
        return ""
    return marker
