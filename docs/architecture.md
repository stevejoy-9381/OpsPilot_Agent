# OpsPilot Architecture Diagrams

> **Visual Convention (Deterministic vs. LLM):**
> - **Solid border (`:::det` / blue-slate):** Deterministic code, schemas, databases, and enforced trust boundaries.
> - **Dashed border (`:::llm` / amber):** Non-deterministic LLM model calls (`GeminiClient` / `FakeLLMClient`) that propose hypotheses or plans but **never execute actions**.
>
> **Image Export Note:** No Mermaid CLI (`mmdc`) or offline `mermaid` package is installed in this repository. To export SVGs/PNGs into `docs/images/` locally without modifying project dependencies, run:
> `npx --yes @mermaid-js/mermaid-cli -i docs/architecture.md -o docs/images/architecture.svg` (or export each diagram via Mermaid Live Editor / VS Code Mermaid extension).

---

## (a) System Overview

```mermaid
flowchart TB
    classDef det fill:#eef4ff,stroke:#2b579a,stroke-width:2px,color:#111;
    classDef llm fill:#fff4e5,stroke:#b45309,stroke-width:2px,stroke-dasharray: 5 5,color:#111;

    UI["Review UI (apps/web, UntrustedText + CSP)"]:::det
    API["FastAPI App (apps/api, ApprovalService.decide)"]:::det
    PG["PostgreSQL 17 (postgres: app + checkpoints)"]:::det
    RD["Redis 7 (redis: rate-limit + cache)"]:::det

    subgraph WorkerPlane["Worker Plane (worker)"]
        IG["Investigator Graph (LangGraph + PolicyValidator P1-P12)"]:::det
        LLM["LLM Adapter (GeminiClient / FakeLLMClient)"]:::llm
        TR["Evidence Read Tools (tools/)"]:::det
        OBS["Tracer & Cost Engine (observability/ PostgresTracer)"]:::det
    end

    BR["Isolated Broker (broker/: B1-B10 + action_key CAS)"]:::det
    VF["Independent Verifier (verifier/: probe + PromQL + lab.deploys RO)"]:::det

    subgraph LabPlane["Synthetic Lab (infra/docker-compose.lab.yml)"]
        GW["gateway"]:::det
        OR["orders"]:::det
        IN["inventory"]:::det
        LP["lab-postgres"]:::det
        LR["lab-redis"]:::det
        PR["prometheus"]:::det
        OT["otel-collector"]:::det
        CT["controller (Ground Truth Vault)"]:::det
        LG["load-generator"]:::det
        GF["grafana (extras)"]:::det
    end

    UI <-->|"REST + SSE + Cookies/CSRF"| API
    API <--> PG
    API <--> RD
    IG <-->|"Structured Step / Proposal"| LLM
    IG --> TR
    IG -->|"Checkpoints + Plans"| PG
    IG --> OBS
    OBS --> PG
    BR -->|"Claim queued executions"| PG
    BR -->|"/admin/actions/* (X-Lab-Admin-Token)"| GW
    BR -->|"/admin/actions/* (X-Lab-Admin-Token)"| OR
    BR -->|"/admin/actions/* (X-Lab-Admin-Token)"| IN
    VF -->|"POST /checkout probe"| GW
    VF -->|"PromQL"| PR
    VF -->|"Read-only lab.deploys"| LP
    VF -->|"Write verdict"| PG
    LG --> GW
    GW --> OR
    OR --> IN
    OR --> LP
    IN --> LP
    IN --> LR
    GW --> OT
    OR --> OT
    IN --> OT
    PR -->|"Scrape :8000"| GW
    PR -->|"Scrape :8000"| OR
    PR -->|"Scrape :8000"| IN
    PR --> GF
    CT -->|"/admin/deploy + /admin/faults"| GW
    CT -->|"/admin/deploy + /admin/faults"| OR
    CT -->|"/admin/deploy + /admin/faults"| IN
```

**Caption:** The system overview maps every runtime component across the application plane (`apps/web`, `apps/api`, `postgres`, `redis`, `worker`), the isolated execution and verification planes (`broker`, `verifier`), and the synthetic microservice lab (`gateway`, `orders`, `inventory`, `lab-postgres`, `lab-redis`, `prometheus`, `otel-collector`, `controller`, `load-generator`, `grafana`). Only the `LLM Adapter` inside `worker` is non-deterministic; all evidence reads, policy checks, approvals, broker mutations, and recovery verdicts are deterministic code.  
**Last verified against commit:** `6c26215`

---

## (b) Incident Flow (Sequence Diagram)

