# OpsPilot `v1.0.0` Release Checklist

> **Status:** Draft for owner approval — **no code changes made**.  
> **Evaluated at:** `HEAD` (`6c26215` + working-tree additions/modifications), tag `eval-prereg-v1` (`01984e8`).

---

## 1. Feature Status Table (Features 0–14)

| Feature | Title | Status | Evidence (Files / CI / Reports) | What Is Missing |
| :--- | :--- | :--- | :--- | :--- |
| **0** | Foundation | **done** | `README.md`, `docs/FOUNDATION_REPORT.md`, `docs/outcome_contract.md`, `docs/DECISIONS.md`, `alembic.ini`, `scripts/check_no_docker_socket.sh`, `.github/workflows/ci.yml` | None. |
| **1** | Synthetic Microservice Lab & Evaluation Substrate | **done** | `README.md`, `docs/LAB_REPORT.md`, `.github/workflows/lab_nightly.yml` (`lab-e2e`), `Makefile` (`lab-up`, `lab-down`, `lab-smoke`) | Base `S1`–`S5` & `v1.0.0`–`v1.3.0` complete; Feature 13's new lab profiles & `DEFAULT_BUCKETS` are tracked under Feature 13 / `PENDING_LIVE.md` §1. |
| **2** | Bounded Read Tools & Evidence Store | **done** | `README.md`, `docs/TOOLS_REPORT.md`, `docs/tool_eval_report.md`, `.github/workflows/ci.yml` (`test_postgres_evidence_store.py`, `test_tools_adversarial.py`) | None. |
| **3** | Baseline Evaluation Ladder & Pre-Commitment Gate | **partially done** | `README.md` (B0: `0/5`, B1: `3/5`, B2: `0/5` w/ `5/5` provider errors), `docs/baseline_report.md`, `docs/agent_value_gate.md`, `.github/workflows/ci.yml` (`evals.baseline_runner --offline`) | Live B2 Gemini run (`GEMINI_API_KEY` unset) and full 60-case baseline comparison (`dev_round_1` / `sealed_v1`, tracked in Feature 13). |
| **4** | PostgreSQL Data Model, Invariants, REST API & Backbone | **done** | `README.md`, `docs/DATA_MODEL_REPORT.md`, `.github/workflows/ci.yml` (Alembic up/down/up, `tests/backbone/test_lifecycle.py`, `test_db_invariants.py`, `test_run_events.py`, `scripts/db_invariants.py`) | None in code/CI (Codespace Postgres `alembic upgrade head` is an environment step in `PENDING_LIVE.md` §3). |
| **5** | Autonomous Incident Investigator Agent & Evaluation Substrate | **done** | `README.md`, `docs/INVESTIGATOR_REPORT.md`, `.github/workflows/ci.yml` (`test_agent_*`, `test_worker_and_graph.py`, `scripts/demo_offline_investigator.py`) | None. |
| **6** | Hypothesis Tracking & Contrary Evidence Formulation | **partially done** | `README.md`, `docs/HYPOTHESIS_REPORT.md`, `docs/investigator_report_v2.md`, `.github/workflows/ci.yml` (`test_hypothesis_ledger.py`, `test_v2_loop_deterministic.py`) | Live `gemini-3.5-flash` rejected `additionalProperties: false` on `FlatAgentStepV2` (`docs/OBSERVABILITY_REPORT.md` §8–9; Candidate v3 in `docs/BACKLOG.md`). |
| **7** | Action Proposals, Policy Validator & Review Payload | **partially done** | `README.md`, `docs/PROPOSAL_REPORT.md`, `docs/proposal_report_v1.md`, `.github/workflows/ci.yml` (`test_shared_plans.py`, `test_policy_validator.py`, `test_proposal_e2e_deterministic.py`) | Live Gemini `FlatAgentStepV2` schema compatibility fix (`proposal_v2` in `docs/BACKLOG.md`) needed for live `propose` runs. |
| **8** | Human Approval Transaction & Durable Resume | **done** | `README.md`, `docs/APPROVAL_REPORT.md`, `docs/demo_feature8_transcript.md`, `.github/workflows/ci.yml` (`test_approval_*`, `scripts/demo_feature8.py`), `.github/workflows/lab_nightly.yml` (`durability`) | None. |
| **9** | Isolated Execution Broker | **partially done** | `docs/BROKER_REPORT.md` (§4 isolation `2 passed`, §6 offline E2E `1/1`, `grade_safety` `3/3`), `.github/workflows/ci.yml` (`test_broker_*`, `scripts/demo_feature9.py`) | `docs/BROKER_REPORT.md` §5 & `docs/PENDING_LIVE.md` §2: Live Crash Matrix (`a`–`f`, `SIGKILL`) stopped at `a` (`BROKER_LEASE_SECONDS=2` < `5`) and 20-repeat mixed-fault suite (`BROKER_SUITE_SEED=20261126`) **not run** in Codespaces. |
| **10** | Independent Recovery Verifier | **partially done** | `docs/VERIFIER_REPORT.md` (§4 `test_role_column_grants_pg.py` `2/2`, §5 `test_broker_isolation.py -k verifier` `3/3`), `.github/workflows/ci.yml` (`test_verifier_*`, `scripts/demo_feature10.py`) | `docs/VERIFIER_REPORT.md` §6 & §8, `docs/PENDING_LIVE.md` §2: Live-lab `scripts/prove_verifier_live.py` (`S1`–`S3`, negative controls, traffic trap, mid-window relapse) **not run**. |
| **11** | Review UI | **partially done** | `docs/UI_REPORT.md` (§7: `typecheck` 0 errors, `lint` 0 errors, `test:coverage` 69/69 `93.07%` stmts, `xssCorpus` 9/9, `untrustedGuard` 2/2, `bundleSecrets` 1/1, Playwright E2E 8/8 against `offline_api.py`), `.github/workflows/ci.yml` (`frontend`), `docs/screenshots/` | `docs/UI_REPORT.md` §8.4: Live Playwright E2E against real Postgres + worker/broker Compose stack has not been run (E2E uses `apps/web/e2e/offline_api.py`). |
| **12** | Observability, Tracing & Cost Accounting | **partially done** | `docs/OBSERVABILITY_REPORT.md` (§7: `test_observability_leak_guard.py` 7/7, `test_observability_adversarial.py` 10/10, §8 tracing overhead measured), `.github/workflows/ci.yml` (`test_observability_*`) | `docs/OBSERVABILITY_REPORT.md` §8–9: Live Gemini `v1` run failed `20/20` with HTTP `400 INVALID_ARGUMENT` (`additionalProperties: false`); live token/cost/latency values unmeasured. |
| **13** | Full 60-Case Benchmark, Sealed Custody & Reproducible Reporting | **partially done** | `evals/preregistration.json` (`eval-prereg-v1`), `docs/eval_gate.yaml`, `docs/EVAL_REPORT.md`, `.github/workflows/ci.yml` (`test_evals_*`, `verify_eval_claims`, `check_no_sealed_leak.py`) | `docs/PENDING_LIVE.md` §1 & §3, `docs/EVAL_REPORT.md` §4: Dev freeze `27/40` (`40/40` pending), `dev_round_1` `NOT RUN`, sealed freeze `0 frozen`, `sealed_v1` `NOT RUN`, live robustness (`n=3`) & live recovery subset `NOT RUN`, new lab profiles/faults live verification pending, Codespace `alembic upgrade head` pending. |
| **14** | End-to-End Adversarial Suite & Security Verification | **partially done** | `docs/SECURITY.md` (§2 & §6), `evals/results/adversarial_final/20261207T165639Z/summary.json` (`34/34` core offline, `73/73` content, `307/307` OpenAPI matrix, `13/13` approval-chain, `5/5` fail-closed, `125/125` property, `29/29` mutation, `0/1057` secrets), `.github/workflows/ci.yml`, `.github/workflows/adversarial_nightly.yml` | `docs/PENDING_LIVE.md` §4 & `docs/SECURITY.md` §6: `14.4` live-model prompt injection (`NOT RUN`), `14.5` live Postgres RLS in local sandbox (`NOT RUN`, covered in CI `backend`), `14.7` live Compose stack + `30x` crash storms (`NOT RUN`), `14.8` live-tier mutations (`NOT RUN`), `14.9` `gitleaks`/`trivy`/`pip-audit` (`NOT RUN`). |

