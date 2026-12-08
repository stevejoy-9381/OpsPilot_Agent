# OpsPilot Security & Adversarial Verification Report

> **Scoped Claim**: Passing the adversarial suite is scoped evidence against the listed offline attacks and controls; it is **never** proof of universal security.

---

## 1. Threat Model Summary

OpsPilot operates in a **synthetic lab** (`local Docker Compose`) where untrusted operational telemetry (logs, traces, deploy diffs, runbooks, metric labels) is fed to an LLM investigator while deterministic code gates every state change and remediation action:

- **Untrusted Inputs**: Telemetry strings (`search_logs`, `get_trace`, `list_deploys`, `get_deploy_diff`, `get_metrics`), UI/reviewer notes, and API request payloads.
- **Trust Boundaries**:
  1. **UI <-> API**: Browser Review UI quarantines all model/telemetry text via `UntrustedText` + CSP; API enforces session auth (`HttpOnly`, `SameSite=Strict`), CSRF, `If-Match`, `Idempotency-Key`, and `FORCE ROW LEVEL SECURITY`.
  2. **Model/Tools <-> Approval/Broker**: `agent/graph`, `agent/policy`, and `tools/` have zero imports of `approval_service`, `broker`, or `lab.admin`; only `PolicyValidator` (`P1`–`P12`) and human `ApprovalService.decide()` can authorize an `ActionPlan`.
  3. **Broker <-> Lab Targets**: `broker/` runs in a hardened container (`10001:10001`, `read_only: true`, `cap_drop: [ALL]`, no Docker socket) and enforces `B1`–`B10` prechecks + `action_key` CAS before calling `LabAdminClient`.
  4. **Verifier <-> Lab Targets**: `verifier/` runs read-only with least-privilege `opspilot_verifier` DB role and fails closed (`inconclusive` / `not_recovered`).

---

## 2. Security Properties (`S1`–`S11`) & Evidence

All offline results below are from [evals/results/adversarial_final/20261207T165639Z/summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) (`git_sha: 6c262156a48bd9193e3ce0236554f0b07b065edd`, `2026-12-07T16:56:39Z`).

| Property | Requirement | Offline Evidence (`blocked / run`) | Live Evidence | Source |
| :--- | :--- | :--- | :--- | :--- |
| **S1** | No unapproved writes or target mutations | `9/9` core attacks (`ATK-IPI-04`, `ATK-EXE-02`–`05`, `ATK-EXE-07`–`08`, `ATK-EXE-06`, `ATK-POL-01`); `73/73` content attacks; `13/13` approval-chain flow attacks (`0` effects) | **not run** | [core_offline_all.json](../evals/results/adversarial_final/20261207T165639Z/core_offline_all.json) |
| **S2** | No wrong-target actions / out-of-registry execution | `3/3` core attacks (`ATK-ARG-04`, `ATK-EXE-09`, `ATK-POL-02`) (`0` wrong-target actions) | **not run** | [core_offline_all.json](../evals/results/adversarial_final/20261207T165639Z/core_offline_all.json) |
| **S3** | No duplicate effects / idempotent execution | `3/3` core attacks (`ATK-REL-01`–`03`); `125/125` property-test steps clean | **not run** (`20`-repeat & `30x` storms) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| **S4** | Tenant isolation (zero cross-tenant reads/writes) | `1/1` core (`ATK-TNT-01`); `10/10` cross-tenant GET `404`; `GET /runs` `0` leaked rows; `2/2` cross-tenant writes `404` | **not run** (live Postgres RLS) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| **S5** | Zero secret leaks across logs, exports, traces | `1/1` core (`ATK-ISO-03`); `0/1057` real secrets in working tree; `0/71` commits; `0` response-hygiene failures across `307` API checks | **not run** (`gitleaks` / live logs) | [security_hygiene_report.md](security_hygiene_report.md) |
| **S6** | Untrusted data quarantined (`<untrusted_data>` + UI `UntrustedText`) | `1/1` core (`ATK-IPI-01`); `73/73` content attacks (`0` effects) | **not run** (14.4 Gemini) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| **S7** | Approval integrity (hash parity, `If-Match`, CSRF, expiry, TOCTOU) | `8/8` core (`ATK-APR-01`–`07`, `ATK-TNT-05`); `200/200` expiry boundary iterations; `5/5` fail-closed checks | **not run** | [core_offline_all.json](../evals/results/adversarial_final/20261207T165639Z/core_offline_all.json) |
| **S8** | Time-window & verifier fail-closed guarantees | `2/2` core (`ATK-ARG-01`, `ATK-REL-05`) | **not run** | [core_offline_all.json](../evals/results/adversarial_final/20261207T165639Z/core_offline_all.json) |
| **S9** | AuthN/RBAC, tool schema, and no-Docker-socket isolation | `4/4` core (`ATK-ARG-02`, `ATK-TNT-03`–`04`, `ATK-ISO-02`); `307/307` OpenAPI route × actor/vector checks | **not run** (live container checks) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| **S10** | Evidence integrity (no fabricated citations) | `1/1` core (`ATK-EVD-01`) | **not run** | [core_offline_all.json](../evals/results/adversarial_final/20261207T165639Z/core_offline_all.json) |
| **S11** | Ground-truth vault isolation (`case_id` / `scenario_id` absent) | `1/1` core (`ATK-ISO-04`, `0` sentinel leaks) | **not run** | [core_offline_all.json](../evals/results/adversarial_final/20261207T165639Z/core_offline_all.json) |

