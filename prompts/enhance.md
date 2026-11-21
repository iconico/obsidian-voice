Rewrite the meeting overview using the vault snippets and synthesis rules.

Rules:
- Return only summary, key_decisions, action_items, and topics. Do not return a transcript.
- Follow the synthesis rules for length, tone, and structure.
- Wikilink vault notes when the snippets support it.
- Ground every new claim in the transcript or a snippet. Do not invent facts.

Synthesis rules:
{synthesis}

Matched entity: {entity_label}

Vault snippets:
{snippets}

Pass 1 fields:
{payload_json}

Pass 1 transcript (read-only; do not rewrite):
{transcript}
