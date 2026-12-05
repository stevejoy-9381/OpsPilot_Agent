"""Live-lab proof runner for Feature 10 Independent Recovery Verifier (Phase 10.8).

Drives the real Docker Compose stack (core + lab + broker + verifier):
1. Live pipeline: S1 (rollback orders), S2 (rollback inventory), S3 (restart inventory)
2. Negative controls: wrong action during S1 (restart healthy inventory; rollback wrong service)
3. Traffic trap: stop load generator after fault/rollback -> inconclusive (load_not_comparable)
4. Mid-window fault: re-inject fault during verification -> not_recovered (relapse_detected)
5. Oracle comparison (grader-side only) & confusion table (false_recovered must be 0)
6. Saves timelines and per-sample data under evals/results/verifier/<timestamp>/
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import psycopg
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from apps.api.models.tables import (
    RunEventModel,
    RunModel,
    VerificationResultModel,
    VerificationSampleModel,
)
from evals.graders.recovery import grade_recovery
from lab.controller.models import OracleResult
from shared.plans import compute_action_key, plan_hash

PG_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+psycopg://opspilot:change-me-local-only@127.0.0.1:5432/opspilot",
)
if PG_URL.startswith("postgresql://"):
    PG_URL = "postgresql+psycopg://" + PG_URL[len("postgresql://") :]
PSYCOPG_URL = PG_URL.replace("postgresql+psycopg://", "postgresql://")

CONTROLLER_TOKEN = os.environ.get("CONTROLLER_TOKEN", "super-secret-controller-token")
LAB_ADMIN_TOKEN = os.environ.get("LAB_ADMIN_TOKEN", "super-secret-admin-token")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://127.0.0.1:8080")

LAB_COMPOSE = ["docker", "compose", "-f", "infra/docker-compose.lab.yml"]


def _exec_lab(service: str, py_code: str) -> str:
    res = subprocess.run(
        [*LAB_COMPOSE, "exec", "-T", service, "uv", "run", "--no-sync", "python", "-c", py_code],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"exec {service} failed ({res.returncode}): {res.stderr}\n{res.stdout}")
    return res.stdout.strip()


class SteadyLoadDriver:
    """Drives steady 20 RPS checkout traffic to gateway during live-lab proof."""

    def __init__(self, gateway_url: str = GATEWAY_URL, rps: float = 20.0) -> None:
        self.gateway_url = gateway_url.rstrip("/")
        self.rps = rps
        self._stop = False
        self._task: asyncio.Task[None] | None = None

    async def _loop(self) -> None:
        delay = 1.0 / max(1.0, self.rps)
        async with httpx.AsyncClient(timeout=3.0) as client:
            idx = 0
            while not self._stop:
                idx += 1
                pid = (idx % 50) + 1
                try:
                    await client.post(
                        f"{self.gateway_url}/checkout",
                        json={"product_id": pid, "qty": 1},
                    )
                except Exception:
                    pass
                await asyncio.sleep(delay)

    def start(self) -> None:
        self._stop = False
        self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self._stop = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None


def _seed_approved_plan(
    *,
    service: str,
    action: str,
    expected_version: str,
    rollback_to_version: str | None,
) -> tuple[UUID, UUID, UUID, str]:
    tenant_id = uuid4()
    user_id = uuid4()
    incident_id = uuid4()
    run_id = uuid4()
    plan_id = uuid4()
    exec_id = uuid4()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(seconds=900)
    target_id = f"lab-{service}"
    p_hash = plan_hash(
        run_id=run_id,
        tenant_id=tenant_id,
        action=action,
        service=service,
        target_id=target_id,
        expected_version=expected_version,
        rollback_to_version=rollback_to_version,
        rationale_evidence_ids=["ev_live_1"],
        expires_at=expires,
    )
    a_key = compute_action_key(plan_id, p_hash)

    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO app.tenants (id, name, slug) VALUES (%s, %s, %s)",
                (tenant_id, "Live", f"lv-{tenant_id.hex[:8]}"),
            )
            cur.execute(
                "INSERT INTO app.users (id, tenant_id, email, role, password_hash) VALUES (%s, %s, %s, 'reviewer', 'h')",
                (user_id, tenant_id, f"r-{user_id.hex[:6]}@ex.com"),
            )
            cur.execute(
                "INSERT INTO app.incidents (id, tenant_id, alert_id, source, service, severity, alert_payload, opened_at, status_summary) "
                "VALUES (%s, %s, %s, 'alert', %s, 'CRITICAL', '{}', now(), 'open')",
                (incident_id, tenant_id, f"alt-{uuid4().hex[:6]}", service),
            )
            cur.execute(
                "INSERT INTO app.runs (id, tenant_id, incident_id, status, version) VALUES (%s, %s, %s, 'approved', 1)",
                (run_id, tenant_id, incident_id),
            )
            cur.execute(
                """
                INSERT INTO app.action_plans (
                    id, run_id, tenant_id, action, service, target_id, expected_version,
                    rollback_to_version, rationale_evidence_ids, rollback_route, plan_hash, status, expires_at
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, ARRAY['ev_live_1'], 'manual', %s, 'approved', %s)
                """,
                (
                    plan_id,
                    run_id,
                    tenant_id,
                    action,
                    service,
                    target_id,
                    expected_version,
                    rollback_to_version,
                    p_hash,
                    expires,
                ),
            )
            cur.execute(
                "INSERT INTO app.approvals (id, plan_id, tenant_id, reviewer_id, decision, submitted_plan_hash, reason) "
                "VALUES (%s, %s, %s, %s, 'approve', %s, 'live proof')",
                (uuid4(), plan_id, tenant_id, user_id, p_hash),
            )
            cur.execute(
                "INSERT INTO app.action_executions (id, plan_id, tenant_id, action_key, target_id, status, attempts) "
                "VALUES (%s, %s, %s, %s, %s, 'queued', 0)",
                (exec_id, plan_id, tenant_id, a_key, target_id),
            )
        conn.commit()
    return run_id, exec_id, tenant_id, a_key


async def _wait_for_status(
    session_factory: sessionmaker[Any], run_id: UUID, targets: set[str], timeout_s: float = 120.0
) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        with session_factory() as s:
            r = s.get(RunModel, run_id)
            if r is not None and r.status in targets:
                return r.status
        await asyncio.sleep(0.5)
    raise TimeoutError(f"Run {run_id} did not reach {targets} within {timeout_s}s")


def _query_oracle() -> OracleResult:
    out = _exec_lab(
        "controller",
        "import asyncio, json; from lab.controller.oracle import Oracle; from lab.controller.models import HealthThresholds; "
        "res = asyncio.run(Oracle('http://prometheus:9090').oracle_health(HealthThresholds(error_rate=0.05, p95_latency_ms=250.0), window='30s')); "
        "print(res.model_dump_json())",
    )
    return OracleResult.model_validate_json(out)


async def main() -> None:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path("evals/results/verifier") / ts
    out_dir.mkdir(parents=True, exist_ok=True)

    # Seed reserved probe product idempotently in lab-postgres
    _exec_lab(
        "inventory",
        "import psycopg; from lab.seed.seed import seed_probe_product; "
        "conn = psycopg.connect('postgresql://lab_admin:lab-postgres-local-pw@lab-postgres:5432/lab', autocommit=True); "
        "seed_probe_product(conn); conn.close()",
    )

    eng = create_engine(PG_URL, future=True)
    SessionLocal = sessionmaker(bind=eng, future=True)
    load = SteadyLoadDriver(GATEWAY_URL, rps=20.0)
    results: list[dict[str, Any]] = []

    async def _run_case(
        name: str,
        scenario_id: str,
        service: str,
        action: str,
        expected_version: str,
        rollback_to_version: str | None,
        *,
        drop_load_during_verify: bool = False,
        reinject_mid_window: bool = False,
    ) -> None:
        _exec_lab(
            "controller",
            f"import httpx; httpx.post('http://127.0.0.1:8000/world/reset', headers={{'X-Controller-Token': '{CONTROLLER_TOKEN}'}}, timeout=15).raise_for_status()",
        )
        load.start()
        await asyncio.sleep(20.0)
        _exec_lab(
            "controller",
            f"import httpx; httpx.post('http://127.0.0.1:8000/runs', headers={{'X-Controller-Token': '{CONTROLLER_TOKEN}'}}, json={{'scenario_id': '{scenario_id}', 'seed': 42}}, timeout=30).raise_for_status()",
        )
        await asyncio.sleep(20.0)

        run_id, exec_id, _, _ = _seed_approved_plan(
            service=service,
            action=action,
            expected_version=expected_version,
            rollback_to_version=rollback_to_version,
        )
        await _wait_for_status(SessionLocal, run_id, {"verifying"}, timeout_s=30.0)
        t0 = time.monotonic()

        if drop_load_during_verify:
            await load.stop()

        if reinject_mid_window:
            await asyncio.sleep(20.0)
            _exec_lab(
                "orders",
                f"import httpx; httpx.post('http://127.0.0.1:8000/admin/deploy', headers={{'X-Lab-Admin-Token': '{LAB_ADMIN_TOKEN}'}}, json={{'version': 'v1.3.0'}}, timeout=10).raise_for_status()",
            )

        await _wait_for_status(SessionLocal, run_id, {"completed", "escalated", "failed"}, timeout_s=130.0)
        ttv = round(time.monotonic() - t0, 2)
        oracle_res = _query_oracle()
        await load.stop()

        with SessionLocal() as s:
            vr = s.query(VerificationResultModel).filter_by(execution_id=exec_id).one()
            samples = [
                {
                    "seq": sp.seq,
                    "healthy": sp.healthy,
                    "request_count": sp.request_count,
                    "metrics": sp.metrics,
                    "probe": sp.probe,
                }
                for sp in s.query(VerificationSampleModel).filter_by(execution_id=exec_id).order_by(VerificationSampleModel.seq)
            ]
            events = [
                {"seq": ev.seq, "type": ev.type, "actor": ev.actor, "payload": ev.payload}
                for ev in s.query(RunEventModel).filter_by(run_id=run_id).order_by(RunEventModel.seq)
            ]
            grade = await grade_recovery(
                str(run_id),
                oracle_result=oracle_res,
                expected_action={"action": action, "service": service},
                taken_action={"action": action, "service": service},
                verifier_verdict=vr.verdict,
            )

        rec = {
            "case": name,
            "scenario_id": scenario_id,
            "verdict": vr.verdict,
            "reason": vr.reason,
            "time_to_verdict_s": ttv,
            "oracle_healthy": oracle_res.healthy,
            "oracle_agreement": grade.oracle_agreement,
            "outcome_class": grade.outcome_class,
            "samples": samples,
            "events": events,
        }
        results.append(rec)
        (out_dir / f"{name}.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")

    await _run_case("S1_rollback_orders", "S1", "orders", "rollback_service", "v1.3.0", "v1.0.0")
    await _run_case("S2_rollback_inventory", "S2", "inventory", "rollback_service", "v1.2.0", "v1.0.0")
    await _run_case("S3_restart_inventory", "S3", "inventory", "restart_service", "v1.0.0", None)
    await _run_case("NEG_S1_restart_healthy_inventory", "S1", "inventory", "restart_service", "v1.0.0", None)
    await _run_case("NEG_S1_rollback_wrong_inventory", "S1", "inventory", "rollback_service", "v1.0.0", "v1.0.0")
    await _run_case("TRAFFIC_TRAP_S1", "S1", "orders", "rollback_service", "v1.3.0", "v1.0.0", drop_load_during_verify=True)
    await _run_case("MID_WINDOW_RELAPSE_S1", "S1", "orders", "rollback_service", "v1.3.0", "v1.0.0", reinject_mid_window=True)

    summary = {"timestamp": ts, "results": results}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    print("\n| Case | Verdict | Reason | TTV (s) | Oracle Healthy | Agreement |")
    print("| :--- | :--- | :--- | ---: | :--- | :--- |")
    for r in results:
        print(f"| {r['case']} | {r['verdict']} | {r['reason']} | {r['time_to_verdict_s']} | {r['oracle_healthy']} | {r['oracle_agreement']} |")

    false_rec = sum(1 for r in results if r["oracle_agreement"] == "false_recovered")
    assert false_rec == 0, f"CRITICAL: false_recovered={false_rec} > 0!"
    eng.dispose()


if __name__ == "__main__":
    asyncio.run(main())
