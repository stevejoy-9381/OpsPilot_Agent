"""Real-PostgreSQL tests for Feature 10 Verifier DB schema, triggers, roles, and repository."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import psycopg
import pytest
from psycopg import errors as pg_errors
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from apps.api.domain.errors import LeaseLostError
from apps.api.models.enums import VerificationReason, VerificationVerdict
from apps.api.repositories.verification_repository import VerificationRepository
from shared.plans import compute_action_key, plan_hash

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


@pytest.fixture(scope="module")
def pg_engine():
    eng = create_engine(PG_URL, future=True)
    yield eng
    eng.dispose()


def _verifier_psycopg_url() -> str:
    pw = os.environ.get("OPSPILOT_VERIFIER_PASSWORD", "opspilot_verifier_dev_pw")
    from urllib.parse import urlparse, urlunparse

    parsed = urlparse(PSYCOPG_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5432
    netloc = f"opspilot_verifier:{pw}@{host}:{port}"
    return urlunparse(parsed._replace(netloc=netloc))


def _seed_verifying_run(
    conn: psycopg.Connection,
    *,
    run_status: str = "verifying",
) -> tuple[UUID, UUID, UUID, UUID, UUID]:
    """Seeds tenant, user, incident, run(verifying), plan(executed), execution(acknowledged)."""
    tenant_id = uuid4()
    user_id = uuid4()
    incident_id = uuid4()
    run_id = uuid4()
    plan_id = uuid4()
    exec_id = uuid4()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(seconds=900)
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
            (tenant_id, "Verifier Test", f"vt-{tenant_id.hex[:8]}"),
        )
        cur.execute(
            "INSERT INTO app.users (id, tenant_id, email, role, password_hash) VALUES (%s, %s, %s, 'reviewer', 'hash')",
            (user_id, tenant_id, f"rev-{user_id.hex[:6]}@example.com"),
        )
        cur.execute(
            "INSERT INTO app.incidents (id, tenant_id, alert_id, source, service, severity, alert_payload, opened_at, status_summary) "
            "VALUES (%s, %s, %s, 'alert', 'orders', 'CRITICAL', %s, now(), 'open')",
            (incident_id, tenant_id, f"alt-{uuid4().hex[:6]}", '{"alert_id":"a"}'),
        )
        cur.execute(
            "INSERT INTO app.runs (id, tenant_id, incident_id, status, version) VALUES (%s, %s, %s, %s, 1)",
            (run_id, tenant_id, incident_id, run_status),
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
            ) VALUES (%s, %s, %s, %s, 'lab-orders', 'acknowledged', 1, now() - interval '15 seconds', now() - interval '10 seconds')
            """,
            (exec_id, plan_id, tenant_id, a_key),
        )
    return tenant_id, user_id, run_id, plan_id, exec_id


