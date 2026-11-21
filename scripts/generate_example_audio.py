"""Write a tiny public-domain weather clip placeholder for local upload tests.

Audio binaries stay gitignored. This script builds a short WAV you can upload
without using private recordings.
"""

from __future__ import annotations

import argparse
import math
import struct
import wave
from pathlib import Path

SAMPLE_RATE = 16_000
DURATION_SECONDS = 3
FREQUENCY_HZ = 440.0


def write_tone(path: Path) -> None:
    """Write a short sine-wave WAV (not speech; safe to commit the generator)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    n_frames = SAMPLE_RATE * DURATION_SECONDS
    with wave.open(str(path), "w") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        for i in range(n_frames):
            value = int(16000 * math.sin(2 * math.pi * FREQUENCY_HZ * i / SAMPLE_RATE))
            wav.writeframes(struct.pack("<h", value))


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate a tiny example WAV for upload tests")
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("fixtures/samsung/example-weather-tone.wav"),
        help="Output WAV path (gitignored)",
    )
    args = parser.parse_args()
    write_tone(args.out)
    print(f"Wrote {args.out} ({DURATION_SECONDS}s, {SAMPLE_RATE} Hz)")
    print("This is a tone, not speech. Use it to test upload and size guards, not transcription quality.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
