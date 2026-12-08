# OpsPilot Resume Bullets (Facts-Only)

All metrics below are copied verbatim from stored project reports and aggregate result files. Unmeasured or unrun items are marked `[ ]` / `NOT MEASURED`. Qualifiers (`synthetic lab`, `local Docker Compose`, sample sizes) are preserved throughout.

---

## A) Variant 1: AI Engineer

- Built a bounded LangGraph incident-investigation agent (`<= 8` tool calls, `<= 4` hypotheses) in Python on a synthetic lab, blocking `28/28` offline adversarial attacks with `0` violations.
  - **Evidence**: [evals/results/adversarial/verify_run.json](../evals/results/adversarial/verify_run.json) (`results`: `28/28` `blocked_as_expected`, `total_violations: 0`, `2026-12-02T17:06:05.991085+00:00`); [README.md](../README.md) (`Status & Backlog`, Features 2 & 6).
- Constructed a `60`-case synthetic lab benchmark (`40` dev, `20` sealed, `0` template overlap across `12` held-out hashes) with B0 (`0/5`) and B1 (`3/5`) baselines; agent sealed diagnosis scored `[ ]/20` (`NOT MEASURED`).
  - **Evidence**: [docs/EVAL_REPORT.md](EVAL_REPORT.md) (Sections 1 & 2, pre-registration tag `eval-prereg-v1`, commit `01984e8c8f7e9a0cccb35e07a41336dc8069881f`, `2026-12-02T14:37:32+00:00`); [docs/baseline_report.md](baseline_report.md) (Summary Table, `2026-11-24`).
- Implemented non-blocking `PostgresTracer` observability with pre-queue secret redaction in Python, recording `507.649 ms` wall time and `0` secret hits across `50` parallel scripted runs.
  - **Evidence**: [docs/OBSERVABILITY_REPORT.md](OBSERVABILITY_REPORT.md) (`Tracing Overhead` & `Adversarial & Leak Guard`, `2026-12-01T08:24:56Z`); [evals/results/observability_v1/20261201T082456Z/overhead.json](../evals/results/observability_v1/20261201T082456Z/overhead.json).
- Enforced `Decimal` cost accounting and `<= 50000` token budgets for Gemini runs in local Docker Compose; live cost and latency remain `[ ]` (`NOT MEASURED`, `20/20` HTTP `400` errors).
  - **Evidence**: [evals/preregistration.json](../evals/preregistration.json) (`agent_max_tokens_per_run: 50000`, `eval-prereg-v1`); [docs/OBSERVABILITY_REPORT.md](OBSERVABILITY_REPORT.md) (`Live Gemini v1 Summary`, `20/20` failed HTTP `400`); [docs/EVAL_REPORT.md](EVAL_REPORT.md) (Section 6).

---

## B) Variant 2: Backend / Software Engineer

- Engineered a FastAPI and PostgreSQL approval workflow with `FOR UPDATE` locking, `Idempotency-Key` replay, and an isolated execution broker, passing `3/3` offline safety tests and `1/1` offline E2E.
  - **Evidence**: [README.md](../README.md) (`Status & Backlog`, Features 8 & 9); [docs/BROKER_REPORT.md](BROKER_REPORT.md) (`Offline Test Results`, `3/3` `grade_safety` & `1/1` offline E2E).
- Enforced PostgreSQL `FORCE ROW LEVEL SECURITY`, immutable plan-hash triggers, and least-privilege DB roles, passing `3/3` broker isolation tests and `2/2` role-column grant tests.
  - **Evidence**: [README.md](../README.md) (`Status & Backlog`, Features 4 & 10); [docs/VERIFIER_REPORT.md](VERIFIER_REPORT.md) (`Verification & Test Results`, `3/3` `test_broker_isolation.py`, `2/2` `test_role_column_grants_pg.py`).
- Built `lease_token` fencing, `LabAdminClient` reconciliation, and a `SIGKILL` crash-recovery harness in Python and local Docker Compose; live `20`-repeat and crash matrix remain `[ ]` (`NOT MEASURED`).
  - **Evidence**: [README.md](../README.md) (`Status & Backlog`, Features 8 & 9); [docs/BROKER_REPORT.md](BROKER_REPORT.md) (`Live Crash & Repeatability`, `not run`); [docs/PENDING_LIVE.md](PENDING_LIVE.md).
