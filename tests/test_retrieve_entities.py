"""Vertex query helpers: heard entities and wikilink stripping."""

from src.models import MeetingPayload, VoiceTranscriptLine
from src.processing.grounding import entities_for_retrieval
from src.processing.rag import search_query, strip_wikilinks

SPELLING_HINTS = ("Pat Lee", "Sam Ortiz", "Acme Health")


def test_strip_wikilinks_uses_display_alias():
    text = "Spoke with [[Sam Ortiz|Ron]] at [[Acme Health|Northwind]]."
    assert strip_wikilinks(text) == "Spoke with Ron at Northwind."


def test_search_query_summary_before_entities():
    query = search_query(
        title="Test RAG",
        summary="Talked with Ron at Northwind about a coaching offer.",
        entities=["Pat Lee", "Sam Ortiz", "Acme Health"],
    )
    assert query.startswith("Talked with Ron at Northwind")
    assert query.endswith("Pat Lee Sam Ortiz Acme Health")
    assert "Test RAG" not in query


def test_search_query_strips_wikilinks_from_summary():
    query = search_query(
        summary="Probe with [[Sam Ortiz|Ron]] at [[Acme Health|Northwind]].",
        entities=["Ron"],
    )
    assert "[[Sam Ortiz|Ron]]" not in query
    assert "Ron at Northwind" in query


def test_entities_for_retrieval_drops_unheard_spelling_hints():
    payload = MeetingPayload(
        summary="RAG probe with [[Sam Ortiz|Ron]] at [[Acme Health|Northwind]].",
        entities=["Pat Lee", "Sam Ortiz", "Acme Health", "Ron", "Northwind"],
        transcript=[
            VoiceTranscriptLine(
                speaker="Speaker 1",
                text="I'm Pat. I just hung up with Ron at Northwind.",
            )
        ],
    )
    assert entities_for_retrieval(payload, spelling_hints=SPELLING_HINTS) == [
        "Pat Lee",
        "Ron",
        "Northwind",
    ]


def test_entities_for_retrieval_keeps_pass1_inference_not_in_spelling():
    payload = MeetingPayload(
        summary="Talked about the contract.",
        entities=["Globex"],
        transcript=[VoiceTranscriptLine(speaker="Speaker 1", text="Hello")],
    )
    assert entities_for_retrieval(payload, spelling_hints=SPELLING_HINTS) == ["Globex"]
