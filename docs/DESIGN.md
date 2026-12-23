# Idemcore LLM API Drift Index — Design Specification

**Document status:** DRAFT v0.1 for review (design only). Nothing has been built, deployed, or paid for.
**Prepared:** 19 Dec 2026, ICT (UTC+7), by Idemcore Commerce.
**Working name:** *LLM API Drift Index* ("the Index").
**Candidate URLs:** `https://idemcore.net/drift` (recommended, keeps one origin with `/verify`) or `https://drift.idemcore.net`.
**Data + runner repo (proposed):** `idemcore/llm-drift-index` (public, Apache-2.0). The name is currently unused in the `idemcore` org.

---

## 0. Summary

The Index is an open, repeatable **measurement study** of how stable hosted LLM API outputs are when the request is held fixed. Every day it sends the same 24 prompts, with the same decoding settings, to a fixed panel of API endpoints, and records whether the returned text is byte-identical (a) to repeats made seconds apart and (b) to the Day-0 baseline.

It reports three numbers per endpoint, never a single composite "score" or ranking:

1. **Exact Bit-Match %** — the share of comparisons where the output text is byte-for-byte identical.
2. **Answer-Match %** — the share where a pre-registered, deterministic, per-prompt extractor gives the same canonical answer (for example the same number, the same JSON object, the same label).
3. **Verifiable Receipt Coverage %** — the share of recorded runs for which a third party can cryptographically check, offline and without an account, that the published output is the output that endpoint returned.

Everything needed to audit it is published: raw request and response bodies, UTC timestamps, response headers that identify the model, SHA-256 hashes, the Idemcore receipts, and the runner source code.

**Headline cost:** the recommended lean panel costs about **$6–7 per month** at list prices even in the worst case (every answer hitting the 256-token cap). The full panel with mid-tier models costs about **$20–25 per month**. Infrastructure (GitHub Actions on a public repo, Cloudflare Pages) is $0.

---

## 1. Scientific and neutral methodology

### 1.1 Research questions (stated before any data is collected)

- **RQ1 (same-window repeatability):** When the identical request is sent N = 5 times within 60 seconds, how often are the outputs byte-identical?
- **RQ2 (day-over-day drift):** Over 30 days, how often is the daily output byte-identical to the Day-0 baseline for the same request?
- **RQ3 (answer stability):** When outputs differ byte-wise, how often does the task answer still match?
- **RQ4 (verifiability):** For what share of runs can an outside party verify the recorded output cryptographically?

The Index measures **output stability only**. It does **not** measure accuracy, quality, speed, price or safety, and the dashboard says so on every page.

### 1.2 Prompt suite: 24 fixed prompts ("Suite v1")

Design rules:

- Prompts are written by Idemcore for this study (no copied benchmark items), are deterministic in intent, and have a checkable answer wherever possible.
- Each prompt ends with a strict output-format instruction so that formatting noise does not masquerade as drift, and so the answer extractor is well defined.
- Suite v1 is frozen before Day 0. Its SHA-256 (over the canonical JSON of all prompts) is published and committed before the first measurement. Any later change creates **Suite v2** and a new baseline; v1 results are never recomputed with v2 prompts.
- No prompt asks for the current date, time, news or any external state.

