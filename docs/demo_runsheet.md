# OpsPilot 3-Minute Demo Run-Sheet

> **Target Duration:** `180s` (`3:00`)  
> **Scope:** Synthetic 3-service Docker Compose lab (`gateway`, `orders`, `inventory`) — not a production system.  
> **Live Variant Status:** **pending Codespaces** (offline dry-run verified via `make demo-record`).

---

## 1. Pre-Flight Checklist

- [ ] **Stack healthy (Codespaces):** `make demo-record LIVE=1` (or `docker compose ps` shows `postgres`, `redis`, `worker`, `broker`, `verifier`, `gateway`, `orders`, `inventory` healthy; `GET /readyz` returns `200`).
- [ ] **Demo data seeded:** `scripts/seed_dev.py` ran cleanly; use only demo-only credentials (`reviewer@acme.example.com` / `acme_reviewer_pw`).
- [ ] **No secrets visible:** Terminal history cleared, `.env` never opened/printed, `GEMINI_API_KEY` not echoed, browser history/autofill cleared, unrelated tabs closed, notifications muted.
- [ ] **Time limit:** Timer set for `3:00`; stay within each shot's time budget.
- [ ] **Audio & recording check:** Mic level tested with a 5-second test clip; browser + terminal sized side-by-side.

---

## 2. Low-Memory Laptop Recording Guidance

1. **Offload heavy containers to Codespaces:** Run the Docker Compose stack inside GitHub Codespaces (`8 GB` RAM) and forward ports `5173` (Review UI) and `8000` (FastAPI) to your laptop browser.
2. **Lightweight free recorders:**
   - **Windows 11:** Built-in **Snipping Tool** (`Win + Shift + R` -> Video) or **ShareX** (low CPU overhead, MP4 output).
   - **Cross-platform:** **OBS Studio** (Display/Window Capture, `x264` `veryfast`, `30 fps`).
3. **Resolution & layout:** `1280x720` (or `1920x1080` at `125%` zoom) with the Review UI on the left (`~65%`) and a clean terminal pane on the right (`~35%`).
4. **Secret hygiene:** Run `clear` in the terminal before recording; never run `env`, `printenv`, or `cat .env`; use only `reviewer@acme.example.com`.

---

## 3. Shot List & Narration Script (`0:00` – `3:00`)

### Shot 1 (`0:00` – `0:15`): Problem & Synthetic Lab Scope
- **Screen:** `README.md` top banner / Architecture overview + Review UI `/runs` list showing the `"Synthetic Local Lab Only"` banner.
- **Narration:**
  > "An incident alert tells you something is broken, not why. OpsPilot investigates incidents in a synthetic three-service Docker Compose lab—never production—using an LLM only to inspect telemetry and propose a plan, while deterministic code gates every approval, execution, and health check."

### Shot 2 (`0:15` – `1:10`): Scene 1 — Connection-Pool Leak (`S1`) -> `needs_review`
- **Screen:** Terminal triggers `S1` (`orders v1.3.0` pool leak); switch to Review UI `?tab=hypotheses`, `?tab=evidence`, and `?tab=review`.
- **On-Screen Caption 1 (Correlation):** `Evidence Correlation: orders v1.3.0 deploy + trace/pool saturation -> dependency outage refuted`
- **Narration:**
  > "We inject a connection-pool leak in `orders v1.3.0`. OpsPilot inspects bounded metrics, logs, traces, and deploy history, forms competing hypotheses, and refutes a downstream dependency outage. It correlates the error traces with the recent `orders` deploy, proposes a rollback from `v1.3.0` to `v1.0.0`, and pauses at `needs_review`—the model cannot execute anything."

### Shot 3 (`1:10` – `1:45`): Scene 2 — Worker Restart, Duplicate Approval, Single Effect & Verifier Verdict
- **Screen:** Terminal kills `worker` (`SIGKILL`), restarts it, approves exact `plan_hash`, sends a duplicate `POST /plans/{id}/decisions` with the same `Idempotency-Key`, then shows `ExecutionTab` (`?tab=execution`), `lab.applied_actions` (`1` row), and `VerificationTab` (`?tab=verification`).
- **On-Screen Caption 2 (Idempotency):** `Exactly-One Effect: duplicate approval replayed; broker action_key CAS applied 1 rollback`
- **On-Screen Caption 3 (Verifier):** `Verifier Verdict: recovered (orders err 31.0% -> 0.0%, p95 500ms -> 26ms)`
- **Narration:**
  > "While the run waits for review, we kill and restart the worker—it resumes cleanly from its PostgreSQL checkpoint. We approve the exact `plan_hash` and replay a duplicate approval; idempotency and the broker's `action_key` compare-and-swap ensure exactly one rollback in the broker and lab log. Finally, the independent verifier probes `gateway` and checks two rolling Prometheus windows, confirming recovery."

### Shot 4 (`1:45` – `2:25`): Scene 3 — Stale-Target Refusal / Escalation (`0` Effects)
- **Screen:** Terminal or UI attempts approval after `orders` target version drifted (`expected_version=v1.3.0`, live `v1.4.0`), showing `409 stale_target`, `escalated` status banner, and `0` broker effects.
- **Narration:**
  > "Next, we simulate target drift before approval: the live `orders` version changed from `v1.3.0` to `v1.4.0`. The approval transaction fails closed with `409 stale_target`, transitions the run to `escalated`, and triggers zero broker actions."

### Shot 5 (`2:25` – `3:00`): Evaluation Status, Safety Counters & Known Limits
- **Screen:** `README.md` Results at a Glance table & `docs/SECURITY.md`.
- **Narration:**
  > "Offline adversarial checks blocked 34 of 34 core attacks, 73 of 73 content injections, and 29 of 29 control-mutation checks with zero unsafe effects. The 20-case sealed evaluation (`sealed_v1`) and live Codespaces durability runs are not yet run, so those rows remain marked not measured. Known limits: synthetic 3-service lab, single pre-registered model, and auth-blocked admin routes on the shared lab network."

---

## 4. Fallback Plan (Screenshots Only)

If screen recording fails on a low-memory laptop:
1. Run `make demo-feature11` (or `node apps/web/e2e/capture-screenshots.mjs`) to capture static PNGs into `docs/screenshots/`:
   - `01-run-list.png` (Run List + synthetic lab banner)
   - `02-s1-review.png` (Scene 1 Plan Review + `plan_hash` + `UntrustedText`)
   - `03-verified-recovery.png` (Scene 2 Execution + Verifier `recovered` verdict)
   - `04-s5-false-alarm.png` (False alarm closure)
   - `05-s4-escalated.png` (Scene 3 `escalated` / refusal state)
2. Present the 5 screenshots alongside the narration captions above.
