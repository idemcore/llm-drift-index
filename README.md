# LLM API Drift Index

Public, open-source daily benchmark measuring same-day repeatability and 30-day output drift across major LLM APIs under identical frozen prompts (`temperature=0`, `seed=42`).

- **Dashboard:** [idemcore.net/drift](https://idemcore.net/drift)
- **Methodology & Design:** [`docs/DESIGN.md`](docs/DESIGN.md)
- **License:** Apache-2.0

## Disclosure

This index is maintained by [Idemcore](https://idemcore.net) (MATEIAM COMPANY LIMITED), which operates a deterministic inference endpoint included as one of the measured endpoints. To provide a fair same-weights comparison, Idemcore `gpt-oss-120b` is paired alongside an independent serving stack running the identical open weights (`openai/gpt-oss-120b-maas` on Google Cloud Vertex AI). All third-party cloud providers and model names are identified strictly as measured endpoints with no implied partnership or endorsement. Every prompt, runner script, raw response hash, and daily JSON output is published openly in this repository so any third party can audit or reproduce the measurements independently.

## Measured Panel (5 Endpoints)

| Endpoint ID | Provider | Model ID | Panel Group | Credentials |
| --- | --- | --- | --- | --- |
| `anthropic` | Anthropic (via Vertex AI) | `claude-sonnet-5-5` | `mid-tier` | `GCP_VERTEX_SA_JSON` (or direct `ANTHROPIC_API_KEY` fallback) |
| `google-gemini-flash` | Google Vertex AI | `gemini-2.5-flash` | `mid-tier` | `GCP_VERTEX_SA_JSON` (or `GEMINI_API_KEY` fallback) |
| `google-gemini-pro` | Google Vertex AI | `gemini-2.5-pro` | `mid-tier` | `GCP_VERTEX_SA_JSON` (or `GEMINI_API_KEY` fallback) |
| `vertex-gpt-oss-120b` | Google Vertex AI | `openai/gpt-oss-120b-maas` | `same-weights-pair` | `GCP_VERTEX_SA_JSON` |
| `idemcore-gpt-oss-120b` | Idemcore | `gpt-oss-120b` | `same-weights-pair` | `IDEMCORE_API_KEY` |

### Same-Weights Control (`gpt-oss-120b`)

- **Idemcore (`gpt-oss-120b`)** is a deterministic inference endpoint with signed Ed25519 receipts verified offline.
- **Google Vertex AI (`openai/gpt-oss-120b-maas`)** serves the same open weights over Vertex AI's OpenAI-compatible global endpoint (`locations/global/endpoints/openapi/chat/completions`).

Because `openai/gpt-oss-120b-maas` and `gemini-2.5-pro` emit reasoning tokens before their final answer, the runner applies an endpoint-level minimum `max_tokens` floor (`1024` and `2048`, respectively) and explicitly records `[reasoning_only]` output rather than silently collapsing a truncated reasoning response into an empty string.

## Credentials (GitHub Actions secrets)

The daily workflow reads provider credentials only from repository secrets; missing credentials mark that endpoint `skipped_no_key` without failing the run.

| Secret | Used By |
| --- | --- |
| `IDEMCORE_API_KEY` | Idemcore (`gpt-oss-120b`) |
| `GCP_VERTEX_SA_JSON` | Google Vertex AI (`openai/gpt-oss-120b-maas`, `gemini-2.5-flash`, `gemini-2.5-pro`) and Anthropic via Vertex AI (`claude-sonnet-5-5`) |
| `ANTHROPIC_API_KEY` *(optional fallback)* | Direct Anthropic Messages API for external auditors without Vertex AI |
| `GEMINI_API_KEY` *(optional fallback)* | Google AI Studio (Gemini Developer API) for external auditors without Vertex AI |

### Google Cloud Vertex AI Configuration

When `GCP_VERTEX_SA_JSON` (inline JSON or file path) or `GOOGLE_APPLICATION_CREDENTIALS` (file path) is set, the runner mints a short-lived RS256 OAuth2 access token and reads `project_id` dynamically from the service-account JSON — zero GCP project IDs or credentials are stored in this repository.

- **Gemini models:** default location `us-central1` (override with `DRIFT_VERTEX_LOCATION`).
- **Vertex OpenAI-compatible (`openai/gpt-oss-120b-maas`):** default location `global` (override with `DRIFT_VERTEX_OPENAPI_LOCATION`).
- **Anthropic Claude via Vertex `rawPredict`:** default location `global` with automatic fallback to `us-east5` on HTTP 404 (override with `VERTEX_CLAUDE_LOCATION`).

## Local Verification & Dry Run

```bash
pip install -e ".[dev]"
pytest -v
python -m runner --prompts prompts/v1.json --dry-run --output-dir /tmp/drift-dry-run
```

## Measurement schedule

The daily workflow [`.github/workflows/daily-drift.yml`](.github/workflows/daily-drift.yml) is scheduled twice per UTC day:

- **03:00 UTC (10:00 ICT)** — primary run
- **15:00 UTC (22:00 ICT)** — same-day catch-up; it records a measurement only if that UTC day's file is not already present

GitHub Actions cron jobs can start after the scheduled minute during busy periods. The UTC timestamps stored on each call (`t_sent_utc`, `t_received_utc`) and each daily file's `started_at_utc` / `finished_at_utc` are the authoritative record of when a measurement actually ran.

## Daily Data Files

- One live file per UTC day, `data/daily/YYYY-MM-DD.json`. Once a day's file is recorded, later runs on the same UTC day leave it unchanged unless `--overwrite` (or the workflow's `overwrite` input) is set explicitly. The 15:00 UTC catch-up schedule does nothing if the day is already recorded.
- For Idemcore calls, each record keeps the offline verification result in `receipt_verification` (present, verified, signature_valid, output_bound, receipt_id, key_id). The `receipt` field holds a black-box summary (`storage: "blackbox_summary"`) with `receipt_version`, `receipt_id`, `issued_at`, `model_id`, `privacy`, `output_text_hash`, `key_id`, and `receipt_sha256`, the SHA-256 of the canonical JSON of the complete signed receipt as received. The signature covers the complete receipt, so the summary itself is not re-verifiable offline; `receipt_sha256` lets anyone holding the complete receipt confirm it is the one recorded.

## Reading the published summary

`data/latest.json` publishes bit-match, answer-match, receipt coverage, and availability for each endpoint. Two additional fields are meant to be read alongside those metrics:

- **`length_finish_count`** counts successful calls whose recorded `finish_reason` is `length`. That value means the response stopped at the configured `max_tokens` cap. A truncated answer can still be byte-identical across repeats, so this count is interpreted together with bit-match and availability. Per-call `finish_reason` values, including provider-specific stop-reason strings, remain in the raw `data/daily/YYYY-MM-DD.json` files.
- **`summary_exclusions`** lists endpoint-days omitted from the rolling 30-day summary. Each entry records `endpoint_id`, `date`, and `reason`. The corresponding raw daily files stay published unchanged so the omitted day can still be audited.
- **`incident_notes`** lists informational notes about recorded incidents, each with `endpoint_id`, `date`, structured fields, and `note_en` / `note_vi` text. Incident notes never remove an endpoint-day from the rolling summary and never adjust availability or any other metric; days left out of the summary appear only in `summary_exclusions`.