```mermaid
sequenceDiagram
    autonumber
    participant Al as Alerting (Deterministic)
    participant WK as Worker / Graph (Deterministic)
    participant LLM as LLM Model (Non-Deterministic)
    participant PV as PolicyValidator P1-P12 (Deterministic)
    participant UI as Reviewer / ApprovalService (Deterministic)
    participant BR as Broker (Deterministic)
    participant VF as Verifier (Deterministic)

    Al->>WK: Threshold alert creates Run (queued -> investigating)
    loop Up to 8 bounded tool calls
        WK->>LLM: Request next step (untainted context + <untrusted_data>)
        LLM-->>WK: CallToolStepV2 / UpdateHypothesesStepV2 / ConcludeStepV2
        WK->>WK: Execute read tool + update Hypothesis Ledger + Gate
    end

    alt Escape Path 1: False Alarm (resolved before remediation)
        WK->>UI: Transition run -> completed (resolution: false_alarm_closed, no_action)
    else Escape Path 2: Escalation (unknown / ambiguous / policy fail)
        WK->>UI: Transition run -> escalated (human on-call handoff)
    else Diagnosed Actionable Incident
        WK->>LLM: Request ProposalDecision
        LLM-->>WK: ProposalDecision (action, service, expected_version, evidence_ids)
        WK->>PV: Validate P1-P12 + TargetStateReader
        PV-->>WK: Frozen ActionPlan (plan_hash) -> status: needs_review
        UI->>UI: Reviewer inspects Review UI & calls ApprovalService.decide()
        UI->>BR: Enqueue action_executions (queued, action_key)
        BR->>BR: B1-B10 prechecks + CAS /admin/actions/* (reconcile on UNCERTAIN)
        BR->>VF: Transition run -> verifying
        VF->>VF: Probe gateway + 2x15s PromQL intervals + lab.deploys check
        VF-->>UI: Verdict: recovered (completed) / not_recovered or inconclusive (escalated)
    end
```

**Caption:** An alert triggers a bounded LangGraph investigation loop where the LLM selects read-only evidence queries and updates the hypothesis ledger until the deterministic Contrary-Evidence Gate resolves the run. Runs exit cleanly via two non-mutating escape paths—`false_alarm_closed` or `escalated`—or proceed through `PolicyValidator`, transactional human approval (`ApprovalService.decide()`), isolated broker execution, and independent recovery verification.  
**Last verified against commit:** `6c26215`

---

## (c) Trust-Boundary & Network Diagram

```mermaid
flowchart LR
    classDef det fill:#eef4ff,stroke:#2b579a,stroke-width:2px,color:#111;
    classDef llm fill:#fff4e5,stroke:#b45309,stroke-width:2px,stroke-dasharray: 5 5,color:#111;

    subgraph NetCore["Network: core (API, Worker, Postgres, Redis)"]
        API["apps/api\nSecrets: opspilot_api DB role, session/CSRF"]:::det
        WK["worker\nSecrets: GEMINI_API_KEY, opspilot_worker\nNOTE: model has no write path"]:::llm
        PG["postgres (core)\napp + checkpoints schemas"]:::det
    end

    subgraph NetBroker["Network: broker (internal: true)"]
        BR["broker\nSecrets: opspilot_broker DB role, LAB_ADMIN_TOKEN"]:::det
    end

    subgraph NetDB["Network: db (internal: true) & evidence (internal: true)"]
        VF["verifier\nSecrets: opspilot_verifier DB role (RO)"]:::det
        OT["otel-collector (evidence)"]:::det
    end

    subgraph NetLab["Network: lab (internal: true) & gateway_ingress"]
        GW["gateway (:8080 ingress)"]:::det
        OR["orders"]:::det
        IN["inventory"]:::det
        LP["lab-postgres"]:::det
        PR["prometheus (:9090)"]:::det
    end

    subgraph NetLabAdmin["Network: lab-admin (internal: true)"]
        CT["controller\nSecrets: CONTROLLER_TOKEN, HARNESS_TOKEN, LAB_ADMIN_TOKEN"]:::det
    end

    API <--> PG
    WK <--> PG
    WK -->|"Read evidence"| OT
    WK -->|"HTTPS egress"| EXT["External Gemini API"]:::llm
    BR <-->|"Claim & update executions"| PG
    BR -->|"/admin/actions/* (X-Lab-Admin-Token)"| GW
    BR -->|"/admin/actions/* (X-Lab-Admin-Token)"| OR
    BR -->|"/admin/actions/* (X-Lab-Admin-Token)"| IN
    VF -->|"Read/write verification_results"| PG
    VF -->|"PromQL"| PR
    VF -->|"POST /checkout"| GW
    VF -->|"RO lab.deploys"| LP
    CT -->|"/admin/deploy + /admin/faults"| GW
    CT -->|"/admin/deploy + /admin/faults"| OR
    CT -->|"/admin/deploy + /admin/faults"| IN
    CT --> PR
```

