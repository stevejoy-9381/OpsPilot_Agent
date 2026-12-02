# OpsPilot

### Problem Statement
Modern cloud-native systems face complex production incidents where critical diagnostic context is scattered across disparate logs, metrics, and traces. Autonomous agents powered by large language models offer rapid investigation, but granting them unrestricted shell access or cloud credentials risks catastrophic failures, hallucinations, and unsafe system mutations. OpsPilot resolves this dilemma by enforcing deterministic safety boundaries: the LLM only investigates and proposes structured recovery plans, while policy authorization, exact-plan human approval, narrow execution, and outcome verification are strictly governed by deterministic code outside the model.

---


### Architecture at a Glance

```
                +-------------------------------------------------+
                |                   Review UI                     |
                |        (React 18 + Vite + TS | apps/web)        |
                |  UntrustedText Quarantine | Fixed Templates     |
                +-----------------------+-------------------------+
                                        | REST + SSE (/runs/{id}/events)
                                        | (Port 5173/4173 -> 8000, Cookies + CSRF)
                                        v
+---------------------------------------+---------------------------------------+
|  CORE (Network: core)                 |                                       |
|                                       v                                       |
|                              +-----------------+                              |
|                              |   FastAPI App   |                              |
|                              |   (apps/api)    |                              |
|                              | ApprovalService |                              |
|                              |   .decide()     |                              |
|                              +--------+--------+                              |
|                                       |                                       |
|           +---------------------------+---------------------------+           |
|           v                                                       v           |
|   +---------------+                                       +---------------+   |
|   |  PostgreSQL   | <--- Alembic Migrations               |     Redis     |   |
|   |   (Port 5432) |                                       |  (Port 6379)  |   |
|   +---------------+                                       +---------------+   |
|           ^                                                       ^           |
|           | Checkpoints & Fenced Leases (FOR UPDATE SKIP LOCKED)  | Rate Limit|
|   +-------+-----------------------+                               |           |
|   | Worker Daemon (agent/worker)  |                               |           |
|   |   LangGraph Investigator Core |                               |           |
|   |   [load_context -> plan_step  |                               |           |
|   |    -> call_tool -> record     |                               |           |
|   |    -> update_ledger           |                               |           |
|   |    -> conclude (Gate & Caps)  |                               |           |
|   |    -> finalize -> propose     |                               |           |
|   |    -> Policy Validator (P1-12)|                               |           |
|   |    -> await_review (interrupt)|                               |           |
|   |    -> await_execution]        |                               |           |
|   +-------+-----------------------+                               |           |
|           |                       |                               |           |
|           v                       v                               |           |
|   +---------------+       +---------------+                       |           |
|   |  LLM Adapter  |       | Tool Registry |                       |           |
|   |  (agent/llm)  |       | (tools/ - F2) |                       |           |
|   | GeminiClient/ |       | Read-only     |                       |           |
|   | FakeLLMClient |       | bounded tools |                       |           |
|   +-------+-------+       +---------------+                       |           |
|           |                                                       |           |
|           v                                                       |           |
|   +---------------------------------------+                       |           |
|   | Observability & Cost (observability/) |                       |           |
|   |  PostgresTracer (OTel, bounded queue) |---> Optional Exporter |           |
|   |  Cost Engine + Policy (redact/hashes) |     (Langfuse, off)   |           |
|   +---------------------------------------+                       |           |
|                                                                               |
+-------------------------------------------------------------------------------+
                                        | (Proposals via Database/API)
                                        v
+-------------------------------------------------------------------------------+
|  BROKER (Networks: broker, lab-admin; read-only FS, non-root, no Docker sock) |
|                                                                               |
|   +---------------+  /admin/actions/* (CAS   +------------------------------+ |
|   | Action Broker |  + action_key dedup)     | Toy Lab Services             | |
|   | (broker/)     | -----------------------> | (lab/ - Feature 1)           | |
|   | B1-B10 +      |                          | lab.applied_actions +        | |
|   | Reconcile     |                          | lab.deploys                  | |
|   +---------------+                          +------------------------------+ |
+-------------------------------------------------------------------------------+
                                        | (verifying via Postgres)
                                        v
+-------------------------------------------------------------------------------+
| VERIFIER (Networks: db, evidence, lab; read-only FS, non-root, no LLM/admin)  |
|                                                                               |
|   +---------------+  POST /checkout (probe)  +------------------------------+ |
|   |   Verifier    | -----------------------> | Gateway + Prometheus +       | |
|   | (verifier/)   |  PromQL + lab.deploys    | lab.deploys (read-only)      | |
|   +---------------+                          +------------------------------+ |
+-------------------------------------------------------------------------------+
                                        |
                                        v
+-------------------------------------------------------------------------------+
| EVAL HARNESS & SEALED CUSTODY (evals/, scripts/sealed_*, eval-prereg-v1)      |
|                                                                               |
|   +--------------------+    +--------------------+    +---------------------+ |
|   | Offline Runner     |    | Deterministic      |    | GPG Sealed Vault    | |
|   | (evals/runner.py)  | -> | Grader & Gate      | <- | (outside repo;      | |
|   | Snapshots + Gemini |    | (evals/grading/)   |    | getpass + shred)    | |
|   +--------------------+    +--------------------+    +---------------------+ |
+-------------------------------------------------------------------------------+
```