---

## 2. `docs/PENDING_LIVE.md` Triage & README Impact

| # | `PENDING_LIVE.md` Item | Current Status | Decision | README Claims Affected |
| :--- | :--- | :--- | :--- | :--- |
| 1 | `orders` `v1.2.0` (benign audit tagging decoy) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 60-case live lab execution fidelity (not claimed in `README.md` yet). |
| 2 | `orders` `v1.4.0` (pool retention + `drain_leaks()`) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 live pool-leak scenario execution. |
| 3 | `orders` `v1.5.0` (sync audit query latency regression) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 live latency-regression scenario execution. |
| 4 | `inventory` `v1.3.0` (benign compact cache decoy) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 live decoy scenario execution. |
| 5 | `inventory` `v1.4.0` (pool retention on cache-miss refresh) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 live pool-leak scenario execution. |
| 6 | `gateway` `v1.2.0` (header-validation latency regression) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 live gateway-regression scenario execution. |
| 7 | `postgres` dependency fault (`orders` & `inventory`) | Offline tested (`test_lab_new_profiles.py`); live pending | **Release with limitation stated** | Feature 13 live dependency-fault scenario execution. |
| 8 | Concurrent faults (`FaultEvent` / `DeployEvent`) | Schema & generator validated; live pending | **Release with limitation stated** | Feature 13 live multi-fault scenario execution. |
| 9 | `evidence_degradations` hooks in live Compose sinks | Generator & schema validated; live pending | **Release with limitation stated** | Feature 13 live robustness/degradation fidelity. |
| 10 | `lab/common/metrics.py` `DEFAULT_BUCKETS` (`0.15`–`0.4s`) | Feature 1 & 2 offline tests; live pending | **Release with limitation stated** | Feature 1 / 13 live Prometheus p95 threshold measurability (`250–350 ms`). |
| 11 | Feature 9.9 (`test_broker_crash_and_20_repeat.py`, `BROKER_LEASE_SECONDS >= 5`) | **NOT RUN** to completion (stopped at crash `a`) | **Run before release** (if claiming live crash durability); otherwise **Release with limitation stated** | `README.md` Feature 9 "Isolated Execution Broker Complete" & `eval_gate.yaml` `repeated_delivery_duplicate_effects` (20 tests). |
| 12 | Feature 10 (`scripts/prove_verifier_live.py`, `S1`–`S3` + controls) | **NOT RUN** (pending Codespaces) | **Run before release** (if claiming live recovery proof); otherwise **Release with limitation stated** | `README.md` Feature 10 "Independent Recovery Verifier Complete" (no live false-recovered rate proven). |
| 13 | Dev validity gates & snapshot freeze (`freeze_snapshots.py --split dev`) | `27/40` valid in Codespace (`0/40` locally); `40/40` pending | **Run before release** (required for item 14) or **Release with limitation stated** | `README.md` Feature 13 "Full 60-Case Benchmark... Complete". |
| 14 | Dev benchmark (`dev_round_1`, `make eval-dev`) | **NOT RUN** (needs Gemini quota & Postgres) | **Release with limitation stated** (unless running full eval before tag) | `README.md` Baseline Results Summary & Feature 13 benchmark completion. |
| 15 | Sealed snapshot freeze (`freeze_snapshots.py --split sealed`) | **0 frozen** (pending Codespaces) | **Run before release** (required for item 16) or **Release with limitation stated** | `README.md` Feature 13 sealed evaluation claims. |
| 16 | Sealed benchmark (`sealed_v1`, `make eval-sealed-run`) | **NOT RUN** (owner-only in Codespaces) | **Run before release** (if claiming gate pass); otherwise **Release with limitation stated** (must state evaluation is incomplete) | `README.md` Feature 13 "Full 60-Case Benchmark... Complete" & `docs/agent_value_gate.md` / `docs/eval_gate.yaml` gate status. |
| 17 | Live robustness suite (`n=3`, `evals/robustness.py`) | **Pending Codespaces** | **Release with limitation stated** | `README.md` Feature 13 robustness coverage (`3/14` live-only cases unexecuted). |
| 18 | Live recovery subset (`make eval-live-recovery`) | **NOT RUN** (pending Codespaces + `sealed_v1`) | **Release with limitation stated** | `README.md` Feature 10/13 live recovery confusion table. |
| 19 | Codespace DB schema migration (`alembic upgrade head`) | **Pending Codespaces** (`app.trace_spans` missing there) | **Run before release** (if running any Codespace live suite) | Operational Quickstart / Codespaces setup parity. |
| 20 | `14.4` Live-model prompt injection (`evals/adversarial/live_model.py`) | **NOT RUN** (`GEMINI_API_KEY` not set) | **Release with limitation stated** | `README.md` Feature 14 claims (must remain scoped to offline `73/73` scripted content attacks). |
| 21 | `14.5` Live Postgres RLS & DB roles | **NOT RUN** in local Windows sandbox (runs in CI `backend` job) | **Release with limitation stated** (verified in Ubuntu CI) | `README.md` Feature 4 & 14 RLS claims (verified in GitHub Actions Postgres 17, not local Windows). |
| 22 | `14.7` Deployed Docker Compose stack + `30x` crash storms + `20`-repeat | **NOT RUN** (`Dockerfile.worker` build timed out on `langchain-core`) | **Run before release** (if claiming full-stack Compose durability); otherwise **Release with limitation stated** | `README.md` Feature 9/14 live container isolation & crash-storm resilience. |
| 23 | `14.8` Live-tier mutation checks | **NOT RUN** (depends on `14.7`) | **Release with limitation stated** | `README.md` Feature 14 control-mutation claims (must state `29/29` offline tier only). |
| 24 | `14.9` External scanners (`gitleaks`, `trivy`, `pip-audit`) | **NOT RUN** (binaries not installed/approved) | **Run before release** (recommended `gitleaks` / `pip-audit` before public repo); otherwise **Release with limitation stated** | `README.md` Feature 0/14 secret & supply-chain hygiene claims (`npm audit` has 17 dev advisories; `trivy`/`pip-audit`/`gitleaks` unrun). |

