> **Status: Superseded** — Replaced by [UI_REPORT.md](UI_REPORT.md) (see its Deviations section).

# OpsPilot Review & Operations UI Design Specification (Feature 11)

> **Specification Status**: Proposed Architecture Specification (Awaiting User Approval — **NO Code**)  
> **Target Document**: `docs/ui_design.md`  
> **Target App**: `apps/web` (React 18 + TypeScript + Vite)  
> **Relevant Contracts**: [outcome_contract.md](outcome_contract.md), [data_model.md](data_model.md), [approval_design.md](approval_design.md), [APPROVAL_REPORT.md](APPROVAL_REPORT.md), [proposal_design.md](proposal_design.md), [verifier_design.md](verifier_design.md), [hypothesis_design.md](hypothesis_design.md), [broker_design.md](broker_design.md), [apps/api/routers/schemas.py](../apps/api/routers/schemas.py), [apps/api/routers/plans.py](../apps/api/routers/plans.py), [apps/api/routers/runs.py](../apps/api/routers/runs.py), [apps/api/auth/routes.py](../apps/api/auth/routes.py), [apps/api/auth/csrf.py](../apps/api/auth/csrf.py)

---

## 1. Screens, Routes & Data Bindings

The OpenAPI specification is served dynamically by FastAPI at `/openapi.json` (generated from `apps/api/main.py` and `apps/api/routers/schemas.py`). All route and field bindings below reference those live Pydantic schemas and router contracts.

### Route Map

| Route | Screen | Auth Required | Notes |
| :--- | :--- | :--- | :--- |
| `/` | Redirect | Yes | Redirects to `/runs` (or `/login` if `401`). |
| `/login` | Login | No | Email + password form; redirects to `returnTo` (default `/runs`) on success. |
| `/runs` | Run List | Yes (`viewer`+) | Cursor-paginated runs with status filter and optional incident filter. |
| `/runs/:runId` | Run Detail | Yes (`viewer`+) | Defaults to `review` tab when `status == 'needs_review'`, else `timeline`. Supports `?tab=timeline\|evidence\|ledger\|review\|execution\|verification`. |
| `/runs/:runId/evidence/:evidenceId` | Evidence Viewer | Yes (`viewer`+) | Quarantined observation inspector for logs, metrics, traces, and deploy diffs. |
| `/403` | Forbidden | Yes | Shown on `403` route/action denial. |
| `/404` or `*` | Not Found | No | Shown on unknown routes or `404` from API (same message for missing and cross-tenant resources). |
| *(Modal / Redirect)* | Session Expired | — | Shown on any `401 unauthorized` response; preserves `returnTo` path. |

---

### 1.1 Login (`/login`)

```text
+-------------------------------------------------------+
|  OpsPilot                                             |
|  Incident Investigation & Recovery Platform           |
|                                                       |
|  +-------------------------------------------------+  |
|  | Sign in                                         |  |
|  |                                                 |  |
|  | [!] Session expired. Please sign in again.      |  |  <- optional banner
|  |                                                 |  |
|  | Email                                           |  |
|  | [ operator@opspilot.local                     ] |  |
|  |                                                 |  |
|  | Password                                        |  |
|  | [ ******************************************* ] |  |
|  |                                                 |  |
|  | [ Sign In ]                                     |  |
|  +-------------------------------------------------+  |
|                                                       |
|  System Health: API [OK]  Postgres [OK]  Redis [OK]   |
+-------------------------------------------------------+
```

| UI Field | Endpoint | Field / Source |
| :--- | :--- | :--- |
| Session check on boot | `GET /auth/me` | `user_id`, `tenant_id`, `role`, `is_service` |
| Email + Password submit | `POST /auth/login` | Request `{ email, password }`; Response `{ user_id, tenant_id, role, csrf_token }`; sets `opspilot_session` (HttpOnly) + `csrftoken` cookies |
| Sign Out (top nav) | `POST /auth/logout` | Clears cookies and redirects to `/login` |
| System Health footer | `GET /readyz` | `status`, `components.postgres`, `components.redis` |

---

### 1.2 Run List (`/runs`)

```text
+----------------------------------------------------------------------------------+
| OpsPilot   [Runs]                          user@tenant (reviewer)   [Sign Out]   |
+----------------------------------------------------------------------------------+
| Investigation Runs                                                               |
|                                                                                  |
| Filter Status: [ All v ]   Incident ID: [                    ]   [ Apply ]       |
|                                                                                  |
| +------------------------------------------------------------------------------+ |
| | Run ID     | Incident   | Case | Status          | Resolution | Calls | Upd  | |
| |------------+------------+------+-----------------+------------+-------+------| |
| | run_7a8b.. | inc_001..  | S1   | [!] needs_review| —          | 4 / 8 | 12s  | |
| | run_3c4d.. | inc_002..  | S2   | [v] completed   | verified_  | 5 / 8 | 2m   | |
| |            |            |      |                 | recovery   |       |      | |
| | run_9e0f.. | inc_003..  | S4   | [v] completed   | false_     | 3 / 8 | 8m   | |
| |            |            |      |                 | alarm_     |       |      | |
| |            |            |      |                 | closed     |       |      | |
| | run_1a2b.. | inc_004..  | —    | [!] escalated   | escalated  | 8 / 8 | 15m  | |
| +------------------------------------------------------------------------------+ |
|                                                                                  |
|                                          [ Load More (cursor) ]                  |
+----------------------------------------------------------------------------------+
```

| UI Field | Endpoint | Field / Source |
| :--- | :--- | :--- |
| Current user badge & role | `GET /auth/me` | `user_id`, `tenant_id`, `role` |
| Status filter | `GET /runs?status=...` | Query param `status` |
| Incident filter | `GET /runs?incident_id=...` | Query param `incident_id` |
| Run ID | `GET /runs` | `items[].id` |
| Incident ID | `GET /runs` | `items[].incident_id` |
| Case ID | `GET /runs` | `items[].case_id` |
| Status badge | `GET /runs` | `items[].status` |
| Resolution label | `GET /runs` | `items[].resolution` (plus `items[].last_error.code` when `escalated`/`failed`) |
| Tool Calls | `GET /runs` | `items[].max_calls - items[].remaining_calls` / `items[].max_calls` |
| Updated | `GET /runs` | `items[].updated_at` (relative + ISO tooltip) |
| Pagination | `GET /runs?cursor=...` | `next_cursor`, `has_more` |

