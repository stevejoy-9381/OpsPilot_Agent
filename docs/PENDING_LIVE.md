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
