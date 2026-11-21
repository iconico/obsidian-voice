# Samsung Voice Fixtures

This directory holds local recordings for development and quality checks. **Audio binaries are gitignored.** Do not commit private calls.

## Public example (safe)

Generate a short tone WAV for upload and size-guard tests:

```powershell
python scripts/generate_example_audio.py
```

That file is a sine wave, not speech. Use it to prove GCS upload and Eventarc wiring. Do not use it to judge transcription quality.

A matching transcript sketch lives in `example-weather-report.md` if you want a dummy note to compare against.

## Private golden clips

Keep private recordings on disk (not in git). Compare pipeline notes against your own ground truth.

| Scenario | What to check |
| :--- | :--- |
| 1:1 call | Speaker names, action items |
| Multi-person meeting | Diarization, leftover `Speaker N` labels |
| Long file | Chunk stitch, no duplicated overlap |

## Local Development Usage

### Manual GCS Upload

```powershell
python scripts/generate_example_audio.py
gcloud storage cp fixtures/samsung/example-weather-tone.wav gs://{INGEST_BUCKET}/sources/samsung/raw/2026-01-01_Example_weather.wav
```

### Direct Processor Spike

```powershell
python scripts/spike_samsung_audio.py --gcs-uri gs://{INGEST_BUCKET}/sources/samsung/raw/2026-01-01_Example_weather.wav
```

## Ground Truth vs. ASR

On-device ASR is a low bar, not ground truth. Production uses Gemini native audio on Vertex (`gemini-3.5-flash` by default).
