# OpsPilot Backlog

This document tracks post-Feature 11 implementation milestones.

- [x] **Feature 10: Independent Outcome Verification (`verifier/` & `evals/`)**
  - Deterministic criteria (`verifier/criteria.py`, `verifier/evaluator.py`), Prometheus/scripted metrics (`verifier/metrics.py`), synthetic gateway probe (`verifier/probe.py`), and fenced worker (`verifier/main.py`).
  - Persists `app.verification_results` and append-only `app.verification_samples`; transitions `verifying -> completed` (`verified_recovery`) or `escalated` / `failed`.
- [x] **Feature 11: Review UI (`apps/web`)**
  - Fact-driven Review UI consuming `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/events` (SSE), `GET /runs/{id}/evidence`, `GET /plans/{id}/review`, `POST /plans/{id}/decisions` (with `If-Match`, `Idempotency-Key`, CSRF), `GET /plans/{id}/decision`, and `GET /runs/{id}/verification`.
  - Enforces `UntrustedText` quarantine, CSP/security headers, `axe-core` accessibility checks, and Chromium Playwright E2E coverage.
- [x] **Feature 12: Tracing, Telemetry & Cost Accounting**
  - End-to-end OpenTelemetry correlation across API, worker, broker, and verifier, plus per-run token/cost attribution.
- [x] **Feature 13: Full 60-Case Sealed Benchmark Evaluation**
  - 60-case corpus (`40` dev, `20` sealed), GPG sealed custody, `eval-prereg-v1` freeze, offline runner, deterministic grader, robustness & live-recovery harnesses, reproducible Makefile/CI commands, and claims-verified `docs/EVAL_REPORT.md`.
- [x] **Feature 14: End-to-End Adversarial Suite**
  - Cross-boundary security, prompt-injection, approval-bypass, access-control matrix, control-mutation detection (`29/29` offline), and hygiene checks ([docs/SECURITY.md](docs/SECURITY.md), [docs/security_hygiene_report.md](docs/security_hygiene_report.md)).
- [ ] **Feature 15: Final Packaging & Release Hardening**
  - Final documentation polish, release packaging, and end-to-end verification checklist.
- [ ] **Post-MVP: Undo / Re-deploy Remediation as a NEW Run**
  - Initiate undo / re-deploy of a previously executed action strictly as a **new** investigation/proposal run (never mutating completed runs or historical approvals/executions).
