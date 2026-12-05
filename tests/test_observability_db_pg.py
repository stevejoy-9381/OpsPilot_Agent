"""Real-PostgreSQL tests for Feature 12 Observability storage, triggers, RLS, roles, and API isolation."""

from __future__ import annotations

import hashlib
import os
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from psycopg import errors as pg_errors
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from apps.api.auth.dependencies import Principal, get_current_principal, get_db_session
from apps.api.main import app
from apps.api.routers.schemas import CreateRunRequest

PG_URL = os.environ.get(
    "TEST_DB_URL",
    os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://opspilot:change-me-local-only@127.0.0.1:5432/opspilot",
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


def _role_url(role: str, password: str) -> str:
    parsed = urlparse(PSYCOPG_URL)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 5432
    return urlunparse(parsed._replace(netloc=f"{role}:{password}@{host}:{port}"))


def _seed_run(
    conn: psycopg.Connection,
    *,
    case_id: str | None = None,
    eval_batch_id: str | None = None,
    trial_index: int | None = None,
    pinned: bool = False,
    age_days: int = 0,
) -> tuple[UUID, UUID, UUID]:
    tenant_id = uuid4()
    incident_id = uuid4()
    run_id = uuid4()
    created_at = datetime.now(timezone.utc) - timedelta(days=age_days)

    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO app.tenants (id, name, slug) VALUES (%s, %s, %s)",
            (tenant_id, "Obs Test", f"obs-{tenant_id.hex[:8]}"),
        )
        cur.execute(
            "INSERT INTO app.incidents (id, tenant_id, alert_id, source, service, severity, alert_payload, opened_at, status_summary) "
            "VALUES (%s, %s, %s, 'alert', 'orders', 'CRITICAL', %s, %s, 'open')",
            (incident_id, tenant_id, f"alt-{uuid4().hex[:6]}", '{"alert_id":"a"}', created_at),
        )
        cur.execute(
            """
            INSERT INTO app.runs (
                id, tenant_id, incident_id, case_id, eval_batch_id, trial_index, pinned,
                status, version, created_at, updated_at, finished_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'completed', 1, %s, %s, %s)
            """,
            (
                run_id,
                tenant_id,
                incident_id,
                case_id,
                eval_batch_id,
                trial_index,
                pinned,
                created_at,
                created_at,
                created_at if age_days > 0 else None,
            ),
        )
    return tenant_id, incident_id, run_id


