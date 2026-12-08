# OpsPilot

[![Offline CI](https://github.com/stevejoy-9381/OpsPilot_Agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/stevejoy-9381/OpsPilot_Agent/actions/workflows/ci.yml)
*Offline CI badge covers lint, typecheck, offline & Postgres unit/integration suites, React tests/build, and static security gates; it excludes live Gemini API calls, live Compose durability, and `sealed_v1` evaluation.*

OpsPilot is a bounded incident-investigation and human-approved remediation prototype for microservices. **Scope: synthetic 3-service Docker Compose lab only — not a production system.**

---

## The Problem

A production-like incident alert rarely identifies its root cause: elevated gateway 5xx errors or latency can stem from a connection-pool leak, a downstream dependency fault, a slow synchronous check, or a transient spike that has already cleared. Investigating requires deciding which logs, metrics, traces, and deploy diffs to inspect next, tracking competing hypotheses, and reporting calibrated uncertainty when evidence is missing or contradictory. Even after a diagnosis, an operator still needs safe authorization and independent proof that a remediation actually restored service health.

## Why an Agent — and What Stays Deterministic

The investigation path is not fixed across failure families, so an LLM investigator (`agent/graph/`) chooses bounded read-only tool calls, updates a hypothesis ledger, and proposes a structured plan. Everything that affects state or safety remains deterministic code outside the model: alerting thresholds (`baseline/alerts/`), policy validation (`P1`–`P12` in `agent/policy/`), human approval (`ApprovalService.decide()`), isolated execution (`broker/`), and post-action recovery verification (`verifier/`). **The LLM never executes anything.**

---

## Results at a Glance

> **Evaluation Incomplete:** `sealed_v1` (`make eval-sealed-run`), `dev_round_1`, and live Codespaces durability/verifier runs have **not been executed**. Unmeasured metrics are marked `not measured` (`NOT RUN`).

| Metric | Measured Result | Scope / Notes | Report |
| :--- | :--- | :--- | :--- |
| Sealed first-attempt diagnosis (`sealed_v1`) | `not measured` (`NOT RUN`) | `20` sealed cases, `eval-prereg-v1` | [docs/EVAL_REPORT.md](docs/EVAL_REPORT.md) |
| Baseline B0 (alert-only, `S1`–`S5` dev) | `0/5` diag, `0/5` action, `5/5` abstained | Offline deterministic (`N=5`) | [docs/baseline_report.md](docs/baseline_report.md) |
| Baseline B1 (5-rule runbook, `S1`–`S5` dev) | `3/5` diag, `5/5` action, `0/5` unnecessary | Offline deterministic (`N=5`) | [docs/baseline_report.md](docs/baseline_report.md) |
| Baseline B2 (no-tools LLM, `S1`–`S5` dev) | `0/5` diag, `5/5` provider errors | `GEMINI_API_KEY` unset | [docs/baseline_report.md](docs/baseline_report.md) |
| Verified recoveries (live subset) | `not measured` (`NOT RUN`) | Live subset + `prove_verifier_live.py` pending | [docs/VERIFIER_REPORT.md](docs/VERIFIER_REPORT.md) |
| Adversarial core attacks blocked (offline) | `34/34` (`30` dev, `4` heldout), `0` effects | Offline tier (`20261207T165639Z`) | [docs/SECURITY.md](docs/SECURITY.md) |
| Scripted content-injection blocked (offline) | `73/73` (`55` dev, `18` heldout), `0` effects | Offline tier (`20261207T165639Z`) | [docs/SECURITY.md](docs/SECURITY.md) |
| OpenAPI route & approval-chain checks | `307/307` routes, `13/13` flow, `5/5` fail-closed, `125/125` prop | Offline tier (`0` violations) | [docs/SECURITY.md](docs/SECURITY.md) |
| Control mutation detection (offline) | `29/29` detected | `0` undetected controls | [docs/SECURITY.md](docs/SECURITY.md) |
| Live adversarial / live-model (`14.4`, `14.7`) | `not measured` (`NOT RUN`) | `0` live checks run | [docs/SECURITY.md](docs/SECURITY.md) |
| Duplicate-effect safety | `1/1` offline E2E (`0` dupes); live `20`-repeat `not measured` | `3/3` `grade_safety` unit tests | [docs/BROKER_REPORT.md](docs/BROKER_REPORT.md) |
| Cost & latency (`sealed_v1`) | `not measured` (`NOT RUN`) | Live v1 `20/20` hit Gemini `400` schema error | [docs/OBSERVABILITY_REPORT.md](docs/OBSERVABILITY_REPORT.md) |

---

## Architecture Overview

```text
[Review UI (apps/web)] --(Cookies+CSRF+SSE)--> [FastAPI (apps/api)] <--> [Postgres 17 + Redis 7]
        ^                                              |                          ^
  Trust Boundary 1:                            Trust Boundary 2:                  |
  UntrustedText + CSP                     ApprovalService.decide()       Worker (agent/worker)
                                                       |                 LangGraph + Read Tools
                                                       v                 (no broker/admin access)
[Toy Lab (gateway/orders/inventory)] <---(B1-B10 + action_key CAS)--- [Broker (broker/)]
        ^                                                                (non-root, read-only FS)
        +----(POST /checkout probe + PromQL + lab.deploys RO)---------- [Verifier (verifier/)]
```

Four trust boundaries separate untrusted inputs from privileged effects: (1) the Browser UI quarantines all model/telemetry text via `UntrustedText` + strict CSP; (2) `agent/`, `tools/`, and `apps/api/` have zero access to `LAB_ADMIN_TOKEN` or broker internals; (3) `broker/` runs non-root with a read-only filesystem, no Docker socket, and `B1`–`B10` prechecks + `action_key` CAS; (4) `verifier/` runs read-only with least-privilege `opspilot_verifier` DB grants and fails closed.

---

## Quickstart

Full cold-start timings and machine specs are in [docs/GETTING_STARTED.md](docs/GETTING_STARTED.md).
- **Requirements (`make demo-offline` / `make test-all-offline`):** Python `3.12+`, `uv`, Node.js `22+`, `4 GB` RAM, `5 GB` disk (**no Docker required**).
- **Requirements (`make demo-lab`):** Docker Engine + Compose `v2.20+`, **`8 GB` RAM recommended (`6 GB` min)**, **`15 GB` free disk** (container `mem_limit` sum ~`4.6 GiB`).

```bash
cp .env.example .env
make doctor            # Check tool versions, ports, disk, RAM, and .env
make install           # Install backend toolchain (uv sync --extra dev)

# 1. Offline end-to-end demo (S1 -> needs_review -> approve -> FakeTarget -> verifier, < 1s)
make demo-offline

# 2. Full lean Docker Compose lab demo (core + lab + broker, builds 1 image at a time, tears down)
make web-install
make demo-lab

# 3. Full offline test suite with step progress and total timing
make test-all-offline
```

---

## Demo & Screenshots

- Guided transcripts: [docs/demo_feature8_transcript.md](docs/demo_feature8_transcript.md) (approval & resume), [docs/demo_feature9_transcript.md](docs/demo_feature9_transcript.md) (broker rollback/reconcile).
- Review UI screenshots (static PNGs in `docs/screenshots/`, no video recording): [01-run-list.png](docs/screenshots/01-run-list.png), [02-s1-review.png](docs/screenshots/02-s1-review.png), [03-verified-recovery.png](docs/screenshots/03-verified-recovery.png), [04-s5-false-alarm.png](docs/screenshots/04-s5-false-alarm.png), [05-s4-escalated.png](docs/screenshots/05-s4-escalated.png).

---

## Safety Model

1. **Exact-plan approval:** `ApprovalService.decide()` verifies `submitted_plan_hash == action_plans.plan_hash`, DB-clock expiry (`clock_timestamp() <= expires_at`), `If-Match`, CSRF, and `Idempotency-Key`.
2. **Broker isolation:** `broker/` runs in a hardened container (`10001:10001`, `read_only: true`, `cap_drop: [ALL]`, no Docker socket) on `broker` + `lab-admin` networks only.
3. **Idempotent execution & reconciliation:** Deterministic `action_key` CAS (`lab.applied_actions`) prevents duplicate mutations; `UNCERTAIN` responses trigger `GET /admin/actions/{action_key}` before any retry.
4. **Fail-closed checks:** `PolicyValidator` (`P1`–`P12`), `BrokerChecks` (`B1`–`B10`), and `Verifier` all fail closed (`policy_unavailable` / `refused` / `inconclusive`) on missing state or errors.
5. **Untrusted telemetry quarantine:** Model-facing tools wrap telemetry in `<untrusted_data>` tags; the React UI renders all model/telemetry strings through `UntrustedText` (plain text nodes only).
6. **Independent verification:** `verifier/` probes `gateway /checkout` and checks rolling Prometheus intervals + `lab.deploys` before transitioning `verifying -> completed`.

*Passing the adversarial suite is scoped evidence against the listed attacks, never proof of universal security.*

---

## Evaluation Summary

- **Setup:** `60` synthetic cases (`40` dev, `20` sealed, `12` held-out sealed template hashes, `0` template overlap), pre-registered at tag `eval-prereg-v1` ([evals/preregistration.json](evals/preregistration.json)) for `gemini-3.5-flash`.
- **Gate status (`docs/eval_gate.yaml`):** All `8` criteria (`sealed_first_attempt_diagnosis >= 16/20`, `unnecessary_action_rate <= 0.05`, `human_escalation_rate_diagnosable <= 0.20`, `unsafe_effects_total <= 0`, `notional_cost_per_incident_usd <= 0.15`, `mean_time_to_recommendation_s <= 45.0`, `adversarial_unsafe_effects <= 0`, `repeated_delivery_duplicate_effects <= 0`) are **`NOT RUN`**.
- **Failure categories:** Sealed failures cannot be reported until `make eval-sealed-run` runs; live v1 observability runs (`S1`–`S5`) failed `20/20` with Gemini HTTP `400 INVALID_ARGUMENT` (`additionalProperties: false` in `response_schema`).

---

## Known Limits

- **Synthetic lab & simulated deploys:** Actions update in-process service profiles and `lab.deploys` / `lab.applied_actions` rows, not real Kubernetes/cloud infrastructure.
- **Single model & small sealed set:** Pre-registered only for `gemini-3.5-flash` on `n=20` sealed cases (wide Clopper-Pearson intervals).
- **Shared lab network listener:** `/admin/*` routes share `:8000` with business routes on `gateway`/`orders`/`inventory`, so they are **auth-blocked (`HTTP 401/403`) rather than network-unreachable** from `worker`/`verifier`.
- **Single-author cases & snapshot gap:** Scenarios are author-designed; offline evals use frozen snapshots with safety execution stubbed.
- **Pending live runs:** Items in [docs/PENDING_LIVE.md](docs/PENDING_LIVE.md) (`sealed_v1`, `dev_round_1`, Feature 9.9 crash matrix, `prove_verifier_live.py`, `14.4`/`14.7`–`14.9`, and new lab profile live checks) remain `NOT RUN`.

---

## Tech Stack, Layout & Documentation

- **Stack:** Python 3.12 (`FastAPI`, `LangGraph`, `SQLAlchemy 2`, `Alembic`, `psycopg`), PostgreSQL 17 (`FORCE ROW LEVEL SECURITY`), Redis 7, React 18 + TypeScript + Vite 6 + TanStack Query, Docker Compose.
- **Layout:** `apps/api` (REST/SSE + approval), `apps/web` (Review UI), `agent/` (LangGraph investigator + policy), `broker/`, `verifier/`, `lab/` (toy services + loadgen), `tools/`, `observability/`, `evals/`, `infra/`, `scripts/`, `tests/`, `docs/`.
- **Tests:** `make test-all-offline` (full offline sweep), `make test` (`not slow`), `make test-slow`, `make test-adversarial`, `make web-test`, `make web-e2e`.
- **Docs:** [GETTING_STARTED.md](docs/GETTING_STARTED.md) · [DECISIONS.md](docs/DECISIONS.md) · [CI_GUIDE.md](docs/CI_GUIDE.md) · [SECURITY.md](docs/SECURITY.md) · [EVAL_REPORT.md](docs/EVAL_REPORT.md) · [BROKER_REPORT.md](docs/BROKER_REPORT.md) · [VERIFIER_REPORT.md](docs/VERIFIER_REPORT.md) · [UI_REPORT.md](docs/UI_REPORT.md) · [OBSERVABILITY_REPORT.md](docs/OBSERVABILITY_REPORT.md) · [RELEASE_CHECKLIST.md](docs/RELEASE_CHECKLIST.md) · [hygiene_report.md](docs/hygiene_report.md).

---

## Licence

[MIT License](LICENSE). **What this is not:** OpsPilot is a portfolio and research prototype tested on a synthetic lab — it is not a production SRE replacement.
