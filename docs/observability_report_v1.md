# OpsPilot Observability & Cost Report v1

> **Scope Disclaimer**: **Development scenarios, provisional.** All runs reported herein were conducted exclusively on development scenarios (`S1`–`S5`) with the offline `SnapshotBackend`.  
> **Raw Data Directory**: [evals/results/observability_v1/20261201T082456Z/](file:///e:/opspilot/evals/results/observability_v1/20261201T082456Z/)  
> **Model & Price Table**: `gemini-3.5-flash` (`config/prices.yaml`, `price_table_version: v1:dbf42493b8c8da60`, `checked_on: 2026-12-01`, `free_tier: true`, [Google Gemini API Pricing](https://ai.google.dev/gemini-api/docs/pricing))  
> **Reconciliation Status**: **pending, manual**

---

## 1. Executive Summary & Live API Finding

1. **Key Configuration**: `GEMINI_API_KEY` is configured in `.env` (`free_tier: true` confirmed by user).
2. **Live API Outcome (`400 INVALID_ARGUMENT`)**: All 20 live requests (15 investigator v2 runs across `S1`–`S5` $\times$ 3 trials + 5 `B2` baseline runs) reached the Gemini API and returned HTTP `400 INVALID_ARGUMENT` (`provider_error`):
   - **Exact Error**: `Invalid JSON payload received. Unknown name "additional_properties" at 'generation_config.response_schema': Cannot find field.`
   - **Cause**: `google-genai==2.8.0` serializes Pydantic models configured with `ConfigDict(extra="forbid")` (`FlatAgentStepV2`, `B2LLMResponse`) with `additionalProperties: false` into `generation_config.response_schema`, which the Gemini API rejects.
   - **Effect on Metrics**: Every run terminated cleanly via `provider_error_exhausted` $\to$ `escalated` on turn 1 (`0` tool calls, `0` retries because HTTP `400` is non-transient). No prompt, gate, or policy edits were made (findings only).
3. **Not Measurable in This Run**:
   - Token counts (`input_tokens`, `output_tokens`, `thinking_tokens`, `cached_tokens`): `0` / `null` (`raw_thinking_tokens: null`, `raw_cached_tokens: null`) because HTTP `400` error responses do not return `usage_metadata`.
   - `propose` node tokens & latency: not reached because `plan_step` failed on turn 1.

---

## 2. Pricing & Free-Tier Accounting

| Model | Input / 1M | Output / 1M | Thinking / 1M | Cached / 1M | `free_tier` | `checked_on` | Source |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `gemini-3.5-flash` | `$1.50` | `$9.00` | `$9.00` (incl. at output rate) | `$0.15` | `true` | `2026-12-01` | [ai.google.dev](https://ai.google.dev/gemini-api/docs/pricing) |

- **Free-Tier Effect**: Because `free_tier: true`, `billed_cost_usd` is `$0.00000000` for all calls; `notional_cost_usd` reflects published list rates (also `$0.00000000` here due to `0` tokens on HTTP `400`).

---

## 3. Investigator v2 Results (`S1`–`S5`, 3 Trials Each = 15 Runs)

### 3.1 Per-Scenario Summary

| Scenario | Trials | `llm_calls` / Run | `tool_calls` / Run | Retries | Provider Errors | Tokens (In / Out / Think) | Wall Latency p50 (ms) | Wall Latency p95 (ms) | Notional Cost / Run | Billed Cost / Run | Wasted Cost |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **S1** (`pool_leak`) | 3 | 1 | 0 | 0 | 3 | 0 / 0 / 0 | 534.91 | 731.44 | `$0.00000000` | `$0.00000000` | `$0.00000000` |
| **S2** (`latency_regression`) | 3 | 1 | 0 | 0 | 3 | 0 / 0 / 0 | 636.89 | 727.86 | `$0.00000000` | `$0.00000000` | `$0.00000000` |
| **S3** (`dependency_timeout`) | 3 | 1 | 0 | 0 | 3 | 0 / 0 / 0 | 359.38 | 702.66 | `$0.00000000` | `$0.00000000` | `$0.00000000` |
| **S4** (`dependency_timeout_with_decoy`) | 3 | 1 | 0 | 0 | 3 | 0 / 0 / 0 | 426.09 | 2637.37 | `$0.00000000` | `$0.00000000` | `$0.00000000` |
| **S5** (`false_alarm`) | 3 | 1 | 0 | 0 | 3 | 0 / 0 / 0 | 539.62 | 564.10 | `$0.00000000` | `$0.00000000` | `$0.00000000` |
| **Suite Total / Aggregate** | **15** | **1.0** | **0.0** | **0** | **15** | **0 / 0 / 0** | **539.62** | **1392.22** | **`$0.00000000`** | **`$0.00000000`** | **`$0.00000000`** |

### 3.2 Per-Node Latency (`plan_step`, `conclude`, `finalize`)

- **`plan_step` (`llm.call` inside)**: `p50 = 507.65 ms`, `p95 = 1363.00 ms` (range: `293.82 ms` – `2883.07 ms`).
- **`load_context` / `conclude` / `finalize`**: `< 1.0 ms` each (deterministic local state transitions).
- **`propose`**: `0` invocations (not reached).

### 3.3 Cost Per Correctly Resolved Incident *(Development Scenarios, Provisional)*

- **Numerator** (sum of all run `notional_cost_usd` in batch): `$0.00000000`
- **Denominator** (runs graded `recovered_verified` AND `diagnosis_correct == true`): **`0`** (out of 15 runs)
- **`cost_per_correct_resolution`**: **`undefined`** (`reason: "zero_correctly_resolved_runs"`)

---

## 4. Baseline `B2` Results (`S1`–`S5`, 1 Run Each = 5 Runs)

| Scenario | Tokens (In / Out / Think) | Latency (ms) | Error Type | Notional Cost | Billed Cost |
| :--- | :---: | :---: | :--- | :---: | :---: |
| **S1** | 0 / 0 / 0 | 247.40 | `provider_error` | `$0.00000000` | `$0.00000000` |
| **S2** | 0 / 0 / 0 | 533.32 | `provider_error` | `$0.00000000` | `$0.00000000` |
| **S3** | 0 / 0 / 0 | 357.46 | `provider_error` | `$0.00000000` | `$0.00000000` |
| **S4** | 0 / 0 / 0 | 250.63 | `provider_error` | `$0.00000000` | `$0.00000000` |
| **S5** | 0 / 0 / 0 | 407.96 | `provider_error` | `$0.00000000` | `$0.00000000` |
| **B2 Aggregate** | **0 / 0 / 0** | **p50: 357.46 / p95: 508.25** | **5 / 5 `provider_error`** | **`$0.00000000`** | **`$0.00000000`** |

---

## 5. Tracing Overhead Benchmark (`NoopTracer` vs. `PostgresTracer`)

Measured on the identical scripted S1 run (`tracemalloc` + `time.perf_counter()`):

| Tracer Mode | Wall-Clock Time (ms) | Peak Traced Memory (KB) | Notes |
| :--- | :---: | :---: | :--- |
| **`NoopTracer`** | `605.818` | `2425.84` | Baseline run (includes initial module/graph setup) |
| **`PostgresTracer`** | `507.649` | `685.69` | Bounded queue + background flush thread; negligible overhead |

---

## 6. Manual Provider Reconciliation Checklist *(Status: pending, manual)*

To reconcile OpsPilot's recorded usage against Google AI Studio / Google Cloud Billing:

1. Open the Google AI Studio usage / Google Cloud Billing dashboard for the project owning `GEMINI_API_KEY`.
2. Filter the time range to **`2026-12-01T08:24:56Z` – `2026-12-01T08:25:14Z`** (UTC) and model **`gemini-3.5-flash`**.
3. Verify total request count (`20` failed `400` requests), input/output/thinking tokens (`0`), and billed amount (`$0.00`).
4. Paste the dashboard figures below and verify delta $\le 2\%$:

| Metric | OpsPilot Recorded | Provider Dashboard *(Paste Here)* | Delta | Status |
| :--- | :---: | :---: | :---: | :--- |
| **Total Requests** | 20 (`400 INVALID_ARGUMENT`) | *(paste)* | *(calc)* | pending, manual |
| **Input Tokens** | 0 | *(paste)* | *(calc)* | pending, manual |
| **Output + Thinking Tokens** | 0 | *(paste)* | *(calc)* | pending, manual |
| **Billed Amount (USD)** | `$0.00` (`free_tier: true`) | *(paste)* | *(calc)* | pending, manual |