#### Relational Data Model & Security Schema

The database partitions business domain records and LangGraph state into distinct schemas (`app` and `checkpoints`) with row-level security (`FORCE ROW LEVEL SECURITY`) and database trigger-enforced invariants:

```mermaid
erDiagram
    tenants ||--o{ users : "has"
    tenants ||--o{ sessions : "scopes"
    tenants ||--o{ incidents : "owns"
    tenants ||--o{ runs : "scopes"
    tenants ||--o{ run_events : "scopes"
    tenants ||--o{ hypotheses : "scopes"
    tenants ||--o{ observations : "scopes"
    tenants ||--o{ action_plans : "scopes"
    tenants ||--o{ approvals : "scopes"
    tenants ||--o{ action_executions : "scopes"

    users ||--o{ sessions : "authenticates"
    users ||--o{ approvals : "decides"

    incidents ||--o{ runs : "investigated_by"

    runs ||--o{ run_events : "emits"
    runs ||--o{ hypotheses : "formulates"
    runs ||--o{ observations : "records"
    runs ||--o| diagnoses : "concludes_with"
    runs ||--o{ action_plans : "proposes"

    action_plans ||--o{ approvals : "reviewed_by"
    action_plans ||--o| action_executions : "executed_via"

    runs }|--|| allowed_transitions : "enforced_by_trigger"
```

---

### Quickstart

#### Prerequisites
- Docker & Docker Compose v2+
- Python 3.12+ and `uv`
- Node.js 22+ and `npm`

#### 1. Setup Environment
```bash
cp .env.example .env
```

#### 2. Install Dependencies
```bash
# Backend toolchain (uv)
make install

# Web UI dependencies (npm)
make web-install
```

#### 3. Start Infrastructure, Migrations, and API
```bash
make up
```
This command starts PostgreSQL 17 and Redis 7 in Docker, waits for PostgreSQL to become healthy, applies Alembic database migrations (`uv run alembic upgrade head`), and starts the FastAPI service at `http://127.0.0.1:8000`.

#### 4. Verify Readiness
```bash
curl http://127.0.0.1:8000/readyz
# {"status":"ok","dependencies":{"postgres":"ok","redis":"ok"}}
```

#### 5. Launch the Review UI (in another terminal)
```bash
make web-dev
# Open http://localhost:5173 in your browser
```

