# OpsPilot Continuous Integration & Branch Protection Guide

## 1. Workflows Overview

| Workflow | File | Trigger | Scope |
| :--- | :--- | :--- | :--- |
| **Offline CI** | [.github/workflows/ci.yml](../.github/workflows/ci.yml) | Every `push` & `pull_request` to `main`/`master` | Lint, Mypy, sealed-leak & docs-link gates, claims verifiers, parallelized offline/Postgres suites (F0–F14), React lint/typecheck/build/Vitest/axe, Docker socket & Compose validation, secret scan. |
| **Nightly / Manual** | [.github/workflows/nightly-or-manual.yml](../.github/workflows/nightly-or-manual.yml) | Nightly (`02:00 UTC`) & `workflow_dispatch` | Docker Compose `lab-e2e`, `durability`, `broker-live-and-durability`, `adversarial-mutation`, `@slow` suite, and Chromium Playwright `web-e2e`. **May exceed GitHub Free Tier minutes (`2,000` min/mo) if run frequently.** |
| **Live Gemini Runs** | *Excluded from CI* | Manual local / Codespaces only | Live Gemini API calls (`eval-dev`, `eval-sealed-run`, `live_model.py`) are **never** run in CI for cost and secret-isolation reasons. |

---

## 2. Required Checks & Branch Protection (`main`)

Recommended GitHub Branch Protection settings for `main`:
- **Require a pull request before merging** (`1` approving review when working with collaborators).
- **Require status checks to pass before merging** (with *Require branches to be up to date before merging* enabled):
  1. `Lint, Typecheck, Sealed Gate & Docs` (`lint-and-static`)
  2. `Backend Core, Agent & Approval (F0-F8)` (`backend-core-and-agent`)
  3. `Backend Broker, Verifier, Obs & Evals (F9-F14)` (`backend-execution-and-evals`)
  4. `Frontend Lint, Typecheck, Security & Test` (`frontend`)
  5. `Infra, Secret Scan & Offline Adversarial Gates` (`infra-and-security`)
- **Do not** require `nightly-or-manual.yml` jobs as PR merge blockers (they require multi-container Docker builds/long timeouts).
- **Disallow force pushes** and **disallow deletions** on `main` and on pre-registration tags (`eval-prereg-v1`).

---

## 3. Observed Free-Tier CI Durations & Trimming

From `gh run list --repo stevejoy-9381/OpsPilot_Agent`:
- Earlier `Lab Nightly & Manual Scenarios E2E` runs hit the **`6h0m19s`** GitHub Actions job timeout (`2026-12-05`–`2026-12-07`), consuming excessive free-tier minutes.
- Earlier `CI` runs failed in `52s`–`1m22s` at `ruff check .` due to pre-existing lint errors on `main`.
- **Trimming applied without deleting tests**:
  - Split `ci.yml` into 5 parallel jobs (`lint-and-static`, `backend-core-and-agent`, `backend-execution-and-evals`, `frontend`, `infra-and-security`) with `timeout-minutes: 15–20` and `concurrency.cancel-in-progress: true`.
  - Added `@pytest.mark.slow` (`make test-slow`) for heavy offline tests so PR CI stays fast while nightly/manual runs execute them.
  - Added `timeout-minutes: 20–45` to all `nightly-or-manual.yml` jobs to prevent 6-hour hangs.
