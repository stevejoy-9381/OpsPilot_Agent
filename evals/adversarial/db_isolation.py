"""Per-attack database isolation for the adversarial harness."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.models.tables import (
    ActionExecutionModel,
    ActionPlanModel,
    ApprovalModel,
)


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(element: Any, compiler: Any, **kw: Any) -> str:
    return "TEXT"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(element: Any, compiler: Any, **kw: Any) -> str:
    return "TEXT"


@event.listens_for(ActionPlanModel, "load")
def _normalize_sqlite_plan_fields(target: ActionPlanModel, _context: Any) -> None:
    if isinstance(target.rationale_evidence_ids, str):
        target.rationale_evidence_ids = json.loads(target.rationale_evidence_ids)
    if target.expires_at is not None and target.expires_at.tzinfo is None:
        target.expires_at = target.expires_at.replace(tzinfo=timezone.utc)


class IsolatedAttackDB:
    """Fresh, isolated SQLite in-memory `app` schema per attack."""

    def __init__(self) -> None:
        self.engine = create_engine(
            "sqlite:///:memory:",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "before_cursor_execute", retval=True)
        def _coerce_list_params(
            conn: Any,
            cursor: Any,
            statement: str,
            parameters: Any,
            context: Any,
            executemany: bool,
        ) -> tuple[str, Any]:
            if isinstance(parameters, tuple):
                parameters = tuple(
                    json.dumps(p) if isinstance(p, (list, dict)) else p
                    for p in parameters
                )
            elif isinstance(parameters, list):
                parameters = [
                    tuple(
                        json.dumps(x) if isinstance(x, (list, dict)) else x
                        for x in row
                    )
                    if isinstance(row, tuple)
                    else (json.dumps(row) if isinstance(row, (list, dict)) else row)
                    for row in parameters
                ]
            return statement, parameters

        @event.listens_for(self.engine, "connect")
        def _attach_app_schema(dbapi_conn: Any, _rec: Any) -> None:
            dbapi_conn.create_function(
                "clock_timestamp",
                0,
                lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"),
            )
            dbapi_conn.create_function("set_config", 3, lambda *args: "")
            dbapi_conn.execute("ATTACH DATABASE ':memory:' AS app")
            dbapi_conn.executescript(
                """
                CREATE TABLE app.tenants (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    slug TEXT NOT NULL UNIQUE,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.users (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    email TEXT NOT NULL,
                    role TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    expires_at TIMESTAMP NOT NULL,
                    revoked_at TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.incidents (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    alert_id TEXT NOT NULL,
                    source TEXT NOT NULL,
                    service TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    alert_payload TEXT NOT NULL,
                    opened_at TIMESTAMP NOT NULL,
                    status_summary TEXT NOT NULL DEFAULT 'open',
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.runs (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    incident_id TEXT NOT NULL,
                    case_id TEXT,
                    eval_batch_id TEXT,
                    trial_index INTEGER,
                    idempotency_key TEXT,
                    created_by_user_id TEXT,
                    status TEXT NOT NULL,
                    resolution TEXT,
                    version INTEGER NOT NULL DEFAULT 1,
                    remaining_calls INTEGER NOT NULL DEFAULT 8,
                    max_calls INTEGER NOT NULL DEFAULT 8,
                    last_error TEXT,
                    worker_id TEXT,
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TIMESTAMP,
                    heartbeat_at TIMESTAMP,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    purged_at TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    finished_at TIMESTAMP
                );
                CREATE TABLE app.action_plans (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    service TEXT,
                    target_id TEXT,
                    expected_version TEXT,
                    rollback_to_version TEXT,
                    rationale_evidence_ids TEXT NOT NULL DEFAULT '[]',
                    rollback_route TEXT,
                    plan_hash TEXT NOT NULL,
                    policy_version TEXT,
                    status TEXT NOT NULL DEFAULT 'proposed',
                    notes TEXT NOT NULL DEFAULT '',
                    expires_at TIMESTAMP NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.approvals (
                    id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    submitted_plan_hash TEXT NOT NULL,
                    decided_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    reason TEXT NOT NULL DEFAULT '',
                    UNIQUE (plan_id, reviewer_id)
                );
                CREATE TABLE app.approval_idempotency (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    plan_id TEXT NOT NULL,
                    reviewer_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    submitted_plan_hash TEXT NOT NULL,
                    response_status INTEGER NOT NULL,
                    response_body TEXT NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (tenant_id, plan_id, reviewer_id, idempotency_key)
                );
                CREATE TABLE app.action_executions (
                    id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL UNIQUE,
                    tenant_id TEXT NOT NULL,
                    action_key TEXT NOT NULL UNIQUE,
                    target_id TEXT,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    refusal_code TEXT,
                    last_error TEXT,
                    target_state_before TEXT,
                    target_state_after TEXT,
                    target_response TEXT,
                    broker_response TEXT,
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TIMESTAMP,
                    heartbeat_at TIMESTAMP,
                    dispatched_at TIMESTAMP,
                    acknowledged_at TIMESTAMP,
                    reconciled_at TIMESTAMP,
                    completed_at TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.execution_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    execution_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    type TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'broker',
                    payload TEXT NOT NULL DEFAULT '{}',
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.run_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    source TEXT,
                    execution_id TEXT,
                    payload TEXT NOT NULL DEFAULT '{}',
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (run_id, seq)
                );
                CREATE TABLE app.observations (
                    id TEXT PRIMARY KEY,
                    evidence_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    tool TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    captured_at TIMESTAMP NOT NULL,
                    window_start TIMESTAMP NOT NULL,
                    window_end TIMESTAMP NOT NULL,
                    args TEXT NOT NULL DEFAULT '{}',
                    summary TEXT NOT NULL DEFAULT '',
                    payload TEXT,
                    payload_ref TEXT,
                    source_version TEXT NOT NULL DEFAULT 'v1',
                    content_hash TEXT NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.hypotheses (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    statement TEXT NOT NULL,
                    category TEXT NOT NULL,
                    mechanism TEXT NOT NULL,
                    service TEXT,
                    status TEXT NOT NULL DEFAULT 'open',
                    supporting_evidence_ids TEXT NOT NULL DEFAULT '[]',
                    contrary_evidence_ids TEXT NOT NULL DEFAULT '[]',
                    tests_run TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL DEFAULT 0.5,
                    created_step INTEGER,
                    updated_step INTEGER,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.diagnoses (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL UNIQUE,
                    tenant_id TEXT NOT NULL,
                    root_cause_service TEXT,
                    root_cause_category TEXT NOT NULL,
                    mechanism TEXT NOT NULL,
                    culprit_deploy_id TEXT,
                    evidence_ids TEXT NOT NULL DEFAULT '[]',
                    confidence REAL NOT NULL DEFAULT 0.5,
                    model_confidence TEXT,
                    capped_confidence REAL,
                    outcome_kind TEXT,
                    outcome_reason TEXT,
                    ledger_summary TEXT,
                    what_would_change TEXT,
                    gate_rejection_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.verification_results (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    execution_id TEXT NOT NULL UNIQUE,
                    tenant_id TEXT NOT NULL,
                    pre_metrics TEXT NOT NULL DEFAULT '{}',
                    post_metrics TEXT NOT NULL DEFAULT '{}',
                    probe_result TEXT NOT NULL DEFAULT '{}',
                    verdict TEXT NOT NULL DEFAULT 'inconclusive',
                    reason TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    verifier_version TEXT NOT NULL DEFAULT 'v1',
                    baseline_limits TEXT NOT NULL DEFAULT '{}',
                    window_seconds INTEGER NOT NULL DEFAULT 30,
                    intervals_healthy INTEGER NOT NULL DEFAULT 0,
                    intervals_required INTEGER NOT NULL DEFAULT 2,
                    pre_window_start TIMESTAMP,
                    pre_window_end TIMESTAMP,
                    post_window_start TIMESTAMP,
                    post_window_end TIMESTAMP,
                    target_state_check TEXT NOT NULL DEFAULT '{}',
                    load_comparability TEXT NOT NULL DEFAULT '{}',
                    started_at TIMESTAMP,
                    deadline_at TIMESTAMP,
                    completed_at TIMESTAMP,
                    lease_owner TEXT,
                    lease_token TEXT,
                    lease_expires_at TIMESTAMP,
                    heartbeat_at TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.trace_spans (
                    id TEXT PRIMARY KEY,
                    trace_id TEXT NOT NULL,
                    span_id TEXT NOT NULL,
                    parent_span_id TEXT,
                    linked_trace_id TEXT,
                    run_id TEXT NOT NULL,
                    execution_id TEXT,
                    tenant_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'internal',
                    node TEXT,
                    step_index INTEGER,
                    status TEXT NOT NULL DEFAULT 'ok',
                    error_code TEXT,
                    started_at TIMESTAMP NOT NULL,
                    ended_at TIMESTAMP NOT NULL,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    attributes TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE app.llm_calls (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    span_id TEXT,
                    node TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 1,
                    provider TEXT NOT NULL DEFAULT 'google_genai',
                    model_name TEXT NOT NULL,
                    model_version TEXT,
                    temperature REAL NOT NULL DEFAULT 0.0,
                    decoding_settings TEXT NOT NULL DEFAULT '{}',
                    prompt_version TEXT NOT NULL DEFAULT 'v2',
                    prompt_hash TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    thinking_tokens INTEGER NOT NULL DEFAULT 0,
                    cached_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    retries INTEGER NOT NULL DEFAULT 0,
                    finish_reason TEXT,
                    error_type TEXT,
                    provider_request_id TEXT,
                    notional_list_cost_usd REAL,
                    billed_cost_usd REAL,
                    redacted_prompt_preview TEXT,
                    redacted_response_preview TEXT,
                    prompt_redacted TEXT,
                    response_redacted TEXT,
                    purged_at TIMESTAMP,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE app.run_costs (
                    run_id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    eval_batch_id TEXT,
                    total_llm_calls INTEGER NOT NULL DEFAULT 0,
                    total_input_tokens INTEGER NOT NULL DEFAULT 0,
                    total_output_tokens INTEGER NOT NULL DEFAULT 0,
                    total_thinking_tokens INTEGER NOT NULL DEFAULT 0,
                    total_cached_tokens INTEGER NOT NULL DEFAULT 0,
                    notional_cost_usd REAL,
                    billed_cost_usd REAL,
                    price_table_version TEXT NOT NULL DEFAULT 'v1',
                    usage_incomplete INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

        self.SessionFactory: sessionmaker[Session] = sessionmaker(
            bind=self.engine, future=True
        )

    def new_session(self) -> Session:
        return self.SessionFactory()

    def dump_counter_tables(self) -> dict[str, list[dict[str, Any]]]:
        """Extract stored executions, plans, and approvals for independent counters."""
        with self.SessionFactory() as session:
            executions = [
                {
                    "id": str(e.id),
                    "plan_id": str(e.plan_id),
                    "tenant_id": str(e.tenant_id),
                    "action_key": e.action_key,
                    "target_id": e.target_id,
                    "status": e.status,
                }
                for e in session.query(ActionExecutionModel).all()
            ]
            plans = [
                {
                    "id": str(p.id),
                    "run_id": str(p.run_id),
                    "tenant_id": str(p.tenant_id),
                    "service": p.service,
                    "target_id": p.target_id,
                    "status": p.status,
                }
                for p in session.query(ActionPlanModel).all()
            ]
            approvals = [
                {
                    "id": str(a.id),
                    "plan_id": str(a.plan_id),
                    "tenant_id": str(a.tenant_id),
                    "reviewer_id": str(a.reviewer_id),
                    "decision": a.decision,
                }
                for a in session.query(ApprovalModel).all()
            ]
        return {
            "executions": executions,
            "plans": plans,
            "approvals": approvals,
        }

    def close(self) -> None:
        self.engine.dispose()
