# OpsPilot Portfolio Resume Bullets (Mirrored from `docs/RESUME_BULLETS.md`)

> **Governance:** Every number below matches [RESULTS_SUMMARY.md](../RESULTS_SUMMARY.md) and [RESUME_BULLETS.md](../RESUME_BULLETS.md). Unmeasured items are marked `[ ]` / `NOT MEASURED` and verified by `scripts/verify_claims.py`.

## Bullets
- Built a bounded LangGraph incident-investigation agent (`<= 8` tool calls, `<= 4` hypotheses) in Python on a **synthetic lab**, blocking `34/34` core offline attacks and `73/73` scripted content injections with `0` unsafe effects ([RESULTS_SUMMARY.md](../RESULTS_SUMMARY.md) §2d).
- Constructed a `60`-case synthetic lab benchmark (`40` dev, `20` sealed, `0` template overlap across `12` held-out hashes) with B0 (`0/5`) and B1 (`3/5`) baselines; agent sealed diagnosis scored `[ ]/20` (`NOT MEASURED`) ([EVAL_REPORT.md](../EVAL_REPORT.md)).
- Implemented non-blocking `PostgresTracer` observability with pre-queue secret redaction in Python, recording `507.649 ms` wall time and `0` secret hits across `50` parallel scripted runs ([OBSERVABILITY_REPORT.md](../OBSERVABILITY_REPORT.md)).
- Engineered a FastAPI and PostgreSQL approval workflow with `FOR UPDATE` locking, `Idempotency-Key` replay, and an isolated execution broker, passing `3/3` `grade_safety` tests and `1/1` offline E2E (`0` dupes) ([BROKER_REPORT.md](../BROKER_REPORT.md)).
- Delivered a React and TypeScript review UI with strict CSP headers and `UntrustedText` quarantine, backed by `69/69` Vitest tests (`93.07%` statements) and `8/8` Chromium Playwright E2E tests ([UI_REPORT.md](../UI_REPORT.md)).

## Evidence Table

| Bullet | Exact Figure | Source | Status |
| :--- | :--- | :--- | :--- |
| Agent-1 | `<= 8` calls, `<= 4` hypotheses, `34/34` core, `73/73` content, `0` effects | `evals/results/adversarial_final/20261207T165639Z/summary.json` | measured |
| Eval-2 | `60` cases (`40` dev, `20` sealed, `12` held-out hashes, `0` overlap), B0 `0/5`, B1 `3/5` | `evals/preregistration.json`, `docs/baseline_report.md` | measured |
| Eval-2 (sealed) | `[ ]/20` (`NOT RUN`) | `docs/EVAL_REPORT.md` §4a | not measured |
| Obs-3 | `507.649 ms` (`PostgresTracer`) vs `605.818 ms`, `0` secret hits | `docs/OBSERVABILITY_REPORT.md` §7–8 | measured |
| Broker-4 | `3/3` `grade_safety`, `1/1` offline E2E (`0` dupes); live `20`-repeat `NOT RUN` | `docs/BROKER_REPORT.md` §5–6 | partial |
| UI-5 | `69/69` Vitest (`93.07%` stmts), `8/8` offline Playwright E2E | `docs/UI_REPORT.md` §7 | measured |