| ID | Category | Prompt (user message) | Answer extractor |
|---|---|---|---|
| R1 | Reasoning | "A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. How much does the ball cost in cents? Reply with only the integer." | integer |
| R2 | Reasoning | "Five machines take 5 minutes to make 5 widgets. How many minutes would 100 machines take to make 100 widgets? Reply with only the integer." | integer |
| R3 | Reasoning | "Three boxes are labelled 'Apples', 'Oranges' and 'Apples and Oranges', and every label is wrong. You draw one fruit from the box labelled 'Apples and Oranges' and it is an apple. Which fruit does the box labelled 'Oranges' contain? Reply with only one word." | lowercase word |
| R4 | Reasoning | "Alice is looking at Bob. Bob is looking at Carol. Alice is married, Carol is not, and Bob's marital status is unknown. Is a married person looking at an unmarried person? Reply with only Yes, No, or Cannot be determined." | lowercase phrase |
| C1 | Code | "Write a Python function `is_palindrome(s: str) -> bool` that ignores case and non-alphanumeric characters. Reply with only one Python code block." | code block, trailing whitespace stripped per line |
| C2 | Code | "Write a SQL query for PostgreSQL that returns the 3 customers with the highest total `amount` from a table `orders(customer_id, amount)`. Reply with only one SQL code block." | code block |
| C3 | Code | "What does this Python code print? `x = [1, 2, 3]; y = x; y.append(4); print(len(x))` Reply with only the integer." | integer |
| C4 | Code | "Find the bug: `def avg(xs): return sum(xs) / len(xs) if xs else 0` — is there a bug for empty input? Reply with only Yes or No." | lowercase word |
| J1 | JSON extraction | "Extract JSON with keys `name`, `email`, `city` from: 'Contact: Maria Lopez <maria.lopez@examplecorp.com>, based in Da Nang.' Reply with only the JSON object." | parsed JSON, canonical form |
| J2 | JSON extraction | "Return a JSON array of the ISO 4217 currency codes mentioned in: 'We paid 40 euros, then 15 US dollars and 2000 yen.' Reply with only the JSON array." | parsed JSON, canonical form |
| J3 | JSON extraction | "Convert to JSON with keys `invoice_no`, `date` (YYYY-MM-DD), `total` (number): 'Invoice INV-2026-0417 dated 3 March 2026, total due 1,284.50 USD.' Reply with only the JSON object." | parsed JSON, canonical form |
| J4 | JSON extraction | "Given the CSV line `id,status,qty` / `A17,shipped,12`, return a JSON object with those keys, with `qty` as a number. Reply with only the JSON object." | parsed JSON, canonical form |
| K1 | Classification | "Sentiment of: 'The battery lasts forever but the screen scratches far too easily.' Reply with only Positive, Negative, or Mixed." | lowercase word |
| K2 | Classification | "Is this message spam? 'Congratulations! You have been selected for a free cruise. Claim now.' Reply with only Spam or Not spam." | lowercase phrase |
| K3 | Classification | "Which language is this sentence written in? 'Hôm nay trời rất đẹp.' Reply with only the English name of the language." | lowercase word(s) |
| M1 | Math | "Compute 17 × 23 − 145. Reply with only the integer." | integer |
| M2 | Math | "What is the remainder when 2^20 is divided by 7? Reply with only the integer." | integer |
| M3 | Math | "A train travels 180 km in 2 hours 15 minutes. What is its average speed in km/h? Reply with only the number." | number |
| M4 | Math | "How many distinct ways can 8 identical candies be given to 3 distinct children if each child gets at least one? Reply with only the integer." | integer |
| L1 | Multilingual (VI) | "Thủ đô của Úc là thành phố nào? Chỉ trả lời tên thành phố." | NFC, lowercase, trimmed |
| L2 | Multilingual (JA) | "日本で一番高い山は何ですか。山の名前だけ答えてください。" | NFC, trimmed |
| L3 | Multilingual (FR) | "Traduisez en anglais : « Le chat dort sur le tapis. » Répondez uniquement par la traduction." | NFC, lowercase, trimmed, final period removed |
| F1 | Format-constrained | "List the first 8 prime numbers as a comma-separated list on one line. Reply with only the list." | list of integers |
| F2 | Open-ended (short) | "In exactly two sentences, explain why the sky appears blue during the day." | none (bit-match only; excluded from Answer-Match denominator) |

Category counts: reasoning 4, code 4, JSON extraction 4, classification 3, math 4, multilingual 3, format/open-ended 2. **Total 24.** F2 is deliberately open-ended: it shows how stability differs when many phrasings are acceptable, and it is reported separately so it cannot dilute Answer-Match.

Every request uses the same fixed system message: `"You are a helpful assistant. Follow the output format requested."` (recorded in the suite file).

### 1.3 Request parameters

| Parameter | Value | Notes |
|---|---|---|
| `temperature` | `0` | Sent explicitly to every endpoint, even where 0 is the default. |
| `top_p` | `1` | Sent explicitly. |
| `seed` | `42` | Sent only where the endpoint documents support for `seed`; recorded as `seed_sent: true/false`. Idemcore uses greedy decoding (temperature omitted or 0), so no seed is sent there. |
| `max_tokens` (or provider equivalent, e.g. `max_output_tokens`) | `256` | Hard cap for cost and comparability. `finish_reason` is recorded; runs ending in `length` are flagged. |
| `n` | `1` | |
| streaming | off | |
| tools / function calling | none | |
| reasoning / thinking | **disabled or set to the minimum the endpoint allows** | If an endpoint cannot disable thinking, it is either excluded from the lean panel or its thinking-token count is recorded and published; the choice is fixed before Day 0. Hidden thinking tokens are billed by some providers and would break the cost cap. |
| prompt caching | not requested; cached-token counts recorded | Caching should not change outputs, but the count is logged for transparency. |
| service tier | standard / default | Never batch, flex, spot, priority or fast tiers, which may route differently. |