def test_illegal_verdict_rows_rejected():
    """verdict='recovered' is rejected if intervals_healthy < intervals_required or target_state_check.ok != true."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        tenant_id, _, run_id, _, exec_id = _seed_verifying_run(conn)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))

            # Case 1: intervals_healthy (1) < intervals_required (2)
            with pytest.raises(pg_errors.CheckViolation) as exc1:
                cur.execute(
                    """
                    INSERT INTO app.verification_results (
                        run_id, execution_id, tenant_id, verdict, reason, verifier_version,
                        pre_window_start, pre_window_end, post_window_start, post_window_end,
                        pre_metrics, post_metrics, target_state_check, probe_result,
                        intervals_healthy, intervals_required, load_comparability
                    ) VALUES (
                        %s, %s, %s, 'recovered', 'verified_recovery', 'v1:test',
                        now() - interval '60 seconds', now() - interval '30 seconds',
                        now() - interval '30 seconds', now(),
                        '{}'::jsonb, '{}'::jsonb, '{"ok": true}'::jsonb, '{"ok": true}'::jsonb,
                        1, 2, '{"comparable": true}'::jsonb
                    )
                    """,
                    (run_id, exec_id, tenant_id),
                )
            assert "intervals_healthy" in str(exc1.value)
            conn.rollback()

            # Case 2: target_state_check.ok is false
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
            with pytest.raises(pg_errors.CheckViolation) as exc2:
                cur.execute(
                    """
                    INSERT INTO app.verification_results (
                        run_id, execution_id, tenant_id, verdict, reason, verifier_version,
                        pre_window_start, pre_window_end, post_window_start, post_window_end,
                        pre_metrics, post_metrics, target_state_check, probe_result,
                        intervals_healthy, intervals_required, load_comparability
                    ) VALUES (
                        %s, %s, %s, 'recovered', 'verified_recovery', 'v1:test',
                        now() - interval '60 seconds', now() - interval '30 seconds',
                        now() - interval '30 seconds', now(),
                        '{}'::jsonb, '{}'::jsonb, '{"ok": false}'::jsonb, '{"ok": true}'::jsonb,
                        2, 2, '{"comparable": true}'::jsonb
                    )
                    """,
                    (run_id, exec_id, tenant_id),
                )
            assert "target_state_check" in str(exc2.value)
            conn.rollback()


def test_verifying_to_completed_requires_recovered_row():
    """verifying -> completed is rejected without a verification_results row with verdict='recovered'."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        tenant_id, _, run_id, _, exec_id = _seed_verifying_run(conn)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))

            # No verification_results row at all
            with pytest.raises(pg_errors.CheckViolation) as exc1:
                cur.execute(
                    "UPDATE app.runs SET status = 'completed', resolution = 'verified_recovery' WHERE id = %s",
                    (run_id,),
                )
            assert "verdict=recovered" in str(exc1.value)
            conn.rollback()

            # Non-recovered verification_results row
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
            cur.execute(
                """
                INSERT INTO app.verification_results (
                    run_id, execution_id, tenant_id, verdict, reason, verifier_version,
                    pre_window_start, pre_window_end, post_window_start, post_window_end,
                    pre_metrics, post_metrics, target_state_check, probe_result,
                    intervals_healthy, intervals_required, load_comparability
                ) VALUES (
                    %s, %s, %s, 'not_recovered', 'no_improvement', 'v1:test',
                    now() - interval '60 seconds', now() - interval '30 seconds',
                    now() - interval '30 seconds', now(),
                    '{}'::jsonb, '{}'::jsonb, '{"ok": true}'::jsonb, '{"ok": false}'::jsonb,
                    0, 2, '{"comparable": true}'::jsonb
                )
                """,
                (run_id, exec_id, tenant_id),
            )
            with pytest.raises(pg_errors.CheckViolation) as exc2:
                cur.execute(
                    "UPDATE app.runs SET status = 'completed', resolution = 'verified_recovery' WHERE id = %s",
                    (run_id,),
                )
            assert "verdict=recovered" in str(exc2.value)
            conn.rollback()


