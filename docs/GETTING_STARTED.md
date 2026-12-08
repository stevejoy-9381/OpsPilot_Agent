# OpsPilot Getting Started & Cold-Start Benchmark

This guide records the verified **fresh-clone** setup from `README.md` on a clean checkout (`/tmp/opspilot-clean`), including exact commands, pinned tool versions, host requirements, and observed cold-start timings.

---

## 1. Tested Machine Spec & Pinned Tool Versions

- **Environment:** GitHub Codespace (`codespaces-55e6bd`), `2` vCPU, `7.8 GiB` RAM (`0 B` swap), `32 GB` disk (`22 GB`–`39.2 GB` free)
- **Python:** `3.12.16` (requires `>= 3.12`)
- **uv:** `0.13.10` (`~/.local/bin/uv`; non-interactive shells need `export PATH="$HOME/.local/bin:$PATH"`)
- **Node.js / npm:** `v26.13.1` / `npm 11.20.0` (requires `Node >= 22`)
- **Docker / Compose:** `Docker 29.10.1-1` / `Docker Compose v2.40.3` (requires `>= v2.20`)

### Host Requirements
- **`make demo-offline` & `make test-all-offline`**: `4 GB` RAM, `5 GB` free disk (**no Docker required**).
- **`make demo-lab`** (`core` + `lab` + `broker` lean profiles with `mem_limit`s): **`8 GB` RAM recommended (`6 GB` min)**, **`15 GB` free disk** (container `mem_limit` sum is ~`4.6 GiB`).

---

## 2. Cold-Start Timing Table (Observed on Clean Checkout)

| Stage | Command | Cold-Start Time | Cached Time | Notes |
| :--- | :--- | ---: | ---: | :--- |
| Clone | `git clone --depth 1 ... /tmp/opspilot-clean` | ~`12s` | — | Shallow fresh clone |
| Preflight | `cp .env.example .env && make doctor` | `4.22s` | — | `0` failures, `0` warnings |
| Backend Install | `UV_HTTP_TIMEOUT=120 make install` | `25.95s` | — | `uv sync --extra dev` (108 packages; initial `hatchling` fetch timed out once before `UV_HTTP_TIMEOUT=120`) |
| Offline Demo | `make demo-offline` | `8.77s` | — | `DEMO_OFFLINE_OK in 0.22s` (target `< 300s`) |
| Web Install | `make web-install` | `59.38s` | — | `npm install` (`409` packages) |
| Build: `inventory` (lab) | `docker compose ... build inventory` | `54.5s` | `3.58s` | Log saved to `logs/build_inventory.log` |
| Build: `broker` | `docker compose ... build broker` | `24.8s` | `1.42s` | Log saved to `logs/build_broker.log` |
| Build: `verifier` | `docker compose ... build verifier` | `28.5s` | `1.37s` | Log saved to `logs/build_verifier.log` |
| Build: `worker` | `docker compose ... build worker` | `27.4s` | `1.47s` | Log saved to `logs/build_worker.log` |
| Compose Up + Healthy | `docker compose ... up -d` + health waits | `74.0s` | `38.14s` | `postgres`, `lab-postgres`, `gateway /healthz` |
| DB Migrate + Seed | `lab/seed/seed.py` + `alembic upgrade head` + `seed_dev.py` | `6.52s` | `6.52s` | 2 tenants, 6 demo-only users, 7,000 lab rows |
| First Incident (`S1` live) | Deploy `orders v1.3.0` -> rollback -> `v1.0.0` + `gateway /healthz` | `1.99s` | `1.99s` | `DEMO_LAB_OK` (total cached `make demo-lab`: `78.46s`) |

---

## 3. Offline Test Suite (`make test-all-offline`)

Executed in `/tmp/opspilot-clean` (`152.50s` total; `4/8` passed on unmodified `main` before adding `Web build` step):
- `Sealed-leak gate`: **PASS** (`2.47s`)
- `Docker socket guard`: **PASS** (`0.04s`)
- `Web lint`: **PASS** (`2.80s`)
- `Web typecheck`: **PASS** (`4.84s`)
- `Ruff lint`: **FAIL** (`0.23s`, `74` pre-existing lint errors on `main`)
- `Mypy typecheck`: **FAIL** (`27.60s`, pre-existing type errors on `main`)
- `Pytest offline suite`: **FAIL** (`92.84s`, `*_pg.py` tests require `postgres` running via `make db-up`)
- `Web Vitest`: **FAIL** (`21.68s`, `bundleSecrets.test.ts` needed `npm run build` first — fixed in `scripts/test_all_offline.py` by adding `Web build` before `Web Vitest`)

---

## 4. Demo-Only Synthetic Credentials (`scripts/seed_dev.py`)

Printed automatically by `make demo-offline` and `make demo-lab` (never use in production):
- `acme-corp` `reviewer`: `reviewer@acme.example.com` / `acme_reviewer_pw`
- `acme-corp` `admin`: `admin@acme.example.com` / `acme_admin_pw`
- `globex-ltd` `reviewer`: `reviewer@globex.example.com` / `globex_reviewer_pw`
- `globex-ltd` `admin`: `admin@globex.example.com` / `globex_admin_pw`