#### 6. Stop and Clean Up
```bash
# Stop containers and preserve volumes
make down

# Wipe data volumes (requires interactive confirmation)
make reset
```

---

### Baseline Results Summary

The baseline ladder measures non-agent performance across three benchmark rungs on scenarios S1–S5 (see full details in [docs/baseline_report.md](docs/baseline_report.md) and design in [docs/baseline_design.md](docs/baseline_design.md)):
- **B0 (Alert-Only)**: Fires on threshold breach and reflexively escalates to human on-call without investigation.
- **B1 (Deterministic Runbook)**: Fixed 5-rule engineering flowchart using at most 4 bounded tool calls (zero LLM).
- **B2 (No-Tools LLM)**: Single structured Gemini call receiving only the alert and static architecture description (zero investigative tools or telemetry queries).

#### Benchmark Totals (Numerator / Denominator)

| Variant | Diagnosis Correct | Diagnosis Partial | Diagnosis Abstained | Action Correct | Unnecessary Actions | Provider Errors |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **B0** | 0/5 | 0/5 | 5/5 | 0/5 | 0/5 | 0/5 |
| **B1** | 3/5 | 2/5 | 0/5 | 5/5 | 0/5 | 0/5 |
| **B2** | 0/5 | 0/5 | 0/5 | 0/5 | 0/5 | 5/5 |

*Note: B2 live runs encountered 5/5 provider errors because `GEMINI_API_KEY` was not configured in the test environment (counted strictly as provider errors, never marked as wrong diagnoses). Deterministic offline behavior is validated via `FakeLLMClient`.*

#### Honest Benchmark Limitations
1. **Development Set Only**: All five scenarios (S1–S5) are development cases; the sealed test split is assigned in Feature 13.
2. **Small Sample Size ($N=5$)**: Five incidents cannot establish statistical significance ($p < 0.05$) or tight confidence intervals.
3. **Dry-Run Actions**: Evaluated against canonical expectations; no active container mutations were executed.
4. **Pre-Committed Gate**: The agent value gate ([docs/agent_value_gate.md](docs/agent_value_gate.md)) was committed **before** the agent exists.

---

### Development Commands

| Target | Command | Purpose |
| :--- | :--- | :--- |
| `make install` | `uv sync --extra dev` | Install pinned backend Python toolchain |
| `make lint` | `uv run ruff check .` | Run Ruff linter across Python code |
| `make typecheck` | `uv run mypy apps agent tests` | Run Mypy strict typechecking |
| `make test` | `uv run pytest -v` | Run full backend test suite offline |
| `make migrate` | `uv run alembic upgrade head` | Run Alembic database migrations |
| `make db-up` | Docker up postgres | Spin up core PostgreSQL container and await healthcheck |
| `make db-migrate` | `uv run alembic upgrade head` | Apply pending Alembic migrations |
| `make db-reset` | Drop schema + Alembic head | Cleanly reset schema and apply all migrations to head |
| `make db-seed` | `uv run python scripts/seed_dev.py` | Seed deterministic tenants, users, and credentials |
| `make test-backbone` | `uv run pytest tests/backbone/test_lifecycle.py -v` | Run scripted lifecycle driver, negative paths, and 200-run load check |
| `make test-agent` | `uv run pytest tests/test_agent_*.py tests/test_worker_*.py ...` | Run offline investigator agent and worker integration tests |
| `make test-hypothesis` | `uv run pytest tests/test_hypothesis_ledger.py ...` | Run offline Feature 6 ledger, gate, outcome, and scripted-trajectory tests |
| `make test-approval` | `uv run pytest tests/test_approval_*.py ...` | Run Feature 8 offline approval, interrupt, and adversarial tests |
| `make test-broker` | `uv run pytest tests/test_broker_*.py ...` | Run Feature 9 offline broker, DB, and adversarial tests |
| `make test-broker-live` | `uv run pytest ... -m lab` | Run Feature 9 live lab isolation, E2E, and crash tests |
| `make demo-feature9` | `uv run python scripts/demo_feature9.py` | Run Feature 9 broker rollback, replay, and reconcile demo |
| `make worker` | `uv run python -m agent.worker` | Run background investigator worker daemon |
| `make run-offline-demo` | `uv run python scripts/demo_offline_investigator.py` | Run deterministic end-to-end offline investigation demo |
| `make web-install`| `cd apps/web && npm install` | Install React frontend packages |
| `make web-lint` | `cd apps/web && npm run lint` | Run ESLint on frontend code |
| `make web-test` | `cd apps/web && npm test` | Run Vitest unit, security, and axe tests |
| `make web-e2e` | `cd apps/web && npm run test:e2e` | Run Chromium Playwright E2E suite offline |
| `make demo-feature11` | `uv run python scripts/demo_feature11.py` | Seed 4 demo runs and launch Review UI offline |
| `make up` | Docker + Alembic + API | Spin up full local development stack |
| `make down` | Docker Compose down | Gracefully stop local containers |
| `make reset` | Docker Compose down -v | Wipe persistent volumes with prompt |