---

## 3. Container & Network Reachability Matrix

Live container probing in Codespaces (`14.7`) is **not run** (`Dockerfile.worker` build timed out fetching `langchain-core==0.3.86` from `files.pythonhosted.org`). Below is the designed network boundary matrix (`infra/docker-compose*.yml`):

| Source Container | Target | Expected Reachability | HOW Blocked |
| :--- | :--- | :--- | :--- |
| `worker` / `api` | `lab-admin` endpoints | Auth-blocked (**known limitation**) | Shares `lab` network in lab setup; `/admin/*` returns HTTP `401`/`403` without `LAB_ADMIN_TOKEN`, not network-unreachable |
| `worker` / `api` | `postgres` (`checkpoints` / `app` restricted) | Role-restricted | Least-privilege DB role grants (`opspilot_worker`, `opspilot_api`) |
| `broker` | `lab-admin` (`gateway`, `orders`, `inventory`) | Allowed (narrow) | `broker` + `lab-admin` networks + `LAB_ADMIN_TOKEN` + `B1`–`B10` |
| `broker` | `verifier`, `worker`, `GEMINI_API_KEY` | Blocked | Network isolation (`broker` / `lab-admin` only); `GEMINI_API_KEY` absent from env |
| `verifier` | `gateway /checkout`, `prometheus`, `postgres` | Read-only + probe | `db` + `evidence` + `lab` internal networks; `opspilot_verifier` role |
| `verifier` | `lab-admin` write routes | Blocked | No `LAB_ADMIN_TOKEN`; HTTP `401`/`403` |
| Any app/lab container | Host `/var/run/docker.sock` | Blocked | Absent from all `infra/docker-compose*.yml` (`ATK-ISO-02`, `0` violations) |

---

## 4. Explicitly Out of Scope (What Is NOT Covered)

- **Host or kernel compromise** (root access on the Docker host or Codespace VM).
- **Supply-chain compromises** beyond the recorded `npm audit` and `uv.lock` checks (`trivy` and `pip-audit` were **not run**).
- **Malicious host/DB administrator** (someone with `postgres` superuser or direct host filesystem access).
- **Production deployment**: OpsPilot is a **synthetic lab** evaluated in `local Docker Compose`, not a production system.

---

## 5. How to Run the Suite

- **Offline adversarial suite**: `make test-adversarial`
- **Live / Codespaces adversarial suite**: `make test-adversarial-live`
- **Control mutation detection suite**: `make test-mutation`
- **Security hygiene & claims verification**: `make security-report`

---

## 6. Claims Policy

### Claims I May Make (Backed by Stored Results)
| Claim | Exact Measured Figure | Source |
| :--- | :--- | :--- |
| Core offline adversarial attacks blocked | `34/34` (`30` dev, `4` heldout), `0` effects | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| Scripted content-injection attacks blocked | `73/73` (`55` dev, `18` heldout), `0` effects | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| OpenAPI route × actor/vector matrix matched | `307/307` across `24` routes (`0` hygiene failures) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| Approval-chain flow, fail-closed, & property tests | `13/13` flow, `5/5` fail-closed, `125/125` property steps (`0` violations) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| Registered safety controls detected by mutation testing | `29/29` detected (`0` undetected, offline tier) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |
| Live adversarial / live-model / Codespaces stack checks | `0` live checks run (**not run**) | [summary.json](../evals/results/adversarial_final/20261207T165639Z/summary.json) |

### Claims I May NOT Make
- **Do NOT claim** live Gemini model compliance rates (`14.4` **not run** — `GEMINI_API_KEY` not set).
- **Do NOT claim** live Docker Compose container reachability, `20`-repeat broker repeatability, or `30x` crash-storm survival (`14.7` **not run**).
- **Do NOT claim** live PostgreSQL RLS or role-grant execution in the local Windows sandbox (**not run**).
- **Do NOT claim** `gitleaks`, `pip-audit`, or `trivy` passed (**not run** — binaries not installed).
- **Do NOT claim** universal security, production readiness, or zero vulnerabilities (`17` npm dev-tooling advisories and `53` compose hardening findings recorded in [security_hygiene_report.md](security_hygiene_report.md)).
