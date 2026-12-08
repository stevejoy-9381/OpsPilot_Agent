# OpsPilot STAR Stories (From Repo History & Reports)

All three stories are grounded strictly in committed git history and project reports.

---

## Story 1: Catching a Hidden Transitive Import Across Trust Boundaries
- **Situation:** `agent/` and `verifier/` must never transitively import `tools.read.backends.factory` or repository modules that violate container isolation (`Dockerfile.broker` / `Dockerfile.verifier` ship narrow dependency subsets).
- **Task:** Ensure `broker/` and `verifier/` build and run in isolated containers with minimal dependencies and zero unintended imports.
- **Action:** Refactored `apps/api/repositories/__init__.py` to lazy-load modules and added a transitive import-graph test (commit `2405f35`), and extracted `PROMQL_TEMPLATES` into `shared/promql.py` so `verifier/metrics.py` stopped transitively importing `tools.read.backends.factory` ([VERIFIER_REPORT.md](../VERIFIER_REPORT.md) §7.1).
- **Result:** `broker` and `verifier` containers built cleanly (`Dockerfile.broker`, `Dockerfile.verifier`), passed `make test-isolation` (`2/2` broker, `3/3` verifier), and stay protected in CI by import-graph tests.

## Story 2: Stopping & Reporting a Live Crash-Matrix Failure Honestly
- **Situation:** Feature 9.9 required running the `SIGKILL` crash matrix (`a`–`f`) and `20`-repeat mixed-fault suite (`tests/durability/test_broker_crash_and_20_repeat.py`) in Codespaces before closing Feature 9.
- **Task:** Verify broker crash recovery end-to-end against real PostgreSQL and Docker Compose.
- **Action:** During the Codespace run, `_spawn_broker` passed `BROKER_LEASE_SECONDS="2"`, which `BrokerSettings` rejected (`>= 5` required, exiting `rc=1` at crash point `a`). Instead of patching numbers silently or claiming partial success, we captured exit status/stdout (`25e3a50`), tore down the stack, and recorded all `6` crash points and the `20`-repeat suite as `not run` in [BROKER_REPORT.md](../BROKER_REPORT.md) §5 and [PENDING_LIVE.md](../PENDING_LIVE.md) §2.
- **Result:** Preserved strict claims integrity (`grade_safety` `3/3` and `1/1` offline E2E reported honestly; live crash matrix flagged as pending Codespaces re-run with `BROKER_LEASE_SECONDS >= 5`).

## Story 3: Documenting the Shared-Network `/admin/*` Limitation Rather Than Hiding It
- **Situation:** In `infra/docker-compose.lab.yml`, `gateway`, `orders`, and `inventory` expose both business endpoints (`/checkout`) and `/admin/*` endpoints on port `:8000` over the shared `lab` network.
- **Task:** Verify container isolation for `verifier` and `worker` and document the actual reachability posture.
- **Action:** Measured real container-to-container reachability in Codespaces via `tests/test_broker_isolation.py` (`3/3` passed for `verifier`), confirming `/admin/state` returned `HTTP 401` (`BLOCKED_AUTH`) rather than a network error (`BLOCKED_NET`). Recorded this explicitly in [VERIFIER_REPORT.md](../VERIFIER_REPORT.md) §5 & §7.1, [SECURITY.md](../SECURITY.md) §3, and [DECISIONS.md](../DECISIONS.md) ADR-009.
- **Result:** Reviewers and security audits see the exact distinction between auth-blocked (`HTTP 401`) and network-unreachable (`opspilot_broker` / `controller`), with zero overstated isolation claims.