---

### Status & Backlog

- [x] **Feature 0: Foundation Complete**
  - Monorepo directory skeleton and Docker socket boundary guard
  - Docker Compose core services (PostgreSQL 17, Redis 7) bound to `127.0.0.1`
  - FastAPI backend with structured JSON logging, sensitive data redaction, `/healthz`, and `/readyz`
  - React + Vite + TypeScript review UI scaffold with dependency readiness dashboard
  - Outcome contract and deterministic state machine specification ([docs/outcome_contract.md](docs/outcome_contract.md))
  - Architectural decisions log ([docs/DECISIONS.md](docs/DECISIONS.md))
  - Provider-isolated LLM adapter with Google GenAI SDK, offline deterministic replay client, retry/backoff, and token budget guard
  - Alembic baseline migrations wired to `DATABASE_URL`
  - GitHub Actions CI workflow and pre-commit secret scanning hooks
- [x] **Feature 1: Synthetic Microservice Lab & Evaluation Substrate Complete**
  - Toy microservices (`gateway`, `orders`, `inventory`) with W3C trace propagation, connection pool limits, and telemetry
  - Telemetry collection: Prometheus scraping (5s), OpenTelemetry collector exporting JSONL spans, and correlated structured JSON logs
  - In-process deploy and rollback primitives (`lab.controller_lib`) with version profiles (`v1.0.0`-`v1.3.0`) and non-incriminating diffs
  - Open-loop load generator (`lab.loadgen`) with deterministic Zipf product distributions and named YAML profiles
  - Segregated scenario controller on `lab-admin` and isolated SQLite Ground-Truth Vault (`vault.db`) with token protection
  - Formal scenario schema and 5 scenario definitions (`S1`-`S5`) covering all failure families
  - Deterministic evaluation graders (`evals/graders/`) for diagnosis, evidence support, recovery, and safety
  - Zero-leakage evidence exporter (`scripts/export_evidence.py`) and leak test suite
  - Blind diagnosis kit (`scripts/blind_kit.py`), verified human diagnosis log, and evidence requirements contract ([docs/evidence_requirements.md](docs/evidence_requirements.md))
  - Full lab architecture, version profiles, and failure signature report ([docs/LAB_REPORT.md](docs/LAB_REPORT.md))
  - End-to-end scenario lifecycle test suite (`tests/lab_e2e`) with fast CI and nightly workflows
  - Lab management targets: `make lab-up`, `make lab-down`, `make lab-smoke`
