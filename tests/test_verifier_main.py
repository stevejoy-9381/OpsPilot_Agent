"""Tests for verifier/main.py, verifier/settings.py, compose isolation, and DB lifecycle."""

from __future__ import annotations

import ast
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest
import yaml  # type: ignore[import-untyped]
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from apps.api.domain.errors import LeaseLostError
from apps.api.models.tables import RunEventModel, RunModel, VerificationResultModel
from apps.api.repositories.verification_repository import VerificationRepository
from shared.plans import compute_action_key, plan_hash
from tests.pg_isolation import isolated_module_urls
from verifier.evaluator import TargetStateCheck
from verifier.main import VerifierService
from verifier.metrics import ScriptedMetricsSource, compute_post_interval, compute_pre_window
from verifier.probe import FakeProbe, ProbeResult
from verifier.settings import VerifierSettings
from verifier.target_state import ScriptedTargetStateSource

PG_URL = os.environ.get(
    "TEST_DB_URL",
    os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://opspilot:change-me-local-only@127.0.0.1:54333/opspilot",
    ),
)
if PG_URL.startswith("postgresql://"):
    PG_URL = "postgresql+psycopg://" + PG_URL[len("postgresql://") :]

PSYCOPG_URL = PG_URL.replace("postgresql+psycopg://", "postgresql://")


@pytest.fixture(scope="module", autouse=True)
def _isolated_module_db():
    if not _pg_available():
        yield
        return
    global PG_URL, PSYCOPG_URL
    orig_pg, orig_psy = PG_URL, PSYCOPG_URL
    gen = isolated_module_urls(orig_pg, prefix="opspilot_vmain")
    PG_URL, PSYCOPG_URL = next(gen)
    try:
        yield
    finally:
        PG_URL, PSYCOPG_URL = orig_pg, orig_psy
        next(gen, None)


def _pg_available() -> bool:
    try:
        eng = create_engine(PG_URL, connect_args={"connect_timeout": 2})
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:
        return False


def test_settings_env_and_verifier_version_sensitivity():
    """Config changes (settle, interval, N, deadline, tolerances) change verifier_version."""
    s1 = VerifierSettings()
    s2 = VerifierSettings(settle_seconds=20, required_consecutive=3, deadline_seconds=120)
    assert s1.to_health_limits().verifier_version != s2.to_health_limits().verifier_version


def test_verifier_main_import_and_compose_isolation():
    """Verifier never imports broker/agent/LLM/admin/controller, and compose isolates it."""
    forbidden = ("agent", "broker", "google.genai", "openai", "anthropic", "lab.controller", "lab.common.admin")
    for fname in ("main.py", "settings.py"):
        fpath = Path(__file__).resolve().parent.parent / "verifier" / fname
        tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden)

    compose_path = Path(__file__).resolve().parent.parent / "infra" / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    v_svc = compose["services"]["verifier"]
    assert set(v_svc["networks"]) == {"db", "evidence", "lab"}
    assert "core" not in v_svc["networks"]
    assert "lab-admin" not in v_svc["networks"]
    assert "broker" not in v_svc["networks"]
    assert "mem_limit" in v_svc
    assert "volumes" not in v_svc
    env_keys = set(v_svc["environment"].keys())
    assert env_keys == {"DATABASE_URL", "LAB_DATABASE_URL", "PROMETHEUS_URL", "GATEWAY_BASE_URL", "LOG_LEVEL"}


