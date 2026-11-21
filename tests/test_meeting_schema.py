"""Gemini response_schema must stay compatible with google-genai Schema."""

from __future__ import annotations

from google.genai import _transformers

from src.models import MeetingPayload
from src.processing.gemini_errors import SCHEMA_REJECTED, classify_ingest_error


def _collect_keys(node: object, found: set[str]) -> None:
    if isinstance(node, dict):
        found.update(node.keys())
        for value in node.values():
            _collect_keys(value, found)
    elif isinstance(node, list):
        for item in node:
            _collect_keys(item, found)


def test_meeting_payload_json_schema_has_no_examples():
    schema = MeetingPayload.model_json_schema()
    keys: set[str] = set()
    _collect_keys(schema, keys)
    assert "examples" not in keys


def test_gemini_t_schema_accepts_meeting_payload():
    """Reproduce the generate_content schema conversion that rejected examples=."""
    schema = _transformers.t_schema(None, MeetingPayload)
    assert schema is not None
    assert schema.properties is not None
    assert "summary" in schema.properties
    assert "entities" in schema.properties


def test_classify_pydantic_examples_as_schema_rejected():
    exc = RuntimeError(
        "6 validation errors for Schema\n"
        "properties.summary.examples\n"
        "  Extra inputs are not permitted [type=extra_forbidden]",
    )
    assert classify_ingest_error(exc) == SCHEMA_REJECTED
