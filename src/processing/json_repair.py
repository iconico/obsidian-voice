"""Retry a JSON model call, then keep any rows that finished if the reply is cut off."""

from __future__ import annotations

import json
import logging
from typing import TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)

_DraftT = TypeVar("_DraftT", bound=BaseModel)
_SALVAGE = "JSON was cut off. Kept the finished rows and dropped the incomplete one."


def _truncated_json(exc: BaseException) -> bool:
    text = str(exc)
    needles = ("MAX_TOKENS", "json_invalid", "EOF while parsing", "Unterminated")
    return any(needle in text for needle in needles)


def _speaker_json(model: object, **kwargs: object) -> str:
    """Call the model. Retry once when the JSON is cut off."""
    saved = ""
    for attempt in (1, 2):
        try:
            return model.complete_json(**kwargs)  # type: ignore[attr-defined]
        except Exception as exc:
            found = getattr(exc, "partial", None)
            if isinstance(found, str) and found:
                saved = found
            if attempt == 1 and _truncated_json(exc):
                logger.warning("Speaker JSON was cut off; retrying once")
                continue
            if saved and not (isinstance(found, str) and found):
                exc.partial = saved  # type: ignore[attr-defined]
            raise
    raise RuntimeError("Speaker JSON was cut off")


def load_draft(
    model: object,
    schema: type[_DraftT],
    *,
    label: str,
    **kwargs: object,
) -> tuple[_DraftT, str]:
    """Parse model JSON. A cut-off reply keeps the rows that finished."""
    caught: Exception | None = None
    text = ""
    try:
        text = _speaker_json(model, schema=schema, **kwargs)
    except Exception as exc:
        caught = exc
        found = getattr(exc, "partial", None)
        text = found if isinstance(found, str) else ""
    if not text:
        if caught is not None:
            raise caught from None
        raise RuntimeError(f"{label} returned empty JSON")
    try:
        return _parse_json(text, schema, label=label)
    except Exception:
        if caught is not None:
            raise caught from None
        raise


def _parse_json(text: str, schema: type[_DraftT], *, label: str) -> tuple[_DraftT, str]:
    try:
        return schema.model_validate_json(text), ""
    except Exception as first:
        repaired = repair_json(text)
        if repaired is None:
            raise
        try:
            parsed = schema.model_validate_json(repaired)
        except Exception:
            raise first from None
        return parsed, f"{label} {_SALVAGE}"


class _JsonScan:
    """Walk JSON text and remember the last value that fully closed."""

    def __init__(self) -> None:
        self.chars: list[str] = []
        self.stack: list[str] = []
        self.in_string = False
        self.escape = False
        self.last_complete = 0

    def feed(self, char: str) -> bool:
        """Consume one character. False means the rest is not usable JSON."""
        if self.in_string:
            self.chars.append(char)
            self._string(char)
            return True
        if char == '"':
            self.in_string = True
            self.chars.append(char)
            return True
        if char in "{[":
            self.stack.append(char)
            self.chars.append(char)
            return True
        if char in "}]":
            return self._close(char)
        self.chars.append(char)
        return True

    def _string(self, char: str) -> None:
        if self.escape:
            self.escape = False
        elif char == "\\":
            self.escape = True
        elif char == '"':
            self.in_string = False

    def _close(self, char: str) -> bool:
        if not self.stack:
            return False
        opener = self.stack[-1]
        if (char == "}" and opener != "{") or (char == "]" and opener != "["):
            return False
        self.stack.pop()
        self.chars.append(char)
        self.last_complete = len(self.chars)
        return True


def repair_json(text: str) -> str | None:
    """Close a cut-off JSON document by keeping only values that finished.

    An incomplete trailing object or string is dropped. Returns None when no
    complete value is left.
    """
    start = text.find("{")
    if start < 0:
        start = text.find("[")
    if start < 0:
        return None
    clipped = _finished_prefix(text[start:])
    if clipped is None:
        return None
    closers = {"{": "}", "[": "]"}
    scan = _JsonScan()
    for char in clipped:
        scan.feed(char)
    repaired = clipped + "".join(closers[item] for item in reversed(scan.stack))
    try:
        json.loads(repaired)
    except json.JSONDecodeError:
        return None
    return repaired


def _finished_prefix(body: str) -> str | None:
    scan = _JsonScan()
    for char in body:
        if not scan.feed(char):
            break
    if scan.last_complete == 0:
        return None
    return "".join(scan.chars[: scan.last_complete]).rstrip().rstrip(",")
