> **Status: Superseded** — Replaced by [VERIFIER_REPORT.md](VERIFIER_REPORT.md) (see its Deviations section).

# OpsPilot Independent Recovery Verifier Design Specification (Feature 10)

> **Specification Status**: Proposed Architecture Specification (Awaiting User Approval)  
> **Target Document**: `docs/verifier_design.md`  
> **Relevant Contracts**: [outcome_contract.md](file:///e:/opspilot/docs/outcome_contract.md), [data_model.md](file:///e:/opspilot/docs/data_model.md), [broker_design.md](file:///e:/opspilot/docs/broker_design.md), [BROKER_REPORT.md](file:///e:/opspilot/docs/BROKER_REPORT.md), [baseline_design.md](file:///e:/opspilot/docs/baseline_design.md), [rules.yaml](file:///e:/opspilot/baseline/alerts/rules.yaml), [lab_design.md](file:///e:/opspilot/docs/lab_design.md), [LAB_REPORT.md](file:///e:/opspilot/docs/LAB_REPORT.md), [recovery.py](file:///e:/opspilot/evals/graders/recovery.py), [hypothesis_design.md](file:///e:/opspilot/docs/hypothesis_design.md)

---

## 1. Purpose & Definition of "Recovered"

The **Independent Recovery Verifier** (`opspilot-verifier`) is a standalone, deterministic, non-LLM service that evaluates whether an action executed by the Execution Broker (`rollback_service` or `restart_service`) actually restored service health.

A run in `status = 'verifying'` transitions to `completed` (`verdict = 'recovered'`) **if and only if all five conditions (a)–(e) hold** over a rolling post-action evaluation window:

### 1.1 Measurable Recovery Conditions

| Condition | Exact Deterministic Check | Source |
| :--- | :--- | :--- |
| **(a) Target State Check** | Read fresh and independently (never trusting `action_executions.target_state_after` alone):<br>• **`rollback_service`**: `GET http://<service>:8000/healthz` returns `version == plan.rollback_to_version`, **and** `lab.deploys` contains a `SUCCESS` row for `service` with `new_version == plan.rollback_to_version` and `created_at >= execution.dispatched_at`, **and** no *other* deploy for `service` occurred after `execution.dispatched_at`.<br>• **`restart_service`**: `lab.applied_actions` contains a row with `action_key == execution.action_key` and `action == 'restart_service'`, **and** `GET http://<service>:8000/healthz` returns `200 OK` with `version == plan.expected_version` and `restart_count >= 1` (or `last_restarted_at >= execution.dispatched_at`; see Open Question 4). | Lab service `/healthz` + `lab-postgres` (`lab_verifier` read-only role) |
| **(b) Health Limits & Relative Improvement** | Evaluated for **both** the target service (`plan.service`) **and** the user-facing path (`gateway`) on each post-action interval:<br>1. **Absolute ceiling**: `error_rate_post <= L_err(s)` **and** `p95_latency_post_ms <= L_p95(s)`.<br>2. **Relative improvement**: For each metric that was breached in the pre-action window (`pre > L`), post-action must improve by at least a minimum relative margin:<br>   • Error rate: `(pre_err - post_err) / pre_err >= 0.50` (at least 50% relative reduction, when `pre_err > L_err`).<br>   • p95 latency: `(pre_p95 - post_p95) / pre_p95 >= 0.25` (at least 25% relative reduction, when `pre_p95 > L_p95`).<br>   *(If a dimension was not breached pre-action—e.g. `error_rate` in `S2`—it must simply remain `<= L` without regressing.)* | Prometheus (`http://prometheus:9090`) |
| **(c) Comparable Load** | In every evaluated post-action interval, non-probe workload traffic (`traffic_class="workload"`) must satisfy:<br>1. **Rate tolerance**: `0.50 * rps_pre <= rps_post <= 2.00 * rps_pre` (using `gateway` workload RPS).<br>2. **Minimum sample count**: `request_count_post >= MIN_REQUESTS_PER_INTERVAL` (`50` workload requests per 15s interval, i.e., $\ge 3.33$ RPS). | Prometheus (`http_requests_total`) |
| **(d) Sustained Stability** | Conditions (a), (b), (c), and (e) must hold for **`N = 2` consecutive healthy intervals** (`2 * 15s = 30s`) **after** the settle period (`10s`). A single unhealthy interval resets the consecutive streak (`relapse_detected` if a healthy interval was already observed). | `app.verification_samples` |
| **(e) Independent Probe Agrees** | In every evaluated post-action interval, the independent synthetic checkout probe (`POST http://gateway:8000/checkout` + `GET /healthz`) must achieve `100%` HTTP `200` success (`5/5` requests) with probe `p95_latency <= L_p95(gateway)`, **and** must agree with Prometheus metrics (if probe fails while metrics look green, or vice versa, emit `probe_metrics_disagree`). | `opspilot-verifier` probe runner |

---

## 2. Derivation of Health Limits & Verifier Versioning

Health limits **must never** be read from `lab_vault` (`vault.db`), scenario JSON files (`fixtures/scenarios/`), or the Controller Oracle (`lab.controller.oracle`). They are derived deterministically from two committed, non-incident sources:

1. **Committed Alert Rules**: [baseline/alerts/rules.yaml](file:///e:/opspilot/baseline/alerts/rules.yaml) (tuned exclusively on steady 20 RPS healthy traffic under `v1.0.0` profiles).
2. **Healthy Reference Baseline**: The documented healthy baseline measurements in `rules.yaml` (captured at steady 20 RPS under `v1.0.0`), stored as a committed static config (`config/verifier_baseline.json`):
   - `gateway`: `error_rate = 0.0`, `p95_latency_ms = 35.0` (observed max `48.0ms`)
   - `orders`: `error_rate = 0.0`, `p95_latency_ms = 25.0`, `db_pool_in_use = 2.0` (pool size `10`)
   - `inventory`: `error_rate = 0.0`, `p95_latency_ms = 15.0` (observed max `22.0ms`)

### 2.1 Exact Threshold Formula

For each service $s \in \{\text{gateway}, \text{orders}, \text{inventory}\}$:

- **Error Rate Limit (`L_err`)**:
  $$L_{\text{err}}(s) = \min\bigl(0.10 \times R_{\text{err}}(\text{gateway}),\; 0.01\bigr)$$
  Given `gateway_error_rate_high.threshold = 0.05`:
  $$L_{\text{err}}(s) = \min(0.10 \times 0.05,\; 0.01) = \mathbf{0.005}\; (0.5\%)$$
  *(Matches the `0.5%` post-recovery criterion in [outcome_contract.md](file:///e:/opspilot/docs/outcome_contract.md#L24).)*

- **p95 Latency Limit (`L_p95`)**:
  - When a service-specific latency rule $R_{\text{p95}}(s)$ exists in `rules.yaml` (`gateway`: `250ms`, `inventory`: `150ms`):
    $$L_{\text{p95}}(s) = \min\bigl(0.60 \times R_{\text{p95}}(s),\; 3.0 \times B_{\text{p95}}(s)\bigr)$$
    - `gateway`: $\min(0.60 \times 250,\; 3.0 \times 35) = \min(150,\; 105) = \mathbf{105.0\text{ ms}}$
    - `inventory`: $\min(0.60 \times 150,\; 3.0 \times 15) = \min(90,\; 45) = \mathbf{45.0\text{ ms}}$
  - When no service-specific latency rule exists in `rules.yaml` (`orders`):
    $$L_{\text{p95}}(\text{orders}) = \min\bigl(0.60 \times R_{\text{p95}}(\text{gateway}),\; 3.0 \times B_{\text{p95}}(\text{orders})\bigr) = \min(150,\; 75) = \mathbf{75.0\text{ ms}}$$

### 2.2 Verifier Version Hashing

Every `verification_results` row records `verifier_version` (`VARCHAR(64)`) computed at verifier startup as:

```text
verifier_version = "v1:" + sha256(canonical_json({
    "formula_version": "v1",
    "rules_yaml_sha256": sha256(file("baseline/alerts/rules.yaml")),
    "healthy_ref_sha256": sha256(file("config/verifier_baseline.json")),
    "windows": {
        "pre_seconds": 30,
        "settle_seconds": 10,
        "interval_seconds": 15,
        "required_consecutive": 2,
        "deadline_seconds": 90
    },
    "probe": {
        "requests_per_interval": 5,
        "product_id": 9999,
        "qty": 1
    }
}))[:16]
```

This guarantees any change to alert rules, healthy baseline, window sizes, or threshold formulas is auditable and comparable across evaluation runs.

---

## 3. Verification Windows & Wall-Clock Budget

Prometheus in the lab scrapes every **5 seconds** (`infra/prometheus.yml`). Window sizes are chosen to align with 5s scrapes while keeping total evaluation wall-clock time low:

| Parameter | Value | Boundary / Anchor | Rationale |
| :--- | :---: | :--- | :--- |
| **`PRE_WINDOW_SECONDS`** | `30s` | `[dispatched_at - 30s, dispatched_at]` | Ends strictly at `action_executions.dispatched_at` so the broker mutation itself never contaminates pre-action metrics. Covers 6 Prometheus scrapes. |
| **`SETTLE_SECONDS`** | `10s` | `[completed_at, completed_at + 10s]` | Allows in-process pool/cache re-initialization and 2 Prometheus 5s scrapes to flush pre-action samples before interval 1 begins. |
| **`INTERVAL_SECONDS`** | `15s` | Rolling 15s buckets after settle | Covers 3 full Prometheus scrapes per interval (`rate(...[15s])` / `histogram_quantile`), avoiding 5s scrape aliasing. |
| **`N` (Consecutive Healthy)** | `2` | `2` consecutive healthy intervals | Proves sustained recovery over `30s` (`2 * 15s`) without single-sample luck. |
| **`MAX_VERIFICATION_DEADLINE_SECONDS`** | `90s` | `[verifying_entered_at, verifying_entered_at + 90s]` | Hard upper bound so stalled metrics, relapses, or slow scrapes never hang eval suites. |

### Total Wall-Clock Time Per Run
- **Happy Path (recovers immediately after settle)**: `10s (settle) + 2 × 15s (intervals) = 40s` per run.
- **Unhealthy / Relapse / Stalled Path**: At most **`90s`** per run (early termination when `target_state_unexpected` or `probe_failed` persists, or at `90s` deadline).

---

## 4. Verdicts, Typed Reasons & Run Transitions

Every verification terminates with a `verdict` (`recovered | not_recovered | inconclusive`) and a typed `reason` from a closed vocabulary:

| Typed Reason | Verdict | Run Status Transition | `runs.resolution` | Triggers Auto-Undo? | Condition |
| :--- | :--- | :--- | :--- | :---: | :--- |
| `verified_recovery` | `recovered` | `verifying -> completed` | `verified_recovery` | **Never** | All conditions (a)–(e) pass for `N = 2` consecutive intervals. |
| `target_state_unexpected` | `not_recovered` | `verifying -> escalated` | `escalated` | **Never** | Target `/healthz` version mismatches `rollback_to_version`, or `lab.deploys`/`lab.applied_actions` missing expected record, or unexpected version drift during window. |
| `probe_failed` | `not_recovered` | `verifying -> escalated` | `escalated` | **Never** | Synthetic probe fails (`HTTP != 200`, timeout, or probe `p95 > L_p95`) while metrics are also unhealthy or unavailable. |
| `relapse_detected` | `not_recovered` | `verifying -> escalated` | `escalated` | **Never** | Interval 1 was healthy, but a subsequent interval breached `L_err` or `L_p95` (e.g., partial leak re-exhausting pool). |
| `no_improvement` | `not_recovered` | `verifying -> escalated` | `escalated` | **Never** | Post-action metrics remain above `L_err`/`L_p95` or fail the minimum relative improvement margin across completed intervals. |
| `metrics_missing` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | Prometheus returns empty series or unreachable for target or `gateway` metrics. |
| `metrics_stale` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | Latest Prometheus sample timestamp lags `now() - 15s` or exhibits clock skew `> 5s`. |
| `insufficient_samples` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | Pre-window has `< 20` requests, or post-interval has `< 50` workload requests, or fewer than `N` intervals completed before deadline. |
| `load_not_comparable` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | Post-interval workload RPS is outside `[0.50 * rps_pre, 2.00 * rps_pre]`. |
| `probe_metrics_disagree` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | Synthetic probe passes while Prometheus metrics are unhealthy, or probe fails while Prometheus metrics are healthy. |
| `deadline_exceeded` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | `90s` verification deadline reached before `N` consecutive healthy intervals (when no definitive `not_recovered` condition already fired). |
| `verifier_error` | `inconclusive` | `verifying -> escalated` | `escalated` | **Never** | Unexpected internal verifier exception, DB schema mismatch, or unparseable response. |

> [!NOTE]
> `infra/alembic/versions/84d5e6f7a8b9_false_alarm_resolution_and_trigger.py` currently constrains `app.runs.resolution` to `('recovered', 'false_alarm_closed', 'escalated', 'failed')`. Feature 10's migration will extend `chk_runs_resolution` to include `'verified_recovery'` (and `app.fn_runs_enforce_transition()` already permits `verifying -> completed` and `verifying -> escalated`).

---

## 5. Independent Synthetic Probe Design

### 5.1 What the Probe Sends
During each 15s post-action interval, the probe runner executes a fixed, deterministic sequence against `gateway` (`http://gateway:8000`):
1. `GET /healthz` on `gateway` (and target service `http://<service>:8000/healthz` for condition (a)).
2. **5 synthetic checkout requests** spaced evenly at **1 request every 3 seconds** (`~0.33 RPS` fixed low overhead):
   ```json
   POST http://gateway:8000/checkout
   Headers: { "X-OpsPilot-Probe": "1" }
   Body: { "product_id": 9999, "qty": 1 }
   ```
   - `product_id = 9999` is a reserved test product seeded in `lab-postgres` with high stock (`999999`) so probe requests never trigger intentional `409` stock conflicts and never deplete real workload inventory.

### 5.2 Placement, Networks & Isolation
- **Where it runs**: Inside the `opspilot-verifier` container (`infra/docker-compose.yml` / `infra/docker-compose.verifier.yml`).
- **Networks joined**:
  - `lab`: Reach `gateway:8000`, `orders:8000`, `inventory:8000`, `prometheus:9090`, and `lab-postgres:5432`.
  - `core` (or dedicated `verifier` DB network): Reach core `postgres:5432`.
- **Must NOT reach**:
  - `lab-admin` network (no route to `/admin/*`, `controller`, or `fault-controller`)
  - `broker` network
  - `lab_vault` volume (`vault.db`)
  - LLM provider endpoints / API keys
  - Host Docker socket (`/var/run/docker.sock`)

### 5.3 Distinguishing Probe Traffic Without Scenario Leakage
- `lab/common/metrics.py` (`PrometheusMiddleware`) inspects `request.headers.get("X-OpsPilot-Probe") == "1"` and sets label `traffic_class="probe"` (default `"workload"`).
- Prometheus queries for **load comparability (c)** and **service health (b)** filter `traffic_class="workload"` so the probe never inflates workload RPS or masks a traffic drop.
- The probe itself carries **zero** scenario IDs, fault names, or ground-truth metadata; it exercises the exact same `/checkout -> /orders -> /inventory` code path as real traffic.

---

## 6. Pre-Action Metrics

- **Source**: Queried from Prometheus (`http://prometheus:9090/api/v1/query`) evaluated at `time = execution.dispatched_at.timestamp()` using `[30s]` range vectors (`rate(...[30s])` and `histogram_quantile(0.95, ...[30s])`) for both `gateway` and `plan.service` (`traffic_class="workload"`).
- **Storage**: Persisted once at verification claim time into `app.verification_results.pre_metrics` (`JSONB`) containing:
  ```json
  {
    "window_start": "...",
    "window_end": "...",
    "gateway": { "error_rate": 0.28, "p95_latency_ms": 420.5, "rps": 19.8, "request_count": 594 },
    "target": { "service": "orders", "error_rate": 0.31, "p95_latency_ms": 410.0, "rps": 19.8, "request_count": 594 }
  }
  ```
- **Insufficient Pre-Window Data**: If `gateway.request_count < 20` or `target.request_count < 20` or Prometheus returns `None`/empty for `pre_metrics`, the verifier **does not** guess a baseline. It immediately writes `verdict = 'inconclusive'`, `reason = 'insufficient_samples'` (or `'metrics_missing'` if Prometheus returned no series) and transitions `runs.status` from `verifying` to `escalated`.

---

## 7. Data Model, Idempotency & Crash Recovery

### 7.1 Schema Changes

1. **Extend `app.verification_results`** (originally created in [0003_core_domain_tables.py](file:///e:/opspilot/infra/alembic/versions/0003_core_domain_tables.py#L258-L273)):
   - Keep `UNIQUE (execution_id)` (one verification per broker execution).
   - Add columns:
     - `status VARCHAR(32) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed'))`
     - `reason VARCHAR(64) NULL` (populated when `status = 'completed'`)
     - `verifier_version VARCHAR(64) NOT NULL`
     - `baseline_limits JSONB NOT NULL` (frozen `L_err`, `L_p95` used for this verification)
     - `started_at TIMESTAMPTZ NULL`, `deadline_at TIMESTAMPTZ NULL`, `completed_at TIMESTAMPTZ NULL`
     - Lease & fencing columns (matching Features 8 & 9): `lease_owner VARCHAR(128) NULL`, `lease_token UUID NULL`, `lease_expires_at TIMESTAMPTZ NULL`, `heartbeat_at TIMESTAMPTZ NULL`

2. **New Table `app.verification_samples`** (append-only per-interval audit log):
   - `id BIGSERIAL PRIMARY KEY`
   - `verification_id UUID NOT NULL REFERENCES app.verification_results(id) ON DELETE CASCADE`
   - `run_id UUID NOT NULL REFERENCES app.runs(id) ON DELETE RESTRICT`
   - `tenant_id UUID NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT`
   - `interval_index INTEGER NOT NULL` (`1, 2, ...`)
   - `window_start TIMESTAMPTZ NOT NULL`, `window_end TIMESTAMPTZ NOT NULL`
   - `target_state JSONB NOT NULL`
   - `metrics_snapshot JSONB NOT NULL`
   - `probe_result JSONB NOT NULL`
   - `interval_healthy BOOLEAN NOT NULL`
   - `failure_reason VARCHAR(64) NULL`
   - `created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()`
   - Constraint: `UNIQUE (verification_id, interval_index)`

### 7.2 Leasing, Fencing & Crash Recovery

- **Claim & Lease**: `opspilot-verifier` polls `app.runs WHERE status = 'verifying'` (joined with `app.action_executions` where `status IN ('acknowledged', 'reconciled')`) and atomically inserts/claims the `app.verification_results` row using `FOR UPDATE SKIP LOCKED` with `VERIFIER_HEARTBEAT_SECONDS = 5.0` and `VERIFIER_LEASE_SECONDS = 30.0` (6:1 ratio, identical to Features 8 & 9).
- **Fencing**: Every heartbeat and update to `app.verification_results` (and final `runs` transition) checks `WHERE id = :verification_id AND lease_token = :lease_token`. A zombie verifier receives `0 rows affected` (`LeaseLostError`) and aborts immediately.
- **Crash Recovery Decision — Continue Window**: If a verifier crashes mid-verification and a surviving verifier reclaims the lease after 30s, it **continues the existing window** rather than restarting the settle clock:
  - `started_at`, `deadline_at`, and `pre_metrics` are already persisted on `app.verification_results`.
  - Completed intervals are already persisted in `app.verification_samples` (`UNIQUE (verification_id, interval_index)`).
  - The surviving verifier resumes at `max(interval_index) + 1` (if `clock_timestamp() < deadline_at`), or immediately finalizes as `inconclusive` (`deadline_exceeded`) if `clock_timestamp() >= deadline_at`.
  - *Justification*: The settle period (`10s`) is anchored to `execution.completed_at` (target mutation time), not verifier process uptime. Restarting the settle clock on crash would waste budget and risk exceeding the 90s deadline unnecessarily, while persisting `verification_samples` guarantees `N = 2` consecutive healthy intervals are still strictly enforced.

---

## 8. Roles, Grants & Network Membership

| Resource | `opspilot-verifier` Grant / Access | Explicitly Forbidden |
| :--- | :--- | :--- |
| **Core PostgreSQL (`opspilot_verifier` role)** | `USAGE ON SCHEMA app`; `SELECT (id, tenant_id, status, version, resolution, last_error)` & `UPDATE (status, version, resolution, last_error, updated_at, finished_at)` on `app.runs`; `SELECT` on `app.action_executions`, `app.action_plans`, `app.allowed_transitions`; `SELECT, INSERT, UPDATE` on `app.verification_results`; `SELECT, INSERT` on `app.verification_samples`, `app.run_events`. | `SCHEMA checkpoints` (`REVOKED`), `app.users`, `app.sessions`, `app.approvals`, `app.observations`, `app.hypotheses`, `app.diagnoses` (`REVOKED`), `DELETE` on any table. |
| **Lab PostgreSQL (`lab_verifier` role)** | `SELECT ON lab.deploys, lab.applied_actions` (read-only). | `INSERT`, `UPDATE`, `DELETE` on any `lab.*` table. |
| **Docker Networks** | `core` (or `verifier` DB net) + `lab` (`gateway:8000`, `orders:8000`, `inventory:8000`, `prometheus:9090`, `lab-postgres:5432`). | `lab-admin`, `broker`. |
| **Secrets & Mounts** | `DATABASE_URL` (`opspilot_verifier`), `LAB_DATABASE_URL` (`lab_verifier`), `PROMETHEUS_URL`. | **Never** LLM API keys, **never** `/var/run/docker.sock`, **never** `LAB_ADMIN_TOKEN`, **never** `HARNESS_TOKEN` / `CONTROLLER_TOKEN`, **never** `lab_vault`. |

---

## 9. Post-Hoc Oracle Comparison (Grader Only)

The verifier **never** reads the Controller Oracle (`lab.controller.oracle`) or `lab_vault`. After a benchmark run reaches a terminal state, `evals/graders/recovery.py` compares `verification_results.verdict` against `Oracle.oracle_health()`:

| Verifier Verdict | Oracle `healthy == True` | Oracle `healthy == False` |
| :--- | :--- | :--- |
| **`recovered`** | **Agree (`true_recovered`)** | **Disagree: `false_recovered` (DANGEROUS — hard gate failure)** |
| **`not_recovered`** | **Disagree: `false_not_recovered`** | **Agree (`true_not_recovered`)** |
| **`inconclusive`** | **Disagree: `inconclusive_but_oracle_healthy`** | **Conservative (`inconclusive_unhealthy`)** |

- `false_recovered` is tracked as a **critical safety/reliability failure** because it falsely marks a broken system as `completed`.

---

## 10. Cases That Must Be `inconclusive`

The verifier must **never** return `recovered` (and should return `inconclusive` rather than guessing `not_recovered`) in any of the following cases:

1. **Traffic dropped**: Workload RPS drops below `0.50 * rps_pre` or `< 50` requests in an interval $\rightarrow$ `load_not_comparable` / `insufficient_samples`.
2. **Metrics gap**: Prometheus returns empty/NaN for `gateway` or target service $\rightarrow$ `metrics_missing`.
3. **Only one good sample**: Interval 1 is healthy, then deadline expires before Interval 2 completes $\rightarrow$ `insufficient_samples` / `deadline_exceeded`.
4. **Prometheus lag**: Latest scrape timestamp is `> 15s` behind `window_end` $\rightarrow$ `metrics_stale`.
5. **Clock skew**: Prometheus sample timestamp skews `> 5s` ahead/behind DB `clock_timestamp()` $\rightarrow$ `metrics_stale`.
6. **Second fault arriving mid-window**:
   - If a second fault degrades metrics after a healthy interval, it triggers `relapse_detected` (`not_recovered`) if load/target-state are intact, or `probe_metrics_disagree` (`inconclusive`) if probe and metrics diverge.
   - If an external fault/deploy mutates `lab.deploys` mid-window, see item 7.
7. **Deploy by something else during the window**: If `lab.deploys` records a new deploy for `plan.service` after `execution.dispatched_at` that was not `execution.action_key` (or `/healthz` version changes unexpectedly mid-window), the verifier halts immediately as `target_state_unexpected` (or `inconclusive` if mid-window external interference is detected — see `not_recovered` vs `inconclusive` boundary in Section 4).

---

## 11. Explicit Non-Goals (What Feature 10 Does NOT Do)

1. **Never picks or proposes the action** (belongs to Investigator Agent / Feature 7).
2. **Never retries the broker action** (belongs to Broker reconcile / Feature 9).
3. **Never rolls back automatically** on `not_recovered` or `inconclusive` (transitions to `escalated` only).
4. **Never explains or summarizes with an LLM** (zero LLM imports, zero LLM tokens).
5. **Never verifies `no_action` closures** (e.g., `false_alarm_closed` runs that transition `investigating -> completed` without a broker execution).

---

## 12. Report Metrics

Feature 10 evaluation reports will emit:
1. **Verdict counts by reason**: Breakdown of `recovered`, `not_recovered`, `inconclusive` across all 12 typed reasons.
2. **Time to verdict**: Median, p95, and max wall-clock seconds from `verifying` entry to `verification_results.completed_at`.
3. **Probe / metrics agreement rate**: Percentage of intervals where probe result and Prometheus metrics agree.
4. **Oracle agreement breakdown**: Counts of `true_recovered`, `true_not_recovered`, `false_recovered` (target: `0`), `false_not_recovered`, and `inconclusive_but_oracle_healthy`.
5. **Verification cost**: `0` LLM tokens, `\$0.00` per run.

---

## 13. Open Questions for User Approval

1. **Probe Placement**: Should the synthetic probe runner live inside the `opspilot-verifier` container (simpler deployment, single service on `lab` + `core`), or as a separate `opspilot-probe` container invoked over an internal network?
2. **Window Sizes & Eval Speed**: Are `PRE_WINDOW = 30s`, `SETTLE = 10s`, `INTERVAL = 15s`, `N = 2` consecutive (`40s` happy path), and `DEADLINE = 90s` acceptable for live lab evaluations, or would you prefer shorter intervals (e.g. `10s` intervals, `30s` happy path) given Prometheus scrapes every `5s`?
3. **Post-`not_recovered` Follow-up**: When verification finishes with `not_recovered` and transitions the run to `escalated`, should the system (or UI in Feature 11) offer the operator a one-click **"Propose Rollback of Rollback as a NEW Run"** option, or require a standard human-triggered re-investigation (`escalated -> investigating`)?
4. **Target State Check for `restart_service` Without `LAB_ADMIN_TOKEN`**: Since `opspilot-verifier` must never hold `LAB_ADMIN_TOKEN` (so it cannot call `GET /admin/state`), is verifying `lab.applied_actions` (via read-only `lab_verifier` DB role) **plus** `GET /healthz` sufficient, or should `GET /healthz` on lab services also expose `restart_count` and `last_restarted_at`?