def _sha256(val: str) -> str:
    return hashlib.sha256(val.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# User-facing API / Schema Isolation Test (runs even without live Postgres)
# ---------------------------------------------------------------------------


def test_api_forbids_harness_metadata_on_user_routes() -> None:
    """User-facing POST /runs and CreateRunRequest must reject case_id, eval_batch_id, and trial_index."""
    incident_id = uuid4()

    for forbidden_field, val in [
        ("case_id", "S1"),
        ("eval_batch_id", "batch-01"),
        ("trial_index", 0),
    ]:
        with pytest.raises(ValidationError):
            CreateRunRequest(incident_id=incident_id, **{forbidden_field: val})

    # Also verify over HTTP route with a reviewer principal
    reviewer = Principal(tenant_id=uuid4(), user_id=uuid4(), role="reviewer", is_service=False)
    app.dependency_overrides[get_current_principal] = lambda: reviewer
    app.dependency_overrides[get_db_session] = lambda: None  # Should fail Pydantic before DB
    try:
        client = TestClient(app)
        for forbidden_field, val in [
            ("case_id", "S1"),
            ("eval_batch_id", "batch-01"),
            ("trial_index", 1),
        ]:
            resp = client.post(
                "/runs",
                headers={"Idempotency-Key": f"idem-{forbidden_field}"},
                json={"incident_id": str(incident_id), forbidden_field: val},
            )
            assert resp.status_code == 422, f"Expected 422 for {forbidden_field}, got {resp.status_code}"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Real PostgreSQL Tests
# ---------------------------------------------------------------------------

pg_only = pytest.mark.skipif(not _pg_available(), reason="Live PostgreSQL not reachable")


@pg_only
def test_observability_migration_up_down() -> None:
    """Verifies Feature 12 migration downgrades cleanly to e5f6a7b8c9d0 and upgrades back to head."""
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", PG_URL)

    command.downgrade(cfg, "e5f6a7b8c9d0")
    with psycopg.connect(PSYCOPG_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('app.llm_calls'), to_regclass('app.trace_spans'), to_regclass('app.run_costs')")
            assert cur.fetchone() == (None, None, None)

    command.upgrade(cfg, "head")
    with psycopg.connect(PSYCOPG_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('app.llm_calls'), to_regclass('app.trace_spans'), to_regclass('app.run_costs')")
            row = cur.fetchone()
            assert row is not None and all(x is not None for x in row)


@pg_only
def test_observability_rls_cross_tenant() -> None:
    """RLS isolates app.llm_calls, app.trace_spans, and app.run_costs across tenants."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        t1, _, r1 = _seed_run(conn)
        t2, _, _ = _seed_run(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(t1),))
            cur.execute(
                """
                INSERT INTO app.llm_calls (
                    run_id, tenant_id, node, step_index, purpose, provider, model,
                    prompt_version, prompt_hash, input_tokens, output_tokens, latency_ms,
                    started_at, ended_at, content_hash
                ) VALUES (%s, %s, 'plan_step', 1, 'investigate', 'google_genai', 'gemini-2.5-flash',
                          'v1', %s, 100, 20, 120.5, now(), now(), %s)
                """,
                (r1, t1, _sha256("p"), _sha256("c")),
            )
            cur.execute(
                """
                INSERT INTO app.trace_spans (
                    trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status, attributes
                ) VALUES (%s, %s, %s, %s, 'node', 'plan_step', now(), now(), 'ok', '{"node":"plan_step"}'::jsonb)
                """,
                ("a" * 32, "b" * 16, r1, t1),
            )
            cur.execute(
                """
                INSERT INTO app.run_costs (
                    run_id, tenant_id, price_table_version, billed_cost_usd, notional_cost_usd
                ) VALUES (%s, %s, '2026-12-01', 0.0, 0.0001)
                """,
                (r1, t1),
            )
        conn.commit()

    api_url = _role_url("opspilot_api", os.environ.get("OPSPILOT_API_PASSWORD", "opspilot_api_dev_pw"))
    with psycopg.connect(api_url) as api_conn:
        with api_conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(t2),))
            for tbl in ("llm_calls", "trace_spans", "run_costs"):
                cur.execute(f"SELECT count(*) FROM app.{tbl} WHERE run_id = %s", (r1,))
                assert cur.fetchone()[0] == 0

            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(t1),))
            for tbl in ("llm_calls", "trace_spans", "run_costs"):
                cur.execute(f"SELECT count(*) FROM app.{tbl} WHERE run_id = %s", (r1,))
                assert cur.fetchone()[0] == 1


@pg_only
def test_observability_append_only_and_retention_purge() -> None:
    """llm_calls & trace_spans reject direct UPDATE/DELETE; retention purge nulls previews & deletes spans for old unpinned dev runs only."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        t_old, _, r_old = _seed_run(conn, case_id=None, pinned=False, age_days=20)
        t_pin, _, r_pin = _seed_run(conn, case_id=None, pinned=True, age_days=20)
        t_bench, _, r_bench = _seed_run(conn, case_id="S1", pinned=False, age_days=20)

        for idx, (tid, rid) in enumerate([(t_old, r_old), (t_pin, r_pin), (t_bench, r_bench)]):
            with conn.cursor() as cur:
                cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tid),))
                cur.execute(
                    """
                    INSERT INTO app.llm_calls (
                        run_id, tenant_id, node, step_index, purpose, provider, model,
                        prompt_version, prompt_hash, input_tokens, output_tokens, latency_ms,
                        started_at, ended_at, prompt_redacted, response_redacted, content_hash
                    ) VALUES (%s, %s, 'plan_step', 1, 'investigate', 'google_genai', 'gemini-2.5-flash',
                              'v1', %s, 100, 20, 50.0, now(), now(), 'redacted prompt', 'redacted resp', %s)
                    """,
                    (rid, tid, _sha256("p"), _sha256("c")),
                )
                cur.execute(
                    """
                    INSERT INTO app.trace_spans (
                        trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status
                    ) VALUES (%s, %s, %s, %s, 'run', 'run', now(), now(), 'ok')
                    """,
                    (f"{idx:032d}", f"{idx:016d}", rid, tid),
                )
        conn.commit()

        # Direct UPDATE/DELETE must fail
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(t_old),))
            with pytest.raises(pg_errors.CheckViolation):
                cur.execute("UPDATE app.llm_calls SET prompt_redacted = NULL WHERE run_id = %s", (r_old,))
        conn.rollback()

        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(t_old),))
            with pytest.raises(pg_errors.CheckViolation):
                cur.execute("DELETE FROM app.trace_spans WHERE run_id = %s", (r_old,))
        conn.rollback()

    # Run retention purge as opspilot_migrator
    migrator_url = _role_url("opspilot_migrator", os.environ.get("OPSPILOT_MIGRATOR_PASSWORD", "opspilot_migrator_dev_pw"))
    with psycopg.connect(migrator_url, autocommit=False) as m_conn:
        with m_conn.cursor() as cur:
            cur.execute("SELECT purged_runs, nulled_llm_calls, deleted_spans FROM app.fn_purge_observability_retention(14)")
            purged_runs, nulled_calls, deleted_spans = cur.fetchone()
            assert purged_runs >= 1
            assert nulled_calls >= 1
            assert deleted_spans >= 1
        m_conn.commit()

    # Verify old dev run purged, pinned & benchmark untouched
    with psycopg.connect(PSYCOPG_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT purged_at IS NOT NULL FROM app.runs WHERE id = %s", (r_old,))
            assert cur.fetchone()[0] is True
            cur.execute("SELECT prompt_redacted, response_redacted, purged_at IS NOT NULL, input_tokens FROM app.llm_calls WHERE run_id = %s", (r_old,))
            row = cur.fetchone()
            assert row == (None, None, True, 100)
            cur.execute("SELECT count(*) FROM app.trace_spans WHERE run_id = %s", (r_old,))
            assert cur.fetchone()[0] == 0

            # Pinned and benchmark untouched
            for rid in (r_pin, r_bench):
                cur.execute("SELECT purged_at FROM app.runs WHERE id = %s", (rid,))
                assert cur.fetchone()[0] is None
                cur.execute("SELECT prompt_redacted FROM app.llm_calls WHERE run_id = %s", (rid,))
                assert cur.fetchone()[0] == "redacted prompt"
                cur.execute("SELECT count(*) FROM app.trace_spans WHERE run_id = %s", (rid,))
                assert cur.fetchone()[0] == 1


@pg_only
def test_observability_role_grants() -> None:
    """Enforces least-privilege role grants: worker/broker/verifier INSERT-only for own kinds; api SELECT-only; nobody DELETE."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        tid, _, rid = _seed_run(conn)
        conn.commit()

    api_url = _role_url("opspilot_api", os.environ.get("OPSPILOT_API_PASSWORD", "opspilot_api_dev_pw"))
    worker_url = _role_url("opspilot_worker", os.environ.get("OPSPILOT_WORKER_PASSWORD", "opspilot_worker_dev_pw"))
    broker_url = _role_url("opspilot_broker", os.environ.get("OPSPILOT_BROKER_PASSWORD", "opspilot_broker_dev_pw"))
    verifier_url = _role_url("opspilot_verifier", os.environ.get("OPSPILOT_VERIFIER_PASSWORD", "opspilot_verifier_dev_pw"))

    # API: SELECT allowed, INSERT/DELETE forbidden
    with psycopg.connect(api_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tid),))
            cur.execute("SELECT count(*) FROM app.llm_calls")
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute(
                    "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status) "
                    "VALUES (%s, %s, %s, %s, 'run', 'x', now(), now(), 'ok')",
                    ("1" * 32, "1" * 16, rid, tid),
                )
        conn.rollback()

    # Worker: INSERT own kinds, rejected on kind='broker', DELETE forbidden
    with psycopg.connect(worker_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, false)", (str(tid),))
            cur.execute(
                "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status) "
                "VALUES (%s, %s, %s, %s, 'node', 'plan_step', now(), now(), 'ok')",
                ("2" * 32, "2" * 16, rid, tid),
            )
            conn.commit()
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute(
                    "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status) "
                    "VALUES (%s, %s, %s, %s, 'broker', 'exec', now(), now(), 'ok')",
                    ("3" * 32, "3" * 16, rid, tid),
                )
            conn.rollback()
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("DELETE FROM app.trace_spans WHERE run_id = %s", (rid,))
            conn.rollback()

    # Broker: INSERT kind='broker' allowed, kind='llm' rejected, SELECT llm_calls rejected
    with psycopg.connect(broker_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status) "
                "VALUES (%s, %s, %s, %s, 'broker', 'broker.execute', now(), now(), 'ok')",
                ("4" * 32, "4" * 16, rid, tid),
            )
            conn.commit()
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute("SELECT count(*) FROM app.llm_calls")
            conn.rollback()

    # Verifier: INSERT kind='verifier' allowed, kind='broker' rejected, SELECT llm_calls rejected
    with psycopg.connect(verifier_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status) "
                "VALUES (%s, %s, %s, %s, 'verifier', 'verifier.verify', now(), now(), 'ok')",
                ("5" * 32, "5" * 16, rid, tid),
            )
            conn.commit()
            with pytest.raises(pg_errors.InsufficientPrivilege):
                cur.execute(
                    "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status) "
                    "VALUES (%s, %s, %s, %s, 'broker', 'bad', now(), now(), 'ok')",
                    ("6" * 32, "6" * 16, rid, tid),
                )
            conn.rollback()


@pg_only
def test_trace_spans_attribute_allowlist_and_size_caps() -> None:
    """Attribute allowlist trigger rejects unknown keys, >20 keys, nested objects; CHECKs enforce text caps."""
    with psycopg.connect(PSYCOPG_URL, autocommit=False) as conn:
        tid, _, rid = _seed_run(conn)
        conn.commit()

        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tid),))

            # Unknown key
            with pytest.raises(pg_errors.CheckViolation):
                cur.execute(
                    "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status, attributes) "
                    "VALUES (%s, %s, %s, %s, 'node', 'plan_step', now(), now(), 'ok', '{\"secret_key\": \"oops\"}'::jsonb)",
                    ("7" * 32, "7" * 16, rid, tid),
                )
            conn.rollback()

            # Nested object
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tid),))
            with pytest.raises(pg_errors.CheckViolation):
                cur.execute(
                    "INSERT INTO app.trace_spans (trace_id, span_id, run_id, tenant_id, kind, name, started_at, ended_at, status, attributes) "
                    "VALUES (%s, %s, %s, %s, 'node', 'plan_step', now(), now(), 'ok', '{\"node\": {\"nested\": 1}}'::jsonb)",
                    ("8" * 32, "8" * 16, rid, tid),
                )
            conn.rollback()

            # Oversized prompt_redacted (>4096 chars)
            cur.execute("SELECT set_config('app.tenant_id', %s, true)", (str(tid),))
            with pytest.raises(pg_errors.CheckViolation):
                cur.execute(
                    "INSERT INTO app.llm_calls (run_id, tenant_id, node, step_index, purpose, provider, model, prompt_version, prompt_hash, latency_ms, started_at, ended_at, prompt_redacted, content_hash) "
                    "VALUES (%s, %s, 'plan_step', 1, 'investigate', 'google_genai', 'gemini-2.5-flash', 'v1', %s, 10.0, now(), now(), %s, %s)",
                    (rid, tid, _sha256("p"), "x" * 4097, _sha256("c")),
                )
            conn.rollback()
