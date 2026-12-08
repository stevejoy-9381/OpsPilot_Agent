# OpsPilot Security Hygiene Report

**Generated**: `2026-12-07`  
**Policy**: Findings are recorded as dated entries (no silent fixes). No unapproved external scanner dependencies were added.

---

## 1. Secret Scanning (Working Tree & Full Git History)

| Scope | Command | Result |
| :--- | :--- | :--- |
| Working tree (`1057` tracked files) | `git ls-files` + regex scan (`AIzaSy...`, `ghp_...`, `AKIA...`, `PRIVATE KEY`, `xox...`) | `2` test-fixture hits (`tests/test_plan_review.py`, `tests/test_sanitize.py`), `0` real secrets |
| Full git history (`71` commits) | `git log -p --all` + regex scan on added lines | `2` test-fixture hits (commits `f7d0f52bba37`, `a58806fcff9d`), `0` real secrets |
| Pre-commit `gitleaks` (`v8.24.0`) | `gitleaks` (configured in `.pre-commit-config.yaml`) | **not run** (`gitleaks` binary not installed locally or in Codespace) |

---

## 2. Dependency Audit (Python & npm)

### npm (`apps/web`)
- **Command**: `npm --prefix apps/web audit --json`
- **Packages audited**: `459` total (`12` prod, `445` dev, `54` optional, `18` peer)
- **Vulnerabilities (`17` total)**: `0` info, `2` low, `10` moderate, `1` high, `4` critical (all in dev/test dependencies: `vitest`, `@vitest/coverage-v8`, `@vitest/mocker`, `vite`, `@typescript-eslint/*`, `@eslint/plugin-kit`)
- **Packages with install scripts (`hasInstallScript: true`)**: `3` (`node_modules/esbuild`, `node_modules/fsevents`, `node_modules/msw`)
- **Unused runtime dependencies**: `0` (`4/4` `dependencies` referenced in `apps/web/src/`)

### Python (`pyproject.toml` & `uv.lock`)
- **Command**: `tomllib` parse of `pyproject.toml` & `uv.lock`
- **Pinned versions**: `20` declared runtime dependencies; `111` locked packages in `uv.lock`
- **Python CVE audit (`pip-audit` / `safety`)**: **not run** (no offline/installed Python CVE scanner; no unapproved dependency added)
- **Unused dependency scan**: `opentelemetry-api`, `opentelemetry-sdk`, `opentelemetry-exporter-otlp`, `opentelemetry-instrumentation-fastapi`, `opentelemetry-instrumentation-httpx` flagged only by naive package-to-module-name matching (their import root is `opentelemetry`).

---

## 3. Container & Compose Configuration Checks (`scripts/check_container_hygiene.py`)

- **Command**: `.\.venv\Scripts\python.exe scripts/check_container_hygiene.py`
- **Summary**: `3` compose files, `15` services, **`53` violations** (`2` services fully compliant: `broker`, `verifier`; `13` services with missing hardening flags; `0` docker.sock mounts; `0` privileged; `0` host network; `15/15` mem_limit present).

| File | Service | Non-Root | Read-Only | Drop ALL | No-New-Priv | No Docker Sock | Not Priv | No Host Net | Mem Limit | No Hardcoded Secret | Violations |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `docker-compose.broker.yml` | `broker` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS | `[]` |
| `docker-compose.yml` | `verifier` | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS | PASS | `[]` |
| `docker-compose.yml` | `worker` | FAIL | FAIL | FAIL | FAIL | PASS | PASS | PASS | PASS | PASS | 4 (`user`, `read_only`, `cap_drop`, `no-new-privileges`) |
| `docker-compose.yml` | `postgres` | FAIL | FAIL | FAIL | FAIL | PASS | PASS | PASS | PASS | PASS | 4 |
| `docker-compose.yml` | `redis` | FAIL | FAIL | FAIL | FAIL | PASS | PASS | PASS | PASS | PASS | 4 |
| `docker-compose.lab.yml` | `grafana` | FAIL | FAIL | FAIL | FAIL | PASS | PASS | PASS | PASS | FAIL | 5 (+ `GF_SECURITY_ADMIN_PASSWORD`) |
| `docker-compose.lab.yml` | `controller`, `gateway`, `inventory`, `orders`, `lab-postgres`, `lab-redis`, `load-generator`, `otel-collector`, `prometheus` (`9` services) | FAIL | FAIL | FAIL | FAIL | PASS | PASS | PASS | PASS | PASS | 4 each (`user`, `read_only`, `cap_drop`, `no-new-privileges`) |

- **Image layer secret inspection (`docker history --no-trunc` in Codespace)**: `opspilot-broker` (`0` secret hits), `opspilot-verifier` (`0` secret hits).

---

## 4. Image Vulnerability Scanner (`trivy`)
- **Result**: **not run** (requires user approval to install/run `trivy` in Codespaces).

---

## 5. Configuration Review

| Check | Source | Finding (`2026-12-07`) |
| :--- | :--- | :--- |
| `.env.example` placeholders | `.env.example` | PASS — placeholders only (`change-me-local-only`, empty `GEMINI_API_KEY=`, `replace-with-supported-model`). |
| CORS allowlist | `apps/api/main.py` | PASS — explicit `allow_origins=["http://localhost:5173"]`. |
| Cookie flags | `apps/api/auth/routes.py` | PASS — session cookie uses `httponly=True`, `samesite="strict"`, `secure=is_prod`; CSRF cookie uses `samesite="strict"`, `secure=is_prod`. |
| CSP header | `apps/web/vite.config.ts` | PASS — `Content-Security-Policy: CSP_HEADER` configured. |
| Default passwords in compose | `infra/docker-compose.lab.yml` | **FINDING (`2026-12-07`)** — `grafana` sets `GF_SECURITY_ADMIN_PASSWORD` directly in compose instead of `${...}` env substitution. |