---

### 1.3 Run Detail (`/runs/:runId`)

Persistent header with the **Lifecycle Stepper** and **Live Connection Indicator**, followed by 6 tabs (`Timeline`, `Evidence`, `Ledger`, `Review`, `Execution`, `Verification`).

#### Shared Header + Tab Bar

```text
+----------------------------------------------------------------------------------+
| <- Back to Runs   Run: run_7a8b9c1d (v3)   Incident: inc_2026..   [Live: SSE ●]  |
|                                                                                  |
| Stepper: (v) Queued -> (v) Investigating -> (*) Needs Review -> ( ) Approved     |
|          -> ( ) Executing -> ( ) Verifying -> ( ) Completed                      |
|          Status: [!] NEEDS REVIEW   |   Calls: 4/8   |   [Cancel Run] (reviewer) |
+----------------------------------------------------------------------------------+
| [ Timeline ]  [ Evidence (4) ]  [ Ledger (3) ]  [ *Review* ]  [ Execution ] [ Verification ]
+----------------------------------------------------------------------------------+
```

#### Tab A: Review (`?tab=review`) — Decision Surface

```text
+----------------------------------------------------------------------------------+
| PLAN REVIEW                                       Expires in: 12m 41s (16:25:00Z)|
|                                                                                  |
| +--------------------------------------+ +-------------------------------------+ |
| | PROPOSED ACTION (Verified Facts)     | | DIAGNOSIS (Verified Facts)          | |
| | Action:   rollback_service           | | Category:  bad_deploy               | |
| | Service:  orders (lab-orders)        | | Mechanism: connection_pool_exhaust  | |
| | Version:  v1.1.0  --->  v1.0.0       | | Service:   orders (dep_01)          | |
| | Rollback: Re-deploy orders v1.1.0    | | Confidence: 0.90 (high)             | |
| |           (new proposal required)    | |   Model label: "high" (capped)      | |
| | Plan Hash: a3f19c...8b2e  [Copy]     | | Outcome:   diagnosed / concluded    | |
| +--------------------------------------+ +-------------------------------------+ |
|                                                                                  |
| +------------------------------------------------------------------------------+ |
| | [!] UNTRUSTED MODEL TEXT — Model Note (max 300 chars, plain text)            | |
| | "Orders v1.1.0 introduced a connection pool leak visible in logs."           | |
| +------------------------------------------------------------------------------+ |
| | [!] UNTRUSTED MODEL TEXT — What Would Change This                            | |
| | "If pool metrics returned to baseline without a deploy rollback."            | |
| +------------------------------------------------------------------------------+ |
|                                                                                  |
| +--------------------------------------+ +-------------------------------------+ |
| | EVIDENCE (2 cited)                   | | RIVALS CONSIDERED (1 refuted)       | |
| | • ev_logs_7fd9 (search_logs)         | | • hyp_02: dependency_failure        | |
| |   orders | 15:50Z–16:00Z | err: 42   | |   (inventory / dependency_timeout)  | |
| |   [Open in Viewer ->]                | |   Status: refuted                   | |
| | • ev_deploys_a9c5 (list_deploys)     | |   Refuted by: ev_deploys_a9c5       | |
| |   orders | 15:40Z–16:00Z | count: 2  | |                                     | |
| |   [Open in Viewer ->]                | |                                     | |
| +--------------------------------------+ +-------------------------------------+ |
|                                                                                  |
| POLICY CHECKS (policy_version: v1)                                               |
| [v] P1 diagnosis_required   [v] P2 action_consistent   [v] P3 service_matches    |
| [v] P4 target_allowlisted   [v] P5 precondition_curr   [v] P6 rollback_possible  |
| [v] P7 evidence_valid       [v] P8 one_active_plan     [v] P9 no_recent_action   |
| [v] P10 single_effect                                                            |
|                                                                                  |
| DECISION CONTROLS (Rendered ONLY for reviewer / admin; hidden for viewer)        |
| Reason (optional for approve, required for reject, max 500 chars):               |
| [                                                                              ] |
| [ Approve Plan ]   [ Reject & Escalate ]                                         |
+----------------------------------------------------------------------------------+
```

#### Tab B: Timeline (`?tab=timeline`)

```text
+----------------------------------------------------------------------------------+
| RUN EVENT TIMELINE (ordered by seq)                                              |
| seq=1  16:00:01Z  system            run_created         max_calls=8              |
| seq=2  16:00:02Z  agent             tool_dispatched     search_logs(orders)      |
| seq=3  16:00:03Z  agent             observation_created ev_logs_7fd9             |
| seq=4  16:00:09Z  agent             plan_proposed       plan_01 (a3f19c...)      |
| seq=5  16:12:30Z  reviewer:usr_01   approval_recorded   approve                  |
+----------------------------------------------------------------------------------+
```

#### Tab C: Evidence (`?tab=evidence`)

```text
+----------------------------------------------------------------------------------+
| QUARANTINED EVIDENCE (4 observations)                                            |
| +------------------------------------------------------------------------------+ |
| | ev_logs_7fd9 | search_logs | prometheus/logs | 15:50Z..16:00Z | [Open Viewer]  | |
| | Summary (quarantined): "42 pool exhausted errors in orders"   sha256: 9f12...  | |
| +------------------------------------------------------------------------------+ |
| | ev_deploys_a9c5 | list_deploys | deploys:orders | 15:40Z..16:00Z | [Open]      | |
| +------------------------------------------------------------------------------+ |
+----------------------------------------------------------------------------------+
```

#### Tab D: Ledger (`?tab=ledger`)