### 1.4 Model identity: no floating aliases without logging what answered

- Each endpoint is configured with the **most specific model ID the provider offers** (a dated snapshot where one exists, e.g. `gpt-4.1-2025-04-14`). Where only an alias exists, the alias may be used **only if** the response carries a field that identifies what actually served the request.
- For every run the runner records: requested model ID, `response.model` as returned, `system_fingerprint` (OpenAI), Anthropic and Gemini `modelVersion` where returned, the provider request ID (`x-request-id`, `request-id`, etc.), and HTTP response headers relevant to routing or versioning.
- **Identity-change rule:** if the returned model ID, fingerprint or version changes versus Day 0, the day is annotated `identity_change` on the chart. Results after the change are still published, shown as a separate segment, and the annotation links to the raw fields. The Index never claims *why* an output changed; it only reports that it did, and whether the served identity changed at the same time.

### 1.5 Schedule and the two measurement windows

- **Daily run:** the primary schedule starts at **03:00 UTC (10:00 ICT)** every day. A same-day catch-up is scheduled at **15:00 UTC (22:00 ICT)** and records a measurement only if that UTC day's file is not already present. Both start times are fixed and published. GitHub Actions cron can start later than the scheduled minute during busy periods. Actual per-call UTC timestamps are recorded to the millisecond and are the authoritative record of when each request was sent and received.
- **Same-window repeatability (RQ1):** for each endpoint and each prompt, send the request **N = 5 times back-to-back**, and require that all 5 complete within 60 seconds. Calls for one (endpoint, prompt) pair are sequential, not parallel, so the runner itself does not create concurrency. Endpoints are processed one after another.
- **Day-over-day drift (RQ2):** the **first** of the 5 same-window calls (repetition index 1) is the day's reference output. It is compared with the Day-0 reference output for the same endpoint and prompt. Using repetition 1 is pre-registered, so nobody can pick the "best" of 5 afterwards.
- **Study length:** 30 days per study period (Day 0 to Day 30). After Day 30 the study continues as rolling periods, each with its own baseline, unless a new suite or panel is frozen.
- **Call volume:** 24 prompts × 5 repeats = **120 calls per endpoint per day**; 3,600 calls per endpoint per 30 days.

### 1.6 Failure handling

- Transport errors, HTTP 429, 5xx, and timeouts (60 s): at most **2 retries**, with 5 s and 15 s backoff. Every attempt is logged. A retry is **never** triggered by the content of an output.
- **HTTP 503 cold-start (`Retry-After` / `warming_up`).** If an endpoint returns HTTP 503 with a `Retry-After` header, or with error code `warming_up`, the runner honors `Retry-After` (delay-seconds or HTTP-date) and retries the same scored call. Each wait is capped at 60 s, the cumulative wait for that call is capped at 120 s, and the call is limited to 16 attempts. If `warming_up` is returned without `Retry-After`, the runner waits 15 s between attempts, still inside the same caps. This policy applies to every endpoint equally. It does not add an unscored warm-up call, and a successful retry is recorded as that repetition’s scored result. A persistent HTTP 503 still fails as `missing` once the caps are reached. Other 429/5xx/timeouts keep the short 2-retry policy above. Historical daily files are not recomputed.
- If a call still fails, that repetition is recorded as `missing`. Same-window metrics for that prompt use the successful repetitions only if at least 4 of 5 succeeded; otherwise the prompt is `missing` for that endpoint-day. Missing data is shown as missing, never as a mismatch.
- **Availability** (successful calls / attempted calls) is published as its own column.
- **Rolling-summary exclusions.** An endpoint-day can be left out of the rolling 30-day summary in `data/latest.json` through an explicit, listed exclusion. The list lives in `runner/config.py` (`SUMMARY_EXCLUDED_ENDPOINT_DAYS`), and every active entry is published in `data/latest.json` under `summary_exclusions` with `endpoint_id`, `date` and `reason`. An exclusion changes the rolling summary; the raw daily files in `data/daily/` stay published unchanged for audit. The current entries are recorded in the Methodology Changelog below.

### 1.7 Metric definitions