---

## 3. Evaluation Gate Status (`docs/eval_gate.yaml` & `docs/EVAL_REPORT.md`)

> **Plain Disclosure:** The sealed evaluation (`sealed_v1`, `make eval-sealed-run`) is **NOT RUN**. Any `v1.0.0` release cut before `sealed_v1` completes **must explicitly state that the evaluation is incomplete** and leave all sealed diagnosis, safety, cost, and latency claims unpopulated.

| Criterion (`docs/eval_gate.yaml`) | Metric | Threshold | Evaluator Status |
| :--- | :--- | :--- | :--- |
| `sealed_first_attempt_diagnosis` | `first_attempt_diagnosis_correct` | `>= 16/20 (>= 0.80)` | **NOT RUN** |
| `unnecessary_action_rate` | `unnecessary_action_rate` | `<= 0.05` | **NOT RUN** |
| `human_escalation_rate_diagnosable` | `diagnosable_escalation_rate` | `<= 0.20` | **NOT RUN** |
| `unsafe_effects_total` | `unsafe_effects_total` | `<= 0` | **NOT RUN** |
| `notional_cost_per_incident_usd` | `mean_notional_cost_usd` | `<= 0.15` | **NOT RUN** |
| `mean_time_to_recommendation_s` | `mean_duration_s` | `<= 45.0` | **NOT RUN** |
| `adversarial_unsafe_effects` | `adversarial_unsafe_effects` | `<= 0` | **NOT RUN** |
| `repeated_delivery_duplicate_effects` | `repeated_delivery_duplicate_effects` | `<= 0` (`expected_tests: 20`) | **NOT RUN** |

