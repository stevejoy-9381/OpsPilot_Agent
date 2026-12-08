"""Postgres-only tests (no Docker) exercising all broker/ and verifier/ query paths under real roles.

Verifies:
1. opspilot_broker executes reconcile_pending_verifications(), claim_next(), and RunService.transition()
   with zero InsufficientPrivilege under column-level SELECT on app.runs.
2. opspilot_verifier executes claim_verifying_run(), heartbeat(), list_samples(), write_sample(),
   write_result(), RunService.transition(), and run_watchdog() with zero InsufficientPrivilege.
3. Selecting non-granted columns fails with InsufficientPrivilege for both roles.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import errors as pg_errors
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from apps.api.domain.context import TenantContext
from apps.api.models.enums import VerificationReason, VerificationVerdict
from apps.api.models.tables import RunModel
from apps.api.repositories.execution_repository import ExecutionRepository
from apps.api.repositories.verification_repository import VerificationRepository
from apps.api.services.run_service import RunService
from broker.main import BrokerService, DefaultVerificationPort
from shared.plans import compute_action_key, plan_hash
from verifier.main import VerifierService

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


def _pg_available() -> bool:
    try:
        eng = create_engine(PG_URL, connect_args={"connect_timeout": 2})
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _pg_available(), reason="Live PostgreSQL not reachable")


@pytest.fixture(autouse=True, scope="module")
def _isolated_module_db() -> object:
    """Run this module against a clean per-module clone of the migrated DB."""
    global PG_URL, PSYCOPG_URL
    from tests.pg_isolation import isolated_module_urls

    orig_pg, orig_psy = PG_URL, PSYCOPG_URL
    for iso_sa, iso_psy in isolated_module_urls(orig_pg, prefix="opspilot_grants"):
        PG_URL = iso_sa
        PSYCOPG_URL = iso_psy
        try:
            yield
        finally:
            PG_URL, PSYCOPG_URL = orig_pg, orig_psy


def _role_url(role: str, password: str, *, sqla: bool = True) -> str:
    parsed = urlparse(PSYCOPG_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5432
    base = urlunparse(parsed._replace(netloc=f"{role}:{password}@{host}:{port}"))
    if sqla:
        return "postgresql+psycopg://" + base[len("postgresql://") :]
    return base


def _seed_plan_and_exec(
    conn: psycopg.Connection,
    *,
    run_status: str,
    exec_status: str,
) -> tuple[UUID, UUID, UUID, UUID]:
    t_id, u_id, inc_id, r_id, p_id, e_id = uuid4(), uuid4(), uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime.now(timezone.utc)
    exp = now + timedelta(seconds=900)
    p_hash = plan_hash(
        run_id=r_id,
        tenant_id=t_id,
        action="rollback_service",
        service="orders",
        target_id="lab-orders",
        expected_version="v1.3.0",
        rollback_to_version="v1.0.0",
        rationale_evidence_ids=["ev_1"],
        expires_at=exp,
    )
    a_key = compute_action_key(p_id, p_hash)
    with conn.cursor() as cur:
        cur.execute("INSERT INTO app.tenants (id, name, slug) VALUES (%s, 'RoleTest', %s)", (t_id, f"rt-{t_id.hex[:8]}"))
        cur.execute("INSERT INTO app.users (id, tenant_id, email, role, password_hash) VALUES (%s, %s, %s, 'reviewer', 'h')", (u_id, t_id, f"r-{u_id.hex[:6]}@ex.com"))
        cur.execute("INSERT INTO app.incidents (id, tenant_id, alert_id, source, service, severity, alert_payload, opened_at, status_summary) VALUES (%s, %s, %s, 'alert', 'orders', 'CRITICAL', '{}', now(), 'open')", (inc_id, t_id, f"alt-{uuid4().hex[:6]}"))
        cur.execute("INSERT INTO app.runs (id, tenant_id, incident_id, status, version) VALUES (%s, %s, %s, %s, 1)", (r_id, t_id, inc_id, run_status))
        cur.execute(
            "INSERT INTO app.action_plans (id, run_id, tenant_id, action, service, target_id, expected_version, rollback_to_version, rationale_evidence_ids, rollback_route, plan_hash, status, expires_at) "
            "VALUES (%s, %s, %s, 'rollback_service', 'orders', 'lab-orders', 'v1.3.0', 'v1.0.0', ARRAY['ev_1'], 'none', %s, 'approved', %s)",
            (p_id, r_id, t_id, p_hash, exp),
        )
        cur.execute("INSERT INTO app.approvals (id, plan_id, tenant_id, reviewer_id, decision, submitted_plan_hash, reason) VALUES (%s, %s, %s, %s, 'approve', %s, 'ok')", (uuid4(), p_id, t_id, u_id, p_hash))
        cur.execute(
            "INSERT INTO app.action_executions (id, plan_id, tenant_id, action_key, target_id, status, attempts, dispatched_at, completed_at) "
            "VALUES (%s, %s, %s, %s, 'lab-orders', %s, 1, now() - interval '20 seconds', now() - interval '10 seconds')",
            (e_id, p_id, t_id, a_key, exec_status),
        )
    return t_id, r_id, p_id, e_id


def test_broker_role_query_paths_and_restricted_columns():
    """All broker/ query paths succeed under opspilot_broker; non-granted columns fail."""
    broker_pw = os.environ.get("OPSPILOT_BROKER_PASSWORD", "opspilot_broker_dev_pw")
    broker_eng = create_engine(_role_url("opspilot_broker", broker_pw, sqla=True), future=True)
    BrokerSession = sessionmaker(bind=broker_eng, future=True)

    with psycopg.connect(PSYCOPG_URL, autocommit=True) as admin_conn:
        t_id, r_id, _, e_id = _seed_plan_and_exec(
            admin_conn, run_status="executing", exec_status="acknowledged"
        )

    # 1. reconcile_pending_verifications() + DefaultVerificationPort.handoff()
    bsvc = BrokerService(BrokerSession, target_client=object(), verification_port=DefaultVerificationPort())  # type: ignore[arg-type]
    reconciled = bsvc.reconcile_pending_verifications()
    assert reconciled >= 0
    with BrokerSession() as s:
        s.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(t_id)})
        r_status = s.scalar(select(RunModel.status).where(RunModel.id == r_id))
        assert r_status == "verifying"

    # 2. ExecutionRepository.claim_next() + RunService.transition()
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as admin_conn:
        _seed_plan_and_exec(admin_conn, run_status="approved", exec_status="queued")
    with BrokerSession() as s:
        ex_repo = ExecutionRepository(s)
        claimed = ex_repo.claim_next("broker-test", lease_seconds=30)
        assert claimed is not None
        s.rollback()

    # 3. Non-granted column on app.runs must fail with InsufficientPrivilege
    with psycopg.connect(_role_url("opspilot_broker", broker_pw, sqla=False), autocommit=True) as bconn:
        with bconn.cursor() as cur:
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT case_id FROM app.runs WHERE id = %s", (r_id,))
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT resolution FROM app.runs WHERE id = %s", (r_id,))

    broker_eng.dispose()


def test_verifier_role_query_paths_and_restricted_columns():
    """All verifier/ query paths succeed under opspilot_verifier; non-granted columns fail."""
    ver_pw = os.environ.get("OPSPILOT_VERIFIER_PASSWORD", "opspilot_verifier_dev_pw")
    ver_eng = create_engine(_role_url("opspilot_verifier", ver_pw, sqla=True), future=True)
    VerSession = sessionmaker(bind=ver_eng, future=True)
    now = datetime.now(timezone.utc)

    with psycopg.connect(PSYCOPG_URL, autocommit=True) as admin_conn:
        t_id, r_id, p_id, e_id = _seed_plan_and_exec(
            admin_conn, run_status="verifying", exec_status="acknowledged"
        )

    with VerSession() as s:
        vrepo = VerificationRepository(s)
        claimed = vrepo.claim_verifying_run("verifier-role-test", lease_seconds=30)
        assert claimed is not None
        rm, em, pm = claimed
        assert rm.lease_token is not None
        vrepo.heartbeat(rm.id, rm.lease_token, lease_seconds=30)
        vrepo.list_samples(em.id)
        vrepo.write_sample(
            execution_id=em.id,
            run_id=rm.id,
            tenant_id=rm.tenant_id,
            lease_token=rm.lease_token,
            seq=1,
            interval_start=now - timedelta(seconds=30),
            interval_end=now - timedelta(seconds=15),
            metrics={"error_rate": 0.0},
            healthy=True,
            request_count=300,
            probe={"ok": True},
        )
        vrepo.write_sample(
            execution_id=em.id,
            run_id=rm.id,
            tenant_id=rm.tenant_id,
            lease_token=rm.lease_token,
            seq=2,
            interval_start=now - timedelta(seconds=15),
            interval_end=now,
            metrics={"error_rate": 0.0},
            healthy=True,
            request_count=300,
            probe={"ok": True},
        )
        vrepo.write_result(
            execution_id=em.id,
            run_id=rm.id,
            tenant_id=rm.tenant_id,
            lease_token=rm.lease_token,
            verdict=VerificationVerdict.RECOVERED,
            reason=VerificationReason.VERIFIED_RECOVERY,
            verifier_version="v1:role-test",
            pre_window_start=now - timedelta(seconds=60),
            pre_window_end=now - timedelta(seconds=30),
            post_window_start=now - timedelta(seconds=30),
            post_window_end=now,
            pre_metrics={"error_rate": 0.25},
            post_metrics={"error_rate": 0.0},
            target_state_check={"ok": True},
            probe_result={"ok": True},
            intervals_healthy=2,
            intervals_required=2,
            load_comparability={"comparable": True},
            transition_run=False,
        )
        run_uuid = rm.id
        tenant_uuid = rm.tenant_id
        lease_tok = rm.lease_token
        s.expunge(rm)
        latest_version = s.scalar(select(RunModel.version).where(RunModel.id == run_uuid))
        assert latest_version is not None
        RunService(s).transition(
            ctx=TenantContext(tenant_id=tenant_uuid, user_id=None, role="system"),
            run_id=run_uuid,
            to_status="completed",
            actor="system",
            expected_version=latest_version,
            resolution="verified_recovery",
            lease_token=lease_tok,
        )
        s.commit()

    # Watchdog query path under opspilot_verifier
    vsvc = VerifierService(VerSession)
    assert vsvc.run_watchdog() >= 0

    # Non-granted columns must fail with InsufficientPrivilege
    with psycopg.connect(_role_url("opspilot_verifier", ver_pw, sqla=False), autocommit=True) as vconn:
        with vconn.cursor() as cur:
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT case_id FROM app.runs WHERE id = %s", (r_id,))
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT rationale_evidence_ids FROM app.action_plans WHERE id = %s", (p_id,))
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT broker_response FROM app.action_executions WHERE id = %s", (e_id,))

    ver_eng.dispose()
