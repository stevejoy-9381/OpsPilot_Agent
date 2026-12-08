> **Status: Superseded** — Replaced by [OBSERVABILITY_REPORT.md](OBSERVABILITY_REPORT.md) (see its Deviations section).

# OpsPilot Observability, Tracing & Cost Accounting Design Specification (Feature 12)

> **Specification Status**: Approved Architecture Specification (Feature 12 — Section 13 Decisions Recorded)  
> **Target Document**: `docs/observability_design.md`  
> **Relevant Contracts**: [outcome_contract.md](file:///e:/opspilot/docs/outcome_contract.md), [data_model.md](file:///e:/opspilot/docs/data_model.md), [investigator_design.md](file:///e:/opspilot/docs/investigator_design.md), [hypothesis_design.md](file:///e:/opspilot/docs/hypothesis_design.md), [proposal_design.md](file:///e:/opspilot/docs/proposal_design.md), [approval_design.md](file:///e:/opspilot/docs/approval_design.md), [broker_design.md](file:///e:/opspilot/docs/broker_design.md), [verifier_design.md](file:///e:/opspilot/docs/verifier_design.md), [baseline_design.md](file:///e:/opspilot/docs/baseline_design.md), [agent_value_gate.md](file:///e:/opspilot/docs/agent_value_gate.md), [registry.py](file:///e:/opspilot/tools/registry.py), [interface.py](file:///e:/opspilot/agent/llm/interface.py), [gemini.py](file:///e:/opspilot/agent/llm/gemini.py)  
> **Implementation Stance**: Pure Architecture & Contract Specification (**NO Code Execution**). Updated with Section 13 decisions; awaiting final approval before Phase 12.2.

---

## 1. Trace Model & Cross-Process Correlation

OpsPilot's lifecycle spans asynchronous boundaries: an agent worker investigates and pauses at `await_review` (`needs_review`), a human operator submits a decision via the API (`POST /plans/{id}/decisions`), the isolated `opspilot-broker` executes the approved plan, and the independent `opspilot-verifier` validates recovery.

Because human review pauses can last up to `APPROVAL_TTL_SECONDS` (900s) and worker/broker/verifier processes may restart across crash-recovery boundaries, **parent/child span trees must never span process restarts or human-in-the-loop pauses**.

### 1.1 Trace Structure
1. **One Root Trace per Investigation Run (`run` trace)**:
   - Created when the worker dequeues a run (`load_context`).
   - Contains **graph node spans** as direct children: `load_context`, `plan_step`, `call_tool`, `record`, `update_ledger`, `conclude`, `finalize`, `propose`, `await_review`, and `resume`.
   - Contains **leaf child spans** under their owning node:
     - `llm.call` (child of `plan_step` or `propose`).
     - `tool.dispatch` (child of `call_tool`).
2. **Separate Linked Traces (Not Children)**:
   - **Approval Transaction Trace** (`approval.decision`): emitted by `apps/api` during `POST /plans/{id}/decisions`.
   - **Broker Execution Trace** (`broker.execute`): emitted by `opspilot-broker` when claiming, checking `B1`–`B10`, dispatching, and reconciling `action_executions`.
   - **Verifier Trace** (`verifier.verify`): emitted by `opspilot-verifier` for pre-window fetch, probe intervals, and final verdict.
   - Each linked trace is joined to the run trace by `run_id` and `execution_id` (plus an OpenTelemetry `SpanLink` to the originating `run` or `propose`/`resume` span context when available), ensuring process restarts never create orphaned or broken span trees.

### 1.2 Mermaid Trace & Linked-Trace Diagram

```mermaid
flowchart TB
    subgraph RunTrace["Trace 1: Run Trace (trace_id = T_run, joined by run_id)"]
        R["Span: run (root)"]
        R --> LC["Span: node.load_context"]
        R --> PS1["Span: node.plan_step (step=1)"]
        PS1 --> LLM1["Span: llm.call (attempt=1)"]
        R --> CT1["Span: node.call_tool (step=1)"]
        CT1 --> TD1["Span: tool.dispatch (get_metrics)"]
        R --> REC1["Span: node.record"]
        R --> UL1["Span: node.update_ledger"]
        R --> CON["Span: node.conclude (Contrary-Evidence Gate)"]
        R --> FIN["Span: node.finalize"]
        R --> PROP["Span: node.propose (Policy Validator P1-P12)"]
        PROP --> LLM2["Span: llm.call (propose_recovery)"]
        R --> AR["Span: node.await_review (interrupt)"]
        R --> RES["Span: node.resume (Command resume)"]
    end

    subgraph ApprovalTrace["Trace 2: Approval Trace (trace_id = T_appr, linked via run_id)"]
        AP["Span: approval.decision (POST /plans/{id}/decisions)"]
    end

    subgraph BrokerTrace["Trace 3: Broker Trace (trace_id = T_brok, linked via run_id + execution_id)"]
        BR["Span: broker.execute"]
        BR --> BCHK["Span: broker.preflight_b1_b10"]
        BR --> BDISP["Span: broker.dispatch_admin"]
        BR --> BREC["Span: broker.reconcile"]
    end

    subgraph VerifierTrace["Trace 4: Verifier Trace (trace_id = T_ver, linked via run_id + execution_id)"]
        VF["Span: verifier.verify"]
        VF --> VPRE["Span: verifier.pre_metrics"]
        VF --> VINT["Span: verifier.interval (1..N)"]
    end

    AR -. "SpanLink (run_id)" .-> AP
    AP -. "SpanLink (run_id, execution_id)" .-> BR
    BR -. "SpanLink (run_id, execution_id)" .-> VF
    AP -. "NOTIFY / poll (run_id)" .-> RES
```

---

## 2. Span Attribute Schema (Strict Allowlist)

Every span emitted by OpsPilot passes through a deterministic attribute filter (`ALLOWED_SPAN_ATTRIBUTES`). **Anything not on this allowlist is silently dropped** before queuing or export.

### 2.1 Allowed Span Attributes

| Attribute Key | Type | Cardinality | Scope / Notes |
| :--- | :--- | :--- | :--- |
| `opspilot.run_id` | `str` (UUID) | High (per run) | Present on all spans; primary join key. Never used as a Prometheus label. |
| `opspilot.execution_id` | `str` (UUID) | High (per execution) | Present on `approval.decision`, `broker.*`, and `verifier.*` spans. |
| `opspilot.tenant_id` | `str` | Low–Medium | Stored raw in local Postgres; **SHA-256 hashed (`tenant_hash`) or omitted** in external exports. |
| `opspilot.case_id` | `str` | Low (benchmark suite) | Harness-supplied eval metadata only (e.g., `S1`, `SCN-001`). Never readable by agent/tools. |
| `opspilot.node` | `str` | Low (enum, $\le 12$) | Graph node name (`load_context`, `plan_step`, `call_tool`, `record`, `update_ledger`, `conclude`, `finalize`, `propose`, `await_review`, `resume`). |
| `opspilot.step_index` | `int` | Low ($0$–$10$) | Monotonic turn counter within a run. |
| `opspilot.tool` | `str` | Low (enum, $5$) | `get_metrics`, `search_logs`, `get_trace`, `list_deploys`, `get_deploy_diff`. |
| `opspilot.evidence_id` | `str` | High (per observation) | Deterministic citation ID (e.g., `ev_metric_a1b2c3d4`) returned by `tool.dispatch`. |
| `opspilot.error_code` | `str` | Low (typed enum) | Typed error code (e.g., `provider_error`, `schema_validation_failed`, `timeout`, `budget_exhausted`, `stale_target`). |
| `opspilot.model` | `str` | Low | Model identifier string (e.g., `gemini-2.5-flash`). |
| `opspilot.prompt_version` | `str` | Low | Version tag of system/prompt template (e.g., `investigator_v2`, `b2_v1`). |
| `opspilot.prompt_hash` | `str` | Low–Medium | 64-char hex SHA-256 digest of the rendered prompt template/messages. |
| `opspilot.tokens_in` | `int` | Numeric | Prompt/input token count for `llm.call`. |
| `opspilot.tokens_out` | `int` | Numeric | Completion/output token count for `llm.call`. |
| `opspilot.tokens_thinking` | `int` | Numeric | Reasoning/thoughts token count if reported by provider API. |
| `opspilot.tokens_cached` | `int` | Numeric | Cached input token count if reported by provider API. |
| `opspilot.latency_ms` | `float` | Numeric | Measured wall-clock duration in milliseconds. |
| `opspilot.attempt` | `int` | Low ($1$–$4$) | Attempt number for LLM retries, tool retries, or broker dispatches. |
| `opspilot.termination_reason` | `str` | Low (enum) | Terminal reason (`concluded_by_model`, `false_alarm_no_action`, `budget_exhausted`, `gate_not_satisfied`, etc.). |

> [!IMPORTANT]
> **OTel Package Compatibility**: `pyproject.toml` pins `opentelemetry-api==1.30.0`, `opentelemetry-sdk==1.30.0`, `opentelemetry-exporter-otlp==1.30.0`, `opentelemetry-instrumentation-fastapi==0.51b0`, and `opentelemetry-instrumentation-httpx==0.51b0` (verified in `.venv/Lib/site-packages`). All attribute values are restricted to OTel primitive types (`str`, `int`, `float`, `bool`); nested dicts/lists are rejected by the allowlist filter.

---

## 3. LLM Call Record (`LLMCallRecord`)

Currently, `agent/llm/interface.py` defines `TokenUsage(input_tokens, output_tokens, total_tokens)` and `StructuredResult` / `ToolCallResult`, while `agent/llm/gemini.py` extracts `prompt_token_count`, `candidates_token_count`, `total_token_count`, and `response.response_id`.

To support accurate cost accounting, thinking-token tracking, and provider-error attribution, Feature 12 defines a typed `LLMCallRecord` emitted on every `LLMClient` invocation (success or failure):

| Field | Type | Source / Notes |
| :--- | :--- | :--- |
| `call_id` | `UUID` | Unique per-invocation identifier. |
| `run_id` | `UUID` | Owning run ID (or baseline eval run ID for B2). |
| `tenant_id` | `str` | Tenant partition. |
| `node` | `str` | Calling node (`plan_step`, `propose`, or `baseline_b2`). |
| `step_index` | `int` | Graph step index (`0` for B2). |
| `provider` | `str` | Provider adapter name (`"google_genai"`, `"fake"`). |
| `model_name` | `str` | Requested model name (e.g., `"gemini-2.5-flash"`). |
| `model_version` | `str \| None` | Exact resolved model version string if returned by the API (`response.model_version` in `google-genai`), else `None`. |
| `temperature` | `float` | Decoding temperature (`0.0` per determinism contract). |
| `decoding_settings` | `dict[str, Any]` | Compact JSON of `{top_p, seed, max_output_tokens, timeout_s}`. |
| `prompt_version` | `str` | Prompt template version tag (e.g., `"investigator_v2"`). |
| `prompt_hash` | `str` | SHA-256 hex digest of the serialized input messages. |
| `input_tokens` | `int` | `usage_metadata.prompt_token_count` (0 if provider failed before usage). |
| `output_tokens` | `int` | `usage_metadata.candidates_token_count`. |
| `thinking_tokens` | `int` | `usage_metadata.thoughts_token_count` (verified field on `google.genai.types.GenerateContentResponseUsageMetadata`; `0` if absent/unreported). |
| `cached_tokens` | `int` | `usage_metadata.cached_content_token_count` (`0` if absent/unreported). |
| `total_tokens` | `int` | `usage_metadata.total_token_count`. |
| `latency_ms` | `float` | Total wall-clock duration including backoff retries. |
| `retries` | `int` | Number of transient retries executed (`0` to `max_retries`). |
| `finish_reason` | `str \| None` | Provider finish reason (`"STOP"`, `"MAX_TOKENS"`, `"SAFETY"`, etc.). |
| `error_type` | `str \| None` | Typed error: `provider_error`, `schema_validation_failed`, `timeout`, `budget_exceeded`, `safety_blocked`, or `None`. |
| `provider_request_id` | `str \| None` | `response.response_id` if available from the SDK. |
| `notional_list_cost_usd` | `Decimal(12, 8) \| None` | Computed list cost from `config/model_pricing.yaml`, or `None` if model price is unverified (`null`). |
| `billed_cost_usd` | `Decimal(12, 8) \| None` | `$0.00` if `free_tier=true` (when price is verified), `notional_list_cost_usd` if paid, or `None` if model price is unverified (`null`). |
| `created_at` | `TIMESTAMPTZ` | UTC timestamp of call completion. |

---

## 4. Cost Model & Price Table

### 4.1 Price Table File (`config/model_pricing.yaml`)
All cost calculations read from a single committed configuration file (`config/model_pricing.yaml`) validated at startup by Pydantic. Every model entry **must** include `checked_on` and `source_url`:

```yaml
currency: USD
models:
  gemini-2.5-flash:
    input_per_1m_usd: 0.30
    output_per_1m_usd: 2.50
    thinking_per_1m_usd: 2.50       # Billed at output rate when thoughts_token_count is reported
    cached_input_per_1m_usd: 0.03
    free_tier: false
    tier: paid
    checked_on: "2026-12-01"
    source_url: "https://ai.google.dev/gemini-api/docs/pricing"
  gemini-2.5-pro:
    input_per_1m_usd: 1.25          # <= 200k prompt tokens
    output_per_1m_usd: 10.00
    thinking_per_1m_usd: 10.00
    cached_input_per_1m_usd: 0.125
    free_tier: false
    tier: paid
    checked_on: "2026-12-01"
    source_url: "https://ai.google.dev/gemini-api/docs/pricing"
  fake:
    input_per_1m_usd: 0.00
    output_per_1m_usd: 0.00
    thinking_per_1m_usd: 0.00
    cached_input_per_1m_usd: 0.00
    free_tier: true
    tier: mock
    checked_on: "2026-12-01"
    source_url: "local://fake-llm"
```

> [!NOTE]
> **Model Deprecation / Routing Note**: Per current Gemini API documentation (effective December 1, 2026), requests targeting deprecated `gemini-2.5-pro` / `gemini-2.5-flash` may be routed to successor models (`gemini-3.8-flash` / `gemini-3.5-flash-lite`) and billed at successor rates. Recording `model_version` from the API response alongside `model_name` ensures the price table can key on the resolved model when available.

### 4.2 Cost Formulae (`notional_list_cost` vs `billed_cost`)

Let:
- $T_{\text{uncached\_in}} = \max(0,\, \text{input\_tokens} - \text{cached\_tokens})$
- $T_{\text{cached\_in}} = \text{cached\_tokens}$
- $T_{\text{out}} = \text{output\_tokens}$
- $T_{\text{think}} = \text{thinking\_tokens}$

Then:
$$\text{notional\_list\_cost\_usd} = \begin{cases} \text{null} & \text{if any required model price is } \text{null} \text{ (unverified)} \\ \dfrac{T_{\text{uncached\_in}} \cdot P_{\text{in}} + T_{\text{cached\_in}} \cdot P_{\text{cached}} + T_{\text{out}} \cdot P_{\text{out}} + T_{\text{think}} \cdot P_{\text{think}}}{1{,}000{,}000} & \text{otherwise} \end{cases}$$

$$\text{billed\_cost\_usd} = \begin{cases} \text{null} & \text{if } \text{notional\_list\_cost\_usd} \text{ is } \text{null} \\ 0.00 & \text{if } \text{tier} = \text{free\_tier} \text{ (or } \text{free\_tier\_override} = \text{true)} \\ \text{notional\_list\_cost\_usd} & \text{otherwise} \end{cases}$$

#### Value Gate & Unverified Price Policy (Approved)
- **Value Gate Evaluation**: The committed Agent Value Gate (`<= $0.15` per incident in `docs/agent_value_gate.md`, threshold unchanged) is evaluated against **`notional_list_cost_usd`**, while **`billed_cost_usd`** (`$0.00` on free tier) is reported alongside it.
- **Unverified Model Price Rule**: If a model's price cannot be verified from the provider's official pricing page, its price fields in `config/model_pricing.yaml` remain **`null`**, `notional_list_cost_usd` and `billed_cost_usd` remain **`null`** (never guessed or coerced to `0.00`), and the cost gate reports **`"not evaluable"`**.

### 4.3 What "Actual" Cost Means & Provider Reconciliation
- **Usage vs. Billing**: The Gemini API returns **token usage counts** (`usage_metadata`), **not** invoice line items or account-level discounts. Therefore, `billed_cost_usd` and `notional_list_cost_usd` are deterministic **usage-derived estimates**, never authoritative billing statements.
- **Reconciliation Procedure**: At the end of a benchmark suite (e.g., 60-case $\times$ 3-trial eval), operators reconcile OpsPilot's `SUM(billed_cost_usd)` and `SUM(input_tokens + output_tokens + thinking_tokens)` over the exact `[suite_start, suite_end]` UTC window against the Google AI Studio / Google Cloud Billing dashboard export, matching by `model_name` and `provider_request_id` / date window. Any discrepancy $> 2\%$ triggers a `config/model_pricing.yaml` audit.

---

## 5. Exact Cost, Latency & Efficiency Metric Definitions

All evaluation and UI cost reports use the following exact definitions (computed over a defined evaluation run set $R$):

| Metric | Exact Formula / Definition | Edge-Case Handling |
| :--- | :--- | :--- |
| **`cost_per_run`** | $\sum_{c \in \text{calls}(r)} \text{cost}(c)$ for run $r$ (reported for both `notional_list_cost_usd` and `billed_cost_usd`). | `$0.00` for runs with 0 LLM calls (e.g., B0, B1, or immediate crash before `plan_step`). |
| **`cost_per_scenario`** | $\frac{1}{|R_s|} \sum_{r \in R_s} \text{cost\_per\_run}(r)$ across all trials of scenario $s$. | Undefined (`null`) if $|R_s| = 0$. |
| **`cost_per_trial`** | $\sum_{r \in R_t} \text{cost\_per\_run}(r)$ for trial index $t$ across all scenarios in the suite. | `$0.00` if no calls executed. |
| **`cost_per_correctly_resolved_incident`** | $\dfrac{\sum_{r \in R} \text{cost\_per\_run}(r)}{\left|\{r \in R \mid \text{recovery}(r) = \texttt{recovered\_verified} \land \text{diagnosis}(r) = \texttt{correct}\}\right|}$ | **Strictly `undefined` (`null` / `N/A`) when the denominator is `0`.** Never coerced to `0` or `∞`. |
| **`cost_per_diagnosis_attempt`** | $\dfrac{\sum_{r \in R} \text{cost\_per\_run}(r)}{\left|\{r \in R \mid \text{run entered } \texttt{finalize} \text{ or emitted } \texttt{Diagnosis}\}\right|}$ | `undefined` (`null`) if denominator is `0`. |
| **`tokens_per_tool_call`** | $\dfrac{\sum_{r \in R} \sum_{c \in \text{calls}(r)} (\text{input\_tokens}(c) + \text{output\_tokens}(c) + \text{thinking\_tokens}(c))}{\sum_{r \in R} \text{count}(\text{tool.dispatch in } r)}$ | `undefined` (`null`) if total tool dispatches $= 0$ (e.g., B2). |
| **`latency_e2e_median_ms` / `p95_ms`** | 50th and 95th percentile of `(finished_at - created_at)` across runs in $R$ (excluding human `await_review` wait time when reporting agent+broker+verifier active latency, reported separately as `active_latency_ms`). | `null` if $R$ is empty. |
| **`latency_per_node_median_ms` / `p95_ms`** | 50th and 95th percentile of `span.latency_ms` grouped by `opspilot.node`. | `null` for nodes with 0 spans. |
| **`provider_error_cost_usd`** | $\sum_{c \in \text{failed\_calls}(R)} \text{cost}(c) + \sum_{r \in R_{\text{prov\_err}}} \text{cost\_per\_run}(r)$ where `failed_calls` are `llm.call` records with `error_type IN ('provider_error', 'timeout', 'schema_validation_failed')` and $R_{\text{prov\_err}}$ are runs terminating with `termination_reason = 'provider_error_exhausted'` (counted without double-counting calls in $R_{\text{prov\_err}}$). | `$0.00` when zero provider/schema errors occur. |
| **`baseline_cost_usd` (B0 / B1 / B2)** | Computed on the **exact same basis** using `cost_per_run` and `cost_per_correctly_resolved_incident` over the same scenario set $R$: B0 $= \$0.00$, B1 $= \$0.00$, B2 $=$ single `LLMCallRecord` cost via `config/model_pricing.yaml`. | Same `undefined` rule if denominator is `0`. |

---

## 6. What Is Traced vs. What Is NOT (Data Governance & Untrusted Text Policy)

OpsPilot enforces a strict boundary between **local operational auditability** and **external trace exports**:
- **Untrusted Text Policy**: Telemetry payloads, model free-text rationales, and human review comments may contain prompt injections, PII, or secrets. Locally, they are **redacted** (via `tools/common/sanitizer.py`) and **length-capped**; in external exports (OTLP / Langfuse), untrusted text is **replaced by its `SHA-256` hash only** (`sha256:<hex>`), never exported in plaintext.
- **Zero Secrets / Admin Tokens**: `GEMINI_API_KEY`, `DATABASE_URL`, `LAB_DATABASE_URL`, `LAB_ADMIN_TOKEN`, `X-Lab-Admin-Token`, `opspilot_session`, `Authorization` headers, and Langfuse keys are **never** recorded in spans, `LLMCallRecord`, or `run_events`.
- **No Ground-Truth Answer Keys**: Ground-truth fault labels (`C_true`), `vault.db` rows, expected recovery actions, and decoy flags are **never** placed in agent-visible context or agent-facing spans.

### 6.1 Untrusted Text Field Inventory & Treatment

| Field / Source | Origin | Local Storage (`app.*` Postgres) | External Export (OTLP / Langfuse) |
| :--- | :--- | :--- | :--- |
| `AlertEvent` (`service`, `metric`, `rule_id`) | Alerting system | Stored in `app.incidents.alert_payload` | Allowed (strict enum/numeric fields only) |
| `observations.payload` / `summary` | Lab telemetry (`logs`, `traces`, `diffs`) | Redacted + capped ($\le 64\text{ KB}$ / $500$ chars) in `app.observations` | **Not exported** (`evidence_id` + `content_hash` only) |
| `CallToolStep.reason` / `ConcludeStep.reason` | LLM output | Redacted + capped ($\le 300$ chars) in `app.run_events` | **Hash only** (`sha256` + char length) |
| `hypotheses.statement` | LLM output | Redacted + capped ($\le 200$ chars) in `app.hypotheses` | **Hash only** |
| `ProposalInput.note` / `action_plans.notes` | LLM output | Control-char stripped + capped ($\le 300$ chars) in `app.action_plans` | **Hash only** |
| `Diagnosis.what_would_change` | LLM output | Redacted + capped in `app.diagnoses` | **Hash only** |
| `approvals.reason` | Human reviewer | Stored in `app.approvals` | **Never exported** (omitted / hash only) |
| `action_executions.broker_response` | Lab target HTTP | Redacted (`X-Lab-Admin-Token` stripped) in `app.action_executions` | **Not exported** (HTTP status + `action_key` only) |
| LLM `messages` / `raw_text` | `LLMClient` | **`STORE_REDACTED_PROMPTS_LOCALLY=true` (Default)**: Redacted via `tools/common/sanitizer.py` and size-capped ($\le 4\text{ KB}$) **before queueing**; stored in `app.llm_calls` until 14-day purge. | **Hash only** (`prompt_hash` + token counts) |

---

## 7. Leak-Prevention Rules (`case_id` / `scenario_id`)

To guarantee benchmark integrity and prevent the investigator agent from shortcutting diagnosis via scenario identifiers:

1. **Storage Boundary**: `case_id` / `scenario_id` live **only** in:
   - Harness-supplied metadata on `app.runs.case_id` (`VARCHAR(64) NULL`), and
   - Observability trace attributes (`opspilot.case_id`) emitted by the harness/root span.
2. **Hard Read Prohibition**:
   - `agent/graph/context.py` (context builder), `agent/graph/nodes/*`, `agent/llm/*`, and `tools/*` **must never** read `runs.case_id` or read back from the `Tracer` / `app.trace_spans` / `opspilot.case_id`.
   - `ToolContext` (`run_id`, `tenant_id`, `window_start`, `window_end`, `allowed_services`) strictly excludes `case_id`.
3. **Automated Enforcement Test (`tests/test_observability_leak_prevention.py`)**:
   - **Static Check**: AST/grep assertion verifying that `agent/` and `tools/` never reference `.case_id`, `scenario_id`, `trace_spans`, or `opspilot.case_id`.
   - **Runtime Canary Test**: Seeds a run with `runs.case_id = "CANARY_CASE_9f8e7d"` and `opspilot.case_id = "CANARY_CASE_9f8e7d"`, executes the investigator graph with a recording `FakeLLMClient`, and asserts that `"CANARY_CASE_9f8e7d"` **never** appears in any `Message.content` passed to `LLMClient`, any `ToolRegistry.dispatch` arguments, or any `app.observations` row, while still appearing on the root `app.trace_spans` attribute row.

---

## 8. Failure Isolation & Resilience

Observability must **never** degrade investigation reliability, latency, or correctness:

1. **Off-Hot-Path Bounded Queue**:
   - `PostgresTracer` and `LangfuseTracer` enqueue completed span/call records into a non-blocking, bounded in-memory queue (`queue.Queue(maxsize=2048)` / `asyncio.Queue(maxsize=2048)`).
   - A dedicated background flush worker drains batches (e.g., `batch_size=64`, `flush_interval_s=2.0`) asynchronously.
2. **Drop-on-Overflow with Counter**:
   - If the queue is full, new telemetry events are **dropped immediately** (never blocking the caller) and a monotonic counter `opspilot_trace_dropped_total{component=...}` is incremented.
3. **Never Raises into Callers**:
   - Every `Tracer` method (`start_span`, `end_span`, `record_llm_call`, `flush`, `shutdown`) catches all exceptions internally, increments `opspilot_trace_errors_total`, and logs a rate-limited warning. An observability DB outage or Langfuse network error cannot fail a run, block a broker execution, or abort verification.
4. **Global Kill Switch**:
   - Setting `OBSERVABILITY_ENABLED=false` (or `OTEL_SDK_DISABLED=true`) binds `NoopTracer` at process startup, performing zero allocations, zero queuing, and zero background threads.

---

## 9. Storage, Indexing & Retention

### 9.1 PostgreSQL Schema (`app.runs` extensions, `app.trace_spans`, and `app.llm_calls`)
Both new tables reside in the `app` schema with `tenant_id` Row-Level Security (RLS) matching `docs/data_model.md`:

- **`app.runs` (Feature 12 column additions)**:
  - `pinned BOOLEAN NOT NULL DEFAULT false` *(prevents 14-day purge of important dev/demo runs)*
  - `purged_at TIMESTAMPTZ NULL` *(set when 14-day purge clears prompt/response previews and `trace_spans`)*
- **`app.trace_spans`**:
  - `id UUID PRIMARY KEY`
  - `trace_id CHAR(32) NOT NULL`, `span_id CHAR(16) NOT NULL`, `parent_span_id CHAR(16) NULL`
  - `linked_trace_id CHAR(32) NULL` *(for `approval`, `broker`, `verifier` trace correlation)*
  - `run_id UUID NOT NULL REFERENCES app.runs(id) ON DELETE RESTRICT`
  - `execution_id UUID NULL`
  - `tenant_id VARCHAR(64) NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT`
  - `name VARCHAR(64) NOT NULL`, `node VARCHAR(32) NULL`, `step_index INTEGER NULL`
  - `status VARCHAR(16) NOT NULL`, `error_code VARCHAR(64) NULL`
  - `started_at TIMESTAMPTZ NOT NULL`, `ended_at TIMESTAMPTZ NOT NULL`, `latency_ms DOUBLE PRECISION NOT NULL`
  - `attributes JSONB NOT NULL DEFAULT '{}'::jsonb` *(strict allowlist enforced before insert)*
- **`app.llm_calls`**:
  - `id UUID PRIMARY KEY`
  - `run_id UUID NOT NULL REFERENCES app.runs(id) ON DELETE RESTRICT`
  - `tenant_id VARCHAR(64) NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT`
  - `span_id CHAR(16) NULL`, `node VARCHAR(32) NOT NULL`, `step_index INTEGER NOT NULL`
  - `provider VARCHAR(32) NOT NULL`, `model_name VARCHAR(64) NOT NULL`, `model_version VARCHAR(64) NULL`
  - `temperature DOUBLE PRECISION NOT NULL`, `decoding_settings JSONB NOT NULL`
  - `prompt_version VARCHAR(64) NOT NULL`, `prompt_hash CHAR(64) NOT NULL`
  - `input_tokens INTEGER NOT NULL`, `output_tokens INTEGER NOT NULL`, `thinking_tokens INTEGER NOT NULL DEFAULT 0`, `cached_tokens INTEGER NOT NULL DEFAULT 0`, `total_tokens INTEGER NOT NULL`
  - `latency_ms DOUBLE PRECISION NOT NULL`, `retries INTEGER NOT NULL DEFAULT 0`
  - `finish_reason VARCHAR(32) NULL`, `error_type VARCHAR(32) NULL`, `provider_request_id VARCHAR(128) NULL`
  - `notional_list_cost_usd NUMERIC(12, 8) NULL`, `billed_cost_usd NUMERIC(12, 8) NULL` *(NULL when model price is unverified)*
  - `redacted_prompt_preview TEXT NULL`, `redacted_response_preview TEXT NULL` *(populated when `STORE_REDACTED_PROMPTS_LOCALLY=true` [default], redacted & size-capped $\le 4\text{ KB}$ before queueing)*
  - `purged_at TIMESTAMPTZ NULL` *(set when 14-day purge nulls prompt/response previews)*
  - `created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`

### 9.2 Indexes
```sql
CREATE INDEX idx_trace_spans_run_started ON app.trace_spans (run_id, started_at ASC);
CREATE INDEX idx_trace_spans_execution ON app.trace_spans (execution_id) WHERE execution_id IS NOT NULL;
CREATE INDEX idx_llm_calls_run_step ON app.llm_calls (run_id, step_index ASC);
CREATE INDEX idx_llm_calls_tenant_created ON app.llm_calls (tenant_id, created_at DESC);
```

### 9.3 Size Estimates: 60-Case × 3-Trial Evaluation (180 Runs)
Assuming an average run executes 6 `plan_step` turns, 5 tool calls, 1 `propose` call, and linked approval/broker/verifier spans (~22 spans and ~7 `llm_calls` per run):
- **`app.trace_spans`**: $180 \times 22 = 3{,}960$ rows $\times \sim 600\text{ B/row (incl. indexes)} \approx \mathbf{2.4\text{ MB}}$.
- **`app.llm_calls` (hash-only prompts)**: $180 \times 7 = 1{,}260$ rows $\times \sim 550\text{ B/row} \approx \mathbf{0.7\text{ MB}}$.
- **`app.llm_calls` (if storing redacted+capped 4 KB prompt previews locally)**: $1{,}260 \times 4.5\text{ KB} \approx \mathbf{5.7\text{ MB}}$.
- **Total per 180-run eval**: **~3.1 MB** (hash-only) to **~8.1 MB** (with local redacted previews)—negligible for PostgreSQL.

### 9.4 Retention & Non-Destructive Purge Policy (Approved)
Because `app.approvals`, `app.action_executions`, and `app.run_events` are delete-protected (Features 4 and 8) and `db_invariants` must remain clean, **whole runs are never purged**:

1. **Benchmark & Pinned Runs (Never Purged)**:
   - Runs with `case_id IS NOT NULL` (benchmark evals) or `pinned = true` (default `false` on `app.runs`) are **never** touched by the purge job.
2. **Dev / Lab Runs (`case_id IS NULL AND pinned = false`) After 14 Days**:
   - **What is cleared**:
     - `UPDATE app.llm_calls SET redacted_prompt_preview = NULL, redacted_response_preview = NULL, purged_at = clock_timestamp()` for eligible runs older than 14 days.
     - `DELETE FROM app.trace_spans` for eligible runs older than 14 days.
   - **What is preserved**:
     - All core domain rows (`app.runs`, `observations`, `hypotheses`, `diagnoses`, `action_plans`, `approvals`, `action_executions`, `run_events`, `verification_results`) remain 100% intact.
     - `app.llm_calls` metadata, token counts, `prompt_hash`, and `notional_list_cost_usd` / `billed_cost_usd` remain intact.
   - **Purge Marker & `verify_run_evidence`**:
     - `app.runs.purged_at` and `app.llm_calls.purged_at` are stamped with `clock_timestamp()`.
     - `verify_run_evidence` is updated to recognize `purged_at IS NOT NULL` so intentionally purged prompt previews or `trace_spans` do not trigger false integrity failures.
3. **Authority & Auditability**:
   - The purge function is **owned by the `migrator` role** (preserving least-privilege `DELETE` restrictions on `opspilot_api` and `opspilot_worker`) and emits a structured log summary (`purged_run_count`, `nulled_llm_calls`, `deleted_spans`).

---

## 10. Exporter Design & Langfuse Integration

### 10.1 `Tracer` Interface & Implementations
All services (`api`, `worker`, `broker`, `verifier`, `evals`) depend on a narrow `Tracer` protocol:
- **`NoopTracer`**: Zero-overhead no-op implementation (used when `OBSERVABILITY_ENABLED=false` or in unit tests).
- **`PostgresTracer` (Default)**: Writes allowlisted spans and `LLMCallRecord` rows to `app.trace_spans` and `app.llm_calls` via the bounded background queue. Zero external network egress.
- **`LangfuseTracer` (Optional, Off by Default)**: Disabled unless explicitly enabled (`TRACER_BACKEND=langfuse`); targets **Langfuse Cloud (free tier)** via OTLP/HTTP exporting **hashes and allowlisted metadata only**. **Self-hosted Langfuse is explicitly out of scope.**

### 10.2 Current Langfuse Documentation Findings (Cited)
Based on current Langfuse documentation:
1. **OTLP Ingestion Support**: Native OTLP ingestion (`/api/public/otel`) was introduced in **Langfuse v3.22.0**. It supports **OTLP over HTTP** (`http/protobuf` and `http/json`) and **does not support OTLP over gRPC**. Authentication uses HTTP Basic Auth (`base64("pk-lf-...:sk-lf-...")`) with header `x-langfuse-ingestion-version=4` ([Langfuse OpenTelemetry Docs](https://langfuse.com/docs/opentelemetry/get-started)).
2. **Python SDK & Cost/Usage Fields**: The Langfuse Python SDK (v4+/v5, built on OpenTelemetry; `langfuse==5.0.1` is present in the environment) tracks tokens via `usage_details` (`input`, `output`, `cached_tokens`, etc.) and explicit monetary costs via `cost_details` (`input`, `output`), where ingested `cost_details` take priority over Langfuse's inferred model pricing ([Langfuse Model Usage & Cost Docs](https://langfuse.com/docs/model-usage-and-cost)).
3. **Self-Host Infrastructure Requirements**: Self-hosting Langfuse v3/v4 via Docker Compose requires **PostgreSQL ($\ge 12$, 15/16 recommended), ClickHouse, Redis/Valkey, MinIO/S3, Langfuse Web, and Langfuse Worker**. While minimal local sandboxing can start around 4 GB RAM, Langfuse recommends **4 CPU cores, 16 GiB RAM, and 100 GiB+ disk** for stable operation ([Langfuse Self-Host Docs](https://langfuse.com/self-hosting)).

### 10.3 Sampling, Batching, Egress & Secrets
- **Sampling**: `100%` (`TRACE_SAMPLE_RATE=1.0`) for eval suites and local lab runs; configurable head-based sampling on `run_id` hash if volume grows.
- **Batching**: `BatchSpanProcessor` / background queue with `max_queue_size=2048`, `max_export_batch_size=64`, `schedule_delay_millis=2000`.
- **What Leaves the Machine**:
  - When `TRACER_BACKEND=postgres` or `noop`: **0 bytes** leave the machine.
  - When `TRACER_BACKEND=langfuse` (Cloud): **only** allowlisted span metadata (`run_id`, hashed `tenant_id`, `node`, `tool`, `model`, `prompt_hash`, token counts, `cost_details`, `latency_ms`, `error_code`). Zero raw logs, zero untrusted text, zero secrets.
- **Secrets Handling**: `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, and `LANGFUSE_BASE_URL` are loaded as `SecretStr` settings, injected only into the `api`/`worker` exporter config (never into `broker` or `verifier` if using `postgres`-only there), and never serialized into spans or logs.

### 10.4 Langfuse Deployment Decision Table

| Option | Infra & Memory Footprint | Cost | Pros | Cons |
| :--- | :--- | :--- | :--- | :--- |
| **1. None (`PostgresTracer` only, Default)** | **0 MB extra** (uses existing `postgres` container) | **\$0** | Zero external deps; 100% offline/air-gapped; exact SQL cost metrics; works in CI & Codespaces. | No external trace waterfall UI (uses small OpsPilot UI panel + SQL). |
| **2. Langfuse Cloud (Free Tier, Optional / Off by Default)** | **0 MB local** | **\$0** (free tier up to ingestion cap) | Rich waterfall UI & token/cost explorer with zero local RAM overhead; exports hashes and metadata only. | Requires outbound HTTPS + API keys when enabled. |
| **3. Self-Hosted Langfuse *(Rejected)*** | **~6–16 GiB RAM** (ClickHouse + MinIO + Redis + Postgres + Web + Worker) | **\$0** (compute-bound) | Full UI locally with zero data egress. | **Rejected**: Prohibitive in standard 8 GB Codespaces (ClickHouse + Node containers risk OOM alongside lab + Postgres). |

---

## 11. Baseline Integration (B0, B1, B2)

To ensure apples-to-apples comparisons against the **Agent Value Gate** (`docs/agent_value_gate.md`), baselines emit records into the exact same observability tables:
- **B0 (`alert_only`) & B1 (`runbook_heuristic`)**: Emit a single root `app.trace_spans` row (`node="baseline_b0"` / `"baseline_b1"`) with `latency_ms` and `0` `app.llm_calls` rows (`cost_per_run = $0.00`).
- **B2 (`no_tools_llm`)**: Invokes the identical `LLMClient` (`model_name`, `temperature=0.0`, `seed=42`) and emits one `app.trace_spans` row (`node="baseline_b2"`) + one `llm.call` child span + one `app.llm_calls` row priced via `config/model_pricing.yaml`.
- Consequently, `cost_per_run`, `cost_per_correctly_resolved_incident`, `provider_error_cost_usd`, and `latency_e2e_p95_ms` are computed by the **exact same aggregation query** across B0, B1, B2, and OpsPilot.

---

## 12. Explicit Non-Goals (What Feature 12 Does NOT Do)

1. **No Standalone Dashboards**: No Grafana/Langfuse custom dashboard suite beyond a compact per-run trace & cost summary panel in the OpsPilot Review UI.
2. **No Alerting on Traces**: Operational alerting remains strictly Prometheus-based (`baseline/alerts/rules.yaml`); traces never trigger pages or incidents.
3. **No Production Monitoring of OpsPilot**: No SaaS APM, host CPU/memory profiling, or user-behavior analytics.

---

## 13. Recorded Decisions (Approved)

All Section 13 architectural decisions are locked as follows:

1. **Langfuse Choice**: **`PostgresTracer` only by default** (`TRACER_BACKEND=postgres`). `LangfuseTracer` is **optional and off by default**, targeting **Langfuse Cloud (free tier)** later with **hashes and allowlisted metadata only** exported. **No self-hosted Langfuse.**
2. **Local Prompt Storage**: **`STORE_REDACTED_PROMPTS_LOCALLY=true`** with a size cap ($\le 4\text{ KB}$ per record), **redacted before queueing** via `tools/common/sanitizer.py`. External exports remain **hash-only** (`prompt_hash`).
3. **Free-Tier vs. Paid Accounting**: Evaluate the committed Agent Value Gate (`<= $0.15` per incident, threshold unchanged) against **`notional_list_cost_usd`** and report **`billed_cost_usd` (`$0.00` on free tier)** alongside it. Any model price that cannot be verified from the provider's official pricing page stays **`null`** and the cost gate reports **`"not evaluable"`**.
4. **Retention & Non-Destructive Purge**: Do **not** purge whole runs (`approvals`, `action_executions`, and `run_events` are delete-protected and `db_invariants` must stay clean). Add `pinned BOOLEAN NOT NULL DEFAULT false` on `app.runs`. For runs with `case_id IS NULL AND pinned = false` older than 14 days, **only** `NULL` stored prompt/response text and delete `app.trace_spans`; keep metadata, token counts, costs, and all core rows; stamp `purged_at` and teach `verify_run_evidence` about purged rows. Benchmark runs (`case_id IS NOT NULL`) are never purged. The purge function is owned by the **`migrator` role** and logged.

---

## 14. Addendum: What Is Stored Where & For How Long (Phase 12.4)

| Artifact / Field | Local Storage (`app.*` Postgres) | In-Memory Queue (`PostgresTracer`) | External Export (`export_view()`) | Retention Duration |
| :--- | :--- | :--- | :--- | :--- |
| **Harness Metadata** (`case_id`, `eval_batch_id`, `trial_index`) | `app.runs` (harness-only; never readable by `agent/` or `tools/`) | `trace_spans.attributes` (allowlisted eval metadata only) | Allowed on root eval span | **Permanent** for `case_id IS NOT NULL` / `pinned = true`; `runs` row preserved forever. |
| **LLM Call Metadata, Tokens & Costs** | `app.llm_calls` (`model`, `prompt_hash`, `content_hash`, token counts, costs) | Redacted & allowlisted before `put_nowait()` | **Metadata & hashes only** (`_EXPORT_LLM_ALLOWLIST`); `tenant_id` $\to$ `tenant_hash` | **Permanent** (retained even after 14-day prompt purge). |
| **LLM Prompts & Responses** (`prompt_redacted`, `response_redacted`) | `app.llm_calls` (when `store_prompts="redacted"` [default]; capped $\le 4\text{ KB}$, redacted via `redact()`) | **Redacted & capped before queueing** (or `None` if `none`/`hash_only`) | **Never exported** (`NEVER_EXPORTED_FIELDS`) | **14 days** for `case_id IS NULL AND pinned = false` (`NULL`ed by `fn_purge_observability_retention`); **permanent** for benchmark/pinned runs. |
| **Trace Spans** (`app.trace_spans`) | `app.trace_spans` (strict 20-key allowlist, redacted strings $\le 256$ chars) | **Redacted & allowlisted before queueing** | Via `export_view()` only (`tenant_id` $\to$ `tenant_hash`) | **14 days** for `case_id IS NULL AND pinned = false` (deleted by `fn_purge_observability_retention`); **permanent** for benchmark/pinned runs. |
| **Run Cost Summaries** (`app.run_costs`) | `app.run_costs` (aggregated tokens, `billed_cost_usd`, `notional_cost_usd`, p50/p95 latencies) | N/A (computed in Phase 12.5) | Metadata & numeric totals only | **Permanent** (retained across 14-day purge). |
| **Reviewer Reason & Broker Response** (`approvals.reason`, `broker_response`) | `app.approvals` / `app.action_executions` (delete-protected) | **Never queued** | **Never exported** (`NEVER_EXPORTED_FIELDS`) | **Permanent** (delete-protected by DB triggers). |