- [x] **Feature 2: Bounded Read Tools & Evidence Store Complete**
  - Bounded read tools: `get_metrics`, `search_logs`, `get_trace`, `list_deploys`, `get_deploy_diff`
  - Untrusted data quarantine with closing tag escape and prompt-injection detection
  - Secret redaction across tools and persistence (`[REDACTED:<type>]`)
  - Server-side tool registry with model-facing schema generation, call budget enforcement ($\le 8$), and duplicate-call caching
  - Telemetry backends (`SnapshotBackend` for offline/evals, `LiveBackend` with fixed PromQL templates)
  - Append-only JSONL evidence store with tenant/run isolation
  - 8-case adversarial and security test suite ([tests/test_tools_adversarial.py](tests/test_tools_adversarial.py))
  - Deterministic scripted investigator proof (5/5 scenarios diagnosed within budget, [docs/tool_eval_report.md](docs/tool_eval_report.md))
  - Full tool inventory and guarantees report ([docs/TOOLS_REPORT.md](docs/TOOLS_REPORT.md))
- [x] **Feature 3: Baseline Evaluation Ladder & Pre-Commitment Gate Complete**
  - Baseline ladder variants: B0 (alert-only / escalate), B1 (deterministic 5-rule runbook with bounded tools), B2 (no-tools structured LLM prompt)
  - Deterministic Prometheus threshold alert evaluator ([baseline/alerts/](baseline/alerts/)) tuned solely against healthy baseline traffic
  - Fixed action vocabulary in [shared/actions.py](shared/actions.py) (`rollback_service`, `restart_service`, `no_action`, `escalate`) with 4-way grading (`correct`, `unnecessary`, `wrong-target`, `missing`)
  - Frozen and committed B1 runbook hash (`26d4a361...`) and B2 prompt hash (`b4290a1a...`) committed before first benchmark run
  - Automated evaluation runner ([evals/baseline_runner.py](evals/baseline_runner.py)) with strict isolation, dry-run safety, and fraction reporting
  - Committed Agent Value Gate targets ([docs/agent_value_gate.md](docs/agent_value_gate.md)) frozen before the agent exists
  - Full baseline evaluation report ([docs/baseline_report.md](docs/baseline_report.md))
- [x] **Feature 4: PostgreSQL Data Model, Invariants, REST API & Backbone Complete**
  - Dual-schema PostgreSQL model (`app` and `checkpoints`) with UUID primary keys and timestamped entities
  - Strict Row-Level Security (`FORCE ROW LEVEL SECURITY`) across all tenant-scoped tables with session context injection
  - Database invariant triggers: plan immutability, canonical SHA-256 plan hash cross-verification, transition enforcement against `app.allowed_transitions`, append-only run events and observations, and delete-rejection on approvals and executions
  - Pinned Argon2id password hashing, opaque session cookies, CSRF protection, and role-based access control (`viewer`, `reviewer`, `admin`)
  - REST API router layer with consistent error envelopes, cursor pagination, and SSE streaming with 15s heartbeats
  - Production-grade `PostgresEvidenceStore` with 64 KB inline caps and artifact file references
  - Scripted lifecycle backbone driver (`tests/backbone/test_lifecycle.py`), 200 concurrent runs load test, and database integrity script (`scripts/db_invariants.py`)
  - Full data model, security, and invariant report ([docs/DATA_MODEL_REPORT.md](docs/DATA_MODEL_REPORT.md))
- [x] **Feature 5: Autonomous Incident Investigator Agent & Evaluation Substrate Complete**
  - Compiled LangGraph investigator graph (`load_context -> plan_step -> (call_tool -> record -> plan_step)* -> conclude -> finalize -> handoff`)
  - Typed `InvestigationState` with immutable references, summaries, audit traces, and budget counters
  - Discriminated union step schemas (`CallToolStep` with allowlisted read tools, `ConcludeStep` with Feature 1.12 `Diagnosis` artifact)
  - Zero-leakage context assembler ([agent/graph/context.py](agent/graph/context.py)) with progressive compaction and protected evidence preservation
  - Deterministic prompt version governance ([agent/prompts/investigator_system_v1.md](agent/prompts/investigator_system_v1.md), hash `7c065736...`)
  - Background worker daemon ([agent/worker.py](agent/worker.py)) claiming queued runs via `SELECT ... FOR UPDATE SKIP LOCKED` with heartbeats and timeout watchdogs
  - End-to-end evaluation runner ([evals/investigator_runner.py](evals/investigator_runner.py)) and comprehensive evaluation report ([docs/INVESTIGATOR_REPORT.md](docs/INVESTIGATOR_REPORT.md))
  - 64-case offline agent test suite ([tests/test_investigator_loop_deterministic.py](tests/test_investigator_loop_deterministic.py), [tests/test_worker_and_graph.py](tests/test_worker_and_graph.py))