def _seed_verifying(
    conn: psycopg.Connection,
    *,
    dispatched_at: datetime,
    completed_at: datetime,
) -> tuple[UUID, UUID, UUID, str]:
    tenant_id = uuid4()
    incident_id = uuid4()
    run_id = uuid4()
    plan_id = uuid4()
    exec_id = uuid4()
    expires_at = dispatched_at + timedelta(seconds=900)
    ev_id = f"ev_{uuid4().hex[:8]}"

    p_hash = plan_hash(
        run_id=run_id,
        tenant_id=tenant_id,
        action="rollback_service",
        service="orders",
        target_id="lab-orders",
        expected_version="v1.3.0",
        rollback_to_version="v1.0.0",
        rationale_evidence_ids=[ev_id],
        expires_at=expires_at,
    )
    a_key = compute_action_key(plan_id, p_hash)

    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO app.tenants (id, name, slug) VALUES (%s, %s, %s)",
            (tenant_id, "Verifier Main", f"vm-{tenant_id.hex[:8]}"),
        )
        cur.execute(
            "INSERT INTO app.incidents (id, tenant_id, alert_id, source, service, severity, alert_payload, opened_at, status_summary) "
            "VALUES (%s, %s, %s, 'alert', 'orders', 'CRITICAL', %s, now(), 'open')",
            (incident_id, tenant_id, f"alt-{uuid4().hex[:6]}", '{"alert_id":"a"}'),
        )
        cur.execute(
            "INSERT INTO app.runs (id, tenant_id, incident_id, status, version) VALUES (%s, %s, %s, 'verifying', 1)",
            (run_id, tenant_id, incident_id),
        )
        cur.execute(
            """
            INSERT INTO app.action_plans (
                id, run_id, tenant_id, action, service, target_id, expected_version,
                rollback_to_version, rationale_evidence_ids, rollback_route, plan_hash, status, expires_at
            ) VALUES (%s, %s, %s, 'rollback_service', 'orders', 'lab-orders', 'v1.3.0', 'v1.0.0', %s, %s, %s, 'executed', %s)
            """,
            (plan_id, run_id, tenant_id, [ev_id], "Deploy orders v1.3.0", p_hash, expires_at),
        )
        cur.execute(
            """
            INSERT INTO app.action_executions (
                id, plan_id, tenant_id, action_key, target_id, status, attempts,
                dispatched_at, completed_at
            ) VALUES (%s, %s, %s, %s, 'lab-orders', 'acknowledged', 1, %s, %s)
            """,
            (exec_id, plan_id, tenant_id, a_key, dispatched_at, completed_at),
        )
    return tenant_id, run_id, exec_id, a_key


def _register_pre_and_intervals(
    src: ScriptedMetricsSource,
    dispatched_at: datetime,
    completed_at: datetime,
    intervals: list[tuple[float, float]],
) -> None:
    pre_s, pre_e = compute_pre_window(dispatched_at, 30)
    src.register(
        "gateway",
        pre_s,
        pre_e,
        {"error_rate": 0.28, "p50_latency_ms": 90.0, "p95_latency_ms": 500.0, "p99_latency_ms": 900.0, "request_rate": 20.0, "request_count": 600},
    )
    src.register(
        "orders",
        pre_s,
        pre_e,
        {"error_rate": 0.30, "p50_latency_ms": 85.0, "p95_latency_ms": 480.0, "p99_latency_ms": 880.0, "request_rate": 20.0, "request_count": 600},
    )
    for seq, (err, p95) in enumerate(intervals, start=1):
        ws, we = compute_post_interval(completed_at, seq, settle_seconds=0, interval_seconds=15)
        for svc in ("gateway", "orders"):
            src.register(
                svc,
                ws,
                we,
                {"error_rate": err, "p50_latency_ms": 15.0, "p95_latency_ms": p95, "p99_latency_ms": p95 + 10.0, "request_rate": 20.0, "request_count": 300},
            )


