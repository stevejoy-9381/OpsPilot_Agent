# OpsPilot Observability, Tracing & Cost Accounting Report

> **Feature 12 Closure Report**  
> **Design Spec**: [observability_design.md](file:///e:/opspilot/docs/observability_design.md)  
> **Live Measurement v1**: [observability_report_v1.md](file:///e:/opspilot/docs/observability_report_v1.md)

---

## 1. Trace Model As Built

Every incident run derives a deterministic 128-bit OpenTelemetry `trace_id` from `run_id` (`SHA-256("opspilot-run:" + run_id)[:32]`) so API submission, worker execution, tool invocations, approval gating, action broker execution, and post-action verification correlate into a single tree without cross-process clock coupling.

```mermaid
flowchart TD
    R["run (kind=run)\nrun_id, tenant_id, termination_reason"] --> N1["node: load_context (kind=node)"]
    R --> N2["node: plan_step (kind=node)\nnode, step_index"]
    N2 --> L1["llm.call (kind=llm)\nmodel, prompt_version, tokens, latency_ms"]
    N2 --> T1["tool.call (kind=tool)\ntool, evidence_id, ok, duration_ms"]
    R --> N3["node: propose (kind=node)"]
    N3 --> L2["llm.call (kind=llm)\npurpose=propose"]
    R --> AP["approval.gate (kind=approval)\nexecution_id"]
    AP --> BR["broker.execute (kind=broker)\nexecution_id, ok"]
    BR --> VF["verifier.check (kind=verifier)\nexecution_id, ok"]
```

### Span Kinds & Lifecycle

- **Allowed `kind` values** (`app.trace_spans`): `run`, `node`, `llm`, `tool`, `approval`, `broker`, `verifier`.
- **Context propagation**: OpenTelemetry `SpanContext` (`NonRecordingSpan` with `TraceFlags.SAMPLED`) carries `(trace_id, span_id)` across sync/async boundaries and LangGraph nodes via `observability/tracer.py`.
- **Crash/resume continuity**: Resumed worker runs reuse the deterministic `trace_id` derived from `run_id` and record `resumed=true` on the resumed span without duplicating prior `app.llm_calls` attempts (idempotent `(run_id, node, step_index, attempt)` keying).

---

## 2. Span & Attribute Allowlist

Defined in [attributes.py](file:///e:/opspilot/observability/attributes.py):

- **Hard limits**:
  - `MAX_ATTRIBUTE_KEYS = 20` per span
  - `MAX_ATTRIBUTE_VALUE_LEN = 256` chars per string attribute
  - `MAX_REDACTED_TEXT_LEN = 4096` chars per stored `prompt_redacted` / `response_redacted`
  - `MAX_ERROR_DETAIL_LEN = 512` chars per `error_detail`
- **Sanitization**: Every string passes through `sanitize_text()` (strips invalid UTF-8 surrogates, applies Feature 2.3 `redact()`, caps length) before entering the in-memory queue. Unknown keys and keys beyond `MAX_ATTRIBUTE_KEYS` are dropped and counted in `ObservabilityMetrics.dropped_attributes`.

| Attribute Keys (`ALLOWED_SPAN_ATTRIBUTES`) | Purpose |
| :--- | :--- |
| `run_id`, `opspilot.run_id` | Run correlation UUID |
| `execution_id`, `opspilot.execution_id` | Action execution UUID (approval/broker/verifier) |
| `tenant_id`, `opspilot.tenant_id` | Tenant isolation scope |
| `case_id`, `opspilot.case_id` | Eval case identifier (span metadata only; never injected into prompts) |
| `node`, `opspilot.node`, `step_index`, `opspilot.step_index` | Graph node name and loop index |
| `tool`, `opspilot.tool`, `evidence_id`, `opspilot.evidence_id` | Tool call & evidence reference |
| `model`, `opspilot.model`, `prompt_version`, `opspilot.prompt_version`, `prompt_hash`, `opspilot.prompt_hash` | Model & prompt provenance |
| `tokens_in`, `tokens_out`, `tokens_thinking`, `tokens_cached` (+ `opspilot.*`) | Token usage |
| `latency_ms`, `duration_ms`, `attempt`, `ok`, `resumed`, `error_code`, `termination_reason` (+ `opspilot.*`) | Execution outcome & timing |
| `clock_skew_clamped` | Marks timestamps clamped when `ended_at < started_at` |

---

## 3. LLM Call Fields (`app.llm_calls` / `LLMCallRecord`)

Defined in [tracer.py](file:///e:/opspilot/observability/tracer.py) and persisted to `app.llm_calls`:

- **Identity & Scope**: `id` (UUID), `run_id`, `tenant_id`, `node`, `step_index`, `purpose` (`investigate | propose | baseline_b2 | judge`), `attempt`, `request_id`.
- **Model & Prompt Provenance**: `provider`, `model`, `model_version`, `settings` (JSONB), `prompt_version`, `prompt_hash`, `content_hash`.
- **Usage & Timing**: `input_tokens`, `output_tokens`, `thinking_tokens` (nullable), `cached_tokens` (nullable), `usage_incomplete` (boolean), `latency_ms`, `started_at`, `ended_at`.
- **Outcome & Redacted Payloads**: `finish_reason`, `error_type`, `error_detail` (capped at 512 chars), `prompt_redacted` (nullable, capped at 4096 chars), `response_redacted` (nullable, capped at 4096 chars).

---

## 4. Cost Model & Formulas

Implemented as pure functions in [cost.py](file:///e:/opspilot/observability/cost.py) using `Decimal` arithmetic quantized to 8 decimal places (`0.00000001`):

1. **Per-Call Notional Cost** (`cost_for_call`):
   $$\text{uncached\_in} = \max(0, \text{input\_tokens} - \text{cached\_tokens})$$
   $$\text{notional\_usd} = \frac{\text{uncached\_in} \cdot p_{\text{in}} + \text{cached\_tokens} \cdot p_{\text{cached}} + \text{output\_tokens} \cdot p_{\text{out}} + \text{thinking\_tokens} \cdot p_{\text{think}}}{1{,}000{,}000}$$
   - If `thinking_per_1m_usd` is `null` in the price table, it falls back to `output_per_1m_usd`; if `cached_input_per_1m_usd` is `null`, it falls back to `input_per_1m_usd`.
   - Calls with negative tokens or tokens $> 10{,}000{,}000$ are flagged `invalid_usage=True`, `usage_incomplete=True`, with `notional_usd=None, billed_usd=None`.
   - Calls missing `input_tokens` or `output_tokens` (or missing/unverified model prices when `free_tier_only=False`) set `usage_incomplete=True` and `notional_usd=None`.
2. **Per-Call Billed Cost**:
   - `billed_usd = Decimal("0.00000000")` when `entry.free_tier` is `True` or `free_tier_only=True`; otherwise `billed_usd = notional_usd`.
3. **Run Aggregation (`app.run_costs`)**:
   - Sums `billed_usd`, `notional_usd`, `input_tokens`, `output_tokens`, `thinking_tokens`, `llm_calls`, and `provider_errors` across `purpose IN ('investigate', 'propose', 'baseline_b2', 'judge')`.
   - **Wasted Cost (`wasted_cost_usd`)**: Sum of `notional_usd` for calls whose `error_type` is in `{"provider_error", "schema_validation_failed", "schema_failure", "timeout"}`.
4. **Cost Per Correctly Resolved Incident**:
   $$\text{cost\_per\_correct\_resolution} = \frac{\sum_{\text{run} \in \text{batch}} \text{notional\_cost\_usd}(\text{run})}{\#\{\text{runs where } \text{recovered\_verified} \land \text{diagnosis\_correct}\}}$$
   - Returns `undefined` when the denominator is `0`.

---

## 5. Price Table Provenance (`config/prices.yaml`)

Loaded and deterministically hashed by `load_price_table()` in [cost.py](file:///e:/opspilot/observability/cost.py) (`price_table_version: v1:dbf42493b8c8da60` in the v1 measurement run). `require_model_prices()` raises `UnverifiedModelPriceError` if a used model is missing or has `null` input/output rates unless `free_tier_only=True`.

| Model | Input / 1M | Output / 1M | Thinking / 1M | Cached / 1M | `free_tier` | `checked_on` | Source |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `gemini-2.5-flash` | `$0.30` | `$2.50` | `$2.50` | `null` *(TODO)* | `false` | `2026-12-01` | [ai.google.dev](https://ai.google.dev/gemini-api/docs/pricing) |
| `gemini-2.5-pro` | `$1.25` | `$10.00` | `$10.00` | `null` *(TODO)* | `false` | `2026-12-01` | [ai.google.dev](https://ai.google.dev/gemini-api/docs/pricing) |
| `gemini-3.5-flash` | `$1.50` | `$9.00` | `$9.00` | `$0.15` | `true` | `2026-12-01` | [ai.google.dev](https://ai.google.dev/gemini-api/docs/pricing) |
| `gemini-3.5-flash-lite` | `$0.30` | `$2.50` | `$2.50` | `null` *(TODO)* | `false` | `2026-12-01` | [ai.google.dev](https://ai.google.dev/gemini-api/docs/pricing) |
| `gemini-3.8-flash` | `$0.75` *(intro)* | `$3.75` *(intro)* | `$3.75` | `null` *(TODO)* | `false` | `2026-12-01` | [ai.google.dev](https://ai.google.dev/gemini-api/docs/pricing) |
| `fake-model` | `$0.00` | `$0.00` | `$0.00` | `$0.00` | `true` | `2026-12-01` | `local://fake-llm` |
| `unverified-model` | `null` *(TODO)* | `null` *(TODO)* | `null` *(TODO)* | `null` *(TODO)* | `false` | `2026-12-01` | `TODO` |

---

## 6. What Is Stored vs. Exported

Governed by `ObservabilityPolicy` in [policy.py](file:///e:/opspilot/observability/policy.py):

| Surface | Default Mode | Prompts / Responses | Sensitive / Free-Text Fields | Retention |
| :--- | :--- | :--- | :--- | :--- |
| **Local Postgres** (`app.llm_calls`, `app.trace_spans`) | `store_prompts="redacted"`, `max_stored_chars=4096` | Redacted via `redact()` **before** queueing; capped at 4096 chars | Stripped/capped via `sanitize_text()` / `sanitize_attributes()`; `admin`-only payload endpoint | Runs with `case_id IS NULL AND pinned = false` after 14 days: NULL prompt/response text & delete `trace_spans`; core metadata/costs preserved |
| **External Export** (`export_view()`) | `export_prompts="never"` | Never exported (`prompt_hash` / `content_hash` + metadata only) | `NEVER_EXPORTED_FIELDS` (`prompt_redacted`, `response_redacted`, `raw_text`, `messages`, `reason`, `reviewer_reason`, `broker_response`, `payload`, `error_detail`, `settings`, `alert_payload`) stripped | N/A |

---

## 7. Leak-Prevention & Failure Isolation Results

- **Leak-guard suite** ([test_observability_leak_guard.py](file:///e:/opspilot/tests/test_observability_leak_guard.py), 7 tests): Proves `case_id`, `scenario_id`, `eval_batch_id`, `trial_index`, vault IDs, and harness metadata never appear in assembled investigator/proposal prompt contexts, tool I/O, `FakeLLMClient` request logs, or LangGraph state/checkpoints; verifies AST scan and `export_view()` stripping.
- **Adversarial suite** ([test_observability_adversarial.py](file:///e:/opspilot/tests/test_observability_adversarial.py), 10 tests):
  - **Failure isolation**: Simulated DB outage, bounded queue overflow, exporter timeout, exporter exception, and disk-full file sink; all runs completed with outcomes identical to `NoopTracer`.
  - **Hostile inputs & secret scans**: Control chars, 10 MB strings, invalid UTF-8 surrogates, deeply nested JSON bombs, and seeded fake secrets in env/logs/tools resulted in 0 secret hits across tables, queues, exports, and reports.
  - **Concurrency & crash/resume**: 50 parallel scripted runs preserved span-tree integrity with zero cross-run attribution; mid-run crash/resume produced one continuous trace with idempotent `llm_calls`.

---

## 8. Measured Overhead & Live Measurement (`v1`)

From [observability_report_v1.md](file:///e:/opspilot/docs/observability_report_v1.md):

- **Tracing overhead** (scripted `S1` run via `tracemalloc` + `time.perf_counter()`):
  - `NoopTracer`: `605.818 ms` wall-clock, `2425.84 KB` peak traced memory (includes initial module/graph setup).
  - `PostgresTracer`: `507.649 ms` wall-clock, `685.69 KB` peak traced memory (bounded queue + background flush thread).
- **Live Gemini measurement (`S1`–`S5` $\times$ 3 trials + 5 `B2` runs, `gemini-3.5-flash`)**:
  - All 20 live requests reached the Gemini API and failed fast with HTTP `400 INVALID_ARGUMENT` (`Unknown name "additional_properties" at 'generation_config.response_schema'`) caused by `google-genai==2.8.0` serializing `ConfigDict(extra="forbid")` Pydantic schemas (`FlatAgentStepV2`, `B2LLMResponse`) with `additionalProperties: false`.
  - Recorded `plan_step` `llm.call` latency: `p50 = 507.65 ms`, `p95 = 1363.00 ms` (range `293.82 ms` – `2883.07 ms`); end-to-end investigator wall latency `p50 = 539.62 ms`, `p95 = 1392.22 ms`.

---

## 9. Known Limits

1. **Token-based estimate, not an invoice**: `notional_cost_usd` is derived from SDK `usage_metadata` counts and `config/prices.yaml` list rates, not provider billing invoices.
2. **Thinking-token visibility**: If a provider SDK omits or bundles thinking/reasoning tokens, `thinking_tokens` records `null` (not `0`) and marks `usage_incomplete=true`.
3. **Free-tier effects**: On `free_tier: true` keys (`gemini-3.5-flash`), `billed_cost_usd` is `$0.00000000`, so budget gates must evaluate against `notional_cost_usd`.
4. **Small denominators**: `cost_per_correct_resolution` is noisy on small dev batches and `undefined` when 0 runs are correctly resolved.
5. **Live schema compatibility**: `gemini-3.5-flash` rejected `additionalProperties: false` in `response_schema` during the v1 live run, preventing live token/propose measurement until the schema adapter strips `additionalProperties` for Gemini.

---

## 10. Deviations from `docs/observability_design.md`

1. **No self-hosted Langfuse**: `PostgresTracer` is the default (`OBS_BACKEND=postgres`); Langfuse export is optional and off by default, and exports send hashes/metadata only.
2. **Non-destructive retention**: Because `approvals`, `action_executions`, and `run_events` are delete-protected (Features 4 & 8), 14-day retention for unpinned non-case runs (`case_id IS NULL AND pinned = false`) NULLs stored prompt/response text and deletes `app.trace_spans` while preserving core rows, token counts, and costs (plus a `pinned` flag on `app.runs`).
3. **Explicit usage-quality flags**: Added `usage_incomplete` and `invalid_usage` flags so missing SDK metadata or out-of-range token counts never silently masquerade as `$0.00` calls.