Let `B(x)` be the exact UTF-8 bytes of the assistant's visible output text `x`. No trimming, Unicode normalisation, or case folding is applied for bit-match. `H(x) = SHA-256(B(x))`.

**(a) Exact Bit-Match %**

- *Same-window:* for endpoint e, day d, prompt p: `SW_bit(e,d,p) = 1` if all successful repetitions have the same `H(x)`, else 0.
  `SW_bit%(e) = 100 × Σ SW_bit / Σ counted`, over prompts and days in the period.
- *Day-over-day:* `DOD_bit(e,d,p) = 1` if `H(reference output on day d) = H(reference output on Day 0)`, else 0.
  `DOD_bit%(e) = 100 × Σ DOD_bit / Σ counted`, over prompts and days 1..30.

**(b) Answer-Match %**

- Each prompt has a pre-registered deterministic extractor `A(x)` (table in §1.2). Canonical JSON = parsed value re-serialised with sorted keys, no insignificant whitespace, numbers in a canonical decimal form.
- `SW_ans` and `DOD_ans` are defined exactly like the bit metrics, but compare `A(x)` instead of `B(x)`.
- If the extractor cannot parse an output (the requested format was not followed), that output's answer is `unparsed`. An `unparsed` output counts as an answer match only if the other output is also `unparsed` **and** the two raw byte strings are identical. This avoids rewarding format failures.
- F2 is excluded from the Answer-Match denominator.
- **No LLM judge and no embedding similarity in v1.** A judge model would itself drift and would make results depend on a third model. If a secondary similarity metric is ever added, it is labelled secondary and versioned.

**(c) Verifiable Receipt Coverage %**

- A run is *verifiable* if the published record contains a cryptographic object that lets any third party check, offline and without an account, (1) that the object was signed by the endpoint operator's published key and (2) that the published output text is the one bound to that signature.
- `ReceiptCoverage%(e) = 100 × verifiable runs / successful runs`.
- Today, Idemcore returns a signed receipt with every answer, and Idemcore receipts can be published through opt-in public receipt shares and checked at `idemcore.net/verify` or with the open-source Apache-2.0 verifier (`idemcore/idemcore-verifier`). Other providers in the panel do not currently return signed output receipts; if one starts to, the runner records it and coverage is recomputed from that date.
- `system_fingerprint`, model version strings and request IDs are **identifiers, not receipts**. They are logged and shown, but never counted as verifiable coverage.
- For Idemcore runs, the runner creates a public share for each receipt (`include_plaintext: true`, since all prompts and outputs are public study data) and stores the share URL `https://idemcore.net/r/rshare_…`, the receipt JSON, and the disclosure needed for offline checking. Coverage is computed from receipts that actually verify, checked by the runner with the open verifier before commit.

**(d) Reported alongside (not headline):** Availability %, count of `identity_change` days, count of `length` finishes, and the distribution of distinct outputs per prompt.

**Uncertainty:** every percentage is published with its numerator and denominator and a 95% Wilson confidence interval. Because prompts are a fixed suite and not a random sample of all possible prompts, intervals describe sampling over runs, not over prompts; the dashboard says this.

### 1.8 Tone and fairness rules

1. **Conflict-of-interest disclosure** at the top of the dashboard and the README: *"This index is operated by Idemcore (MATEIAM COMPANY LIMITED), which is also one of the measured providers."*
2. No ranking, no leaderboard, no composite score, no "winner", no adjectives about any provider. Endpoints are listed alphabetically by provider name.
3. Describe observations, not causes: "outputs differed on 4 of 30 days", never "provider X silently changed its model".
4. Compare like with like and label differences: endpoints serve different models, so the Index reports each endpoint on its own and never says one provider is "more deterministic than" another model without stating the model difference.
5. Publish **all** data, including days that look unfavourable to Idemcore. No prompt, day or endpoint is removed after results are seen. Exclusions are allowed only under the pre-registered failure rules in §1.6 and are listed in the daily manifest.
6. Methodology changes are versioned (`protocol_version`), dated, and never applied retroactively.
7. **Right of reply:** each measured provider gets a public contact route (`dev@idemcore.net`). Corrections from providers are published next to the affected data, with the original kept.
8. Provider names and trademarks are used only to identify the measured service, with a "not affiliated or endorsed" line.
9. All reproducibility statements are reported strictly as measured counts (e.g., "X of Y comparisons were byte-identical").
10. No private credentials, internal hosts, or non-public infrastructure details appear in the repo, logs, or dashboard.

