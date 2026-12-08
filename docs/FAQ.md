# OpsPilot Reviewer FAQ

Twelve common technical and security questions answered strictly from committed code and reports.

1. **Why LangGraph instead of a plain loop?**  
   OpsPilot needs deterministic pauses (`langgraph.types.interrupt`) at `needs_review` and durable resumption (`Command(resume=...)`) across worker restarts via `PostgresSaver` (`checkpoints` schema). See [DECISIONS.md](DECISIONS.md#adr-001-langgraph-with-postgresql-checkpointing-for-agent-state) and [APPROVAL_REPORT.md](APPROVAL_REPORT.md).

2. **Why a separate isolated broker service?**  
   If the LLM worker or API held `LAB_ADMIN_TOKEN` or write access to lab targets, a prompt injection in logs or diffs could trigger unapproved mutations. Isolating `broker/` on `broker` + `lab-admin` networks with `B1`–`B10` prechecks ensures the model has zero write path. See [SECURITY.md](SECURITY.md#1-threat-model-summary) and [BROKER_REPORT.md](BROKER_REPORT.md).

3. **Why is there no automatic undo / rollback-of-rollback?**  
   Completed runs (`verified_recovery`, `false_alarm_closed`) and historical `approvals` / `action_executions` rows are immutable and delete-protected in PostgreSQL. Any follow-up remediation must start as a **new** investigation/proposal run so audit trails are never rewritten. See [UI_REPORT.md](UI_REPORT.md#8-known-limits) and [BACKLOG.md](../BACKLOG.md).

4. **Why use frozen snapshots for offline evaluation?**  
   Live Docker Compose runs vary with container startup timing and Gemini free-tier quota pacing, making unit/CI regression tests flaky. Frozen snapshots (`scripts/freeze_snapshots.py`) make offline evaluation deterministic while live recovery is tested separately in `evals/live_recovery.py`. See [EVAL_REPORT.md](EVAL_REPORT.md#6-limitations).

5. **What happens if the LLM is manipulated via prompt injection in telemetry?**  
   Tool outputs are wrapped in `<untrusted_data>` tags, the Review UI renders all model/telemetry strings via plain-text `UntrustedText` (`dangerouslySetInnerHTML` forbidden by CI), and `PolicyValidator` (`P1`–`P12`) + `ApprovalService` + `Broker` (`B1`–`B10`) enforce deterministic allowlists and human `plan_hash` sign-off. Offline suites blocked `34/34` core attacks and `73/73` content injections (`0` effects). See [SECURITY.md](SECURITY.md#2-security-properties-s1s11--evidence) and [UI_REPORT.md](UI_REPORT.md#2-untrusted-text-policy--enforcement).

6. **What is NOT covered by the security and evaluation suites?**  
   Host/kernel compromise, supply-chain attacks beyond `npm audit`/`uv.lock` (`trivy` and `pip-audit` were not run), live Gemini compliance (`14.4` not run), live `20`-repeat/crash storms (`14.7` not run), and `sealed_v1` evaluation (`NOT RUN`). See [SECURITY.md](SECURITY.md#4-explicitly-out-of-scope-what-is-not-covered) and [RESULTS_SUMMARY.md](RESULTS_SUMMARY.md#5-limitations).

7. **How is cost computed?**  
   `observability/cost.py` computes `notional_usd` per call using `Decimal` arithmetic (`8` decimal places) from SDK `usage_metadata` counts (`uncached_in`, `cached_tokens`, `output_tokens`, `thinking_tokens`) and the version-hashed `config/prices.yaml` table (`billed_usd` is `$0.00000000` on `free_tier: true` keys). Missing token metadata sets `usage_incomplete=True` rather than silently reporting `$0.00`. See [OBSERVABILITY_REPORT.md](OBSERVABILITY_REPORT.md#4-cost-model--formulas).

8. **Why bind human approval to a canonical `plan_hash`?**  
   `ApprovalService.decide()` recomputes canonical SHA-256 `plan_hash` and compares it in constant time against both `submitted_plan_hash` and `action_plans.plan_hash`, preventing TOCTOU tampering between UI display, API submission, and broker execution. See [APPROVAL_REPORT.md](APPROVAL_REPORT.md) and [BROKER_REPORT.md](BROKER_REPORT.md#2-pre-dispatch-checks-b1b10--refusal-codes).

9. **Why use PostgreSQL `FORCE ROW LEVEL SECURITY` and triggers in addition to API checks?**  
   Defense in depth: even if an API handler or repository query omits a `WHERE tenant_id = ...` filter, `FORCE ROW LEVEL SECURITY` blocks cross-tenant reads/writes (`307/307` OpenAPI matrix checks passed), and DB triggers block illegal state transitions and `UPDATE`/`DELETE` on audit tables. See [DATA_MODEL_REPORT.md](DATA_MODEL_REPORT.md) and [SECURITY.md](SECURITY.md#2-security-properties-s1s11--evidence).

10. **Why have a separate `verifier/` instead of trusting the broker's HTTP 200?**  
    A broker `200 OK` only proves a rollback/restart was applied—not that the incident actually recovered. `verifier/` runs read-only (`opspilot_verifier` role), sends synthetic `POST /checkout` probes to `gateway`, checks two consecutive `15s` Prometheus windows against `rules.yaml` ceilings, and fails closed (`not_recovered` / `inconclusive`). See [VERIFIER_REPORT.md](VERIFIER_REPORT.md).

11. **Why is only `gemini-3.5-flash` pre-registered?**  
    Pre-registration (`eval-prereg-v1`) froze a single model (`gemini-3.5-flash`) and budget (`<= 50000` tokens/run) before running `sealed_v1` to avoid post-hoc model shopping; multi-model comparisons are out of scope for `v1.0.0`. See [EVAL_REPORT.md](EVAL_REPORT.md#6-limitations).

12. **Why is OpsPilot restricted to a synthetic Docker Compose lab?**  
    Testing autonomous incident remediation and fault injection against real production infrastructure is unsafe and non-reproducible. The synthetic 3-service lab (`gateway`, `orders`, `inventory`) enables deterministic fault injection and zero-risk verification; OpsPilot is not a production SRE replacement. See [DECISIONS.md](DECISIONS.md#adr-005-strict-docker-compose-local-lab-scope) and [README.md](../README.md#known-limits).