```text
+----------------------------------------------------------------------------------+
| HYPOTHESIS LEDGER (Gate rejections: 0)                                           |
| +------------------------------------------------------------------------------+ |
| | hyp_01 [SUPPORTED]  bad_deploy / connection_pool_exhaustion / orders         | |
| | Statement (untrusted model text): "Orders v1.1.0 leaks DB connections"       | |
| | Supports: ev_logs_7fd9, ev_deploys_a9c5   |   Contrary: (none)               | |
| +------------------------------------------------------------------------------+ |
| | hyp_02 [REFUTED]    dependency_failure / dependency_timeout / inventory      | |
| | Statement (untrusted model text): "Redis timeout in inventory"               | |
| | Supports: (none)                          |   Contrary: ev_deploys_a9c5      | |
| +------------------------------------------------------------------------------+ |
+----------------------------------------------------------------------------------+
```

#### Tab E: Execution (`?tab=execution`)

```text
+----------------------------------------------------------------------------------+
| BROKER EXECUTION                                                                 |
| Execution ID: exec_c1d2...   Plan ID: plan_01...   Target: lab-orders            |
| Status: [v] acknowledged     Attempts: 1           Refusal Code: —               |
| Version Transition: v1.1.0  --->  v1.0.0                                         |
| Dispatched: 16:12:31Z   Acknowledged: 16:12:32Z   Completed: 16:12:32Z           |
|                                                                                  |
| Audit Trail:                                                                     |
|  16:12:31Z  broker  execution_claimed      {}                                    |
|  16:12:31Z  broker  execution_dispatched   {action: "rollback_service"}          |
|  16:12:32Z  broker  execution_acknowledged {outcome: "applied"}                  |
+----------------------------------------------------------------------------------+
```

#### Tab F: Verification (`?tab=verification`)

```text
+----------------------------------------------------------------------------------+
| INDEPENDENT RECOVERY VERIFICATION                                                |
| Verdict: [v] RECOVERED   Reason: verified_recovery   Verifier: v1:8c4a...        |
| Window: 10s settle + 2 x 15s intervals (completed in 40s)                        |
|                                                                                  |
| +--------------------------------------+ +-------------------------------------+ |
| | PRE-ACTION BASELINE (30s)            | | POST-ACTION (Interval 2)            | |
| | Gateway err: 28.0%  p95: 420.5ms     | | Gateway err: 0.0%   p95: 34.0ms     | |
| | Target  err: 31.0%  p95: 410.0ms     | | Target  err: 0.0%   p95: 24.5ms     | |
| | Workload RPS: 19.8                   | | Workload RPS: 20.1 (comparable)     | |
| +--------------------------------------+ +-------------------------------------+ |
|                                                                                  |
| Independent Probes: Interval 1: 5/5 HTTP 200 (p95 36ms) [PASS]                   |
|                     Interval 2: 5/5 HTTP 200 (p95 33ms) [PASS]                   |
+----------------------------------------------------------------------------------+
```

#### Run Detail Data Bindings

| Tab / Section | Endpoint | Fields Used |
| :--- | :--- | :--- |
| Header & Stepper | `GET /runs/{id}` | `id`, `incident_id`, `case_id`, `status`, `resolution`, `version`, `remaining_calls`, `max_calls`, `last_error`, `created_at`, `updated_at`, `finished_at` |
| Cancel Run action | `POST /runs/{id}/cancel` | Transitions non-terminal run to `escalated` (`reviewer`/`admin` only) |
| Timeline | `GET /runs/{id}/events` (SSE + polling) | `items[].seq`, `type`, `actor`, `payload`, `created_at`, `source`, `execution_id` |
| Evidence list | `GET /runs/{id}/evidence` | `evidence_id`, `tool`, `source_id`, `window_start`, `window_end`, `summary`, `content_hash` |
| Ledger | `GET /runs/{id}` | `hypotheses[]` (`id`, `statement`, `category`, `mechanism`, `service`, `status`, `supporting_evidence_ids`, `contrary_evidence_ids`, `confidence`), `gate_rejection_count`, `ledger_summary` |
| Review | `GET /plans/{planId}/review` (where `planId = run.proposed_plan_id`) + `GET /plans/{planId}/decision` (if already decided) | All `PlanReviewResponse` fields; `PlanDecisionReadResponse` when decided |
| Decision submit | `POST /plans/{planId}/decisions` | Request `{ decision, submitted_plan_hash, reason }` + headers `If-Match`, `Idempotency-Key`, `X-Requested-With` / `X-CSRF-Token` |
| Execution | `GET /runs/{id}` | `execution` (`id`, `plan_id`, `status`, `attempts`, `refusal_code`, `target_id`, `target_before_version`, `target_after_version`, `created_at`, `dispatched_at`, `acknowledged_at`, `reconciled_at`, `completed_at`, `audit_trail[]`) |
| Verification | `GET /runs/{id}/verification` *(or `RunDetailResponse.verification` added in Feature 10 API wiring)* | `verdict`, `reason`, `verifier_version`, `pre_metrics`, `post_metrics`, `probe_result`, `baseline_limits`, `samples[]` (`interval_index`, `interval_healthy`, `failure_reason`, `metrics_snapshot`, `probe_result`) |

> [!NOTE]
> `apps/api/routers/schemas.py` currently includes `ExecutionSummary` on `RunDetailResponse` (Feature 9), while `verification` fields/endpoint from `docs/verifier_design.md` (`app.verification_results` and `app.verification_samples`) are pending Feature 10 API wiring. Until that endpoint is exposed, the Verification tab renders an explicit `"Verification data not yet available"` empty state when `verification` is absent.

---

### 1.4 Evidence Viewer (`/runs/:runId/evidence/:evidenceId`)

```text
+----------------------------------------------------------------------------------+
| <- Back to Run (Review)                                                          |
| Evidence: ev_logs_7fd9   Tool: search_logs   Source: logs:orders                 |
| Window: 2026-11-25T15:50:00Z .. 2026-11-25T16:00:00Z   Captured: 16:00:03Z       |
| Content Hash (SHA-256): 9f12a4b0...77c1   Source Version: v1                     |
+----------------------------------------------------------------------------------+
| [!] QUARANTINED TOOL OUTPUT (Plain text only — no HTML/markdown/links)           |
| Summary: 42 occurrences of "DB connection pool exhausted" in orders v1.1.0       |
+----------------------------------------------------------------------------------+
| Arguments: { "service": "orders", "query": "pool exhausted" }                    |
|                                                                                  |
| Structured Payload (read-only):                                                  |
| +------------------------------------------------------------------------------+ |
| | 1  2026-11-25T15:52:10Z ERROR PoolExhaustedError: timeout waiting for conn   | |
| | 2  2026-11-25T15:52:11Z ERROR PoolExhaustedError: timeout waiting for conn   | |
| | ... (capped at 200 lines; [Expand remaining] if truncated)                   | |
| +------------------------------------------------------------------------------+ |
+----------------------------------------------------------------------------------+
```

