# OpsPilot Pre-Share Repository Hygiene Report

> **Facts Only:** Every count, file path, and check outcome below comes directly from commands executed on `2026-12-08`. No secret values or sealed case contents were printed.

---

## 1. Tracked-File & Git History Audit

### Summary
- **Tracked files (`git ls-files`):** `1,076` files.
- **Tracked `evals/results/` files:** `436` files; `0` matches for `label|sealed|truth`.
- **Tracked `*snapshot*` files:** `3` source/test files (`scripts/freeze_snapshots.py`, `tests/test_freeze_snapshots_sealed_mode.py`, `tools/read/backends/snapshot.py`); `0` snapshot data directories.
- **Sealed-leak CI gate (`scripts/check_no_sealed_leak.py`):** `OK: zero sealed case IDs, label preimages, or sealed archives found in repository.` (Already wired in `.github/workflows/ci.yml` lines 59–60.)

### Sensitive Path History Checks (`git log --all --stat -- <path>`)

| Path / Pattern | Tracked (`git ls-files`) | Working Tree | Git History (`git log --all --stat`) | Status |
| :--- | :--- | :--- | :--- | :--- |
| `vault.db` | `0` | Present locally (git-ignored) | `0` lines | Clean in git |
| `vault_acceptance.db` | `0` | Present locally (git-ignored) | `0` lines | Clean in git |
| `*.db` | `0` | Local ignored `.pg_test_cluster` / `.mypy_cache` / root `*.db` | `0` lines | Clean in git |
| `scratch/` | `0` | Present locally (git-ignored, 3 scripts) | `0` lines | Clean in git |
| `.env` | `0` | Present locally (git-ignored) | `0` lines | Clean in git |
| `evals/cases/sealed` | `0` | Absent | `0` lines | Clean |
| `sealed_bundle*` | `0` | Absent | `0` lines | Clean |
| `sealed_labels*` | `0` | Absent | `0` lines | Clean |
| `*.gpg` | `0` | Absent | `0` lines | Clean |
| `*.age` | `0` | Absent | `0` lines | Clean |
| `.opspilot-sealed-vault` | `0` | Absent | `0` lines | Clean |
| `.gemini` (Antigravity brain/logs) | `0` | Absent in repo | `0` lines | Clean |
| `data/` | `0` | Present locally (git-ignored) | `0` lines | Clean in git |
| `blind_packets/` | `0` | Present locally (git-ignored) | `0` lines | Clean in git |
| `evals/snapshots/` / `snapshots/` | `0` | Absent | `0` lines | Clean |

---

## 2. Secret Scanning

| Scanner | Scope | Command | Result (Counts Only) |
| :--- | :--- | :--- | :--- |
| Regex secret scan (Python) | Working tree (`1,076` tracked files) | `.\.venv\Scripts\python.exe -c "..."` (`AIzaSy...`, `ghp_...`, `AKIA...`, `PRIVATE KEY`, `xox...`) | `5` test-fixture hits across `5` test files (`tests/test_observability_adversarial.py`, `tests/test_observability_leak_guard.py`, `tests/test_observability_tracer.py`, `tests/test_plan_review.py`, `tests/test_sanitize.py`); **`0` real secrets** |
| Regex secret scan (Python) | Full git history (`174,773` added lines) | `git log -p --all` + regex scan on `+` lines | `5` test-fixture hits; **`0` real secrets** |
| `gitleaks` (`v8.24.0` in `.pre-commit-config.yaml`) | Working tree + history | `Get-Command gitleaks` | **NOT RUN** (`gitleaks` binary not installed locally) — **needs my decision** (install & run before making repo public?) |

---

## 3. File Size Audit (`>= 1 MB`)

| Scope | Command | Result |
| :--- | :--- | :--- |
| Tracked files (`git ls-files`) | `git ls-files` size check (`>= 1048576` bytes) | **`0` tracked files over 1 MB** (largest tracked file is `uv.lock` at `464.2 KB`) |
| Working tree (excluding `.git`, `node_modules`, `.venv`) | `Get-ChildItem -Recurse -File -Force` (`>= 1048576` bytes) | `21` git-ignored files: `19` in `.mypy_cache/3.12/` (`1.31`–`6.07 MB`) and `2` in `.pg_test_cluster/pg_wal/` (`16.0 MB` each) |

---

## 4. `.env.example` & Docker Compose Credential Audit