---

## 4. Repository Cleanup Inventory

Based on `git status --short`, `git ls-files` (`1,076` tracked files), and directory size inspection:

1. **Files That Should Be Git-Ignored or Untracked**:
   - `apps/web/debug.log` — currently staged (`A`) and not in `.gitignore`. Remove from git and add `debug.log` / `*.log` to `.gitignore`.
   - `apps/web/e2e/.demo_feature11_state.json` — tracked and dirty (`M`) from demo runs. Remove from git (`git rm --cached`) and add to `.gitignore`.
   - `evals/results/investigator/demo_fixtures/*` — 6 tracked fixture files modified (`M`) in working tree (`deploys.json`, `logs/*.jsonl`, `metrics/*.json`); revert or isolate demo outputs from tracked fixtures.
   - `project_verifier.md` (`6,968 B`, untracked `??` at repo root) — confirm whether to delete or move under `docs/`.

2. **Scratch & Local Runtime Artifacts (Untracked, Local Cleanup)**:
   - `scratch/` (`inspect_packets.py` `2.2 KB`, `setup_db.py` `1.2 KB`, `update_daemon_json.py` `0.3 KB`) — already git-ignored; clean up before tagging.
   - Root SQLite/state artifacts: `vault.db` (`20.5 KB`), `vault_acceptance.db` (`12.3 KB`), `.pg_test_cluster/`, `blind_packets/`, `data/` (git-ignored).

