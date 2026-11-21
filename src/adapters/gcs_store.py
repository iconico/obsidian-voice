"""GCS as an ObjectStore. Swap this file for disk or S3."""

from __future__ import annotations

from google.cloud import storage  # type: ignore[attr-defined]


class GcsObjectStore:
    """One-bucket blob store."""

    def __init__(self, bucket: str, client: storage.Client | None = None) -> None:
        self.bucket_name = bucket
        self._storage = client or storage.Client()

    def _blob(self, key: str):
        return self._storage.bucket(self.bucket_name).blob(key)

    def size(self, key: str) -> int | None:
        blob = self._blob(key)
        if not blob.exists():
            return None
        blob.reload()
        return blob.size

    def exists(self, key: str) -> bool:
        return bool(self._blob(key).exists())

    def put_text(self, key: str, text: str, content_type: str) -> None:
        self._blob(key).upload_from_string(text, content_type=content_type)

    def get_text(self, key: str) -> str:
        return self._blob(key).download_as_text()

    def delete(self, key: str) -> None:
        blob = self._blob(key)
        if blob.exists():
            blob.delete()

    def copy(self, src: str, dest: str) -> None:
        bucket = self._storage.bucket(self.bucket_name)
        bucket.copy_blob(bucket.blob(src), bucket, dest)