| Target | Command / Inspection | Result |
| :--- | :--- | :--- |
| `.env.example` | Direct file inspection (lines 1–28) | **PASS** — placeholders only (`POSTGRES_PASSWORD=change-me-local-only`, empty `GEMINI_API_KEY=`, `GEMINI_MODEL=replace-with-supported-model`). |
| `infra/docker-compose.yml` | `Select-String -Path infra/docker-compose*.yml -Pattern "PASSWORD\|TOKEN\|SECRET\|KEY\|PASS"` | **PASS (dev defaults)** — uses `${POSTGRES_PASSWORD:-change-me-local-only}`, `${OPSPILOT_SERVICE_TOKEN:-service-principal-token-test}`, `${OPSPILOT_VERIFIER_PASSWORD:-opspilot_verifier_dev_pw}`. |
| `infra/docker-compose.broker.yml` | Same `Select-String` | **PASS (dev defaults)** — uses `${OPSPILOT_BROKER_PASSWORD:-opspilot_broker_dev_pw}` and `${LAB_ADMIN_TOKEN:-super-secret-admin-token}`. |
| `infra/docker-compose.lab.yml` | Same `Select-String` | **1 FINDING (`needs my decision`)** — line 231 sets `- GF_SECURITY_ADMIN_PASSWORD=admin` literally without `${...}` env substitution; all other tokens/passwords use `${VAR:-dev_default}`. |

---

## 5. `.gitignore`, CI Gate & Repo Docs

- **`.gitignore` updated** to cover: `*.log`, `debug.log`, `*.db-wal`, `*.db-shm`, `evals/snapshots/`, `snapshots/`, `evals/results/dev_round_*/`, `evals/results/sealed_*/`, `evals/results/live_recovery/`, `apps/web/e2e/.demo_feature11_state.json`, `.gemini/`, `.claude/`, `.cursor/`, `.agent/` (alongside existing `.env`, `*.db`, `scratch/`, `evals/cases/sealed/`, `*.gpg`, `*.age`, `build/`, `dist/`, `.idea/`, `.vscode/`).
- **CI sealed-id grep gate**: Already present in `.github/workflows/ci.yml` (`uv run python scripts/check_no_sealed_leak.py`).
- **Added**: Root [SECURITY.md](../SECURITY.md) pointer and [CONTRIBUTING.md](../CONTRIBUTING.md) stating OpsPilot is a portfolio project with a synthetic lab.
- **License (`needs my decision`)**: [LICENSE](../LICENSE) already exists as `MIT License` (`Copyright (c) 2026 OpsPilot contributors`); left unchanged pending your confirmation.

---

## 6. Pending Cleanup Items (Awaiting Owner Approval — Nothing Deleted)

Per Requirement 4, none of the following were deleted or relocated yet:

1. `apps/web/debug.log` (currently staged `A`, not referenced by any test/doc) — **unstage & delete** (`git reset HEAD apps/web/debug.log` + remove file).
2. `apps/web/e2e/.demo_feature11_state.json` (currently tracked & modified `M`, runtime state file written by `apps/web/e2e/capture-screenshots.mjs` and `scripts/demo_feature11.py`) — **untrack only** (`git rm --cached apps/web/e2e/.demo_feature11_state.json`); do **not** delete references in scripts.
3. `project_verifier.md` (`6,968 B`, untracked `??` at repo root, 0 references in tracked files) — **needs my decision** (delete or move to `docs/`).
4. `scratch/` (`inspect_packets.py`, `setup_db.py`, `update_daemon_json.py`, untracked & git-ignored, 0 references in tracked files) — **delete local scratch folder**?
5. `vault.db` (`20,480 B`) & `vault_acceptance.db` (`12,288 B`) at root (untracked & git-ignored) — **delete local SQLite files**?
6. `evals/results/investigator/demo_fixtures/*` (6 tracked files modified `M` in working tree) — **restore with `git checkout -- evals/results/investigator/demo_fixtures`**?
7. Redundant staged `evals/results/adversarial/run_20261207_*.json` (`5` files) and `evals/results/adversarial_final/20261207T165431Z/` (`1` duplicate folder alongside `20261207T165639Z/`) — **needs my decision** (keep only canonical `20261207T165639Z/`).
8. Duplicated `BACKLOG.md` (root) vs `docs/BACKLOG.md` — **needs my decision** (consolidate or archive `docs/BACKLOG.md`).