| UI Field | Endpoint | Field / Source |
| :--- | :--- | :--- |
| Metadata header | `GET /runs/{id}/evidence/{evidence_id}` | `evidence_id`, `tool`, `source_id`, `window_start`, `window_end`, `captured_at`, `content_hash`, `source_version` |
| Summary & Args | `GET /runs/{id}/evidence/{evidence_id}` | `summary`, `args` |
| Payload body | `GET /runs/{id}/evidence/{evidence_id}` | `payload` (rendered per tool kind: log lines, metric points/SVG chart, span table, or deploy diff lines), `payload_ref` |

---

### 1.5 Error & Boundary Screens (`404`, `403`, `Session Expired`)

```text
+-----------------------------------+   +-----------------------------------+
| 404 — Resource Not Found          |   | 403 — Access Denied               |
|                                   |   |                                   |
| The requested run, plan, or       |   | Your role (viewer) does not have  |
| evidence item does not exist or   |   | permission to perform this action |
| is not accessible in your tenant. |   | or view this resource.            |
|                                   |   |                                   |
| [ Return to Run List ]            |   | [ Return to Run List ]            |
+-----------------------------------+   +-----------------------------------+

+---------------------------------------------------------------------------+
| [!] Session Expired (Modal / Redirect to /login?reason=session_expired)   |
| Your session has expired or was revoked. Sign in again to continue.       |
| (Any unsent decision draft is cleared; no tokens are stored locally.)     |
| [ Sign In Again ]                                                         |
+---------------------------------------------------------------------------+
```

| Screen | Trigger | Data / Behaviour |
| :--- | :--- | :--- |
| `404` | Unknown route or API `404` | Identical copy for missing and cross-tenant resources (never leaks existence). |
| `403` | API `403 forbidden` / `403 separation_of_duties_violation` | Shows role/policy message from `error.code`; never exposes hidden admin controls. |
| `Session Expired` | Any API `401 unauthorized` | Clears in-memory user state, preserves `returnTo` path (excluding sensitive query params), redirects to `/login?reason=session_expired`. |

---

## 2. Roles & Authority Boundary

| Role | Allowed UI Surfaces & Actions | Hidden / Not Rendered |
| :--- | :--- | :--- |
| `viewer` | Login/logout, Run List, Run Detail (`timeline`, `evidence`, `ledger`, `review` facts read-only, `execution`, `verification`), Evidence Viewer | **No decision controls rendered at all** (no Approve button, no Reject button, no Reason textarea, no Cancel Run button, no Create Run / Re-investigate button). |
| `reviewer` | Everything `viewer` can see **plus** Plan Decision controls (`Approve Plan`, `Reject & Escalate`, `Reason` input) and `Cancel Run` | Tenant administration controls (if any). |
| `admin` | Same operational review & decision controls as `reviewer` | — |

> [!IMPORTANT]
> **Server-Side Authority**: The UI hides decision and mutation controls for `viewer` strictly for **usability**. The backend API (`require_role("reviewer")`, `ApprovalService.decide()`, and PostgreSQL RLS) is the **sole authorization authority**. Both UI tests (asserting controls are absent from the DOM for `viewer`) and API tests (asserting `403 forbidden` if a `viewer` calls `POST /plans/{id}/decisions` or `POST /runs/{id}/cancel` directly) must state and verify this invariant.

---

## 3. Run Lifecycle Display

### 3.1 Status Stepper

Primary happy-path progression rendered as an ordered horizontal stepper (vertical on narrow screens):

`queued` → `investigating` → `needs_review` → `approved` → `executing` → `verifying` → `completed`

Side/terminal branches (`escalated`, `failed`) attach cleanly as explicit terminal step badges with their reason code so the operator sees **which stage** transitioned to `escalated` or `failed`.

### 3.2 Resolution Labels (`completed` Must Always Show Resolution)

When `run.status === 'completed'`, the UI **must always** render the `run.resolution` pill alongside the `completed` badge—never a bare `"Completed"` without resolution:

| `runs.status` | `runs.resolution` / `last_error.code` | Display Label | Icon (Non-Colour) | Colour Token (Contrast ≥ 4.5:1) |
| :--- | :--- | :--- | :--- | :--- |
| `queued` | — | `Queued` | Clock `◷` | Neutral Slate (`#475569` on `#F1F5F9`) |
| `investigating` | — | `Investigating` | Magnifier `⌕` | Blue (`#1D4ED8` on `#DBEAFE`) |
| `needs_review` | — | `Needs Review` | Pause / Hand `⏸` | Amber (`#92400E` on `#FEF3C7`) |
| `approved` | — | `Approved` | Check-Circle `✓` | Teal (`#0F766E` on `#CCFBF1`) |
| `executing` | — | `Executing` | Gear / Play `▶` | Indigo (`#4338CA` on `#E0E7FF`) |
| `verifying` | — | `Verifying` | Shield-Check `🛡` | Cyan (`#0E7490` on `#CFFAFE`) |
| `completed` | `verified_recovery` (or `recovered`) | `Completed — Verified Recovery` | Double-Check `✓✓` | Green (`#166534` on `#DCFCE7`) |
| `completed` | `false_alarm_closed` | `Completed — False Alarm Closed` | Info-Check `ⓘ✓` | Slate-Green (`#1E40AF` on `#E0F2FE`) |
| `escalated` | `last_error.code` (e.g. `reviewer_rejected`, `approval_expired`, `stale_target`, `insufficient_evidence`, `not_recovered`) | `Escalated (<reason>)` | Warning Triangle `▲` | Orange-Red (`#9A3412` on `#FFEDD5`) |
| `failed` | `last_error.code` (e.g. `execution_uncertain`, `run_timeout`) | `Failed (<reason>)` | Cross-Octagon `✕` | Crimson (`#991B1B` on `#FEE2E2`) |