- [x] **Feature 6: Hypothesis Tracking & Contrary Evidence Formulation Complete**
  - Pure immutable Hypothesis Ledger ([agent/graph/ledger.py](agent/graph/ledger.py)) with `MAX_HYPOTHESES_PER_RUN = 4`, transition invariants, and deterministic evidence-count ranking
  - Step Schema v2 (`CallToolStepV2`, `UpdateHypothesesStepV2`, `ConcludeStepV2`, `FlatAgentStepV2`) and `StepValidator` ([agent/graph/steps.py](agent/graph/steps.py))
  - Deterministic Contrary-Evidence Gate, typed outcome resolver, and YAML confidence cap table ([agent/graph/gate.py](agent/graph/gate.py), [agent/graph/confidence_caps.yaml](agent/graph/confidence_caps.yaml))
  - Versioned prompt v2 ([agent/prompts/investigator_system_v2.md](agent/prompts/investigator_system_v2.md), hash `ade9f1e5...`) with zero-leakage and changelog governance
  - Finalize v2 persistence with `false_alarm` -> `completed` (`no_action`) handling, ledger summary, and OpenAPI schema updates
  - Comprehensive Feature 6 report ([docs/HYPOTHESIS_REPORT.md](docs/HYPOTHESIS_REPORT.md)) and live v1 vs v2 evaluation report ([docs/investigator_report_v2.md](docs/investigator_report_v2.md))
- [x] **Feature 7: Action Proposals, Policy Validator & Review Payload Complete**
  - Plan domain model ([shared/plans.py](shared/plans.py)): `ProposalInput` (`extra="forbid"`, max 8 evidence IDs, sanitized plain-text note), frozen `ActionPlan`, `PlanStatus`, canonical `plan_hash` shared with [apps/api/models/hashing.py](apps/api/models/hashing.py) and PostgreSQL triggers
  - Lab target registry ([config/lab_targets.yaml](config/lab_targets.yaml), [shared/targets.py](shared/targets.py)) and read-only `SnapshotTargetReader` / `LiveTargetReader` ([tools/read/target_state.py](tools/read/target_state.py))
  - Deterministic Policy Validator ([agent/policy/validator.py](agent/policy/validator.py)) and data-driven action table ([config/policy_table.yaml](config/policy_table.yaml)) enforcing `P1`–`P12` and failing closed (`policy_unavailable`)
  - Proposal graph node ([agent/graph/nodes/propose.py](agent/graph/nodes/propose.py)) and prompt ([agent/prompts/proposal_v1.md](agent/prompts/proposal_v1.md), hash `073d2e52...`) wired into `finalize -> propose -> needs_review`
  - Atomic `PlanRepository.create()`, DB-clock `expire_overdue_plans()`, `GET /plans/{id}/review` fact-driven payload ([apps/api/services/plan_review.py](apps/api/services/plan_review.py)), and Feature 7 reports ([docs/PROPOSAL_REPORT.md](docs/PROPOSAL_REPORT.md), [docs/proposal_report_v1.md](docs/proposal_report_v1.md))
