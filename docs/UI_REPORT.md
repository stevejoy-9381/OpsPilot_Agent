# OpsPilot Review & Operations UI Report (Feature 11)

> **Target App**: `apps/web` (React 18 + TypeScript + Vite 6 + TanStack Query v5 + React Router v7)  
> **Design Contract**: [docs/ui_design.md](ui_design.md)  
> **Scope**: Synthetic Local Lab Only (all actions, target mutations, and recovery verifications apply strictly to the local lab environment)

---

## 1. Screens as Built & API Endpoints

| Route | Screen / Tab | Auth | Endpoints Consumed | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| `/login` | Sign-In & System Health | Public | `GET /auth/me`, `POST /auth/login`, `GET /readyz` | Cookie-based authentication (`opspilot_session` + `csrftoken`), `returnTo` preservation, readiness summary. |
| `/runs` | Run List (`RunsListPage`) | `viewer`+ | `GET /runs` (`limit=25`, `cursor`, `status`, `incident_id`) | Cursor-paginated run list, `needs_review` shortcut filter, wait/expiry sorting, 15s visible auto-refresh + focus refetch, real `<a>` links. |
| `/runs/:runId` | Run Detail Shell (`RunDetailPage`) | `viewer`+ | `GET /runs/{id}`, `POST /runs/{id}/cancel` (reviewer+) | Header with status/resolution badges, run version, lifecycle stepper, final resolution banner, SSE connection indicator (`ARIA polite`). |
| `?tab=timeline` | Live Event Timeline | `viewer`+ | `GET /runs/{id}/events?after_seq=N` (JSON + `text/event-stream` SSE) | `fetch`-streaming SSE with `credentials: 'include'`, `Last-Event-ID` resume, heartbeat handling, backoff + jitter, polling fallback, gap detection. |
| `?tab=evidence` | Evidence List | `viewer`+ | `GET /runs/{id}/evidence`, `GET /plans/{id}/review` | Lists observations with tool filter, numeric summaries, and citation badges (`Diagnosis`, `Hypothesis`, `Plan`). |
| `?tab=hypotheses` (`?tab=ledger` alias) | Hypothesis Ledger & Diagnosis | `viewer`+ | `GET /runs/{id}` | Ledger table (statement, status, supporting/contrary evidence chips, refutations) + Diagnosis card (`diagnosed`/`unknown`/`escalate`, model vs capped confidence). |
| `?tab=review` | Fact-Driven Plan Review (`RunReviewTab`) | `viewer`+ | `GET /plans/{id}/review`, `GET /plans/{id}/decision`, `POST /plans/{id}/decisions` | Fixed-template plain-language headline, action card, diagnosis & cited evidence, refuted rivals, P1–P10 checks, `CopyableHash` + display-only `Countdown`, untrusted model text boxes, confirmation modal + reviewer decision controls. |
| `?tab=execution` | Broker Execution (`ExecutionTab`) | `viewer`+ | `GET /runs/{id}` | Execution status (`queued`..`refused`), attempts, typed refusal meaning, target before/after versions, B1–B10 audit trail, `uncertain`/`reconciled` explanation. |
| `?tab=verification` | Outcome Verification (`VerificationTab`) | `viewer`+ | `GET /runs/{id}/verification` | Fixed-template verdict (`recovered`/`not_recovered`/`inconclusive`), pre vs post metrics table, rolling interval strip, probe & target state checks, `verifier_version`. |
| `/runs/:runId/evidence/:evidenceId` | Quarantined Evidence Viewer (`EvidenceViewerPage`) | `viewer`+ | `GET /runs/{id}/evidence/{evidence_id}` | Tool-specific rendering (`metrics` table + inline SVG sparkline, `logs` aggregation + rows, `traces` span tree, `deploys` table + diff), `content_hash`, integrity note, `possible_instruction_like_text` chip. |
| `/403`, `/404` | Forbidden / Not Found | Any | — | Typed access-denied and missing/cross-tenant-opaque fallback pages. |

---

## 2. Untrusted-Text Policy & Enforcement