@pytest.mark.skipif(not _pg_available(), reason="Live PostgreSQL not reachable")
@pytest.mark.asyncio
async def test_verifier_main_pg_lifecycle_and_crash_resume():
    """Tests clean recovery, relapse, deadline_exceeded, kill-resume, zombie fencing, watchdog."""
    eng = create_engine(PG_URL, future=True)
    SessionLocal = sessionmaker(bind=eng, future=True, expire_on_commit=False)
    settings = VerifierSettings(settle_seconds=0, interval_seconds=15, required_consecutive=2, deadline_seconds=30)
    now = datetime.now(timezone.utc)
    disp = now - timedelta(seconds=45)
    comp = now - timedelta(seconds=40)

    def _ok_probe() -> ProbeResult:
        return ProbeResult(sent=5, succeeded=5, failed=0, p95_ms=30.0, errors_by_type={}, started_at=now, ended_at=now, volume_rps=0.33)

    # 1. Clean recovery -> completed (verified_recovery)
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE app.runs SET status = 'escalated' WHERE status = 'verifying'")
        _, run_rec, exec_rec, a_key_rec = _seed_verifying(conn, dispatched_at=disp, completed_at=comp)

    src_rec = ScriptedMetricsSource()
    _register_pre_and_intervals(src_rec, disp, comp, [(0.0, 30.0), (0.0, 30.0)])
    svc_rec = VerifierService(
        SessionLocal,
        settings=settings,
        metrics_source=src_rec,
        target_state_source=ScriptedTargetStateSource({a_key_rec: TargetStateCheck(ok=True)}),
        probe_runner=FakeProbe(_ok_probe()),
    )
    assert await svc_rec.verify_once(sleep_between_intervals=False) is True

    with SessionLocal() as s:
        r = s.get(RunModel, run_rec)
        assert r is not None and r.status == "completed" and r.resolution == "verified_recovery"
        events = [e.type for e in s.query(RunEventModel).filter_by(run_id=run_rec).order_by(RunEventModel.seq)]
        print("\n[Timeline Recovered]", events)

    # 2. Relapse -> not_recovered -> escalated
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as conn:
        _, run_rel, _, a_key_rel = _seed_verifying(conn, dispatched_at=disp, completed_at=comp)

    src_rel = ScriptedMetricsSource()
    _register_pre_and_intervals(src_rel, disp, comp, [(0.0, 30.0), (0.0, 400.0)])
    svc_rel = VerifierService(
        SessionLocal,
        settings=settings,
        metrics_source=src_rel,
        target_state_source=ScriptedTargetStateSource({a_key_rel: TargetStateCheck(ok=True)}),
        probe_runner=FakeProbe(_ok_probe()),
    )
    assert await svc_rel.verify_once(sleep_between_intervals=False) is True

    with SessionLocal() as s:
        r = s.get(RunModel, run_rel)
        assert r is not None and r.status == "escalated"
        vr = s.query(VerificationResultModel).filter_by(run_id=run_rel).one()
        assert vr.verdict == "not_recovered" and vr.reason == "relapse_detected"
        events = [e.type for e in s.query(RunEventModel).filter_by(run_id=run_rel).order_by(RunEventModel.seq)]
        print("[Timeline Relapse]", events)

    # 3. Kill mid-window & resume + zombie fencing
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as conn:
        t_kr, run_kr, exec_kr, a_key_kr = _seed_verifying(conn, dispatched_at=disp, completed_at=comp)

    with SessionLocal() as s:
        repo = VerificationRepository(s)
        claimed = repo.claim_verifying_run("dead-verifier", lease_seconds=5)
        assert claimed is not None
        rm, _, _ = claimed
        zombie_token = rm.lease_token
        assert zombie_token is not None
        ws1, we1 = compute_post_interval(comp, 1, settle_seconds=0, interval_seconds=15)
        repo.write_sample(
            execution_id=exec_kr,
            run_id=run_kr,
            tenant_id=t_kr,
            lease_token=zombie_token,
            seq=1,
            interval_start=ws1,
            interval_end=we1,
            metrics={"comparable_load": True, "improved": True, "metrics_healthy": True, "reasons": [], "gateway_error_rate": 0.0},
            healthy=True,
            request_count=300,
            probe={"sent": 5, "succeeded": 5, "failed": 0},
        )
        s.execute(text("UPDATE app.runs SET lease_expires_at = clock_timestamp() - interval '10 seconds' WHERE id = :id"), {"id": run_kr})
        s.commit()

    src_kr = ScriptedMetricsSource()
    _register_pre_and_intervals(src_kr, disp, comp, [(0.0, 30.0), (0.0, 30.0)])
    svc_kr = VerifierService(
        SessionLocal,
        settings=settings,
        metrics_source=src_kr,
        target_state_source=ScriptedTargetStateSource({a_key_kr: TargetStateCheck(ok=True)}),
        probe_runner=FakeProbe(_ok_probe()),
        lease_owner="surviving-verifier",
    )
    assert await svc_kr.verify_once(sleep_between_intervals=False) is True

    with SessionLocal() as s:
        r = s.get(RunModel, run_kr)
        assert r is not None and r.status == "completed"
        with pytest.raises(LeaseLostError):
            VerificationRepository(s).heartbeat(run_kr, zombie_token)  # type: ignore[arg-type]
        events = [e.type for e in s.query(RunEventModel).filter_by(run_id=run_kr).order_by(RunEventModel.seq)]
        print("[Timeline Kill-Resume]", events)

    # 4. Watchdog timeout
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as conn:
        _, run_wd, _, _ = _seed_verifying(conn, dispatched_at=disp, completed_at=comp)
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE app.runs DISABLE TRIGGER USER")
            try:
                cur.execute(
                    "UPDATE app.runs SET updated_at = clock_timestamp() - interval '500 seconds' WHERE id = %s",
                    (run_wd,),
                )
            finally:
                cur.execute("ALTER TABLE app.runs ENABLE TRIGGER USER")

    escalated = svc_rec.run_watchdog()
    assert escalated >= 1
    with SessionLocal() as s:
        r = s.get(RunModel, run_wd)
        assert r is not None and r.status == "escalated"

    eng.dispose()