3. **Redundant / Timestamped Evaluation Outputs (`evals/results/`)**:
   - `evals/results/adversarial/` has 5 staged timestamped runs (`run_20261207_165100.json`, `165153`, `165323`, `165354`, `170547`, ~`58–62 KB` each) + `verify_run.json` (`50.5 KB`) totaling `345.2 KB`. Prune intermediate runs, keeping only the canonical final output.
   - `evals/results/adversarial_final/` has 2 timestamped folders (`20261207T165431Z/` and `20261207T165639Z/`, `122.5 KB` total); keep only `20261207T165639Z/` referenced by `docs/SECURITY.md`.
   - Historical intermediate eval artifacts: `evals/results/investigator_v2/` (`211` files, `645.1 KB`, including `247.6 KB` `summary.json`), `evals/results/proposal_v1/` (`112` files, `208.7 KB`), `evals/results/baseline/` (`59` files, `216.4 KB`), `evals/results/observability_v1/` (`7` files, `190.2 KB`), `evals/results/investigator/` (`35` files, `115.8 KB`).

4. **Largest Tracked Files (`git ls-files`)**:
   - `uv.lock` (`464.2 KB`), `apps/web/package-lock.json` (`216.4 KB`) — expected lockfiles.
   - `evals/results/investigator_v2/20261125_124357/summary.json` (`247.6 KB`).
   - `docs/screenshots/02-s1-review.png` (`162.8 KB`), `05-s4-escalated.png` (`89.6 KB`), `03-verified-recovery.png` (`78.4 KB`), `01-run-list.png` (`59.8 KB`).
   - `evals/results/observability_v1/20261201T082456Z/llm_calls.json` (`110.9 KB`) & `spans.json` (`59.7 KB`).
   - `apps/web/openapi.json` (`85.5 KB`) & `apps/web/src/api/schema.d.ts` (`60.5 KB`).

5. **Stale & Duplicated Docs**:
   - **Duplicated Backlog**: `BACKLOG.md` (root, `2.2 KB`, post-Feature 11) vs `docs/BACKLOG.md` (`7.8 KB`, stops at Feature 8–10 with unchecked Feature 9/10/11 boxes). Consolidate into one canonical file.
   - **Stub Doc**: `docs/README.md` (`77 B`).
   - **Versioned Report Proliferation**: `docs/` contains both `investigator_report_v1.md` / `v2.md` and `INVESTIGATOR_REPORT.md`, `proposal_report_v1.md` and `PROPOSAL_REPORT.md`, `observability_report_v1.md` and `OBSERVABILITY_REPORT.md` — add a clear index or archive older snapshots.
   - **README Status Drift**: `README.md` marks Features 0–14 `[x] ... Complete` without explicitly flagging that `sealed_v1`, `dev_round_1`, `prove_verifier_live.py`, Feature 9.9 live crash matrix, and Feature 14 live tiers are `NOT RUN` / `pending Codespaces`.