All model-generated prose and external telemetry strings are treated as **untrusted data** and quarantined through [UntrustedText.tsx](file:///e:/opspilot/apps/web/src/components/UntrustedText.tsx):

- **Quarantined Rendering**: Renders strictly as React text nodes (no `dangerouslySetInnerHTML`, no `innerHTML`, no HTML/Markdown interpretation, no dynamic `href`/`src` URLs).
- **Explicit Provenance**: Every quarantined box displays an explicit origin badge (e.g., `untrusted model text`, `logs:orders`, `operator input`) and truncates overly long strings safely with a toggle.
- **Instruction-Like Warning**: Evidence payloads flagged with `possible_instruction_like_text: true` display a visible `instruction-warning-chip` warning badge.
- **Automated CI Enforcement**:
  - [untrustedGuard.test.ts](file:///e:/opspilot/apps/web/src/untrustedGuard.test.ts) scans all `src/**/*.{ts,tsx}` source files and fails the build on `dangerouslySetInnerHTML`, `.innerHTML`, `eval(`, `new Function(`, `document.write(`, or direct JSX interpolation of any field listed in [untrustedFields.ts](file:///e:/opspilot/apps/web/src/components/untrustedFields.ts) outside `UntrustedText.tsx`.
  - [xssCorpus.test.tsx](file:///e:/opspilot/apps/web/src/xssCorpus.test.tsx) injects 9 hostile payloads (`<script>`, `onerror=`, `javascript:`/`data:` URLs, SVG `onload`, template literals, Markdown links, RTL/zero-width characters, 10 KB strings) across Review, Timeline, Evidence Viewer, and Decision flows, asserting zero script execution, zero new DOM element nodes beyond text, and zero unintended navigation/network requests.

---

## 3. Decision Request Contract

Reviewer decisions (`approve` / `reject`) are submitted via `POST /plans/{plan_id}/decisions` ([client.ts](file:///e:/opspilot/apps/web/src/api/client.ts), [RunReviewTab.tsx](file:///e:/opspilot/apps/web/src/pages/RunReviewTab.tsx), [DecisionConfirmDialog.tsx](file:///e:/opspilot/apps/web/src/components/DecisionConfirmDialog.tsx)):

- **Exact Request Body** (no extra fields ever sent; verified by unit test):
  ```json
  {
    "decision": "approve | reject",
    "submitted_plan_hash": "<64-char sha256 from GET /plans/{id}/review>",
    "reason": "<plain text, max 500 chars; required for reject, optional for approve>"
  }
  ```
- **Required Headers & Credentials**:
  - `credentials: 'include'` (`opspilot_session` HttpOnly cookie)
  - `If-Match`: loaded `run.version` integer
  - `Idempotency-Key`: UUID generated once per confirmation dialog open; reused across network retries of the same attempt; regenerated on a new attempt after a typed refusal
  - `X-Requested-With: OpsPilotApp` and `X-CSRF-Token` (from `csrftoken` cookie)
- **Confirmation & Double-Submit Protection**: Clicking **Approve Plan** or **Reject & Escalate** opens an accessible modal (`DecisionConfirmDialog`) restating action, target, service, `current_version -> target_version`, short plan hash, and expiry. Confirm disables immediately on click and while in flight.

---

## 4. Typed Error Table

Implemented in [errors.ts](file:///e:/opspilot/apps/web/src/api/errors.ts) (`100%` branch coverage):

| Error Code | Reloads Plan? | Retry Same Key? | UI Guidance & Next Action |
| :--- | :---: | :---: | :--- |
| `network_error` | No | Yes | Network error; no confirmation received. Retry same attempt (reuses `Idempotency-Key`) or check `GET /plans/{id}/decision`. |
| `plan_hash_mismatch` | Yes | No | Screen hash no longer matches server record. Reloads latest plan before deciding. |
| `plan_not_proposed` / `plan_superseded` / `invalid_plan_status` | Yes | No | Plan is no longer `proposed`. Inspect updated plan or run status. |
| `run_not_in_review` | Yes | No | Run is no longer `needs_review`. Inspect Timeline or Execution. |
| `concurrent_modification` | Yes | No | Run version changed (`expected_version` vs `actual_version`). Reloads latest state. |
| `plan_expired` (`410`) | Yes | No | Approval window expired; run transitioned to `escalated`. Start a new run if needed. |
| `stale_target` (`409`) | Yes | No | Live target version changed (`expected_version` vs `live_version`); plan superseded, run escalated. |
| `already_decided` / `decision_conflict` | Yes | No | Decision already recorded; loads `GET /plans/{id}/decision`. |
| `idempotency_conflict` | Yes | No | `Idempotency-Key` reused with a different decision or reason; resets attempt. |
| `target_state_unavailable` | No | Yes | Live target state could not be verified; no decision recorded. Retry same attempt. |
| `separation_of_duties_violation` | No | No | Reviewer cannot approve a run they created; another reviewer must decide. |
| `csrf_failed` | No | No | CSRF check failed; refresh page to renew `csrftoken` cookie. |
| `forbidden` (`403`) | No | No | Insufficient role; reviewer or admin required. |
| `not_found` (`404`) | No | No | Plan or run not found (same message for cross-tenant). |
| `rate_limited` (`429`) | No | Yes | Too many attempts; displays `Retry-After` seconds when provided. |
| `unauthorized` (`401`) | No | No | Session expired; redirects to `/login?reason=session_expired&returnTo=...`. |

---

## 5. CSP & Security Headers

Configured in [vite.config.ts](file:///e:/opspilot/apps/web/vite.config.ts) (`build.sourcemap: false`, enforced on both `server` and `preview`, and verified by [untrustedGuard.test.ts](file:///e:/opspilot/apps/web/src/untrustedGuard.test.ts)):

| Header | Value |
| :--- | :--- |
| `Content-Security-Policy` | `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self' http://127.0.0.1:8000 http://localhost:8000; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'` |
| `X-Frame-Options` | `DENY` |
| `X-Content-Type-Options` | `nosniff` |
| `Referrer-Policy` | `strict-origin-when-cross-origin` |
| `Permissions-Policy` | `camera=(), microphone=(), geolocation=()` |

Production static hosts (Nginx/CDN) should serve the same headers and set `connect-src` to the deployed API origin only.

---

## 6. Accessibility Results

- **Automated `axe-core` suite** ([a11y.test.tsx](file:///e:/opspilot/apps/web/src/a11y.test.tsx)): **10/10 tests passed** with zero axe violations across `/runs`, all 6 run detail tabs (`timeline`, `evidence`, `hypotheses`, `review`, `execution`, `verification`), Evidence Viewer (`/runs/:id/evidence/ev_1`), `/403`, `/404`, and the open `DecisionConfirmDialog` modal.
- **Additional `axe-core` checks** in [App.test.tsx](file:///e:/opspilot/apps/web/src/App.test.tsx): `/login` and approval flow pass axe with zero violations.
- **Manual Verification Checklist**: Documented in [docs/ui_design.md](ui_design.md) covering keyboard-only approval, ARIA live-region screen-reader announcements, and 200% zoom reflow.

---

## 7. Test Results & Coverage

| Suite | Command | Result | Details |
| :--- | :--- | :--- | :--- |
| Typecheck | `npm run typecheck` | **Passed** | `tsc --noEmit` (0 errors) |
| Lint | `npm run lint` | **Passed** | `eslint .` (0 errors) |
| Unit / Component / A11y / Security + V8 Coverage | `npm run test:coverage` | **14 files, 69/69 passed** | `93.07%` Stmts, `78.89%` Branch, `83.45%` Funcs, `93.07%` Lines (`226.88s` under `maxWorkers: 2`). `UntrustedText.tsx`, `errors.ts`, `DecisionConfirmDialog.tsx`: **100% branch coverage**. |
| XSS Corpus | `src/xssCorpus.test.tsx` | **9/9 passed** | All 9 hostile payload classes rendered inertly. |
| CI Code Scan | `src/untrustedGuard.test.ts` | **2/2 passed** | Zero forbidden DOM/eval sinks or unquarantined untrusted fields; CSP/sourcemap verified. |
| Bundle Secret Scan | `src/bundleSecrets.test.ts` | **1/1 passed** | Zero Feature 2.3 secret patterns in `dist/assets/*.js`. |
| Playwright E2E (Chromium) | `npm run test:e2e` | **8/8 passed (`25.5s`)** | Scenarios (a)–(h) against offline scripted FastAPI backend ([offline_api.py](file:///e:/opspilot/apps/web/e2e/offline_api.py)), `31.44s` total including build/startup/teardown. |

---

## 8. Known Limits

1. **Desktop & Narrow-Window Layout Only**: Responsive layout works cleanly down to narrow windows and 200% zoom, but dedicated mobile touch ergonomics are out of scope.
2. **No Reopen or Undo Actions**: Completed runs (`verified_recovery`, `false_alarm_closed`) are immutable; any follow-up remediation or rollback-of-rollback must be initiated as a **new run** (tracked in [BACKLOG.md](../BACKLOG.md)).
3. **English Only**: All fixed UI templates, badges, and typed error messages are English-only (no i18n bundle).
4. **Offline E2E Backend**: `npm run test:e2e` runs against the scripted FastAPI backend (`apps/web/e2e/offline_api.py`) so it requires zero Docker containers locally; live Postgres + worker/broker UI E2E requires the full Docker Compose stack.

---

## 9. Deviations from `docs/ui_design.md`

1. **Canonical Ledger Tab Query Param**: `RunDetailPage.tsx` uses `?tab=hypotheses` as the canonical tab key in the UI and normalizes `?tab=ledger` as a supported alias so deep links from both specs resolve to the Hypothesis Ledger tab.
2. **Cancel Run Control**: `RunDetailPage.tsx` exposes `Cancel Run` (`POST /runs/{id}/cancel`) for `reviewer`/`admin` on non-terminal runs directly in the header, consistent with the header wireframe.
3. **Same-Origin Vite Preview Proxy for E2E**: `vite.config.ts` configures `preview.proxy` with a `text/html` bypass on `/runs` so `vite preview` can serve the SPA and proxy API/SSE calls on `127.0.0.1:4173` with `SameSite=Strict` cookies during offline E2E and `demo_feature11.py`.
