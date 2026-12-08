# OpsPilot Documentation Index

Every document in `docs/` is indexed below by category, with a one-line description and status (`final` | `superseded` | `historical`). Numbers live canonically in [RESULTS_SUMMARY.md](RESULTS_SUMMARY.md).

---

## 1. Design Docs (What We Planned)

| Document | Description | Status |
| :--- | :--- | :--- |
| [architecture.md](architecture.md) | System, sequence, network/trust-boundary, state-machine, and eval Mermaid diagrams. | **final** |
| [DECISIONS.md](DECISIONS.md) | Architecture Decision Records (`ADR-001`–`ADR-012`) with status and consequences. | **final** |
| [outcome_contract.md](outcome_contract.md) | Deterministic run lifecycle states, transitions, and resolution invariants. | **final** |
| [evidence_requirements.md](evidence_requirements.md) | Evidence citation rules and ground-truth isolation contract. | **final** |
| [telemetry_layout.md](telemetry_layout.md) | Telemetry directory, JSONL spans, logs, and Prometheus scrape layout. | **final** |
| [threat_model.md](threat_model.md) | Trust boundaries, threat actors, and security properties (`S1`–`S11`). | **final** |
| [attack_catalogue.md](attack_catalogue.md) | Catalog of offline and live adversarial attack recipes (`ATK-*`). | **final** |
| [lab_design.md](lab_design.md) | Feature 1 synthetic 3-service lab design; replaced by [LAB_REPORT.md](LAB_REPORT.md). | **superseded** |
| [tool_contract.md](tool_contract.md) | Feature 2 bounded read-tool contract; replaced by [TOOLS_REPORT.md](TOOLS_REPORT.md). | **superseded** |
| [baseline_design.md](baseline_design.md) | Feature 3 B0/B1/B2 baseline ladder design; replaced by [baseline_report.md](baseline_report.md). | **superseded** |
| [data_model.md](data_model.md) | Feature 4 Postgres `app`/`checkpoints` schema design; replaced by [DATA_MODEL_REPORT.md](DATA_MODEL_REPORT.md). | **superseded** |
| [investigator_design.md](investigator_design.md) | Feature 5 LangGraph investigator design; replaced by [INVESTIGATOR_REPORT.md](INVESTIGATOR_REPORT.md). | **superseded** |
| [hypothesis_design.md](hypothesis_design.md) | Feature 6 hypothesis ledger & gate design; replaced by [HYPOTHESIS_REPORT.md](HYPOTHESIS_REPORT.md). | **superseded** |
| [proposal_design.md](proposal_design.md) | Feature 7 proposal & policy validator design; replaced by [PROPOSAL_REPORT.md](PROPOSAL_REPORT.md). | **superseded** |
| [approval_design.md](approval_design.md) | Feature 8 human approval & durable resume design; replaced by [APPROVAL_REPORT.md](APPROVAL_REPORT.md). | **superseded** |
| [broker_design.md](broker_design.md) | Feature 9 isolated execution broker design; replaced by [BROKER_REPORT.md](BROKER_REPORT.md). | **superseded** |
| [verifier_design.md](verifier_design.md) | Feature 10 independent recovery verifier design; replaced by [VERIFIER_REPORT.md](VERIFIER_REPORT.md). | **superseded** |
| [ui_design.md](ui_design.md) | Feature 11 Review UI design & XSS/a11y contract; replaced by [UI_REPORT.md](UI_REPORT.md). | **superseded** |
| [observability_design.md](observability_design.md) | Feature 12 tracing & cost accounting design; replaced by [OBSERVABILITY_REPORT.md](OBSERVABILITY_REPORT.md). | **superseded** |
| [eval_design.md](eval_design.md) | Feature 13 60-case benchmark & gate design; replaced by [EVAL_REPORT.md](EVAL_REPORT.md). | **superseded** |

---

## 2. Reports (What We Measured)