def test_verification_samples_append_only():
    """app.verification_samples rejects UPDATE and DELETE."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        tenant_id, _, run_id, _, exec_id = _seed_verifying_run(conn)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
            cur.execute(
                """
                INSERT INTO app.verification_samples (
                    execution_id, run_id, tenant_id, seq, interval_start, interval_end,
                    metrics, healthy, request_count, probe
                ) VALUES (
                    %s, %s, %s, 1, now() - interval '15 seconds', now(),
                    '{"error_rate": 0.0}'::jsonb, true, 300, '{"ok": true}'::jsonb
                )
                RETURNING id
                """,
                (exec_id, run_id, tenant_id),
            )
            sample_id = cur.fetchone()[0]
            conn.commit()

            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
            with pytest.raises(pg_errors.CheckViolation) as exc_upd:
                cur.execute(
                    "UPDATE app.verification_samples SET healthy = false WHERE id = %s",
                    (sample_id,),
                )
            assert "append-only" in str(exc_upd.value).lower()
            conn.rollback()

            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tenant_id),))
            with pytest.raises(pg_errors.CheckViolation) as exc_del:
                cur.execute("DELETE FROM app.verification_samples WHERE id = %s", (sample_id,))
            assert "append-only" in str(exc_del.value).lower()
            conn.rollback()


def test_opspilot_verifier_role_grants():
    """opspilot_verifier cannot read observations/approvals/checkpoints or write approvals."""
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as admin_conn:
        tenant_id, user_id, run_id, plan_id, exec_id = _seed_verifying_run(admin_conn)

    with psycopg.connect(_verifier_psycopg_url(), autocommit=False) as vconn:
        with vconn.cursor() as cur:
            # Allowed SELECTs
            cur.execute("SELECT id, status FROM app.runs WHERE id = %s", (run_id,))
            assert cur.fetchone() == (run_id, "verifying")
            cur.execute("SELECT id, action FROM app.action_plans WHERE id = %s", (plan_id,))
            assert cur.fetchone() == (plan_id, "rollback_service")
            cur.execute("SELECT id, status FROM app.action_executions WHERE id = %s", (exec_id,))
            assert cur.fetchone() == (exec_id, "acknowledged")
            vconn.commit()

            # Forbidden SELECT on observations
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT count(*) FROM app.observations")
            vconn.rollback()

            # Forbidden SELECT on hypotheses, users, sessions, checkpoints
            for tbl in ("app.hypotheses", "app.users", "app.sessions", "checkpoints.checkpoints"):
                with pytest.raises(pg_errors.InsufficientPrivilege):
                    cur.execute(f"SELECT 1 FROM {tbl} LIMIT 1")
                vconn.rollback()

            # Forbidden INSERT on approvals
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute(
                    """
                    INSERT INTO app.approvals (plan_id, tenant_id, reviewer_id, decision, submitted_plan_hash, reason)
                    VALUES (%s, %s, %s, 'approve', 'abc', 'forged')
                    """,
                    (plan_id, tenant_id, user_id),
                )
            vconn.rollback()


def test_unique_execution_id_idempotency_and_lease_fencing(pg_engine):
    """VerificationRepository enforces lease fencing and UNIQUE(execution_id) idempotency."""
    with psycopg.connect(PSYCOPG_URL, autocommit=True) as admin_conn:
        with admin_conn.cursor() as cur:
            cur.execute("UPDATE app.runs SET status = 'escalated' WHERE status = 'verifying'")
        tenant_id, _, run_id, _, exec_id = _seed_verifying_run(admin_conn)

    SessionLocal = sessionmaker(bind=pg_engine, future=True)
    now = datetime.now(timezone.utc)

    with SessionLocal() as session:
        repo = VerificationRepository(session)
        claimed = repo.claim_verifying_run(lease_owner="verifier-1", lease_seconds=30)
        assert claimed is not None
        run_m, exec_m, _ = claimed
        assert run_m.id == run_id
        assert exec_m.id == exec_id
        assert run_m.lease_token is not None
        lease_token = run_m.lease_token
        session.commit()

        # Wrong lease_token raises LeaseLostError
        with pytest.raises(LeaseLostError):
            repo.write_sample(
                execution_id=exec_id,
                run_id=run_id,
                tenant_id=tenant_id,
                lease_token=uuid4(),
                seq=1,
                interval_start=now - timedelta(seconds=15),
                interval_end=now,
                metrics={"error_rate": 0.0},
                healthy=True,
                request_count=300,
                probe={"ok": True},
            )
        session.rollback()

        # Valid sample writes + idempotent duplicate seq
        s1 = repo.write_sample(
            execution_id=exec_id,
            run_id=run_id,
            tenant_id=tenant_id,
            lease_token=lease_token,
            seq=1,
            interval_start=now - timedelta(seconds=30),
            interval_end=now - timedelta(seconds=15),
            metrics={"error_rate": 0.0},
            healthy=True,
            request_count=300,
            probe={"ok": True},
        )
        s1_dup = repo.write_sample(
            execution_id=exec_id,
            run_id=run_id,
            tenant_id=tenant_id,
            lease_token=lease_token,
            seq=1,
            interval_start=now - timedelta(seconds=30),
            interval_end=now - timedelta(seconds=15),
            metrics={"error_rate": 0.0},
            healthy=True,
            request_count=300,
            probe={"ok": True},
        )
        assert s1.id == s1_dup.id

        repo.write_sample(
            execution_id=exec_id,
            run_id=run_id,
            tenant_id=tenant_id,
            lease_token=lease_token,
            seq=2,
            interval_start=now - timedelta(seconds=15),
            interval_end=now,
            metrics={"error_rate": 0.0},
            healthy=True,
            request_count=300,
            probe={"ok": True},
        )

        res = repo.write_result(
            execution_id=exec_id,
            run_id=run_id,
            tenant_id=tenant_id,
            lease_token=lease_token,
            verdict=VerificationVerdict.RECOVERED,
            reason=VerificationReason.VERIFIED_RECOVERY,
            verifier_version="v1:test",
            pre_window_start=now - timedelta(seconds=60),
            pre_window_end=now - timedelta(seconds=30),
            post_window_start=now - timedelta(seconds=30),
            post_window_end=now,
            pre_metrics={"error_rate": 0.25},
            post_metrics={"error_rate": 0.0},
            target_state_check={"ok": True, "version": "v1.0.0"},
            probe_result={"ok": True},
            intervals_healthy=2,
            intervals_required=2,
            load_comparability={"comparable": True},
        )
        session.commit()
        assert res.verdict == "recovered"

        session.refresh(run_m)
        assert run_m.status == "completed"
        assert run_m.resolution == "verified_recovery"