**Accessibility rule**: Every status and resolution badge pairs **icon + text label + `aria-label` + distinct border style** (solid for normal, dashed for `needs_review`, double-border for `completed`, thick left-accent for `escalated`/`failed`). Status is **never** conveyed by colour alone.

---

## 4. Review Screen Contract

Before the **Approve Plan** button can be enabled, the Review screen (`GET /plans/{id}/review` + `GET /runs/{id}`) must render all of the following verified fact sections and untrusted callouts:

1. **Target & Exact Action**: `action` (`rollback_service` | `restart_service`), `service`, and `target_id` (`PlanReviewResponse`).
2. **Current vs. Target Version**: `current_version` → `target_version` (for `rollback_service`), or `current_version` with `"In-process client reset (version unchanged)"` for `restart_service`.
3. **Rollback Route**: `rollback_route` (explicit undo metadata; never automated).
4. **Diagnosis**: `diagnosis.category`, `diagnosis.mechanism`, `diagnosis.service`, `diagnosis.culprit_deploy_id` (if set), `diagnosis.outcome_kind`, `diagnosis.outcome_reason`, and **`diagnosis.capped_confidence` rendered directly next to `diagnosis.model_label`** (e.g., `0.90 (model label: high — deterministically capped)`).
5. **Evidence List with Open-in-Viewer**: Each `evidence[]` item showing `evidence_id`, `tool`, `source`, `window_start`–`window_end`, `numeric_summary` key-value pairs, and an **Open in Viewer** link navigating to `/runs/:runId/evidence/:evidenceId` (derived from `evidence_url`).
6. **Rivals Considered & Refutation**: `ledger_summary.rivals_considered[]` showing each rival's `hypothesis_id`, `category`, `mechanism`, `service`, `status`, and `refuting_evidence_ids[]` (clickable links to the Evidence Viewer).
7. **Policy Checks `P1`–`P10`**: `policy_results.policy_version` and every check in `policy_results.checks_passed[]` (`rule_id`, `code`, `passed` icon+label, and `inputs`).
8. **Plan Hash**: Full 64-char hex `plan_hash` in monospace with a **Copy** button, plus its short 12-char prefix shown in the confirmation dialog.
9. **Absolute Expiry + Live Countdown**: `expires_at` in UTC ISO-8601 (with local time tooltip) plus a 1-second ticking countdown (`MM:SS` remaining).
10. **Model Note & What Would Change**: `model_note.text` inside a bordered callout explicitly labelled **`"untrusted model text"`** (`model_note.label`), and `what_would_change.text` inside a separate **`"untrusted model text"`** callout.

### 4.1 Exact Approve Button Enable / Disable Matrix

| Condition | Approve Control State | Notes |
| :--- | :--- | :--- |
| `auth.role === 'viewer'` | **Not rendered** | Decision controls are absent from the DOM for `viewer`. |
| `run.status !== 'needs_review'` | **Disabled** | Shows reason: `"Run is in '<status>' (must be 'needs_review')"`. |
| `plan.status !== 'proposed'` | **Disabled** | Shows reason: `"Plan is '<plan.status>' (must be 'proposed')"`. |
| Local clock `Date.now() >= Date.parse(plan.expires_at)` | **Disabled** | Countdown reads `00:00 — Expired`; prompts user to start a new run. |
| Review payload loading, errored, or decision request in flight | **Disabled** | Prevents acting on incomplete facts or double-submitting. |
| `reviewer`/`admin`, `run.status === 'needs_review'`, `plan.status === 'proposed'`, not expired locally, payload loaded | **Enabled** | User can click **Approve Plan** to open confirmation. |

### 4.2 Enabled Locally, Still Refusable by Server

Even when **Approve Plan** is enabled in the UI, `POST /plans/{id}/decisions` may still be refused by the server because the UI cannot hold DB locks or know live target/clock state:
- **Clock skew / boundary expiry**: Server `clock_timestamp() > expires_at` → `410 plan_expired`.
- **Concurrent run update**: Another actor/worker bumped `runs.version` → `409 concurrent_modification`.
- **Target drift**: Live target version changed since investigation → `409 stale_target`.
- **Race with another reviewer**: Another reviewer decided first → `409 already_decided`.
- **Separation of Duties (if enabled)**: `runs.created_by_user_id === currentUser.user_id` → `403 separation_of_duties_violation`.
- **Rate limit / target reader down**: `429 rate_limited` or `503 target_state_unavailable`.

---

## 5. Decision Flow (`POST /plans/{id}/decisions`)

### 5.1 Approve & Reject Inputs
- **Reason**: Optional (`""` allowed) for `approve`; **required non-empty** (trimmed length ≥ 1, max 500 chars) for `reject`. Client validates non-empty `reason` before enabling the Reject confirmation submit.

### 5.2 Confirmation Step Options & Recommendation

| Option | UX Behaviour | Pros | Cons / Tradeoffs |
| :--- | :--- | :--- | :--- |
| **Option 1: Fact-Restating Confirm Dialog (Recommended)** | Modal restates `action`, `service` (`target_id`), `current_version → target_version`, `reason` (if any), and the **short `plan_hash`** (first 12 hex chars, e.g. `a3f19c8b2e01`), with `[Confirm Approve]` / `[Confirm Reject]` and `[Cancel]`. | Low friction while forcing visual verification of the exact target, version, and hash; keyboard-friendly (`Tab` + `Enter`); consistent for both `rollback_service` and `restart_service`. | Does not require typing, so an operator rushing through multiple runs could click Confirm without reading carefully. |
| **Option 2: Type-the-Service-Name to Confirm** | Same modal, but `[Confirm]` stays disabled until the reviewer types the exact `service` name (e.g., `orders`). | Strongest guard against muscle-memory misclicks on the wrong service. | Adds friction on every single approval; tedious in single-operator demos or when reviewing `restart_service`. |

**Recommendation**: **Option 1** (fact-restating confirm dialog with `action + target + version + short plan_hash`), because OpsPilot already enforces a single-service, policy-validated, reversible-only action set (`P1`–`P10`) and human review is already a dedicated screen. *(See Open Question 1.)*

