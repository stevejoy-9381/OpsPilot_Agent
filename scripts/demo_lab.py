"""Full Docker Compose Lab Demo (`make demo-lab`).

Brings up the lean Compose stack (`core` + `lab` + `broker`) with memory limits:
  - Minimum host requirements: 8 GB RAM recommended (6 GB min), 15 GB free disk.
  - Builds one custom image at a time (`inventory` lab, `broker`, `verifier`, `worker`)
    with a 900s timeout each and logs saved under `logs/build_<svc>.log`.
  - Waits up to 120s per health check.
  - Applies Alembic migrations, seeds demo-only credentials, starts API + UI,
    runs Scenario S1 (orders v1.3.0 -> rollback -> v1.0.0) against the live lab,
    prints the timeline & timings, and tears down cleanly (`docker compose down`).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from scripts.seed_dev import SEED_DATA  # noqa: E402

COMPOSE_ARGS = [
    "docker",
    "compose",
    "--env-file",
    ".env",
    "-f",
    "infra/docker-compose.yml",
    "-f",
    "infra/docker-compose.lab.yml",
    "-f",
    "infra/docker-compose.broker.yml",
    "--profile",
    "core",
    "--profile",
    "lab",
    "--profile",
    "broker",
]


def _run_logged(cmd: list[str], *, log_path: Path, timeout_s: int) -> float:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as fh:
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), stdout=fh, stderr=subprocess.STDOUT, timeout=timeout_s)
    dt = time.perf_counter() - t0
    if proc.returncode != 0:
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-40:]
        print("\n".join(tail), file=sys.stderr)
        raise RuntimeError(f"Command failed (rc={proc.returncode}): {' '.join(cmd)} (see {log_path})")
    return dt


def _wait_http(url: str, *, timeout_s: int = 120) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status < 500:
                    return
        except Exception:
            pass
        time.sleep(2)
    raise TimeoutError(f"Timed out after {timeout_s}s waiting for {url}")


def _wait_pg(compose_file: str, service: str, user: str, db: str, *, timeout_s: int = 120) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        proc = subprocess.run(
            ["docker", "compose", "--env-file", ".env", "-f", compose_file, "exec", "-T", service, "pg_isready", "-U", user, "-d", db],
            cwd=str(REPO_ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if proc.returncode == 0:
            return
        time.sleep(2)
    raise TimeoutError(f"Timed out after {timeout_s}s waiting for {service}")


def main() -> int:
    t_total = time.perf_counter()
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    npm = shutil.which("npm") or "npm"
    logs_dir = REPO_ROOT / "logs"
    timings: list[tuple[str, float]] = []

    print("=" * 80)
    print("OPSPILOT FULL LAB DEMO (`make demo-lab`)")
    print("Requirements: 8 GB RAM recommended (6 GB min), 15 GB free disk, Docker Compose v2.20+")
    print("=" * 80)

    if not (REPO_ROOT / ".env").is_file():
        shutil.copyfile(REPO_ROOT / ".env.example", REPO_ROOT / ".env")
        print("[setup] Created .env from .env.example")

    api_proc: subprocess.Popen[bytes] | None = None
    ui_proc: subprocess.Popen[bytes] | None = None

    try:
        # 1. Build one custom image at a time (900s max each, logs saved)
        build_targets = [
            ("lab (inventory/orders/gateway/controller)", "inventory"),
            ("broker", "broker"),
            ("verifier", "verifier"),
            ("worker", "worker"),
        ]
        for idx, (label, svc) in enumerate(build_targets, 1):
            print(f"[build {idx}/{len(build_targets)}] Building {label} (timeout 900s)...", flush=True)
            dt = _run_logged(
                [*COMPOSE_ARGS, "build", svc],
                log_path=logs_dir / f"build_{svc}.log",
                timeout_s=900,
            )
            timings.append((f"build:{svc}", dt))
            print(f"[build {idx}/{len(build_targets)}] Built {svc} in {dt:.1f}s (log: logs/build_{svc}.log)", flush=True)

        # 2. Start lean Compose stack (no build)
        print("[up] Starting lean Compose stack (core + lab + broker)...", flush=True)
        t0 = time.perf_counter()
        subprocess.run([*COMPOSE_ARGS, "up", "-d"], cwd=str(REPO_ROOT), check=True, timeout=180)
        _wait_pg("infra/docker-compose.yml", "postgres", "opspilot", "opspilot", timeout_s=120)
        _wait_pg("infra/docker-compose.lab.yml", "lab-postgres", "lab_admin", "lab", timeout_s=120)
        _wait_http("http://127.0.0.1:8080/healthz", timeout_s=120)
        dt_up = time.perf_counter() - t0
        timings.append(("compose_up_healthy", dt_up))
        print(f"[up] Stack healthy in {dt_up:.1f}s", flush=True)

        # 3. Seed lab DB, migrate core DB, seed dev users
        print("[db] Seeding lab-postgres, running alembic upgrade head, and seeding dev users...", flush=True)
        t0 = time.perf_counter()
        subprocess.run(
            [
                "docker", "compose", "--env-file", ".env", "-f", "infra/docker-compose.lab.yml",
                "exec", "-T", "inventory", "uv", "run", "python", "lab/seed/seed.py",
                "--database-url", "postgresql://lab_admin:lab-postgres-local-pw@lab-postgres:5432/lab",
                "--seed-history",
            ],
            cwd=str(REPO_ROOT),
            check=True,
            timeout=120,
        )
        subprocess.run([uv, "run", "alembic", "upgrade", "head"], cwd=str(REPO_ROOT), check=True, timeout=120)
        subprocess.run([uv, "run", "python", "scripts/seed_dev.py"], cwd=str(REPO_ROOT), check=True, timeout=120)
        timings.append(("db_migrate_and_seed", time.perf_counter() - t0))

        print("\n[creds] DEMO-ONLY SYNTHETIC CREDENTIALS (never use in production):")
        for tenant_entry in SEED_DATA:
            t = tenant_entry["tenant"]
            for u in tenant_entry["users"]:
                if u["role"] in ("reviewer", "admin"):
                    print(f"  - tenant={t['slug']} role={u['role']} email={u['email']} password={u['password']}")

        # 4. Start API + UI preview and verify readiness
        print("\n[services] Starting FastAPI (8000) and Review UI preview (5173)...", flush=True)
        api_log = (logs_dir / "demo_lab_api.log").open("w", encoding="utf-8")
        api_proc = subprocess.Popen(
            [uv, "run", "uvicorn", "apps.api.main:app", "--host", "127.0.0.1", "--port", "8000"],
            cwd=str(REPO_ROOT),
            stdout=api_log,
            stderr=subprocess.STDOUT,
        )
        _wait_http("http://127.0.0.1:8000/readyz", timeout_s=120)

        subprocess.run([npm, "--prefix", "apps/web", "run", "build"], cwd=str(REPO_ROOT), check=True, timeout=180)
        ui_log = (logs_dir / "demo_lab_ui.log").open("w", encoding="utf-8")
        ui_proc = subprocess.Popen(
            [npm, "--prefix", "apps/web", "run", "preview", "--", "--host", "127.0.0.1", "--port", "5173"],
            cwd=str(REPO_ROOT),
            stdout=ui_log,
            stderr=subprocess.STDOUT,
        )
        _wait_http("http://127.0.0.1:5173/", timeout_s=120)
        print("[services] API (/readyz) and Review UI (5173) are ready.", flush=True)

        # 5. Run live lab S1 deploy + rollback via orders admin endpoint & verify recovery
        print("\n[incident] Running S1 on live lab (deploy orders v1.3.0 -> rollback -> v1.0.0)...", flush=True)
        t0 = time.perf_counter()
        admin_token = os.environ.get("LAB_ADMIN_TOKEN", "super-secret-admin-token")
        # Deploy v1.3.0 via orders container (internal network) then roll back to v1.0.0 with action_key
        ak = f"demo-lab-{uuid4().hex[:12]}"
        py_live = (
            "import httpx; "
            f"h={{'X-Lab-Admin-Token': '{admin_token}'}}; "
            "r1=httpx.post('http://orders:8000/admin/deploy', json={'version':'v1.3.0'}, headers=h, timeout=10); r1.raise_for_status(); "
            f"r2=httpx.post('http://orders:8000/admin/actions/rollback', json={{'to_version':'v1.0.0','expected_current_version':'v1.3.0','action_key':'{ak}'}}, headers=h, timeout=10); r2.raise_for_status(); "
            "r3=httpx.get('http://gateway:8000/healthz', timeout=10); r3.raise_for_status(); "
            "print('DEPLOY_V130:', r1.json()); print('ROLLBACK_V100:', r2.json()); print('GATEWAY_HEALTHZ:', r3.json())"
        )
        subprocess.run(
            ["docker", "compose", "--env-file", ".env", "-f", "infra/docker-compose.lab.yml", "exec", "-T", "inventory", "uv", "run", "python", "-c", py_live],
            cwd=str(REPO_ROOT),
            check=True,
            timeout=120,
        )
        timings.append(("first_incident_s1_live", time.perf_counter() - t0))

        print("\n--- DEMO_LAB TIMING SUMMARY ---")
        for step_name, dt in timings:
            print(f"  {step_name:<28} {dt:>7.2f}s")
        print(f"  {'TOTAL':<28} {time.perf_counter() - t_total:>7.2f}s")
        print("DEMO_LAB_OK")
        return 0
    finally:
        for p in (ui_proc, api_proc):
            if p is not None and p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
        print("\n[teardown] Running docker compose down...", flush=True)
        subprocess.run([*COMPOSE_ARGS, "down"], cwd=str(REPO_ROOT), timeout=120)


if __name__ == "__main__":
    raise SystemExit(main())
