# OpsPilot Independent Recovery Verifier Report (Feature 10)

> **Status**: Feature 10 Implementation, Offline/Adversarial Suites, Role-Column Postgres Tests & Container Isolation Verified; Live-Lab `prove_verifier_live.py` Pending  
> **Specification**: [verifier_design.md](file:///e:/opspilot/docs/verifier_design.md)  
> **Demo Script**: [demo_feature10.py](file:///e:/opspilot/scripts/demo_feature10.py)

---

## 1. Recovery Criteria As Built

### 1.1 Derived Health Limits (`verifier/criteria.py`)
Health limits are derived strictly from committed healthy-baseline alert rules ([rules.yaml](file:///e:/opspilot/baseline/alerts/rules.yaml)) and `DEFAULT_HEALTHY_REFERENCE` (steady 20 RPS `v1.0.0` baseline). Scenario files, `lab_vault`, and the controller oracle are never read:
- **Error Rate Ceiling**:
  $$L_{\text{err}}(s) = \min\bigl(0.10 \times R_{\text{err}}(\text{gateway}),\; 0.01\bigr) = \mathbf{0.005}\; (0.5\%)$$
- **p95 Latency Ceiling**:
  $$L_{\text{p95}}(s) = \min\bigl(0.60 \times R_{\text{p95}}(s),\; 3.0 \times B_{\text{p95}}(s)\bigr)$$
  - `gateway`: `105.0 ms` (`error_rate_max = 0.005`)
  - `orders`: `75.0 ms` (`error_rate_max = 0.005`)
  - `inventory`: `45.0 ms` (`error_rate_max = 0.005`)
- **Relative Improvement Margin**: When pre-action metrics breached limits, post-action must reduce `error_rate` by $\ge 50\%$ and `p95_latency_ms` by $\ge 25\%$.
- **Verifier Version Hash**: `v1:e7a8a12240457d21` (SHA-256 over `formula_version`, `rules.yaml`, `DEFAULT_HEALTHY_REFERENCE`, `WindowConfig`, and `ProbeConfig`).

### 1.2 Window Parameters (`verifier/settings.py`)
| Parameter | Default | Anchor / Rule |
| :--- | :---: | :--- |
| `PRE_WINDOW_SECONDS` | `30s` | `[dispatched_at - 30s, dispatched_at]` (never "now") |
| `SETTLE_SECONDS` | `10s` | `[completed_at, completed_at + 10s]` |
| `INTERVAL_SECONDS` | `15s` | Rolling 15s intervals (3 Prometheus 5s scrapes) |
| `REQUIRED_CONSECUTIVE` (`N`) | `2` | `2` consecutive healthy comparable intervals (`30s`) |
| `DEADLINE_SECONDS` | `90s` | Hard verification deadline (`+ 30s` watchdog grace) |
| `MIN_PRE_REQUESTS` / `MIN_INTERVAL_REQUESTS` | `20` / `50` | Minimum sample counts per window |
| `LOAD_RPS_MIN_RATIO` / `MAX_RATIO` | `0.50` / `2.00` | Workload RPS comparability band |

---

## 2. Verdicts & Typed Reasons (`verifier/evaluator.py`)

Evaluated in strict deterministic precedence (`verifier_error` > `target_state_unexpected` > `metrics_missing` > `metrics_stale` > `load_not_comparable` > `insufficient_samples` > `probe_metrics_disagree` > `probe_failed` > `relapse_detected` > `no_improvement` > `verified_recovery` > `deadline_exceeded`):

| Reason | Verdict | Run Status | `runs.resolution` |
| :--- | :--- | :--- | :--- |
| `verified_recovery` | `recovered` | `completed` | `verified_recovery` |
| `target_state_unexpected` | `not_recovered` | `escalated` | `escalated` |
| `probe_failed` | `not_recovered` | `escalated` | `escalated` |
| `relapse_detected` | `not_recovered` | `escalated` | `escalated` |
| `no_improvement` | `not_recovered` | `escalated` | `escalated` |
| `metrics_missing` | `inconclusive` | `escalated` | `escalated` |
| `metrics_stale` | `inconclusive` | `escalated` | `escalated` |
| `insufficient_samples` | `inconclusive` | `escalated` | `escalated` |
| `load_not_comparable` | `inconclusive` | `escalated` | `escalated` |
| `probe_metrics_disagree` | `inconclusive` | `escalated` | `escalated` |
| `deadline_exceeded` | `inconclusive` | `escalated` | `escalated` |
| `verifier_error` | `inconclusive` | `failed` | `failed` |

---

## 3. Independent Synthetic Probe (`verifier/probe.py`)

- Sends `POST http://gateway:8000/checkout` (`product_id=9999`, `qty=1`, `X-OpsPilot-Probe: 1`) with `follow_redirects=False`, strict timeout, and zero retries.
- Gateway base URL is validated against `TargetRegistry` ([lab_targets.yaml](file:///e:/opspilot/config/lab_targets.yaml)).
- Reserved test item (`SKU-PROBE-9999`, stock `999999`) is seeded idempotently via `seed_probe_product` in [seed.py](file:///e:/opspilot/lab/seed/seed.py).
- Stub HTTP target `ProbeResult` samples:
  - Healthy (`20/20` HTTP 200): `p95_ms = 0.664` (`ok=True`)
  - Failing (`0/20` HTTP 503): `errors_by_type = {"http_5xx": 20}` (`ok=False`)
  - Slow (`5/5` HTTP 200, `132.237ms > 105.0ms`): `ok=False`

---

## 4. Data Model, Role Grants & Crash Safety

- **Migration**: [e5f6a7b8c9d0_verifier_results_samples_and_roles.py](file:///e:/opspilot/infra/alembic/versions/e5f6a7b8c9d0_verifier_results_samples_and_roles.py)
  - `app.verification_results` (`UNIQUE(execution_id)`), guarded by `trg_verification_results_enforce_verdict` (`verdict='recovered'` requires `intervals_healthy >= intervals_required` and `target_state_check.ok = true`).
  - `app.verification_samples` (`UNIQUE(execution_id, seq)`), append-only (`BEFORE UPDATE OR DELETE` trigger).
  - `app.fn_runs_enforce_transition()` guards `verifying -> completed` and `resolution = 'verified_recovery'` on a matching `verdict = 'recovered'` row for the run's latest execution.
  - Least-privilege role `opspilot_verifier` (verified in [test_role_column_grants_pg.py](file:///e:/opspilot/tests/test_role_column_grants_pg.py), **2/2 passed**).
- **Crash Safety**: `VerificationRepository` (`FOR UPDATE SKIP LOCKED`, `lease_token` fencing, `HEARTBEAT=5s`, `LEASE=30s`) resumes from persisted `verification_samples` without duplicate `seq` or double verdicts, plus `VerifierService.run_watchdog()` escalating stalled runs past `deadline + grace` with `verification_timeout`.

---

## 5. Isolation & Reachability Matrix (Measured in Codespaces)

Measured via `pytest -s -m lab tests/test_broker_isolation.py -v` (**3/3 passed**):

| Source | Target | Expected | Actual | How |
| :--- | :--- | :--- | :--- | :--- |
| `verifier` | `prometheus:9090/-/ready` | `ALLOWED` | `ALLOWED` | `OPEN_HTTP_200` |
| `verifier` | `gateway:8000/healthz` | `ALLOWED` | `ALLOWED` | `OPEN_HTTP_200` |
| `verifier` | `lab-postgres:5432(lab.deploys)` | `ALLOWED` | `ALLOWED` | `OPEN_TCP` |
| `verifier` | `gateway/admin/state` | `BLOCKED_AUTH` | `BLOCKED_AUTH` | `HTTP_401` (auth-blocked, not network-unreachable) |
| `verifier` | `orders/admin/state` | `BLOCKED_AUTH` | `BLOCKED_AUTH` | `HTTP_401` (auth-blocked, not network-unreachable) |
| `verifier` | `inventory/admin/state` | `BLOCKED_AUTH` | `BLOCKED_AUTH` | `HTTP_401` (auth-blocked, not network-unreachable) |
| `verifier` | `broker:8090/healthz` | `BLOCKED_NET` | `BLOCKED_NET` | `NET_URLError` (network unreachable) |
| `verifier` | `controller:8000/healthz` | `BLOCKED_NET` | `BLOCKED_NET` | `NET_URLError` (network unreachable) |
| `verifier` | `/vault` | `BLOCKED_MOUNT` | `BLOCKED_MOUNT` | `path absent` |
| `verifier` | `internet(1.1.1.1:80)` | `BLOCKED_NET` | `BLOCKED_NET` | `NET_OSError` (network unreachable) |

Network internal flags: `opspilot_broker=true`, `opspilot_db=true`, `opspilot_evidence=true`, `opspilot_lab=true`, `opspilot_lab-admin=true`, `opspilot_core=false` (worker Gemini egress + Postgres host port), `opspilot_gateway_ingress=false` (published `127.0.0.1:8080:8000`).

---

## 6. Negative Controls & Oracle Agreement

- **Live-lab `scripts/prove_verifier_live.py`**: **not run** (per explicit stop-gate prior to live-lab execution).
- **Confusion Table (`evals/graders/recovery.py`)**:

| Verifier \ Oracle | `healthy == True` | `healthy == False` |
| :--- | :--- | :--- |
| **`recovered`** | `true_recovered` (not run live) | `false_recovered` (0/0 offline; live not run) |
| **`not_recovered`** | `false_not_recovered` (not run live) | `true_not_recovered` (not run live) |
| **`inconclusive`** | `inconclusive_but_oracle_healthy` (not run live) | `inconclusive_unhealthy` (not run live) |

---

## 7. Known Limits & Deviations from `verifier_design.md`

### Known Limits
1. **Admin routes on shared `lab` network**: `gateway`, `orders`, and `inventory` serve `/admin/*` on the same `:8000` listener as business routes; Docker networks do not firewall ports within a shared network, so `/admin/state` is **auth-blocked (`HTTP 401`) rather than network-unreachable** from `verifier` (`verifier` holds zero `LAB_ADMIN_TOKEN`).
2. **Synthetic lab & short windows**: `15s` intervals (`N=2`, `40s` happy path) and `5` probe requests per interval are tuned for the toy lab; real production services with sparse traffic or longer warm-up curves would require larger denominators and windows.
3. **Small denominators**: Intervals with `< 50` workload requests fail closed to `insufficient_samples`.

### Deviations from `docs/verifier_design.md`
1. Extracted `PROMQL_TEMPLATES` to [promql.py](file:///e:/opspilot/shared/promql.py) so `verifier/metrics.py` does not transitively import `tools.read.backends.factory`.
2. Added a dedicated `opspilot_db` (`internal: true`) network separating `verifier` from `opspilot_broker`, and `opspilot_gateway_ingress` for `gateway`'s `127.0.0.1:8080` port.
3. Added [Dockerfile.verifier](file:///e:/opspilot/infra/Dockerfile.verifier) (`non-root 10001:10001`, `read_only: true`, `cap_drop: [ALL]`).

---

## 8. What Is NOT Yet Proven
- **Live-lab end-to-end proof (`scripts/prove_verifier_live.py`)**: Live `S1`, `S2`, `S3`, negative controls, traffic trap, and mid-window relapse runs against the real Compose stack have not yet been executed.
- **60-case evaluation suite (Feature 13)**: Whether the full end-to-end pipeline (Investigator + Gate + Policy + Approval + Broker + Verifier) meets all acceptance targets across the full 60-case benchmark split remains **unproven until Feature 13**.
