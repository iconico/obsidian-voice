# Plaud Cloud API Adapter (Backburner)

The pipeline includes a built-and-tested poller for the unofficial Plaud Cloud API. This allows you to pull recordings from a Plaud Note directly into your GCS ingest bucket.

> **Status**: This adapter is on the backburner. Record with Samsung Voice Recorder, Xbox Game Bar, a Mac, or an iPhone. Those paths are the ones documented for 2026.

---

## API Reference (Unofficial)

| Endpoint | Method | Purpose |
| :--- | :--- | :--- |
| `https://api.plaud.ai/file/simple/web` | GET | List all recordings (`data_file_list`) |
| `https://api.plaud.ai/file/temp-url/{file_id}` | GET | Get presigned download URL (`temp_url`) |
| `https://api.plaud.ai/user-app/profile/account/me` | GET | Profile (useful for token extraction) |

---

## Lessons Learned: Response Shapes

The Plaud API is inconsistent across regions. `src/poller.py` is designed to be resilient by checking multiple possible keys:

- **List Recordings**: Checks for `data_file_list`, `file_list`, `data.list`, `data.files`, and `data.items`.
- **Download URL**: Checks for `temp_url`, `url`, `audio_url`, and nested `data.temp_url`.
- **File ID**: Checks for `file_id` and `id`.
- **File Name**: Checks for `file_name`, `filename`, and `name`.

---

## Authentication

To get your `PLAUD_BEARER_TOKEN`:
1. Log in to [web.plaud.ai](https://web.plaud.ai).
2. Open DevTools → Network tab.
3. Find a request to `api.plaud.ai`.
4. Copy the `Authorization: Bearer ...` header value.
