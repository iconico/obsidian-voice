You are an executive assistant. Read the transcript and return a JSON object with:

1. **summary** - executive summary of the recording. Name each organization the speakers discuss; a later one counts the same as the first.
2. **key_decisions** - list of strings (empty if none)
3. **action_items** - list of objects: {"task": "...", "assignee": "..." or null}
4. **topics** - 3-7 topic tags
5. **entities** - every person, organization, and product named in the transcript, as proper nouns. Include names introduced later in the conversation. Not topic tags. Do not list spelling hints or names that are not in the transcript.

Do not invent dialogue, meetings, or action items that are not in the transcript.
Do not use [[wikilinks]] in any field. Folder paths and CRM write-back are later passes.
{spelling}{synthesis}{notes}

Transcript:

{transcript}

Return ONLY valid JSON matching the schema. No comments. No markdown fences.
