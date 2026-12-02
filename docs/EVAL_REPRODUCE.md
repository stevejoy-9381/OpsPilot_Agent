# Reproducing OpsPilot Evaluation Results

This guide provides one reproducible command per evaluation level. Offline CI runs use deterministic mocks and `FakeLLMClient`; live-lab and Gemini API runs remain manual.

## Reproducible Commands

| Level | Command | Network / API Key | Description |
| --- | --- | --- | --- |
| **Estimate (no calls)** | `make eval-estimate` | None | Prints worst-case calls, tokens, notional USD, and RPM duration for `dev` (`40` cases, `trials=1`) and `sealed` (`20` cases, `trials=3`). |
| **Dev Run (offline)** | `make eval-dev` | `GEMINI_API_KEY` + Postgres | Runs the `40` dev cases (`b0,b1,b2,agent`, `trials=1`) against frozen snapshots (`evals/results/dev_round_1/`) and grades them. |
| **Report & Claims Audit** | `make eval-report` | None | Regenerates `docs/EVAL_REPORT.md`, `docs/EVAL_SUMMARY_README.md`, and `evals/results/final_report/*.{json,csv}` from stored results, then runs `scripts/verify_eval_claims.py`. |
| **Sealed Verification** | `make eval-sealed-verify` | None | Verifies `evals/manifest.json` integrity, `evals/preregistration.json` hashes against disk, `scripts/check_no_sealed_leak.py`, and stored `evals/results/sealed_v1/aggregates.json` (if present). |
| **Sealed Execution (owner)** | `make eval-sealed-run` | `GEMINI_API_KEY` + GPG passphrase | Interactive owner-only command run in Codespaces: verifies tag/hashes, prompts for confirmation + `getpass` passphrase, unpacks to `0700` temp dir, runs `sealed_v1`, grades, shreds temp dir, and prints only aggregates + gate output. |
| **Live Recovery Subset** | `make eval-live-recovery` | Docker Compose lab (Codespaces) | Selects eligible sealed diagnosable cases + 5 deterministic dev cases and runs live-lab verification with `TEST_HARNESS_REVIEWER` via `ApprovalService`. |

## What a Third-Party Reader Can and Cannot Verify

Without the encrypted sealed bundle passphrase or unpacked sealed labels:

- **You CAN verify:**
  1. All `40` dev cases (`evals/cases/dev/*.yaml`), dev snapshot validity, and dev grading outputs.
  2. `evals/manifest.json` SHA-256 integrity (`manifest_sha256`, `sealed_archive_sha256`, `0` template overlap between dev and sealed `template_id_hash` values).
  3. Every frozen hash in `evals/preregistration.json` (`eval-prereg-v1`) against the working tree (`prompts`, `policy_version`, `verifier_version`, `evals/grading/`, `docs/eval_gate.yaml`).
  4. Zero sealed-ID / ground-truth leaks (`scripts/check_no_sealed_leak.py`, import-graph tests).
  5. Sealed aggregate tables and gate evaluator outputs in `evals/results/sealed_v1/aggregates.json` and `docs/EVAL_REPORT.md` once published.
- **You CANNOT verify without the sealed labels:**
  1. Re-grading individual sealed case outputs from raw traces against `labels.json`.
  2. Inspecting per-case sealed prompt/evidence content.