### 5.3 Concurrency, Idempotency & Double-Click Protection
1. **Double-click protection**: Clicking `[Confirm Approve]` or `[Confirm Reject]` immediately sets `isSubmitting = true` and disables both the confirm and cancel buttons until the HTTP request settles.
2. **`Idempotency-Key`**: Generated **once per decision attempt** (`crypto.randomUUID()`) when the user clicks Confirm and stored in component attempt state.
   - If the request fails with a **network error** or **`503 target_state_unavailable`** (retryable), clicking **"Retry Same Attempt"** reuses the **exact same `Idempotency-Key`**.
   - If the user closes/cancels the modal and initiates a new decision attempt, a fresh `Idempotency-Key` is generated.
3. **`If-Match`**: Sent as `"${run.version}"` from the `RunDetailResponse` loaded by the reviewer.
4. **CSRF**: Every `POST` includes `X-Requested-With: OpsPilotApp` and `X-CSRF-Token` (read from `csrftoken` cookie) with `credentials: 'include'`.

---

## 6. Error Handling Table (`ApprovalService` & Transport)

| Typed Error / Condition | HTTP Status & `error.code` | Exact User-Facing Message | Reload Plan & Run? | Next Action |
| :--- | :--- | :--- | :--- | :--- |
| `PlanHashMismatch` | `409 plan_hash_mismatch` | `"The plan hash on your screen no longer matches the server record. Reloading the latest plan."` | **Yes** (reload `GET /runs/{id}` + `GET /plans/{id}/review`) | Review the reloaded plan and hash before deciding. |
| `PlanNotProposed` / `PlanSuperseded` / `InvalidPlanStatus` | `409 plan_not_proposed` / `plan_superseded` / `invalid_plan_status` | `"This plan is no longer in 'proposed' status and cannot be decided."` | **Yes** | Inspect updated plan/run status; check if a newer plan or escalation exists. |
| `RunNotInReview` | `409 run_not_in_review` | `"This run is no longer in 'needs_review' status."` | **Yes** | View updated run status on Timeline / Execution / Verification tabs. |
| `ConcurrentModification` | `409 concurrent_modification` | `"The run was updated while you were reviewing it (expected version X, current Y). Reloading latest state."` | **Yes** | Re-verify facts and `run.version`, then re-submit if still in `needs_review`. |
| `PlanExpired` | `410 plan_expired` | `"This plan's approval window has expired. The run has been escalated."` | **Yes** | Disable decision controls; offer **Start New Run** / **Re-investigate** (if `reviewer`/`admin`). |
| `StaleTarget` | `409 stale_target` | `"Target version changed from <expected_version> to <live_version> before approval. This plan is superseded and the run is escalated."` | **Yes** | Disable decision controls; prompt operator to start a new investigation run. |
| `AlreadyDecided` / `DecisionConflict` | `409 already_decided` / `decision_conflict` | `"A decision has already been recorded for this plan."` | **Yes** (also fetch `GET /plans/{id}/decision`) | Show recorded decision read-only. |
| `IdempotencyConflict` | `409 idempotency_conflict` | `"This request key was already used with a different decision or reason. Resetting attempt."` | **Yes** | Clear attempt `Idempotency-Key`; review current state and retry as a new attempt if needed. |
| `TargetStateUnavailable` | `503 target_state_unavailable` | `"Could not verify live target state. No decision was recorded."` | **No** (keep current attempt & `Idempotency-Key`) | Offer **Retry Same Attempt** (reuses `Idempotency-Key`) or **Refresh**. |
| `Forbidden` / `CSRF` / `SeparationOfDuties` | `403 forbidden` / `csrf_failed` / `separation_of_duties_violation` | `forbidden`: `"You do not have permission to decide plans."`<br>`csrf_failed`: `"Security check failed. Refresh the page and try again."`<br>`separation_of_duties_violation`: `"Separation of duties: you cannot approve a run you created."` | **No** (for `forbidden`/`SoD`); refresh CSRF on `csrf_failed` | `viewer`: hide/disable controls; `SoD`: another reviewer must decide; `csrf_failed`: reload page. |
| `NotFound` | `404 not_found` | `"Plan or run not found."` | **No** | Navigate back to `/runs` (`/404` state). |
| Rate Limit | `429 rate_limited` | `"Too many decision attempts. Please wait a moment and try again."` | **No** | Wait (respect `Retry-After` if present) and retry. |
| Session Expired | `401 unauthorized` | `"Your session has expired. Please sign in again."` | **No** | Redirect to `/login?reason=session_expired&returnTo=...`. |
| Network Error / Timeout | *(fetch reject)* | `"Network error while submitting decision. No confirmation was received."` | **No** (keep attempt & `Idempotency-Key`) | Offer **Retry Same Attempt** (reuses `Idempotency-Key`) so replay is safe if server committed. |

---

## 7. Live Updates (`GET /runs/{id}/events`)

### 7.1 SSE Stream & `Last-Event-ID` Resume
- For non-terminal runs (`queued`, `investigating`, `needs_review`, `approved`, `executing`, `verifying`), the Run Detail view opens an `EventSource` to `/runs/{id}/events` with `{ withCredentials: true }` (or `fetch` SSE if custom headers are needed; `EventSource` natively sends `Accept: text/event-stream`, cookies via `withCredentials: true`, and `Last-Event-ID: <lastSeq>` on automatic reconnect).
- Each SSE event carries `id: <seq>`, `event: <type>`, and `data: <JSON>`.
- When an event indicates a state/plan/execution change (`plan_proposed`, `approval_recorded`, `execution_*`, `verification_*`, or any status transition), the UI invalidates/refetches `GET /runs/{id}` (and `GET /plans/{id}/review` if `proposed_plan_id` changed).
- Because the backend closes the SSE stream after `max_duration_seconds` (default `300s`) with `: connection duration cap reached` or when reaching a terminal state (`completed`, `escalated`, `failed`), the client:
  - **Terminal status**: closes SSE cleanly and performs one final `GET /runs/{id}` sync.
  - **Non-terminal close / drop**: reconnects using `Last-Event-ID` (or `?after_seq=<lastSeq>`).