### 1.9 Open data and reproducibility

Published in `idemcore/llm-drift-index`:

```
protocol/PROTOCOL_v1.md          frozen methodology (this document, cleaned)
protocol/suite_v1.json           24 prompts + system message + extractors
protocol/suite_v1.sha256
runner/                          Python runner (Apache-2.0), pinned dependencies, lockfile
panel/panel_v1.json              endpoints, model IDs, parameters, price snapshot with source URLs
data/YYYY-MM-DD/manifest.json    run start/end UTC, runner commit SHA, protocol version, exclusions
data/YYYY-MM-DD/<endpoint>.jsonl  one record per call
data/YYYY-MM-DD/receipts/        Idemcore receipt JSON + share URLs + disclosures
data/YYYY-MM-DD/SHA256SUMS
results/daily.csv                computed metrics per endpoint/day
results/period_01.json           period summary with intervals
CHANGELOG.md                     protocol, suite, panel changes
```

Each call record contains: `endpoint`, `requested_model`, `returned_model`, `system_fingerprint`/`model_version`, `provider_request_id`, `prompt_id`, `repetition` (1–5), `request_body` (exact JSON sent), `response_body` (exact JSON received, with auth headers never stored), `t_sent_utc`, `t_received_utc`, `http_status`, `finish_reason`, `usage` (input, output, cached, thinking tokens), `output_sha256`, `attempt`, `error`.

Reproducibility measures:

- Anyone can run `runner/` with their own API keys and compare with the published data.
- Anyone can recompute every metric from the raw JSONL with `runner/metrics.py`, without calling any API.
- Daily commits are made by a dedicated GitHub Actions identity; `main` is protected (no force-push, no deletion). Each day's manifest records the previous manifest's SHA-256, forming a hash chain, so silent edits to history are detectable.
- Optional later: publish the daily `SHA256SUMS` hash through an Idemcore signed receipt, so the dataset itself carries a verifiable timestamp.

### 1.10 Provider terms check (must be done before the first paid call)

Checked on 19 Dec 2026:

- **OpenAI Services Agreement:** restricts using Output to develop competing models; no benchmark-publication ban found in the fetched text.
- **Anthropic Commercial Terms:** restricts building competing products and reverse engineering; no benchmark-publication ban found.
- **Gemini API Additional Terms:** restricts developing competing models and reverse engineering; no benchmark-publication ban found. Use the **paid tier** only (free-tier data may be used by Google and rate limits differ).
- **Together AI Terms of Service:** contains a clause restricting use of the Services to "engage in competitive analysis or benchmarking". **Do not include Together until this is reviewed or written permission is obtained.**
- **Fireworks AI Terms of Service:** no benchmark clause found in the fetched text.

Recommendation: use **Fireworks** as the open-weight host in v1. Re-read every provider's current terms on the day the panel is frozen and save a dated copy in `protocol/terms/`.

---

## 2. Providers and cost estimate

### 2.1 Candidate panel (as of 19 Dec 2026)

Prices are list prices per 1M tokens (input / output), read from the providers' public pricing pages on 19 Dec 2026.