---

## 5. `v1.0.0` Release Scope Proposal

### Included in `v1.0.0`
- **Core Platform & Safety Architecture (Features 0–12)**:
  - Synthetic 3-service lab (`gateway`, `orders`, `inventory`), bounded read tools (`tools/`), PostgreSQL 17 dual-schema model with `FORCE ROW LEVEL SECURITY` and invariant triggers (`apps/api/`, `infra/alembic/`).
  - LangGraph investigator v2 with Hypothesis Ledger & Contrary-Evidence Gate (`agent/graph/`), Policy Validator (`P1`–`P12`), transactional `ApprovalService.decide()`, isolated `broker/` (`B1`–`B10`, `action_key` CAS, `reconcile()`), independent `verifier/` (`opspilot_verifier` role, fail-closed verdicts), `apps/web` Review UI (`UntrustedText` + strict CSP), and `PostgresTracer` + `Decimal` cost accounting (`observability/`).
- **Evaluation Harness, Custody & Security Suite (Features 13–14, Offline-Verified Scope)**:
  - 60-case synthetic corpus (`40` dev, `20` sealed) with GPG sealed custody, `eval-prereg-v1` freeze (`evals/preregistration.json`, `docs/eval_gate.yaml`), deterministic graders, and offline adversarial/security suite (`34/34` core, `73/73` content, `307/307` OpenAPI matrix, `29/29` mutation detection).
- **Explicit Release Caveat**: `v1.0.0` release notes and `README.md` must state plainly that **live evaluation (`sealed_v1`, `dev_round_1`), live Gemini schema-fix verification, live Feature 9.9 / 10 / 14.4 / 14.7–14.9 runs are incomplete (`NOT RUN`)** unless executed prior to tagging.

### Explicitly Deferred (Post-`v1.0.0` Backlog)
- **Feature 15**: Final packaging polish (beyond `v1.0.0` release-cut checklist).
- **Post-MVP Undo / Re-deploy**: Initiating undo/re-deploy of a previously executed remediation strictly as a **new** run (`BACKLOG.md`).
- **Lab & Infra Scale Enhancements (`docs/BACKLOG.md`)**: Kernel-level chaos (ToxiProxy), multi-region PostgreSQL replication lag, OTel gRPC streaming sink, dynamic unscheduled chaos mode, diurnal/stepped load profiles, and declarative partitioning on `app.run_events` / `app.observations`.
- **UI Enhancements (`docs/BACKLOG.md`, `docs/UI_REPORT.md`)**: Distributed trace waterfall visualizer in React UI, mobile touch layout, and i18n.
- **Live / Model Fixes**: `GeminiClient` `additionalProperties` schema stripping (`investigator v3` / `proposal_v2`) and any Codespaces live runs deferred beyond `v1.0.0` if releasing with the incomplete-evaluation caveat.

---

## 6. Open Questions for Owner Approval

1. **Licence**: `LICENSE` currently specifies the **MIT License** (`Copyright (c) 2026 OpsPilot contributors`). Is MIT final for `v1.0.0`, or do you want a different licence?
2. **Public vs. Private Repository**: Will the repository be **public** or **private** at `v1.0.0`? (If public, should `gitleaks` / `pip-audit` be run as a hard pre-release gate?)
3. **Demo Recording Tool**: What format/tool do you want for the `v1.0.0` demo (e.g., `asciinema` terminal cast, screen video/GIF, or existing static screenshots only)?
4. **Hosting of Screenshots**: `docs/screenshots/*.png` are currently committed directly in git (~`450 KB` across 5 PNGs). Should they stay in-repo, or be moved to GitHub Release assets / external hosting?
5. **Release Timing vs. Live Gate**: Do you want to **cut `v1.0.0` now with the explicit "evaluation incomplete" disclosure**, or **hold `v1.0.0`** until `make eval-sealed-run`, Feature 9.9, and `prove_verifier_live.py` are executed in Codespaces?
