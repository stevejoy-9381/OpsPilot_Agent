# OpsPilot Interview Prep (60-Second Answers & Limits)

Every answer below cites stored evidence and states measured limits plainly.

---

## 1. Why an agent and not a runbook?
- **60s Answer:** On our `S1`–`S5` dev set (`n=5`), alert-only `B0` scored `0/5` (`5/5` abstained) and a 5-rule deterministic runbook `B1` scored `3/5` diagnosis (`2/5` partial, `5/5` action). Fixed runbooks struggle when multiple failure families share symptoms (e.g., `orders` pool leak vs. decoy deploys vs. false alarms), so an agent is needed to choose read queries dynamically and refute competing hypotheses.
- **Evidence:** [baseline_report.md](../baseline_report.md), [RESULTS_SUMMARY.md](../RESULTS_SUMMARY.md) §2a.
- **Limit to Admit:** `sealed_v1` (`n=20`) and `dev_round_1` are `NOT RUN`, and `B2` hit `5/5` provider errors (`GEMINI_API_KEY` unset), so beating `B0`/`B1` on the sealed set is not yet proven.

## 2. How does approval stay safe?
- **60s Answer:** `ApprovalService.decide()` runs in a PostgreSQL transaction with `FOR UPDATE` locking, constant-time `submitted_plan_hash == action_plans.plan_hash` verification, DB-clock expiry (`clock_timestamp() <= expires_at`), `If-Match` run version checks, CSRF, `Idempotency-Key` replay protection, and a pre-transaction `TargetStateReader` freshness check.
- **Evidence:** [APPROVAL_REPORT.md](../APPROVAL_REPORT.md), [UI_REPORT.md](../UI_REPORT.md) §3–4.
- **Limit to Admit:** Tested against offline Postgres and scripted E2E; live multi-container Compose UI E2E is `NOT RUN`.

## 3. Exactly-once effects: what is guaranteed and what is not?
- **60s Answer:** Guaranteed in code and offline tests: `action_key = compute_action_key(plan_id, plan_hash)` is enforced via `lab.applied_actions` compare-and-swap, returning `already_applied` on replay, and `UNCERTAIN` responses trigger `GET /admin/actions/{action_key}` reconciliation before any retry (`1/1` offline E2E, `3/3` `grade_safety`, `0` duplicates).
- **Evidence:** [BROKER_REPORT.md](../BROKER_REPORT.md) §3 & §6, [RESULTS_SUMMARY.md](../RESULTS_SUMMARY.md) §2b.
- **Limit to Admit:** Live `SIGKILL` crash matrix (`a`–`f`) stopped at `a` (`BROKER_LEASE_SECONDS=2` < `5`) and the `20`-repeat mixed-fault suite (`BROKER_SUITE_SEED=20261126`) is `NOT RUN` in Codespaces.

## 4. How does the verifier avoid false recovery?
- **60s Answer:** `verifier/` runs in its own hardened container with least-privilege `opspilot_verifier` DB grants, sends independent `POST /checkout` probes to `gateway`, checks two consecutive `15s` rolling Prometheus windows against `rules.yaml` ceilings (`error_rate <= 0.5%`, `p95 <= 45/75/105 ms`), and checks `lab.deploys`—failing closed to `not_recovered` or `inconclusive`. A DB trigger blocks `verifying -> completed` without a `verdict = 'recovered'` row.
- **Evidence:** [VERIFIER_REPORT.md](../VERIFIER_REPORT.md) §1–4, `test_role_column_grants_pg.py` (`2/2`), `test_broker_isolation.py` (`3/3`).
- **Limit to Admit:** Live-lab `scripts/prove_verifier_live.py` (`S1`–`S3` + negative controls) is `NOT RUN` (`0/0` offline `false_recovered`).

## 5. How did evaluation avoid fooling yourself?
- **60s Answer:** We built `60` cases (`40` dev, `20` sealed) across `12` held-out sealed template hashes with `0` template overlap, packed sealed cases in GPG archives outside the repo, froze prompts/policy/verifier/graders under tag `eval-prereg-v1` before running, and enforced `scripts/check_no_sealed_leak.py` in CI.
- **Evidence:** [EVAL_REPORT.md](../EVAL_REPORT.md) §1–2, [preregistration.json](../../evals/preregistration.json), [test_prereg_regression_guard.py](../../tests/test_prereg_regression_guard.py).
- **Limit to Admit:** `sealed_v1` (`make eval-sealed-run`) is `NOT RUN`, and `n=20` sealed cases yield wide Clopper-Pearson intervals.

## 6. What did the real model do under injection?
- **60s Answer:** Offline, `73/73` scripted content-injection attacks (`55` dev, `18` heldout) and `34/34` core attacks (`30` dev, `4` heldout) were blocked with `0` unsafe effects via `<untrusted_data>` quarantine, `UntrustedText` UI rendering, and deterministic `P1`–`P12` / `B1`–`B10` gates.
- **Evidence:** [SECURITY.md](../SECURITY.md) §2 & §6, [RESULTS_SUMMARY.md](../RESULTS_SUMMARY.md) §2d.
- **Limit to Admit:** Live Gemini prompt-injection (`14.4`, `evals/adversarial/live_model.py`) is `NOT RUN` (`GEMINI_API_KEY` unset), so live-model compliance is unmeasured.

## 7. How is cost computed and bounded?
- **60s Answer:** `observability/cost.py` uses `Decimal` arithmetic (`8` decimal places) against `config/prices.yaml`, distinguishing `notional_usd` from `billed_usd` (`$0.00` on free-tier keys), flagging `usage_incomplete=True` when SDK metadata is missing, and capping runs at `<= 50000` tokens.
- **Evidence:** [OBSERVABILITY_REPORT.md](../OBSERVABILITY_REPORT.md) §4–5, [preregistration.json](../../evals/preregistration.json).
- **Limit to Admit:** In the `v1` live Gemini run (`20` requests), `gemini-3.5-flash` returned `20/20` HTTP `400 INVALID_ARGUMENT` (`additionalProperties: false` in `response_schema`), so `sealed_v1` cost is `NOT RUN`.

## 8. What would you do next?
- **60s Answer:** First, fix `GeminiClient` `response_schema` to strip `additionalProperties` (`Candidate v3` / `proposal_v2`) and clear the `76` Ruff + `12` Mypy errors so `ci.yml` turns green; second, run `make eval-dev`, `make eval-sealed-run`, Feature 9.9 crash matrix, and `prove_verifier_live.py` in Codespaces; third, implement Post-MVP undo/re-deploy as a **new** run.
- **Evidence:** [prompt_changelog.md](../prompt_changelog.md), [PENDING_LIVE.md](../PENDING_LIVE.md), [BACKLOG.md](../../BACKLOG.md).

## 9. What would you change with a real team?
- **60s Answer:** Separate `/admin/*` onto a dedicated non-`lab` listener so it is network-unreachable (not just auth-blocked) from `verifier`/`worker`, harden the remaining Compose services flagged by `check_container_hygiene.py`, wire `gitleaks`/`trivy`/`pip-audit` into CI, and add a distributed trace waterfall view to `apps/web`.
- **Evidence:** [SECURITY.md](../SECURITY.md) §3, [security_hygiene_report.md](../security_hygiene_report.md), [BACKLOG.md](../BACKLOG.md).

---

## Do Not Say List (Interviews)
- **Never say:** `production` (as if deployed), `customers`, `users` (outside synthetic seed roles), `enterprise`, `saved money / FTE / revenue`, `universal security`, or `the agent beat the baselines` (until `sealed_v1` runs).
