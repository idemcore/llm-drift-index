# LLM API Drift Index

Public, open-source daily benchmark measuring same-day repeatability and 30-day output drift across major LLM APIs under identical frozen prompts (`temperature=0`, `seed=42`).

- **Dashboard:** [idemcore.net/drift](https://idemcore.net/drift)
- **Methodology & Design:** [`docs/DESIGN.md`](docs/DESIGN.md)
- **License:** Apache-2.0

## Disclosure

This index is maintained by [Idemcore](https://idemcore.net), which operates a deterministic AI inference service included as one of the measured endpoints (paired on identical open weights `gpt-oss-120b` alongside an independent inference provider). Every prompt, runner script, raw response hash, and daily JSON output is published openly in this repository so any third party can audit or reproduce the measurements independently.

## Status

Day 0 — repository initialized; automated runner and dashboard PR in progress.
