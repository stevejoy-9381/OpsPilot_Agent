# Changelog

All notable changes to OpsPilot are documented in this file.

## [1.0.0] — Release Blocked (Draft)

> **Status:** Not yet tagged (`v1.0.0` blocked by `make test-all-offline` failures in `ruff`, `mypy`, and Postgres-dependent pytest cases without `make db-up`; `sealed_v1` evaluation is also `NOT RUN`).

### Features Included (Features 0–14)
- **Feature 0–2 (Foundation, Synthetic Lab & Bounded Read Tools):** 3-service Docker Compose lab (`gateway`, `orders`, `inventory`), Prometheus + OTel JSONL telemetry, `lab.loadgen`, read-only tools (`get_metrics`, `search_logs`, `get_trace`, `list_deploys`, `get_deploy_diff`) with `<untrusted_data>` quarantine and `[REDACTED:<type>]` secret redaction.
- **Feature 3–4 (Baselines & PostgreSQL Core):** B0/B1/B2 baseline ladder (`S1`–`S5`), PostgreSQL 17 dual-schema model (`app` + `checkpoints`) with `FORCE ROW LEVEL SECURITY`, invariant triggers, Argon2id/cookie/CSRF auth, and SSE `/runs/{id}/events`.
- **Feature 5–7 (Investigator v2, Hypothesis Ledger & Policy Validator):** LangGraph investigator loop (`<= 8` calls), immutable Hypothesis Ledger (`<= 4` hypotheses), Contrary-Evidence Gate, and deterministic `PolicyValidator` (`P1`–`P12`).
- **Feature 8–10 (Approval, Isolated Broker & Recovery Verifier):** Transactional `ApprovalService.decide()` (`plan_hash` + `If-Match` + `Idempotency-Key`), `PostgresSaver` durable interrupt/resume, isolated `broker/` (`B1`–`B10`, `action_key` CAS, `reconcile()`), and independent `verifier/` (`opspilot_verifier` role, `POST /checkout` probe, rolling PromQL checks).
- **Feature 11–12 (Review UI & Observability):** React 18 + Vite 6 + TypeScript Review UI (`UntrustedText`, strict CSP, `axe-core`, Playwright E2E), `PostgresTracer`, and `Decimal` cost accounting (`config/prices.yaml`).
- **Feature 13–14 (Evaluation Custody & Adversarial Suite):** `60`-case corpus (`40` dev, `20` sealed, `12` held-out template hashes), `eval-prereg-v1` freeze, offline adversarial suite (`34/34` core, `73/73` content, `307/307` OpenAPI matrix, `13/13` flow, `5/5` fail-closed, `125/125` property, `29/29` mutation detection).
- **Release Readiness & Docs:** `make doctor`, `make demo-offline`, `make demo-lab`, `make test-all-offline`, `make demo-record`, `docs/architecture.md`, `docs/RESULTS_SUMMARY.md`, `docs/GETTING_STARTED.md`, `docs/CI_GUIDE.md`, `docs/FAQ.md`, `scripts/verify_claims.py`, `scripts/check_docs_links.py`.

### Known Limits
- **Evaluation Incomplete:** `sealed_v1` (`make eval-sealed-run`), `dev_round_1`, live recovery subset, Feature 9.9 crash matrix / 20-repeat, `prove_verifier_live.py`, and Feature 14 live tiers (`14.4`, `14.7`–`14.9`) are **`NOT RUN`** (`docs/PENDING_LIVE.md`).
- **Synthetic Lab Only:** Simulated in-process deploys/restarts against `gateway`, `orders`, and `inventory`; not a production SRE replacement.
- **Single Model & Small Sealed Set:** Pre-registered for `gemini-3.5-flash` only (`n=20` sealed cases).
- **Shared Lab Network Listener:** `/admin/*` endpoints are auth-blocked (`HTTP 401`/`403`) rather than network-unreachable inside `lab`.