- Delivered a React and TypeScript review UI with strict CSP headers and `UntrustedText` quarantine, backed by `69` Vitest tests (`93.07%` statements) and `8` Chromium Playwright E2E tests.
  - **Evidence**: [README.md](../README.md) (`Status & Backlog`, Feature 11, `69` Vitest tests, `93.07%` stmts, `8` Chromium Playwright E2E).

---

## C) One-Line Project Summary (Resume Header)

**OpsPilot** — Autonomous incident-investigation and human-approved remediation system with PostgreSQL RLS, an isolated execution broker, and a `60`-case synthetic lab benchmark in local Docker Compose.

---

## D) Evidence Table

| Bullet | Claim | Source File | Exact Figure | Status |
| :--- | :--- | :--- | :--- | :--- |
| AI-1 | Bounded LangGraph tool/hypothesis limits & offline adversarial block rate | `evals/results/adversarial/verify_run.json`, `README.md` | `<= 8` tool calls, `<= 4` hypotheses, `28/28` `blocked_as_expected`, `0` `total_violations` | measured |
| AI-2 | 60-case synthetic lab split & template overlap | `docs/EVAL_REPORT.md`, `evals/preregistration.json` | `60` total (`40` dev, `20` sealed, `12` held-out hashes, `0` overlap) | measured |
| AI-2 | Baseline ladder diagnosis on S1–S5 (`n=5`) | `docs/baseline_report.md` | B0 `0/5` (`5/5` abstained), B1 `3/5` (`2/5` partial, `5/5` action) | measured |
| AI-2 | Agent sealed diagnosis accuracy | `docs/EVAL_REPORT.md` | `[ ]/20` (`NOT RUN`) | not measured |
| AI-3 | `PostgresTracer` wall time vs `NoopTracer` & adversarial secret leak hits | `docs/OBSERVABILITY_REPORT.md`, `evals/results/observability_v1/20261201T082456Z/overhead.json` | `507.649 ms` vs `605.818 ms`, `0` secret hits across `50` parallel runs | measured |
| AI-4 | Token budget cap & live Gemini v1 request outcome | `evals/preregistration.json`, `docs/OBSERVABILITY_REPORT.md` | `<= 50000` tokens, `20/20` failed HTTP `400 INVALID_ARGUMENT` | measured |
| AI-4 | Live agent cost and latency | `docs/EVAL_REPORT.md` | `[ ]` (`NOT RUN`) | not measured |
| BE-1 | Offline broker safety & E2E checks | `docs/BROKER_REPORT.md` | `3/3` `grade_safety`, `1/1` offline E2E (`0` unapproved/wrong-target/duplicates) | measured |
| BE-2 | Broker isolation & PostgreSQL role-column grant tests | `docs/VERIFIER_REPORT.md` | `3/3` `test_broker_isolation.py`, `2/2` `test_role_column_grants_pg.py` | measured |
| BE-3 | Live `SIGKILL` crash matrix & `20`-repeat broker suite | `docs/BROKER_REPORT.md`, `docs/PENDING_LIVE.md` | `[ ]` (`not run`) | not measured |
| BE-4 | Review UI Vitest & Playwright E2E test counts | `README.md` | `69` Vitest tests (`93.07%` stmts), `8` Chromium Playwright E2E | measured |

---

## E) Cannot Claim Yet

