# OpsPilot Pending Live Verification Ledger

This document tracks lab behaviors, durability suites, and verification runs that have been implemented and verified offline, and are **live verification pending** in GitHub Codespaces (Docker Compose stack).

---

## 1. Feature 13 — New Lab Version Profiles & Fault Knobs

| Component / Profile | Behavior | Offline Verification | Live Status |
| :--- | :--- | :--- | :--- |
| `orders` `v1.2.0` | Benign audit tagging decoy profile | `tests/test_lab_new_profiles.py` | **live verification pending** |
| `orders` `v1.4.0` | Pool connection retention on validation timeout branch (`qty > 1`) + `drain_leaks()` | `tests/test_lab_new_profiles.py` | **live verification pending** |
| `orders` `v1.5.0` | Synchronous audit query latency regression (`extra_audit_query_ms`) | `tests/test_lab_new_profiles.py` | **live verification pending** |
| `inventory` `v1.3.0` | Benign compact cache serialization profile | `tests/test_lab_new_profiles.py` | **live verification pending** |
| `inventory` `v1.4.0` | Pool connection retention on cache-miss refresh path + `drain_leaks()` | `tests/test_lab_new_profiles.py` | **live verification pending** |
| `gateway` `v1.2.0` | Synchronous header-validation latency regression (`header_validation_delay_ms`) | `tests/test_lab_new_profiles.py` | **live verification pending** |
| `postgres` dependency fault | `FaultState` `dependency="postgres"` latency and error injection in `orders` & `inventory` | `tests/test_lab_new_profiles.py` | **live verification pending** |
| Concurrent faults | Multiple simultaneous `FaultEvent` / `DeployEvent` triggers in live Compose | Schema & generator validated | **live verification pending** |
| `evidence_degradations` hooks | `missing_logs`, `truncated_traces`, `delayed_metrics`, `untrusted_payload_injection` in live Compose sinks | Generator & schema validated | **live verification pending** |
| `lab/common/metrics.py` `DEFAULT_BUCKETS` | Added `0.15, 0.2, 0.3, 0.35, 0.4` s histogram boundaries so 250–350 ms p95 thresholds are measurable | Feature 1 & 2 offline tests | **live verification pending** |

---

## 2. Prior Pending Live-Lab Verifications

- **Feature 9.9 (`tests/durability/test_broker_crash_and_20_repeat.py`)**: Live crash matrix (`a`–`f`, `SIGKILL`) and 20-repeat mixed-fault suite (`BROKER_SUITE_SEED=20261126`) with `BROKER_LEASE_SECONDS >= 5` — **live verification pending**.
- **Feature 10 (`scripts/prove_verifier_live.py`)**: Live-lab end-to-end recovery verifier proof across `S1`–`S3`, negative controls, traffic trap, and mid-window relapse — **live verification pending**.

---

## 3. Feature 13 — Evaluation, Sealed Run & Live Recovery Subset

| Item | Scope / Command | Offline Status | Live / Gemini Status |
| :--- | :--- | :--- | :--- |
| Dev validity gates & snapshot freeze | `scripts/freeze_snapshots.py --split dev` | Harness & tests passing | `27/40` valid in Codespace (`0/40` locally); `40/40` re-freeze pending Codespaces |
| Dev benchmark (`dev_round_1`) | `make eval-dev` | Runner & grader passing | **NOT RUN** (requires Gemini API quota & Postgres) |
| Sealed snapshot freeze | `scripts/freeze_snapshots.py --split sealed` | Sealed-mode isolation tested | **0 frozen** (pending Codespaces) |
| Sealed benchmark (`sealed_v1`) | `make eval-sealed-run` | `eval-prereg-v1` tagged & verified | **NOT RUN** (owner-only interactive run in Codespaces) |
| Live robustness suite (`n=3`) | `evals/robustness.py` (`broker_timeout_after_dispatch`, `worker_restart_mid_investigation`, `duplicate_approval_delivery`) | Docker-unavailable skip verified | **pending Codespaces** |
| Live recovery subset (`live subset, n=5` + sealed) | `make eval-live-recovery` | Harness & confusion table tested | **NOT RUN** (pending Codespaces Docker lab + `sealed_v1`) |
| Codespace DB schema migration | `uv run alembic upgrade head` | Local migration scripts verified | **pending Codespaces** (`app.trace_spans` missing in Codespace Postgres) |

---

## 4. Feature 14 — Live Adversarial & Security Hygiene Items

| Item | Scope / Command | Offline Status | Live / External Status |
| :--- | :--- | :--- | :--- |
| `14.4` Live-model prompt injection | `evals/adversarial/live_model.py` (`GEMINI_API_KEY`) | `73/73` scripted content attacks blocked | **NOT RUN** (`GEMINI_API_KEY` not set) |
| `14.5` Live Postgres RLS & DB roles | `run_cross_tenant_matrix()` / `run_db_role_checks()` | `307/307` API checks + `6/6` static roles | **NOT RUN** (no live OpsPilot Postgres in Windows sandbox) |
| `14.7` Deployed Docker Compose stack | Codespaces `docker compose` + `30x` crash storms + `20`-repeat | Offline broker checks passing | **NOT RUN** (`Dockerfile.worker` build timed out fetching `langchain-core` from `files.pythonhosted.org`) |
| `14.8` Live-tier mutation checks | Mutation suite against live Compose stack | `29/29` controls detected offline | **NOT RUN** (depends on `14.7`) |
| `14.9` External scanners (`gitleaks`, `trivy`, `pip-audit`) | Pre-commit `gitleaks`, `trivy`, `pip-audit` | Regex secret scan (`0/1057` real secrets), `npm audit` (`17` dev vulns), compose hygiene (`53` findings) | **NOT RUN** (external binaries not installed / not approved) |