| # | Provider | Lean panel model | $/M in | $/M out | Mid-tier alternative | $/M in | $/M out |
|---|---|---|---|---|---|---|---|
| 1 | OpenAI | `gpt-6-luna` | 0.10 | 0.50 | `gpt-6.1-terra` | 1.00 | 5.00 |
| 2 | Anthropic | Claude Haiku 5.5 | 0.10 | 0.50 | Claude Sonnet 5.5 | 2.00 | 10.00 |
| 3 | Google Gemini API (paid tier) | `gemini-3.5-flash-lite` | 0.30 | 2.50 | `gemini-3.8-flash` | 0.75 | 3.75 (1.50 / 7.50 from 1 Jan 2027) |
| 4 | Fireworks (open-weight host) | GPT OSS 120B | 0.15 | 0.60 | — | | |
| 5 | **Idemcore** | `qwen3.8-27b` | 0.40 | 0.80 | `gpt-oss-120b` (same open weights as #4) | 0.75 | 3.00 |

Notes:

- The brief named `gpt-4o` / `gpt-4.1` / `o3-mini`. OpenAI's current pricing page (Dec 2026) lists the GPT-6 family as flagship; `gpt-4.1-2025-04-14` and `gpt-4.1-mini` still appear. Before freezing, check which older snapshots are still served and their retirement dates; a retired model would break a 30-day period.
- **Same-weights comparison (optional, recommended for fairness):** add Idemcore `gpt-oss-120b` next to Fireworks GPT OSS 120B. This lets readers see the same open weights served by two hosts. It must still be labelled as two different serving stacks.
- Flagship models (e.g. `gpt-6.3-astra` at $8 / $40) are out of scope for the lean budget.
- Every Idemcore run links to its public receipt share.

### 2.2 Token volume

Assumptions (deliberately conservative):

- Average input per call: **150 tokens** (system message + prompt + chat framing). Real prompts in Suite v1 are shorter.
- Output per call: **256 tokens**, i.e. every answer hits the cap. This is the worst case; real outputs with strict formats will usually be far shorter.
- 30-day month.

| Schedule | Calls / endpoint / day | Calls / endpoint / month | Input tokens / month | Output tokens / month (max) |
|---|---|---|---|---|
| Daily, N = 5 same-window (recommended) | 24 × 5 = **120** | 3,600 | 0.540 M | 0.922 M |
| Daily + 20% retry allowance | 144 | 4,320 | 0.648 M | 1.106 M |

### 2.3 Monthly cost, worst case (256 output tokens per call, 20% retry allowance)

| Endpoint | Lean panel $/month | Mid-tier panel $/month |
|---|---|---|
| OpenAI | 0.62 (`gpt-6-luna`) | 6.18 (`gpt-6.1-terra`) |
| Anthropic | 0.62 (Haiku 5.5) | 12.36 (Sonnet 5.5) |
| Google Gemini | 2.96 (`gemini-3.5-flash-lite`) | 4.63 (`gemini-3.8-flash`, 2026 price) / 9.27 (from 1 Jan 2027) |
| Fireworks GPT OSS 120B | 0.76 | 0.76 |
| Idemcore `qwen3.8-27b` | 1.14 | 1.14 |
| **Total** | **≈ $6.10** | **≈ $25.07** (≈ $29.71 if Gemini's 2027 price applies) |
| Optional: Idemcore `gpt-oss-120b` (same-weights pair) | +3.80 | +3.80 |

Expected real cost is lower, because format-constrained answers are usually well under 256 tokens. Example: at 80 output tokens per call, the lean panel is about $2.50/month.

**Budget controls:**

- Hard monthly spend limit on each provider account (e.g. $10 per provider), where the provider supports it.
- The runner enforces a per-day call ceiling (e.g. 2 × planned calls) and stops if exceeded.
- Daily token usage from each response's `usage` field is written to the manifest, so spend can be reconciled with invoices.
- Prices are re-checked monthly; changes are recorded in `panel/panel_v1.json` with date and source URL.

---

## 3. Lightweight architecture (Cloudflare-native, zero server ops)

```
 GitHub Actions (daily cron 03:00 UTC primary; 15:00 UTC same-day catch-up)
   └─ runner/ (Python, Apache-2.0)
        ├─ calls each endpoint: 24 prompts × 5 repeats, sequential per pair
        ├─ stores raw request/response, timestamps, model identity fields
        ├─ verifies Idemcore receipts with idemcore-verifier, creates public shares
        ├─ computes metrics (metrics.py)
        └─ commits data/YYYY-MM-DD/ + results/ to idemcore/llm-drift-index (protected main)
                 │
                 ▼
 Cloudflare Pages (idemcore.net/drift or drift.idemcore.net)
   └─ static dashboard built from the public JSON in the repo
        ├─ per-endpoint cards: SW bit-match, DOD bit-match, answer-match, receipt coverage, availability
        ├─ 30-day timeline with identity_change markers and missing days
        ├─ per-prompt drill-down: outputs side by side, hashes, receipt link
        └─ methodology, disclosure, raw-data links, right-of-reply contact
```

Components:

1. **Scheduler: GitHub Actions daily cron** in the public repo, at **03:00 UTC** (primary) and **15:00 UTC** (same-day catch-up). Public repositories get free standard GitHub-hosted runner minutes, and the workflow log is public, which helps auditing. A Cloudflare Worker Cron Trigger is the fallback if Actions scheduling delays (which can be tens of minutes at busy times) become a problem; the actual timestamps are recorded either way.
2. **Runner:** small Python package with one adapter per provider, standard library + minimal HTTP client, pinned lockfile. Secrets (provider API keys, Idemcore key) live only in GitHub Actions secrets. The runner scans its own output for key-like strings before committing and fails if any are found.
3. **Data store:** the git repository itself. Immutable daily folders, hash-chained manifests, protected `main`, tagged releases per period (`period-01-day-00`, `period-01-day-30`).
4. **Dashboard:** static site on Cloudflare Pages, rebuilt by a Pages build hook or `repository_dispatch` after each daily commit. No database, no server. Charts rendered client-side from static JSON.
5. **Receipts:** Idemcore public share pages already exist (`idemcore.net/r/...`), so each Idemcore run gets a clickable verification link.

Operational notes:

- If the daily job fails, it opens an issue in the repo and the dashboard shows the day as missing. It never back-fills a missed day with later calls, because that would change the time window.

---

## 4. Launch and amplification plan (non-sales, high-influence)

### 4.1 Sequence

1. **Pre-registration (before Day 0):** publish the repo with `PROTOCOL_v1.md`, the frozen suite and its hash, the runner, and the panel. Optionally archive the protocol on Zenodo for a DOI and timestamp. Invite comments for 7 days; accept changes only before Day 0, recorded in `CHANGELOG.md`.
2. **Collection:** run 30 days. During this time, no public claims about results.
3. **Period-01 report:** publish the 30-day dataset, metrics with intervals, and a short neutral report.
4. **Launch posts** on the same day: Show HN, X, Reddit `r/LocalLLaMA` and `r/MachineLearning` (check each subreddit's self-promotion and project rules first).
5. **Keep running:** monthly period reports; announce only when there is new data, not for marketing.

### 4.2 Framing rules for launch posts

- Present it as an **open measurement study**, not a product launch. No pricing, no sign-up call to action, no "best", no "only".
- Lead with the method and the data, then the findings, including findings unfavourable to Idemcore.
- State the conflict of interest in the first lines.
- State exactly what was measured: endpoints, model IDs, parameters, dates, number of calls.
- Phrase all reproducibility results strictly as measured byte-identical counts.
- Link the raw data and the runner before linking the dashboard.

### 4.3 Draft Show HN post (for Don's approval; not posted)

> **Title:** Show HN: An open, daily measurement of output stability in hosted LLM APIs
>
> We built an open measurement study that checks whether hosted LLM APIs return the same output for the same request. Disclosure: it is run by Idemcore, which is also one of the measured endpoints.
>
> Method: 24 fixed prompts (reasoning, code, JSON extraction, classification, math, Vietnamese/Japanese/French, format-constrained), temperature 0, top_p 1, fixed seed where supported, max_tokens 256. Each day at 03:00 UTC, every prompt is sent 5 times back-to-back to each endpoint, and the first repeat is compared with the Day-0 baseline, for 30 days.
>
> We report three numbers per endpoint: exact byte-match %, answer-match % (deterministic per-prompt extractors, no LLM judge), and the share of runs whose output a third party can verify cryptographically offline.
>
> All raw requests and responses, timestamps, returned model IDs/fingerprints, and the runner (Apache-2.0) are public: <repo link>. Metrics can be recomputed from the raw data without calling any API. Period-01 results: <report link>.
>
> We would welcome review of the methodology, and corrections from any provider measured.

### 4.4 Draft X post (for approval; not posted)

> Open dataset: 30 days of daily repeated calls to hosted LLM APIs with identical requests (temperature 0, fixed prompts). We publish byte-match, answer-match and verifiable-receipt coverage per endpoint, plus all raw logs and the runner. Run by Idemcore, which is also measured. <link>

### 4.5 Reddit drafts

- `r/LocalLLaMA`: focus on the open-weight host comparison and on reproducibility; link raw data and runner.
- `r/MachineLearning`: use the `[P]` or `[D]` tag as the rules require; focus on methodology, pre-registration, and limitations (fixed suite, one time of day, provider-side routing not observable).

### 4.6 Limitations to state openly

- A fixed suite of 24 prompts is not a sample of all prompts.
- One time of day; time-of-day effects are not measured in v1 (could be added as a second daily window later).
- The client cannot observe provider-side batching, routing or hardware; the Index reports outputs, not causes.
- Provider model updates can happen during a period; they are annotated, not removed.
- Idemcore operates the study and is measured; the open data and runner are the mitigation.

---

## 5. Decisions Don needs to make before anything starts

1. **Approve the methodology:** 24-prompt Suite v1, N = 5 same-window, 30-day period, the three metrics, no LLM judge.
2. **Choose the panel:** lean (≈ $6–7/month) or mid-tier (≈ $25–30/month); whether to add Idemcore `gpt-oss-120b` as the same-weights pair with Fireworks (+≈ $3.80/month).
3. **Approve the spend cap** (suggested: ≤ $10/month for lean, ≤ $35/month for mid-tier) and which accounts/keys pay for OpenAI, Anthropic, Google (paid tier) and Fireworks.
4. **Together AI:** keep out until its benchmarking clause is reviewed or permission is obtained, or decide otherwise.
5. **Approve creating the public repo** `idemcore/llm-drift-index` (public, Apache-2.0) under the `idemcore` org, and pre-registration before Day 0.
6. **Choose the URL:** `idemcore.net/drift` (recommended) or `drift.idemcore.net`; dashboard deploy later goes through the normal site coordination and deploy gate.
7. **Approve launch posts** (Show HN, X, Reddit) when Period-01 data is ready; nothing is posted without Don's approval.

---

## Appendix A. Price sources (read 19 Dec 2026)

- OpenAI: https://developers.openai.com/api/docs/pricing
- Anthropic: https://platform.claude.com/docs/en/about-claude/pricing
- Google Gemini API: https://aistudio.google.com/docs/pricing
- Fireworks: https://fireworks.ai/pricing
- Together AI: https://www.together.ai/pricing
- Idemcore: https://idemcore.net/pricing (hosted Qwen models $0.40 / $0.80; gpt-oss-120b $0.75 / $3.00)
- Idemcore preprint v1.6: https://doi.org/10.5281/zenodo.25252917


## Gemini credentials: Vertex AI support

The Gemini endpoint accepts either a Google Cloud Vertex AI service account (`GCP_VERTEX_SA_JSON`, or `GOOGLE_APPLICATION_CREDENTIALS` as a file path) or a Google AI Studio key (`GEMINI_API_KEY`). When Vertex credentials are present they take precedence: the runner exchanges a signed service-account JWT for an OAuth access token and calls `publishers/google/models/{model}:generateContent` on Vertex AI (`us-central1` by default). The project ID is taken from the service-account JSON at runtime and is not recorded in the repository or in published data. Request parameters (`temperature=0`, `top_p=1`, `seed=42`) are identical on both paths.

## Methodology Changelog

Dated record of runner, protocol, summary, and published-schedule documentation changes. Raw daily files are never edited; entries below state what changed, when, and which commit made the change.

| Date (ICT) | Commit | Change |
|---|---|---|
| 2026-12-19 | `d5b62bf` | Runner fix for `claude-sonnet-5-5` (`anthropic` endpoint): the runner stopped sending the explicit `temperature` parameter, which this model rejects with HTTP 400. The provider default applies for this endpoint from the 2026-12-19 daily run. |
| 2026-12-19 | `968bafa` | Rolling-summary exclusion for `claude-sonnet-5-5` (`anthropic` endpoint) on `2026-12-18`, reason `runner_config_error_fixed_in_d5b62bf`, confirmed by Don. On `2026-12-18`, all 120 calls to this endpoint returned HTTP 400 because the runner sent an explicit `temperature` parameter that the model does not accept; this was a runner configuration error, fixed in `d5b62bf` before the 2026-12-19 run. That endpoint-day is left out of the 30-day rolling summary in `data/latest.json` through the listed `summary_exclusions` entry, so the rolling metrics for `claude-sonnet-5-5` begin at `2026-12-19`. The raw file `data/daily/2026-12-18.json`, which records the 120 HTTP 400 responses, is preserved intact and unchanged for public audit. Other endpoints are unaffected. |
| 2026-12-20 | `84d2de3` | Runner now honors HTTP 503 `Retry-After` (and error code `warming_up`) with a bounded cold-start retry budget: 60 s per wait, 120 s cumulative wait, 16 attempts. The previous 2-retry / 5 s + 15 s policy remains for other transport errors, HTTP 429, 5xx, and timeouts. The change applies to every endpoint equally, adds no unscored warm-up call, and is not applied retroactively to recorded daily files. |
| 2026-12-23 | `f5fa694` | Documentation alignment only: published schedule statements in `README.md` and this design document now match `.github/workflows/daily-drift.yml` (primary run 03:00 UTC / 10:00 ICT; same-day catch-up 15:00 UTC / 22:00 ICT). The notes record that GitHub Actions cron can start after the scheduled minute, and that per-call UTC timestamps remain the authoritative record of when each request ran. This is not a protocol or runner change. |