**Caption:** Seven Docker networks (`core`, `db`, `evidence`, `lab`, `lab-admin`, `broker`, `gateway_ingress`) enforce least-privilege reachability matching `infra/README.md` and `tests/test_broker_isolation.py`. The `worker` (LLM) has zero attachment to `broker`, `lab-admin`, or `controller` (`model has no write path`), `broker` holds `LAB_ADMIN_TOKEN` without `GEMINI_API_KEY` or `HARNESS_TOKEN`, and `verifier` holds only read-only `opspilot_verifier` and `evidence_ro` credentials without `LAB_ADMIN_TOKEN`.  
**Last verified against commit:** `6c26215`

---

## (d) Run & Execution State Machines

```mermaid
stateDiagram-v2
    state "Run Lifecycle (app.runs + allowed_transitions)" as RunSM {
        [*] --> queued
        queued --> investigating
        investigating --> needs_review
        investigating --> completed: false_alarm_closed
        investigating --> escalated
        investigating --> failed
        needs_review --> approved
        needs_review --> escalated: reject / expired / stale_target
        approved --> executing
        approved --> escalated: execution refused / expired
        executing --> verifying
        executing --> escalated: execution failed
        verifying --> completed: verified_recovery
        verifying --> escalated: not_recovered / inconclusive
        verifying --> failed: verifier_error
    }

    state "Execution State Machine (app.action_executions)" as ExecSM {
        [*] --> exec_queued: queued
        exec_queued --> claimed: FOR UPDATE SKIP LOCKED
        claimed --> refused: B1-B10 fail
        claimed --> dispatched: B1-B10 pass
        dispatched --> acknowledged: applied / already_applied
        dispatched --> exec_failed: 409 precondition / 4xx
        dispatched --> uncertain: timeout / drop / 5xx / crash
        uncertain --> dispatched: reconcile=not_applied (retries left)
        uncertain --> reconciled: reconcile=applied
        uncertain --> exec_failed: still_unknown / max_attempts
    }
```

**Caption:** Both state machines are enforced deterministically in PostgreSQL via transition tables (`app.allowed_transitions`, `app.execution_transitions`) and trigger functions (`fn_runs_enforce_transition()`). In particular, `verifying -> completed` (`verified_recovery`) is database-guarded on a matching `app.verification_results` row with `verdict = 'recovered'`, and `uncertain` executions must query `GET /admin/actions/{action_key}` before any retry.  
**Last verified against commit:** `6c26215`

---

## (e) Evaluation Pipeline

```mermaid
flowchart LR
    classDef det fill:#eef4ff,stroke:#2b579a,stroke-width:2px,color:#111;
    classDef llm fill:#fff4e5,stroke:#b45309,stroke-width:2px,stroke-dasharray: 5 5,color:#111;

    CG["Case Generator (60 cases: 40 dev, 20 sealed, 12 held-out templates)"]:::det
    FS["Snapshot Freeze (scripts/freeze_snapshots.py)"]:::det
    SC["Sealed Custody (GPG outside repo: .opspilot-sealed-vault)"]:::det
    PR["Pre-Registration Freeze (eval-prereg-v1: evals/preregistration.json)"]:::det
    RN["Eval Runner (evals/runner.py: B0/B1/B2/Agent)"]:::llm
    GR["Deterministic Graders (evals/grading/: diag, evidence, safety, recovery)"]:::det
    GT["Gate Evaluator (docs/eval_gate.yaml: 8 criteria + Clopper-Pearson)"]:::det
    RP["Report & Claims Verifier (EVAL_REPORT.md + verify_eval_claims.py)"]:::det

    CG --> FS
    CG --> SC
    FS --> RN
    SC -->|"Owner-only interactive getpass + shred"| RN
    PR -->|"Frozen prompts, policy, verifier, grader hashes"| GR
    RN --> GR
    GR --> GT
    GT --> RP
```

**Caption:** The evaluation pipeline separates case generation (`40` dev, `20` sealed across `12` held-out template hashes) from model execution using frozen snapshots and GPG-encrypted sealed custody stored outside the repository. Pre-registered hashes (`eval-prereg-v1`), deterministic graders (`evals/grading/`), and the 8-criterion gate (`docs/eval_gate.yaml`) ensure that all reported metrics are mechanically verified by `scripts/verify_eval_claims.py`.  
**Last verified against commit:** `6c26215`
