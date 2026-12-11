"""Process local audio when Application Default Credentials are the wrong GCP account.

Uses `gcloud auth print-access-token` so Vertex and the Gemini Files API run as the
ingest project from `.env`, then writes vault notes through the same generator as Cloud Run.
"""

from __future__ import annotations

import argparse
import logging
import shutil
import subprocess
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from google.oauth2.credentials import Credentials

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from google import genai  # noqa: E402
from google.cloud import storage  # noqa: E402

from src.config import get_settings  # noqa: E402
from src.models import NoteMetadata  # noqa: E402
from src.processing.entity_config import load_entity_config  # noqa: E402
from src.processing.generator import write_note  # noqa: E402
from src.processing.grounding import build_grounding_pack  # noqa: E402
from src.processing.ingest_context import load_ingest_context  # noqa: E402
from src.processing.native_audio import NativeAudioTranscriber  # noqa: E402

logger = logging.getLogger(__name__)


def _gcloud_bin() -> str:
    found = shutil.which("gcloud")
    if found:
        return found
    raise FileNotFoundError(
        "gcloud not found on PATH. Install Google Cloud SDK and ensure `gcloud` is available."
    )


class GcloudUserTranscriber(NativeAudioTranscriber):
    """Vertex client authenticated as the gcloud user, not stale ADC."""

    extra_instructions: str = ""
    gcloud_account: str = ""

    def _build_prompt(self, *, prior: str = "") -> str:
        prompt = super()._build_prompt(prior=prior)
        if self.extra_instructions.strip():
            prompt += f"\n{self.extra_instructions.strip()}\n"
        return prompt

    def _gcloud_creds(self) -> Credentials:
        cmd = [_gcloud_bin(), "auth", "print-access-token"]
        if self.gcloud_account.strip():
            cmd.append(f"--account={self.gcloud_account.strip()}")
        token = subprocess.check_output(cmd, text=True).strip()  # noqa: S603
        return Credentials(token=token, quota_project_id=self._settings.gcp_project)

    def _make_client(self) -> genai.Client:
        return genai.Client(
            vertexai=True,
            project=self._settings.gcp_project,
            location=self._settings.gemini_location or "global",
            credentials=self._gcloud_creds(),
        )

    def _storage_client(self) -> storage.Client:
        return storage.Client(project=self._settings.gcp_project, credentials=self._gcloud_creds())


def parse_args(default_vault: Path) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Transcribe local voice files into the vault inbox")
    parser.add_argument("--local", type=Path, required=True, action="append")
    parser.add_argument("--date", default=None, help="Note date YYYY-MM-DD (default: today)")
    parser.add_argument("--title", action="append", help="One title per --local, in order")
    parser.add_argument(
        "--source-uri",
        action="append",
        help="Optional gs:// URI per --local, in order",
    )
    parser.add_argument("--vault-dir", type=Path, default=default_vault)
    parser.add_argument("--source", default="upload", help="Frontmatter source label")
    parser.add_argument("--gcloud-account", default="", help="Optional gcloud account email")
    parser.add_argument("--extra-prompt", default="")
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv(ROOT / ".env")
    settings = get_settings()
    args = parse_args(Path(settings.vault_path))
    titles = args.title or []
    uris = args.source_uri or []
    if titles and len(titles) != len(args.local):
        logger.error("--title count must match --local count")
        return 2

    from datetime import UTC, datetime

    note_date = args.date or datetime.now(tz=UTC).date().isoformat()
    transcriber = GcloudUserTranscriber(settings=settings)
    transcriber.extra_instructions = args.extra_prompt
    transcriber.gcloud_account = args.gcloud_account
    ingest_ctx = load_ingest_context(args.vault_dir)
    entity_config = load_entity_config(args.vault_dir, settings.ingest_entities_vault_path)
    transcriber.set_spelling_hints(ingest_ctx.spelling)
    transcriber.set_synthesis_rules(ingest_ctx.pass1_synthesis)
    transcriber.set_transcript_config(entity_config.transcript)

    for index, local in enumerate(args.local):
        title = titles[index] if titles else local.stem.replace("_", " ")
        source_uri = uris[index] if index < len(uris) else str(local.resolve())
        logger.info("Processing %s (%s)", local.name, title)
        pack = build_grounding_pack(
            title=title,
            vault_root=args.vault_dir,
            entity_config=entity_config,
            extra_spellings=ingest_ctx.spelling,
            settings=settings,
            extract_entities=lambda path=local, uri=source_uri: (
                transcriber.extract_preflight_entities(gcs_uri=uri)
                if uri.startswith("gs://")
                else transcriber.extract_preflight_entities(local_path=path)
            ),
        )
        transcriber.set_grounding_pack(pack)
        start = time.time()
        if source_uri.startswith("gs://"):
            payload = transcriber.transcribe_from_gcs(source_uri)
        else:
            payload = transcriber.transcribe_from_local(local)
        elapsed = time.time() - start
        metadata = NoteMetadata(
            date=note_date,
            title=title,
            source=args.source,
            source_uri=source_uri,
        )
        note_path = write_note(
            payload,
            metadata,
            args.vault_dir,
            entity_config=entity_config,
            note_template_path=settings.ingest_note_template_path,
        )
        logger.info("Wrote %s in %.1fs (%d lines)", note_path.name, elapsed, len(payload.transcript))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
