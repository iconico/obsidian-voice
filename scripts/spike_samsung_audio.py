"""Phase 1 spike CLI — thin wrapper around native_audio + generator."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import get_settings  # noqa: E402
from src.models import NoteMetadata  # noqa: E402
from src.processing.entity_config import load_entity_config  # noqa: E402
from src.processing.generator import note_filename, write_note  # noqa: E402
from src.processing.grounding import build_grounding_pack  # noqa: E402
from src.processing.ingest_context import load_ingest_context  # noqa: E402
from src.processing.native_audio import NativeAudioTranscriber  # noqa: E402

logger = logging.getLogger(__name__)


def parse_args(default_vault: Path) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Spike Samsung audio via Gemini native audio")
    parser.add_argument(
        "--gcs-uri",
        default=os.environ.get(
            "SPIKE_GCS_URI",
            "gs://my-ingest/sources/samsung/raw/2026-08-04_Voice_143919.m4a",
        ),
    )
    parser.add_argument("--local", type=Path, help="Local .m4a path")
    parser.add_argument("--model", default=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash"))
    parser.add_argument("--date", default="2026-08-04")
    parser.add_argument("--title", default="Voice 143919")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs")
    parser.add_argument("--vault-dir", type=Path, default=default_vault)
    parser.add_argument("--no-vault", action="store_true")
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv(ROOT / ".env")
    settings = get_settings()
    args = parse_args(Path(settings.vault_path))

    transcriber = NativeAudioTranscriber(model_name=args.model, settings=settings)
    ingest_ctx = load_ingest_context(args.vault_dir)
    transcriber.set_spelling_hints(ingest_ctx.spelling)
    transcriber.set_synthesis_rules(ingest_ctx.pass1_synthesis)
    source_uri = str(args.local.resolve()) if args.local else args.gcs_uri
    pack = build_grounding_pack(
        title=args.title,
        vault_root=args.vault_dir,
        entity_config=load_entity_config(args.vault_dir, settings.ingest_entities_vault_path),
        extra_spellings=ingest_ctx.spelling,
        settings=settings,
        extract_entities=lambda: (
            transcriber.extract_preflight_entities(local_path=args.local)
            if args.local
            else transcriber.extract_preflight_entities(gcs_uri=args.gcs_uri)
        ),
    )
    transcriber.set_grounding_pack(pack)

    start = time.time()
    if args.local:
        payload = transcriber.transcribe_from_local(args.local)
    else:
        payload = transcriber.transcribe_from_gcs(args.gcs_uri)
    elapsed = time.time() - start

    args.output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"spike_{args.date.replace('-', '')}"
    json_path = args.output_dir / f"{stem}.json"
    json_path.write_text(
        json.dumps(
            {
                "source_uri": source_uri,
                "model": args.model,
                "processing_time_seconds": round(elapsed, 2),
                "payload": payload.model_dump(),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    logger.info("Wrote JSON: %s (%.1fs)", json_path, elapsed)

    if not args.no_vault:
        metadata = NoteMetadata(
            date=args.date,
            title=args.title,
            source="samsung",
            source_uri=source_uri,
        )
        entity_config = load_entity_config(args.vault_dir, settings.ingest_entities_vault_path)
        note_path = write_note(
            payload,
            metadata,
            args.vault_dir,
            entity_config=entity_config,
            note_template_path=settings.ingest_note_template_path,
        )
        logger.info("Wrote Obsidian note: %s", note_path)

    print(
        f"\nDone in {elapsed:.1f}s — "
        f"{note_filename(NoteMetadata(date=args.date, title=args.title, source='samsung', source_uri=source_uri))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