| Document | Description | Status |
| :--- | :--- | :--- |
| [RESULTS_SUMMARY.md](RESULTS_SUMMARY.md) | Canonical one-page results summary, gate status, and claims-verifier target. | **final** |
| [FOUNDATION_REPORT.md](FOUNDATION_REPORT.md) | Feature 0 foundation and health/readiness verification report. | **final** |
| [LAB_REPORT.md](LAB_REPORT.md) | Feature 1 synthetic microservice lab architecture and failure signatures. | **final** |
| [TOOLS_REPORT.md](TOOLS_REPORT.md) | Feature 2 bounded read tools, quarantine, and secret redaction report. | **final** |
| [tool_eval_report.md](tool_eval_report.md) | Deterministic scripted investigator tool-budget evaluation (`5/5` within budget). | **historical** |
| [baseline_report.md](baseline_report.md) | Feature 3 B0/B1/B2 baseline evaluation report on `S1`–`S5`. | **final** |
| [DATA_MODEL_REPORT.md](DATA_MODEL_REPORT.md) | Feature 4 PostgreSQL RLS, triggers, and 200-run backbone load report. | **final** |
| [INVESTIGATOR_REPORT.md](INVESTIGATOR_REPORT.md) | Feature 5 investigator agent v1 implementation and offline report. | **final** |
| [investigator_report_v1.md](investigator_report_v1.md) | Early v1 investigator evaluation snapshot. | **historical** |
| [investigator_report_v2.md](investigator_report_v2.md) | Live v1 vs v2 investigator comparison snapshot. | **historical** |
| [HYPOTHESIS_REPORT.md](HYPOTHESIS_REPORT.md) | Feature 6 hypothesis ledger, contrary-evidence gate, and confidence caps report. | **final** |
| [PROPOSAL_REPORT.md](PROPOSAL_REPORT.md) | Feature 7 action proposal, `PolicyValidator` (`P1`–`P12`), and review payload report. | **final** |
| [proposal_report_v1.md](proposal_report_v1.md) | Feature 7 v1 proposal evaluation snapshot. | **historical** |
| [APPROVAL_REPORT.md](APPROVAL_REPORT.md) | Feature 8 `ApprovalService.decide()` and durable interrupt/resume report. | **final** |
| [BROKER_REPORT.md](BROKER_REPORT.md) | Feature 9 isolated broker, `B1`–`B10`, isolation, and crash-matrix status report. | **final** |
| [VERIFIER_REPORT.md](VERIFIER_REPORT.md) | Feature 10 independent recovery verifier, `opspilot_verifier` grants, and probe report. | **final** |
| [UI_REPORT.md](UI_REPORT.md) | Feature 11 Review UI, `UntrustedText`, CSP, `axe-core`, and Playwright E2E report. | **final** |
| [OBSERVABILITY_REPORT.md](OBSERVABILITY_REPORT.md) | Feature 12 `PostgresTracer`, `Decimal` cost model, and leak-guard report. | **final** |
| [observability_report_v1.md](observability_report_v1.md) | Feature 12 v1 live Gemini measurement (`20/20` HTTP `400` schema error). | **historical** |
| [EVAL_REPORT.md](EVAL_REPORT.md) | Feature 13 final evaluation report (`sealed_v1=NOT RUN`, claims audit). | **final** |
| [EVAL_SUMMARY_README.md](EVAL_SUMMARY_README.md) | Short pointer to `EVAL_REPORT.md` and `eval-prereg-v1`. | **historical** |
| [DOCKER_AUDIT.md](DOCKER_AUDIT.md) | Container and Compose audit notes. | **historical** |
| [human_diagnosis_log.md](human_diagnosis_log.md) | Blind human diagnosis log from Feature 1 validation. | **historical** |

---

## 3. Operations (How to Run)

| Document | Description | Status |
| :--- | :--- | :--- |
| [GETTING_STARTED.md](GETTING_STARTED.md) | Verified fresh-clone walkthrough, machine specs, and cold-start timing table. | **final** |
| [CI_GUIDE.md](CI_GUIDE.md) | CI workflows (`ci.yml`, `nightly-or-manual.yml`), branch protection, and free-tier trimming. | **final** |
| [demo_runsheet.md](demo_runsheet.md) | 3-minute demo shot list, narration, low-memory recording guide, and screenshot fallback. | **final** |
| [demo_feature8_transcript.md](demo_feature8_transcript.md) | Feature 8 offline approval and resume demo transcript. | **historical** |
| [demo_feature9_transcript.md](demo_feature9_transcript.md) | Feature 9 broker rollback, replay, and reconcile transcript. | **historical** |
| [FAQ.md](FAQ.md) | 12 reviewer questions answered with links to code and reports. | **final** |
| [PENDING_LIVE.md](PENDING_LIVE.md) | Ledger of items verified offline and pending live Codespaces / Gemini runs. | **final** |
| [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md) | `v1.0.0` feature-by-feature status, cleanup inventory, and release scope. | **final** |
| [RESUME_BULLETS.md](RESUME_BULLETS.md) | Facts-only resume bullets backed by stored artifacts. | **final** |
| [BACKLOG.md](BACKLOG.md) | Post-MVP and Feature 1–8 follow-up backlog items (see also root `BACKLOG.md`). | **historical** |

---

## 4. Security & Evaluation

| Document | Description | Status |
| :--- | :--- | :--- |
| [SECURITY.md](SECURITY.md) | Threat model summary, `S1`–`S11` evidence, reachability matrix, and claims policy. | **final** |
| [security_hygiene_report.md](security_hygiene_report.md) | Secret scan, `npm audit`, and `check_container_hygiene.py` findings. | **final** |
| [hygiene_report.md](hygiene_report.md) | Pre-share repository audit (`git ls-files`, history checks, `.gitignore`, cleanup list). | **final** |
| [agent_value_gate.md](agent_value_gate.md) | Pre-committed target gate comparing agent against B0/B1/B2 baselines. | **final** |
| [eval_gate.yaml](eval_gate.yaml) | Machine-readable 8-criterion finish gate specification. | **final** |
| [eval_preregistration.md](eval_preregistration.md) | Human-readable `eval-prereg-v1` freeze record (`evals/preregistration.json`). | **final** |
| [EVAL_REPRODUCE.md](EVAL_REPRODUCE.md) | Reproducible evaluation commands (`eval-estimate`, `eval-dev`, `eval-sealed-run`). | **final** |
| [prompt_changelog.md](prompt_changelog.md) | Cryptographic prompt hash governance and candidate v3 / `proposal_v2` notes. | **final** |