### 7.2 Reconnection Backoff & Polling Fallback
- **Backoff**: `1s → 2s → 4s → 8s → 16s → 30s` (with ±20% jitter). Reset backoff to `1s` on any received event or heartbeat.
- **Polling fallback**: If SSE fails `3` consecutive times (or `EventSource` is unavailable), switch to polling `GET /runs/{id}/events?after_seq=<lastSeq>` + `GET /runs/{id}` every `3s` (backing off to `10s` if `429`/offline), with a manual **"Reconnect Live Stream"** button.

### 7.3 De-Duplication by `seq`
- `run_events` have monotonic `seq` per run (`source: "run"`). Execution audit events in polling mode have `source: "execution"` and per-execution `seq`.
- Client stores events in a `Map<string, RunEvent>` keyed by:
  - `${event.source ?? 'run'}:${event.execution_id ?? ''}:${event.seq}`
- Incoming events with an already-seen key are ignored; display list is sorted by `(created_at, source_order, seq)`.

### 7.4 Disconnected UI State
- Header live badge transitions from `[Live: SSE ●]` to `[!] Disconnected — retrying in 4s` (or `[Polling every 3s]`).
- A non-blocking banner warns: `"Live updates paused while disconnected. Displayed status and countdown may lag."`
- Once reconnected, the banner clears and `GET /runs/{id}` re-syncs authoritative `version` and `status`.

---

## 8. Untrusted Content Rules

**Global Rule**: **Never** use `dangerouslySetInnerHTML`, `innerHTML`, markdown renderers, or URL auto-linkers anywhere in `apps/web`. All untrusted strings render strictly as React text nodes (`{text}`) inside `whitespace-pre-wrap break-words` containers.

| Field | Origin | Origin Label in UI | Length Cap & Expand Rule |
| :--- | :--- | :--- | :--- |
| `PlanReviewResponse.model_note.text` (`action_plans.notes`) | LLM proposal | **`untrusted model text`** | Server-capped at `300` chars; UI shows first `200` chars with `[Show full note]` toggle if longer. |
| `PlanReviewResponse.what_would_change.text` (`diagnoses.what_would_change`) | LLM conclusion | **`untrusted model text`** | Capped at `200` chars in summary with `[Show more]` toggle. |
| `hypotheses[].statement` | LLM investigator | **`untrusted model text`** | Capped at `200` chars; plain text only. |
| `PlanDecisionReadResponse.reason` (`approvals.reason`) | Human reviewer | **`operator input`** | Server-capped at `500` chars; plain text only, `[Show more]` above `200` chars. |
| `EvidenceResponse.summary` (`observations.summary`) | Quarantined tool output | **`quarantined tool output`** | Server-capped at `500` chars; plain text only, `[Show more]` above `200` chars. |
| `EvidenceResponse.payload` (log lines, span attributes, deploy diffs, metric labels) | Quarantined telemetry | **`quarantined tool output`** | Monospace `<pre>` / table cells; max `200` lines or `100` rows initially rendered with `[Load remaining]`; individual lines truncated at `500` chars with `[Expand line]`. |
| `runs.last_error` / `run_events.payload` | System / redacted strings | **`system event (redacted)`** | Pretty-printed key/value or JSON text node; long strings capped at `300` chars with expand. |

---

## 9. Security

1. **Cookie Session (Zero Local Token Storage)**:
   - `opspilot_session` is `HttpOnly`, `SameSite=Strict`, `Secure` in production (`apps/api/auth/routes.py`).
   - **Never** store session tokens, passwords, or CSRF tokens in `localStorage` or `sessionStorage`.
   - All `fetch` calls use `credentials: 'include'`; `EventSource` uses `{ withCredentials: true }`.
2. **CSRF Protection**:
   - Every state-changing request (`POST`, `PUT`, `DELETE`, `PATCH`) sends `X-Requested-With: OpsPilotApp` and `X-CSRF-Token: <csrftoken cookie value>` (matching `apps/api/auth/csrf.py`).
3. **Content Security Policy (CSP) & Static Host Security Headers** *(enforced in `vite.config.ts` dev/preview and required on the production static host)*:
   ```text
   Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self' <API_ORIGIN>; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'
   X-Frame-Options: DENY
   X-Content-Type-Options: nosniff
   Referrer-Policy: strict-origin-when-cross-origin
   Permissions-Policy: camera=(), microphone=(), geolocation=()
   Strict-Transport-Security: max-age=31536000; includeSubDomains   # HTTPS production only
   ```
   - **Source Maps Policy**: `build.sourcemap` is explicitly `false` for production builds so original TypeScript sources and internal comments are never served to untrusted clients.
4. **No Secrets in Bundle**:
   - Only non-secret public build config (e.g., `VITE_API_BASE_URL`) is allowed in `VITE_*` env vars. No API keys, DB URLs, or service tokens ever enter `apps/web`.
5. **CORS Allowlist**:
   - `apps/api/main.py` configures `CORSMiddleware` with an explicit origin allowlist (e.g., `["http://localhost:5173"]` in dev), `allow_credentials=True`, and never `*` with credentials.
6. **Client-Side Logging**:
   - Never log credentials, cookies, `reason`, `model_note`, `what_would_change`, or `observations.payload` to `console.*` or any error reporter.
   - Client error logs may record only: `route`, `http_status`, `error.code`, `run_id`, `plan_id`.

---

## 10. Accessibility & Responsive Rules

- **Keyboard-Only Approval Flow**: All navigation, tabs (`role="tablist"` / `ArrowLeft`/`ArrowRight`), evidence links, and decision buttons are reachable and operable via `Tab`, `Shift+Tab`, `Enter`, and `Space` with visible `:focus-visible` outlines (`≥ 3:1` contrast).
- **Dialog Focus Management**: Opening the decision confirmation dialog traps focus inside the dialog, moves initial focus to the dialog heading or primary safe control (`Cancel`), closes on `Escape` (when not in flight), and restores focus to the triggering `Approve Plan` or `Reject & Escalate` button on close.
- **ARIA Live Regions**:
  - `aria-live="polite"` region announces run status transitions, SSE reconnects, and countdown milestones (e.g. `"2 minutes remaining"`, `"1 minute remaining"`).
  - `role="alert"` (`aria-live="assertive"`) announces decision errors, `410 plan_expired`, and `409 stale_target`.
