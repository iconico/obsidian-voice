"""Tests for the public example WAV generator."""

from pathlib import Path

from scripts.generate_example_audio import write_tone


def test_write_tone_creates_wav(tmp_path: Path):
    dest = tmp_path / "tone.wav"
    write_tone(dest)
    assert dest.is_file()
    assert dest.stat().st_size > 1000
