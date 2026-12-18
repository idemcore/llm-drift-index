# LLM API Drift Index

Public, open-source daily benchmark measuring same-day repeatability and 30-day output drift across major LLM APIs under identical frozen prompts (`temperature=0`, `seed=42`).

- **Dashboard:** [idemcore.net/drift](https://idemcore.net/drift)
- **Methodology & Design:** [`docs/DESIGN.md`](docs/DESIGN.md)
- **License:** Apache-2.0

## Disclosure

This index is maintained by [Idemcore](https://idemcore.net), which operates a deterministic AI inference service included as one of the measured endpoints (paired on identical open weights `gpt-oss-120b` alongside an independent inference provider). Every prompt, runner script, raw response hash, and daily JSON output is published openly in this repository so any third party can audit or reproduce the measurements independently.

## Status

Day 0 — repository initialized; automated runner and dashboard PR in progress.

## Credentials (GitHub Actions secrets)

The daily workflow reads provider credentials only from repository secrets; missing credentials make that endpoint `skipped_no_key` without failing the run.

| Endpoint | Secret(s) |
| --- | --- |
| OpenAI | `OPENAI_API_KEY` |
| Anthropic | `ANTHROPIC_API_KEY` |
| Google Gemini | `GCP_VERTEX_SA_JSON` (preferred) or `GEMINI_API_KEY` |
| Fireworks AI | `FIREWORKS_API_KEY` |
| Idemcore | `IDEMCORE_API_KEY` |

### Google Gemini: Vertex AI or Google AI Studio

- **Vertex AI (preferred):** set `GCP_VERTEX_SA_JSON` to a Google Cloud service-account JSON key (the JSON content itself, as stored in the Actions secret) or to a path to that file. Locally, `GOOGLE_APPLICATION_CREDENTIALS` pointing at the JSON file also works. The runner signs a short-lived RS256 JWT with the service account key, exchanges it at Google's OAuth token endpoint for an access token, and calls `gemini-2.5-flash` on Vertex AI in `us-central1` (`DRIFT_VERTEX_LOCATION` overrides the region; `global` is supported). The Google Cloud project ID is read from the service-account JSON at runtime and is never stored in this repository.
- **Google AI Studio fallback:** if neither Vertex variable is set, the runner calls the Gemini Developer API with `GEMINI_API_KEY` (sent in the `x-goog-api-key` header), so external auditors can reproduce the Gemini measurements with an AI Studio key.

Never commit service-account JSON files or API keys.
