# GCP cost estimates

Ballpark numbers for budgeting. **Not a quote.** Check [Vertex AI pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing), [Cloud Run pricing](https://cloud.google.com/run/pricing), and [Cloud Storage pricing](https://cloud.google.com/storage/pricing) before you deploy.

**Defaults assumed:** `gemini-3.5-flash`, `GEMINI_LOCATION=global`, the shared voice ingest path, three pipeline passes (preflight + Pass 1 audio + Pass 2/3 text), Vertex AI Search for vault retrieval. Dollar figures below still use Flash-Lite list rates as a floor; Flash is higher.

---

## No monthly SaaS fee

This repo has **no subscription**. You pay Google for what you use.

Commercial meeting tools typically charge per seat whether you record or not:

| Product | Typical paid tier |
|---------|-------------------|
| [Granola](https://www.granola.ai/) | ~$19/mo per seat |
| [Plaud](https://www.plaud.ai/) | Hardware + ~$10/mo cloud |
| [Otter.ai](https://otter.ai/) | ~$17–20/mo Pro |
| [Fireflies.ai](https://fireflies.ai/) | ~$18/mo Pro |
| [Fathom](https://fathom.video/) | Free solo; paid teams |
| [Read.ai](https://www.read.ai/) | Paid team plans |
| [Krisp](https://krisp.ai/) | Paid plans with meeting notes |

**Obsidian Voice:** $0/mo software fee. GCP usage only.

---

## Variable cost per meeting

Source: [Vertex Gemini pricing](https://cloud.google.com/vertex-ai/generative-ai/pricing) (Gemini 3.5 Flash-Lite, Global, Standard) and [audio token counts](https://ai.google.dev/gemini-api/docs/tokens) (32 tokens/second).

### Formula

| Input | Rate | How this repo uses it |
|-------|------|------------------------|
| Audio / text input | **$0.30 / 1M tokens** | Preflight (first 60s) + Pass 1a full listen. Audio ≈ 32 tokens/s = **1,920 tokens/min** ≈ **$0.00058 per minute of audio sent**. |
| Text output (incl. reasoning) | **$2.50 / 1M tokens** | Pass 1a returns transcript JSON. Output, not audio, is usually the bigger line. |
| Pass 1b notes | Same rates, **text only** | One extra call on the stitched transcript. Small vs 1a output. |
| Pass 2 enhance | Same rates, **text only** | Summary + vault snippets. Typically a few thousand tokens. Pass 3 is local (no Gemini). |

Chunking: recordings **over 12 minutes** split into **10-minute windows with 1-minute overlap** (`audio_single_max_seconds`, `audio_chunk_seconds`, `audio_overlap_seconds`). Overlap is billed twice.

Worked example, **30-minute call** (one attempt, no retries, thinking off):

1. Preflight: 1 min audio → 1,920 tokens × $0.30/1M ≈ **$0.0006**
2. Pass 1a audio: ~33 min billed (4 windows) → 63,360 tokens × $0.30/1M ≈ **$0.019**
3. Pass 1a output: ~4 chunks × 4–8k tokens ≈ 16–32k × $2.50/1M ≈ **$0.04–0.08**
4. Pass 1b text: transcript in + notes out ≈ **$0.01**
5. Pass 2 text: ~10–20k in + 1–3k out ≈ **$0.01**
6. Cloud Run + GCS + Search: **under $0.01**

**≈ $0.07–0.12** for that call.

| Recording length | Audio billed | Gemini (calc.) | Run + GCS + Search | **Total** |
|------------------|--------------|----------------|--------------------|-----------|
| 5 minutes (1 pass, + preflight) | ~6 min | ~$0.01–0.03 | under $0.01 | **~$0.02–0.04** |
| 15 minutes (2 chunks) | ~17 min | ~$0.04–0.07 | under $0.01 | **~$0.04–0.08** |
| 30 minutes (4 chunks) | ~34 min | ~$0.07–0.12 | under $0.01 | **~$0.08–0.13** |
| 60 minutes (7 chunks) | ~67 min | ~$0.12–0.25 | ~$0.01 | **~$0.13–0.26** |

Ranges are transcript density (quiet memo vs talkative meeting) and how much vault text is stuffed into Pass 1/2. They assume **one successful attempt**. Retries (up to 3) multiply the failed call.

**What would make this wrong:**

- Switching to **`gemini-3.5-flash`** (not Lite): input $1.50 / output $9.00 per 1M. Expect roughly **5–8×** these numbers.
- **Thinking / reasoning** tokens if you enable them: billed at the output rate; can dwarf the transcript.
- Tokenization at 25 tok/s (some Live-API docs) instead of 32: ~20% cheaper on audio only. Audio is a small slice here.

**Rule of thumb on Flash-Lite + global:** short memos are **a couple of cents**; a one-hour call is usually **under $0.30**, not under a dollar.

---

## Vertex AI Search (how this is actually billed)

Use **General Pricing** when you create the data store ([Agent Search pricing](https://cloud.google.com/generative-ai-app-builder/pricing)). Do **not** enable **Configurable Pricing** unless you are at enterprise scale (minimum commitment is 1,000 QPM + 50 GiB storage subscription, priced for high-throughput workloads).

This pipeline calls Search **1–2 times per recording** (Pass 1 grounding + Pass 2 enhance). Official General tier meters:

| Meter | Rate | Free allowance |
|-------|------|----------------|
| **Search queries** (Standard Edition) | $1.50 / 1,000 queries | **10,000 queries / month** per account |
| **Index storage** | $5.00 / GiB / month | **10 GiB / month** free |

### Solo-user math (typical)

Assume a personal vault indexed in Search: **~2 GiB** of markdown (thousands of notes). Well under the 10 GiB free tier → **$0 storage**.

| Meetings/mo | Search calls (×2) | Query cost | Storage cost |
|-------------|-------------------|------------|--------------|
| 10 | 20 | $0 (under 10k free) | $0 |
| 40 | 80 | $0 | $0 |
| 200 | 400 | $0 | $0 |
| 5,000 | 10,000 | $0 (at free limit) | $0 |

You would need **~5,000 meetings/month** (10,000 search calls) before query charges kick in. After that: `(queries − 10,000) × $1.50 / 1000`. Example: 6,000 meetings/mo → 2,000 billable queries → **~$3/mo** in Search queries alone.

Storage only matters if your indexed corpus exceeds **10 GiB**. Example: **15 GiB** indexed → 5 GiB billable → **~$25/mo** storage.

**Bottom line for most readers:** Vertex Search is **~$0/mo** on General Pricing at personal scale. The earlier ~$35–55/mo figure was wrong for this use case; it does not apply to solo vaults on the General tier.

**Skip Search entirely:** leave `VAULT_RAG_DATA_STORE` empty. The pipeline falls back to local filename/entity matching (see [technical setup](technical-setup.md)). Cost = $0, retrieval quality drops.

---

## Fixed monthly infrastructure

Idle infra excluding Search (which is usually $0 for solo users):

| Service | What it does | Typical idle cost |
|---------|--------------|-------------------|
| **Cloud Run** | Scales to zero | ~$0–2/mo |
| **GCS** | Raw audio + state | ~$0.05–0.50/mo |
| **Artifact Registry** | Docker images | ~$0.10–0.50/mo |
| **Vertex AI Search** | Vault index (General tier) | **~$0/mo** under 10k queries + 10 GiB (typical solo vault) |
| **Secret Manager** | Keys and tokens | under $1/mo |
| **Cloud Scheduler** | Optional Plaud poll | ~$0.10/job |

---

## Example monthly totals

Gemini dominates. Search and idle infra are usually noise at personal scale.

Benchmark: **30-minute meetings** (~$0.08–0.13 each from the table above).

| Profile | Meetings/mo | Gemini + Run + GCS (est.) | Search + idle (est.) | **Total (est.)** |
|---------|-------------|---------------------------|----------------------|------------------|
| Light   | 10 × 30 min | ~$1                       | ~$0–2                | **~$1–3/mo**     |
| Regular | 40 × 30 min | ~$4                       | ~$0–2                | **~$4–6/mo**     |
| Heavy   | 80 × 30 min | ~$8                       | ~$0–2                | **~$8–10/mo**    |

vs a **~$19/mo** Otter/Granola seat you pay whether you record or not:

- You own the audio and markdown forever
- No per-seat multiplier
- Cost tracks recordings, not the calendar

---

## Cost optimization

1. **`gemini-3.5-flash`** on **`global`** (10% cheaper than `us`; see [technical setup](technical-setup.md#gemini-model)). Use `gemini-3.5-flash-lite` if you need the cheaper floor.
2. **Skip preflight** on very short clips (already automatic under 60s in many paths).
3. **Right-size Search**: index only CRM folders, exclude inbox via `rag_exclude` in `entities.yaml`.
4. **Cloud Run min instances = 0** so you do not pay for idle CPU.
5. **Lifecycle rules** on GCS if you archive raw audio after delivery.

---

## Measuring your actual spend

```powershell
# Billing export or console: filter by service
# Vertex AI, Cloud Run, Cloud Storage, Discovery Engine
```

After your first week, check **Billing → Reports** grouped by service. Adjust the tables above with your real numbers and open a PR if you want to share anonymized benchmarks.
