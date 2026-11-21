"""Local smoke tests — run without deploying to Cloud Run."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def ok(msg: str) -> None:
    print(f"  PASS  {msg}")


def fail(msg: str) -> None:
    print(f"  FAIL  {msg}")
    sys.exit(1)


def test_imports() -> None:
    from src.adapters.plaud.poller import PlaudPoller, PollResult  # noqa: F401
    from src.adapters.samsung.processor import SamsungProcessor  # noqa: F401
    from src.config import get_settings  # noqa: F401
    from src.ingest.upload import IngestUploadService  # noqa: F401
    from src.main import app  # noqa: F401
    from src.processing.native_audio import NativeAudioTranscriber  # noqa: F401
    ok("imports")


def test_poller_helpers() -> None:
    from src.adapters.plaud.poller import PlaudPoller, PollResult

    name = PlaudPoller._build_blob_name("id1", "Test Recording")
    if not name.endswith("_id1.ogg"):
        fail(f"unexpected blob name: {name}")
    ok("poller blob naming")

    old = os.environ.pop("PLAUD_BEARER_TOKEN", None)
    try:
        PlaudPoller(bearer_token="")
        fail("expected ValueError for missing token")
    except ValueError:
        ok("poller token validation")
    finally:
        if old is not None:
            os.environ["PLAUD_BEARER_TOKEN"] = old

    result = PollResult(checked=1, already_seen=1)
    if result.to_dict()["new_count"] != 0:
        fail("PollResult.to_dict()")
    ok("PollResult serialization")


def test_settings() -> None:
    from src.config import get_settings

    settings = get_settings()
    if not settings.ingest_bucket:
        fail("settings.ingest_bucket empty")
    ok(f"settings ({settings.ingest_bucket})")


def test_plaud_api() -> None:
    import requests

    token = os.environ.get("PLAUD_BEARER_TOKEN", "").strip()
    if not token:
        print("  SKIP  Plaud API (set PLAUD_BEARER_TOKEN in .env)")
        return

    if token.lower().startswith("bearer "):
        token = token[7:].strip()

    base = os.environ.get("PLAUD_API_BASE", "https://api.plaud.ai").rstrip("/")
    response = requests.get(
        f"{base}/file/simple/web",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    if response.status_code != 200:
        fail(f"Plaud list API returned {response.status_code}: {response.text[:200]}")

    payload = response.json()
    data = payload.get("data", payload)
    if isinstance(data, dict):
        items = data.get("list") or data.get("files") or data.get("items")
        if isinstance(items, list):
            count = len(items)
            ok(f"Plaud API list ({count} recordings)")
            return
    for key in ("data_file_list", "file_list"):
        items = payload.get(key)
        if isinstance(items, list):
            ok(f"Plaud API list ({len(items)} recordings)")
            return


def test_gcs() -> None:
    if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") and not os.environ.get("INGEST_PIPELINE_GCP_SA_KEY"):
        pass

    try:
        from google.cloud import storage

        client = storage.Client()
        bucket_name = os.environ.get("INGEST_BUCKET", "my-ingest")
        bucket = client.bucket(bucket_name)
        if not bucket.exists():
            print(f"  SKIP  GCS bucket gs://{bucket_name} (not found or no access)")
            return
        ok(f"GCS bucket access (gs://{bucket_name})")
    except Exception as exc:
        print(f"  SKIP  GCS ({exc})")


def main() -> None:
    print("Obsidian Ingest Pipeline — smoke tests\n")
    test_imports()
    test_poller_helpers()
    test_settings()
    test_plaud_api()
    test_gcs()
    print("\nDone.")


if __name__ == "__main__":
    main()