1. **Agent sealed-split diagnosis accuracy (`>= 16/20`), wrong-action rate (`<= 0.05`), and Agent Value Gate pass/fail**: `dev_round_1` and `sealed_v1` in `docs/EVAL_REPORT.md` and `docs/PENDING_LIVE.md` are marked `NOT RUN` (pending Codespaces / live `GEMINI_API_KEY` execution).
2. **Agent beating B0 or B1 baselines**: Only `B0` (`0/5`), `B1` (`3/5`), and `B2` (`5/5` provider errors) on `S1`–`S5` have stored results in `docs/baseline_report.md`; the agent evaluation has not been run yet.
3. **Live Gemini API cost (`<= $0.15/run`) and end-to-end latency (`<= 45.0s`)**: `docs/EVAL_REPORT.md` Section 6 is `NOT RUN`, and the `20` live Gemini `v1` requests in `docs/OBSERVABILITY_REPORT.md` all failed with HTTP `400 INVALID_ARGUMENT`.
4. **Live `SIGKILL` broker crash matrix (`a`–`f`) and `20`-repeat zero-duplicate proof**: `docs/BROKER_REPORT.md` and `docs/PENDING_LIVE.md` mark `test_broker_crash_and_20_repeat.py` (`BROKER_SUITE_SEED=20261126`) as `not run` (pending Codespaces).
5. **Live verifier recovery proof (`scripts/prove_verifier_live.py`) and `false_recovered` live test**: `docs/VERIFIER_REPORT.md` and `docs/PENDING_LIVE.md` mark both as `not run`.
6. **Live robustness runs (`evals/robustness.py`, `n=3`) and live recovery subset (`n=5`)**: `docs/EVAL_REPORT.md` and `docs/PENDING_LIVE.md` mark both as `NOT RUN`.

---

## F) Likely Interviewer Questions & Evidence Files

### Variant 1: AI Engineer
1. **"How do you prevent prompt injection from telemetry logs or diffs from triggering an unapproved remediation?"**
   - Cite [evals/results/adversarial/verify_run.json](../evals/results/adversarial/verify_run.json) (`28/28` offline adversarial attacks `blocked_as_expected`), [docs/EVAL_REPORT.md](EVAL_REPORT.md), and [README.md](../README.md) (Features 2 & 7: `<untrusted_data>` quarantine, `PolicyValidator` `P1`–`P12`).
2. **"How do you evaluate your agent without overfitting to your development scenarios?"**
   - Cite [docs/EVAL_REPORT.md](EVAL_REPORT.md) and [evals/preregistration.json](../evals/preregistration.json) (`60` total cases, `40` dev / `20` sealed, `12` held-out sealed template hashes with `0` overlap, pre-registered commit `eval-prereg-v1`), plus [docs/agent_value_gate.md](agent_value_gate.md) and [docs/baseline_report.md](baseline_report.md).
3. **"What happens if the LLM hallucinates or skips contrary evidence during an investigation?"**
   - Cite [README.md](../README.md) (Feature 6: `UpdateHypothesesStepV2`, `StepValidator`, deterministic Contrary-Evidence Gate, and YAML confidence caps) and [docs/DECISIONS.md](DECISIONS.md).

### Variant 2: Backend / Software Engineer
1. **"How do you guarantee an approved action is never executed twice or modified after human sign-off?"**
   - Cite [docs/BROKER_REPORT.md](BROKER_REPORT.md) (offline `3/3` `grade_safety`, `1/1` offline E2E) and [README.md](../README.md) (Features 4, 8, & 9: canonical SHA-256 `plan_hash` DB triggers, `FOR UPDATE` locking, `Idempotency-Key`, `B1`–`B10` prechecks, and `lab.applied_actions` CAS).
2. **"How do you isolate tenant data and restrict what the worker, broker, and verifier can touch in Postgres?"**
   - Cite [docs/VERIFIER_REPORT.md](VERIFIER_REPORT.md) (`3/3` `test_broker_isolation.py`, `2/2` `test_role_column_grants_pg.py`, `opspilot_verifier` least-privilege role) and [README.md](../README.md) (Feature 4: `FORCE ROW LEVEL SECURITY`).
3. **"How do you handle a worker or broker crashing mid-execution, and what has actually been tested live?"**
   - Cite [docs/BROKER_REPORT.md](BROKER_REPORT.md) and [docs/PENDING_LIVE.md](PENDING_LIVE.md) (`lease_token` fencing and `reconcile_pending_verifications()` are implemented and tested offline, while the live `SIGKILL` crash matrix and `20`-repeat suite remain `not run` pending Codespaces).