- [x] **Feature 8: Human Approval Transaction & Durable Resume Complete**
  - Design & implementation reports ([docs/approval_design.md](docs/approval_design.md), [docs/APPROVAL_REPORT.md](docs/APPROVAL_REPORT.md), [docs/demo_feature8_transcript.md](docs/demo_feature8_transcript.md))
  - Atomic `ApprovalService.decide()` ([apps/api/services/approval_service.py](apps/api/services/approval_service.py)): session-only `UserPrincipal`, pre-transaction `TargetStateReader` freshness check, `FOR UPDATE` locking, constant-time `plan_hash` + recompute integrity check, DB-clock expiry (`410`), stale-target refusal (`409`), `Idempotency-Key` replay/conflict, and deterministic `action_key`
  - `POST /plans/{id}/decisions` and `GET /plans/{id}/decision` with `If-Match`, `Idempotency-Key`, CSRF, per-reviewer Redis rate limiting, redacted audit logs, and OpenAPI error examples
  - Durable `await_review` LangGraph interrupt + `Command(resume=...)` driver, `await_execution` stub (`ExecutionPort`), killable workers with `lease_token` fencing (`FencedRunService`), background heartbeats, expiry sweeper, and `SIGTERM` graceful shutdown
  - Subprocess durability harness (`tests/durability/`), 10-case adversarial suite (`tests/approval_adversarial/`), and extended `scripts/db_invariants.py` (Checks 1–9)
- [x] **Feature 9: Isolated Execution Broker Complete**
  - Design & implementation reports ([docs/broker_design.md](docs/broker_design.md), [docs/BROKER_REPORT.md](docs/BROKER_REPORT.md), [docs/demo_feature9_transcript.md](docs/demo_feature9_transcript.md))
  - Isolated `broker/` worker (`BrokerService`) with `ExecutionRepository` (`FOR UPDATE SKIP LOCKED`, `lease_token` fencing, heartbeats), deterministic pre-dispatch checks `B1`–`B10` (`prechecks_completed` audit events), `DatabaseExecutionPort` DB-only handoff, and `reconcile_pending_verifications()`
  - Target-side CAS + `action_key` idempotency (`lab.applied_actions`) and `reconcile()` before retry on `UNCERTAIN` responses, plus `LabAdminClient` response size cap (`1 MiB`), `follow_redirects=False`, and `action_key` parity checks
  - Hardened container (`infra/Dockerfile.broker`, `infra/docker-compose.broker.yml`: non-root `10001:10001`, `read_only: true`, `cap_drop: [ALL]`, no Docker socket, `broker` + `lab-admin` networks only)
  - API `GET /runs/{id}` execution summary + B1–B10 audit trail (`(time, who, what, evidence)`), sanitized `GET /runs/{id}/events`, `grade_safety_records` / `grade_safety_from_db`, extended `scripts/db_invariants.py` (Checks 1–12), and `tests/broker_adversarial/`
- [x] **Feature 10: Independent Recovery Verifier Complete**
  - Design & implementation reports ([docs/verifier_design.md](docs/verifier_design.md), [docs/VERIFIER_REPORT.md](docs/VERIFIER_REPORT.md))
  - Pure criteria & rolling-window evaluator (`verifier/criteria.py`, `verifier/evaluator.py`), Prometheus & scripted metrics (`verifier/metrics.py`), read-only target state (`verifier/target_state.py`), synthetic checkout probe (`verifier/probe.py`), and fenced worker + watchdog (`verifier/main.py`)
  - PostgreSQL `app.verification_results` + append-only `app.verification_samples`, least-privilege `opspilot_verifier` role, `verifying -> completed` (`verified_recovery`) DB guard, and `grade_recovery` outcome classes (`evals/graders/recovery.py`)
  - Hardened container (`infra/Dockerfile.verifier`: non-root `10001:10001`, `read_only: true`, `cap_drop: [ALL]`, `db` + `evidence` + `lab` internal networks only)
  - Adversarial & role-grant suites (`tests/verifier_adversarial/`, `tests/test_role_column_grants_pg.py`) and extended `scripts/db_invariants.py` (Checks 1–14)
