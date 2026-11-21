Listen to the attached audio and return a JSON object with:

1. **has_speech** - true only if there is intelligible spoken content
2. **entities** - people, company, and product names heard, as proper nouns (empty if no speech)

Do not return a transcript, summary, decisions, or action items.
Return ONLY valid JSON matching the schema. No comments. No markdown fences.