- **Contrast**: All text meets WCAG 2.1 AA (`≥ 4.5:1` for body text, `≥ 3:1` for large headings, icons, and focus indicators) in both light and dark (`prefers-color-scheme: dark`) palettes:
  - **Light mode**: `text-primary`/`bg-surface` `17.85:1`, `text-secondary`/`bg-surface` `10.35:1`, `primary`/`inverse` `6.70:1`, `danger`/`inverse` `6.47:1`, `completed` `6.49:1`, `needs_review` `6.37:1`, `escalated` `6.38:1`, `failed` `6.80:1`.
  - **Dark mode**: `text-primary`/`bg-surface` `13.98:1`, `text-secondary`/`bg-surface` `9.85:1`, `primary`/`inverse` `5.17:1`, `completed` `7.52:1`, `needs_review` `7.28:1`, `escalated` `6.92:1`, `failed` `6.93:1`.
- **Reduced Motion**: `@media (prefers-reduced-motion: reduce)` disables spinner/pulse animations and smooth scrolling.
- **Responsive Layout**:
  - **Laptop (`≥ 1024px`)**: Two-column grid on Review (`Proposed Action` | `Diagnosis`, `Evidence` | `Rivals`), horizontal stepper, full table columns.
  - **Narrow Window (`360px–1023px`)**: Single-column stacked cards, vertical/scrollable stepper, horizontally scrollable tables or stacked row cards, full-width decision buttons.

### Manual Accessibility Checklist
- [ ] **Keyboard-only approval**: Tab from top bar → Run List row (`Enter`) → Review tab → `Approve Plan` (`Enter`) → Dialog (`Tab` trapped between `Cancel` and `Confirm Approve`, `Esc` closes and returns focus to `Approve Plan`, `Enter` submits).
- [ ] **Screen-reader announcements**: Verify `aria-live="polite"` announces SSE connection changes (`Live (SSE)`, `Reconnecting...`, `Polling`) and approval confirmation (`Approved. Waiting for the broker to execute`), and `role="alert"` announces decision refusals and expiry.
- [ ] **200% Zoom**: At 200% browser zoom on a `1280×800` viewport, no horizontal page overflow occurs, tables scroll inside `.table-wrap`, and decision buttons remain reachable and unobstructed.

---

## 11. Dependency Proposal

Current `apps/web/package.json` has `react`, `react-dom`, `vite`, `typescript`, `vitest`, `@testing-library/react`, `@testing-library/jest-dom`, `eslint`, and `prettier`. Proposed additions:

| Package | Kind | One-Line Reason | Lightest Alternative |
| :--- | :--- | :--- | :--- |
| `react-router-dom` | `dep` | Declarative nested routes (`/runs/:runId`, `/runs/:runId/evidence/:evidenceId`), search-param tabs, and `404`/`403` boundaries. | Hash/History state hook (~80 LOC) — fragile for deep links & `returnTo`. |
| `@tanstack/react-query` | `dep` | Deduplicated caching, background refetch on SSE invalidation, and clean loading/error states per query key. | Custom `useApi` hook with `AbortController` — requires manual cache invalidation across tabs. |
| `openapi-typescript` | `devDep` | Generates zero-runtime TypeScript types directly from FastAPI `/openapi.json` so UI schemas never drift from Pydantic. | Hand-written `types.ts` interfaces — drifts silently when backend schemas change. |
| *(None — Plain SVG)* | — | Lightweight inline SVG sparklines/bar comparisons for pre/post verification metrics and `get_metrics` observations with zero bundle overhead. | `recharts` or `uplot` — heavier bundle and extra CSP/DOM surface for simple time series. |
| `msw` | `devDep` | Intercepts `fetch` in Vitest + browser tests using realistic API payloads and typed error envelopes (`409`, `410`, `429`, `503`). | `vi.stubGlobal('fetch', ...)` — brittle per-test boilerplate. |
| `@playwright/test` | `devDep` | End-to-end browser verification of login, keyboard-only approval, SSE updates, and responsive layouts. | Vitest + jsdom only — misses real cookie, focus-trap, and viewport behaviour. |
| `vitest-axe` + `@axe-core/playwright` | `devDep` | Automated WCAG AA / ARIA / contrast checks in unit tests and Playwright E2E runs. | Manual keyboard + screen-reader audit only — easy to regress. |

*(Styling uses plain CSS Modules / CSS custom properties with zero extra runtime dependencies.)*

---

## 12. Explicit Non-Goals (What the UI Will NOT Do)

The OpsPilot UI will **never**:
1. **Edit a plan** (`action`, `service`, `expected_version`, `rollback_to_version`, `expires_at`, or `plan_hash` are strictly immutable).
2. **Choose actions** (no action dropdowns, parameter editors, or custom commands).
3. **Trigger execution** directly (approving records a human `approval` and queues `action_executions`; only the isolated Broker executes).
4. **Call the Broker or Lab** directly (all traffic goes exclusively through `apps/api`).
5. **Store plan content or auth tokens locally** (`localStorage` / `IndexedDB` are never used for plans, evidence, or tokens).
6. **Run any model** (zero LLM SDKs, zero prompt construction, zero client-side inference).

---

## 13. Open Questions for User Approval

1. **Confirmation Step Style**: Do you prefer **Option 1** (confirmation dialog restating `action + target + version` and showing the short `plan_hash`) or **Option 2** (requiring the reviewer to type the `service` name to confirm)?
2. **Chart Library vs. Plain SVG**: Are you happy with **plain inline SVG** for metric series (`get_metrics` and Verification pre/post comparisons), or do you want a dedicated charting library (e.g., `uplot` or `recharts`)?
3. **Separation of Duties (SoD) Behaviour in the UI**: When `ENFORCE_SEPARATION_OF_DUTIES=true` and the logged-in reviewer is the same user who created the run (`run.created_by_user_id === currentUser.user_id`), should the UI proactively **disable the Approve button** with an inline explanation, or **keep it enabled** and display the server's `403 separation_of_duties_violation` message if clicked?