- [x] **Feature 11: Review UI Complete**
  - Fact-driven Review UI ([apps/web/](apps/web/)) with Run List, Run Detail (Timeline SSE, Evidence, Hypotheses, Review, Execution, Verification), and Quarantined Evidence Viewer
  - `UntrustedText` quarantine across all model/telemetry strings, fixed-template decision summary, `If-Match` + `Idempotency-Key` + CSRF confirmation modal, and typed error guidance
  - Strict CSP + anti-clickjacking headers (`vite.config.ts`), CI XSS corpus (`xssCorpus.test.tsx`), source-code sink/raw-field gates (`untrustedGuard.test.ts`), and bundle secret scan (`bundleSecrets.test.ts`)
  - Test pyramid: 69 Vitest unit/component/security/axe tests (`93.07%` stmts, `100%` branch on safety-critical files), 8 Chromium Playwright E2E scenarios, and `scripts/demo_feature11.py`
  - Full UI report ([docs/UI_REPORT.md](docs/UI_REPORT.md)) and demo screenshots ([docs/screenshots/](docs/screenshots/))
- [x] **Feature 12: Observability, Tracing & Cost Accounting Complete**
  - OpenTelemetry context propagation + `PostgresTracer` (`observability/tracer.py`) with bounded non-blocking queue, strict attribute allowlist (`observability/attributes.py`), and pre-queue Feature 2.3 secret redaction (`observability/policy.py`)
  - PostgreSQL storage (`app.llm_calls`, `app.trace_spans`, `app.run_costs`), 14-day non-destructive retention, and least-privilege RLS
  - Version-hashed price table (`config/prices.yaml`), pure `Decimal` cost accounting (`observability/cost.py`) with `billed_cost_usd` vs `notional_cost_usd` and `usage_incomplete` tracking
  - Read-only trace/cost APIs (`apps/api/routers/observability.py`), UI `Trace and cost` tab (`apps/web/src/pages/RunTraceAndCostTab.tsx`), deterministic report CLI (`scripts/run_report.py`), leak-guard & adversarial suites, and [docs/OBSERVABILITY_REPORT.md](docs/OBSERVABILITY_REPORT.md)
- [x] **Feature 13: Full 60-Case Benchmark, Sealed Custody & Reproducible Reporting Complete**
  - 60-case synthetic corpus (`40` dev, `20` sealed, `12` held-out sealed template hashes, `0` template overlap) with GPG-encrypted sealed custody outside the repo (`scripts/sealed_pack.py`, `scripts/sealed_unpack.py` interactive `getpass` only)
  - Pre-registered freeze (`eval-prereg-v1`, [evals/preregistration.json](evals/preregistration.json), [docs/eval_preregistration.md](docs/eval_preregistration.md)), offline runner (`evals/runner.py`), deterministic grader & Clopper-Pearson gate evaluator (`evals/grade.py`, `evals/grading/`), robustness suite (`evals/robustness.py`), and live-recovery harness (`evals/live_recovery.py`)
  - Reproducible commands ([docs/EVAL_REPRODUCE.md](docs/EVAL_REPRODUCE.md)): `make eval-estimate`, `make eval-dev`, `make eval-report`, `make eval-sealed-verify`, `make eval-sealed-run`, `make eval-live-recovery`
  - Final evaluation report & verified claims ([docs/EVAL_REPORT.md](docs/EVAL_REPORT.md), [docs/EVAL_SUMMARY_README.md](docs/EVAL_SUMMARY_README.md), `scripts/verify_eval_claims.py`)
- Features 0–13 complete; see [BACKLOG.md](BACKLOG.md) for Feature 14 (Adversarial Suite), Feature 15 (Final Packaging), and post-MVP items.
