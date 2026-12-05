"""Read-only observability endpoints: trace tree, LLM calls, payloads, run cost, and eval batch cost summary."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.orm import Session

from apps.api.auth.dependencies import Principal, get_db_session, require_role
from observability.attributes import sanitize_attributes
from observability.cost import compute_run_cost, load_price_table
from observability.policy import get_policy
from observability.tracer import derive_trace_id, format_trace_id

router = APIRouter(tags=["observability"])

COST_BASIS_NOTE = "estimate from token usage x price table; not a provider invoice"


class TraceSpanView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    span_id: str
    parent_span_id: str | None = None
    execution_id: str | None = None
    kind: str
    name: str
    started_at: datetime
    ended_at: datetime
    duration_ms: float
    status: str
    error_code: str | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


class RunTraceResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    trace_id: str
    spans: list[TraceSpanView] = Field(default_factory=list)


class LLMCallSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    run_id: UUID
    node: str
    step_index: int
    purpose: str
    provider: str
    model: str
    model_version: str | None = None
    prompt_version: str
    prompt_hash: str
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    cached_tokens: int
    latency_ms: float
    attempt: int
    finish_reason: str | None = None
    error_type: str | None = None
    request_id: str | None = None
    started_at: datetime
    ended_at: datetime
    has_payload: bool = False
    purged_at: datetime | None = None


class LLMCallPayloadView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: UUID
    run_id: UUID
    untrusted: bool = True
    label: str = "Untrusted redacted prompt/response text"
    prompt_redacted: str | None = None
    response_redacted: str | None = None
    purged_at: datetime | None = None


class RunCostView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_id: UUID
    eval_batch_id: str | None = None
    computed_at: datetime | None = None
    price_table_version: str
    checked_on: str | None = None
    billed_cost_usd: str | None = None
    notional_cost_usd: str | None = None
    wasted_cost_usd: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    llm_calls: int = 0
    provider_errors: int = 0
    node_latency_p50_ms: dict[str, float] = Field(default_factory=dict)
    node_latency_p95_ms: dict[str, float] = Field(default_factory=dict)
    total_wall_ms: float | None = None
    tool_calls: int = 0
    verifier_ms: float | None = None
    usage_incomplete: bool = False
    cost_basis_note: str = COST_BASIS_NOTE


class EvalBatchCostSummaryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    total_runs: int
    total_billed_cost_usd: str | None = None
    total_notional_cost_usd: str | None = None
    total_wasted_cost_usd: str | None = None
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_thinking_tokens: int = 0
    total_llm_calls: int = 0
    total_provider_errors: int = 0
    price_table_version: str
    cost_basis_note: str = COST_BASIS_NOTE


def _set_rls_tenant(db: Session, tenant_id: UUID) -> None:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": str(tenant_id)})


def _require_run_in_tenant(db: Session, run_id: UUID, tenant_id: UUID) -> dict[str, Any]:
    _set_rls_tenant(db, tenant_id)
    row = db.execute(
        text("SELECT id, tenant_id, eval_batch_id FROM app.runs WHERE id = :rid AND tenant_id = :tid"),
        {"rid": str(run_id), "tid": str(tenant_id)},
    ).mappings().first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Run {run_id} not found")
    return dict(row)


@router.get("/runs/{run_id}/trace", response_model=RunTraceResponse)
def get_run_trace(
    run_id: UUID,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db_session),
) -> RunTraceResponse:
    _require_run_in_tenant(db, run_id, principal.tenant_id)
    rows = db.execute(
        text(
            """
            SELECT trace_id, span_id, parent_span_id, execution_id, kind, name,
                   started_at, ended_at, status, attributes, error_code
            FROM app.trace_spans
            WHERE run_id = :rid
            ORDER BY started_at ASC
            """
        ),
        {"rid": str(run_id)},
    ).mappings().all()

    spans: list[TraceSpanView] = []
    for r in rows:
        st = r["started_at"]
        en = r["ended_at"]
        dur_ms = round((en - st).total_seconds() * 1000.0, 3) if (st and en) else 0.0
        clean_attrs, _ = sanitize_attributes(r["attributes"] or {})
        spans.append(
            TraceSpanView(
                trace_id=str(r["trace_id"]),
                span_id=str(r["span_id"]),
                parent_span_id=str(r["parent_span_id"]) if r["parent_span_id"] else None,
                execution_id=str(r["execution_id"]) if r["execution_id"] else None,
                kind=str(r["kind"]),
                name=str(r["name"]),
                started_at=st,
                ended_at=en,
                duration_ms=dur_ms,
                status=str(r["status"]),
                error_code=r["error_code"],
                attributes=clean_attrs,
            )
        )

    trace_id = spans[0].trace_id if spans else format_trace_id(derive_trace_id(run_id))
    return RunTraceResponse(run_id=run_id, trace_id=trace_id, spans=spans)


@router.get("/runs/{run_id}/llm-calls", response_model=list[LLMCallSummaryView])
def get_run_llm_calls(
    run_id: UUID,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db_session),
) -> list[LLMCallSummaryView]:
    _require_run_in_tenant(db, run_id, principal.tenant_id)
    rows = db.execute(
        text(
            """
            SELECT id, run_id, node, step_index, purpose, provider, model, model_version,
                   prompt_version, prompt_hash, input_tokens, output_tokens, thinking_tokens,
                   cached_tokens, latency_ms, attempt, finish_reason, error_type, request_id,
                   started_at, ended_at,
                   (prompt_redacted IS NOT NULL OR response_redacted IS NOT NULL) AS has_payload,
                   purged_at
            FROM app.llm_calls
            WHERE run_id = :rid
            ORDER BY step_index ASC, started_at ASC
            """
        ),
        {"rid": str(run_id)},
    ).mappings().all()

    return [
        LLMCallSummaryView(
            id=UUID(str(r["id"])),
            run_id=UUID(str(r["run_id"])),
            node=str(r["node"]),
            step_index=int(r["step_index"]),
            purpose=str(r["purpose"]),
            provider=str(r["provider"]),
            model=str(r["model"]),
            model_version=r["model_version"],
            prompt_version=str(r["prompt_version"]),
            prompt_hash=str(r["prompt_hash"]),
            input_tokens=int(r["input_tokens"]),
            output_tokens=int(r["output_tokens"]),
            thinking_tokens=int(r["thinking_tokens"]),
            cached_tokens=int(r["cached_tokens"]),
            latency_ms=float(r["latency_ms"]),
            attempt=int(r["attempt"]),
            finish_reason=r["finish_reason"],
            error_type=r["error_type"],
            request_id=r["request_id"],
            started_at=r["started_at"],
            ended_at=r["ended_at"],
            has_payload=bool(r["has_payload"]),
            purged_at=r["purged_at"],
        )
        for r in rows
    ]


@router.get("/llm-calls/{call_id}/payload", response_model=LLMCallPayloadView)
def get_llm_call_payload(
    call_id: UUID,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db_session),
) -> LLMCallPayloadView:
    policy = get_policy()
    if policy.store_prompts != "redacted":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Prompt/response payload storage is disabled by policy",
        )

    _set_rls_tenant(db, principal.tenant_id)
    row = db.execute(
        text(
            """
            SELECT id, run_id, prompt_redacted, response_redacted, purged_at
            FROM app.llm_calls
            WHERE id = :cid AND tenant_id = :tid
            """
        ),
        {"cid": str(call_id), "tid": str(principal.tenant_id)},
    ).mappings().first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"LLM call {call_id} not found",
        )

    return LLMCallPayloadView(
        id=UUID(str(row["id"])),
        run_id=UUID(str(row["run_id"])),
        prompt_redacted=row.get("prompt_redacted"),
        response_redacted=row.get("response_redacted"),
        purged_at=row.get("purged_at"),
    )


@router.get("/runs/{run_id}/cost", response_model=RunCostView)
def get_run_cost(
    run_id: UUID,
    principal: Principal = Depends(require_role("viewer")),
    db: Session = Depends(get_db_session),
) -> RunCostView:
    run_row = _require_run_in_tenant(db, run_id, principal.tenant_id)
    pt = load_price_table()

    row = db.execute(
        text("SELECT * FROM app.run_costs WHERE run_id = :rid"),
        {"rid": str(run_id)},
    ).mappings().first()

    if row is not None:
        return RunCostView(
            run_id=run_id,
            eval_batch_id=row["eval_batch_id"],
            computed_at=row["computed_at"],
            price_table_version=str(row["price_table_version"]),
            checked_on=next((m.checked_on for m in pt.models.values()), None),
            billed_cost_usd=str(row["billed_cost_usd"]) if row["billed_cost_usd"] is not None else None,
            notional_cost_usd=str(row["notional_cost_usd"]) if row["notional_cost_usd"] is not None else None,
            wasted_cost_usd=str(row["wasted_cost_usd"]) if row["wasted_cost_usd"] is not None else None,
            input_tokens=int(row["input_tokens"]),
            output_tokens=int(row["output_tokens"]),
            thinking_tokens=int(row["thinking_tokens"]),
            llm_calls=int(row["llm_calls"]),
            provider_errors=int(row["provider_errors"]),
            node_latency_p50_ms=dict(row["node_latency_p50_ms"] or {}),
            node_latency_p95_ms=dict(row["node_latency_p95_ms"] or {}),
            total_wall_ms=float(row["total_wall_ms"]) if row["total_wall_ms"] is not None else None,
            tool_calls=int(row["tool_calls"]),
            verifier_ms=float(row["verifier_ms"]) if row["verifier_ms"] is not None else None,
            usage_incomplete=False,
        )

    # Fallback: compute read-only from app.llm_calls and app.trace_spans
    call_rows = db.execute(
        text("SELECT * FROM app.llm_calls WHERE run_id = :rid ORDER BY step_index ASC"),
        {"rid": str(run_id)},
    ).mappings().all()
    span_rows = db.execute(
        text("SELECT * FROM app.trace_spans WHERE run_id = :rid ORDER BY started_at ASC"),
        {"rid": str(run_id)},
    ).mappings().all()
    rc = compute_run_cost(
        run_id,
        calls=list(call_rows),
        spans=list(span_rows),
        price_table=pt,
        eval_batch_id=run_row.get("eval_batch_id"),
        tenant_id=principal.tenant_id,
    )
    checked_on = next((m.checked_on for m in pt.models.values()), None)
    return RunCostView(
        run_id=run_id,
        eval_batch_id=rc.eval_batch_id,
        computed_at=rc.computed_at,
        price_table_version=rc.price_table_version,
        checked_on=checked_on,
        billed_cost_usd=str(rc.billed_cost_usd) if rc.billed_cost_usd is not None else None,
        notional_cost_usd=str(rc.notional_cost_usd) if rc.notional_cost_usd is not None else None,
        wasted_cost_usd=str(rc.wasted_cost_usd) if rc.wasted_cost_usd is not None else None,
        input_tokens=rc.input_tokens,
        output_tokens=rc.output_tokens,
        thinking_tokens=rc.thinking_tokens,
        llm_calls=rc.llm_calls,
        provider_errors=rc.provider_errors,
        node_latency_p50_ms=rc.node_latency_p50_ms,
        node_latency_p95_ms=rc.node_latency_p95_ms,
        total_wall_ms=rc.total_wall_ms,
        tool_calls=rc.tool_calls,
        verifier_ms=rc.verifier_ms,
        usage_incomplete=rc.usage_incomplete,
    )


@router.get("/eval-batches/{batch_id}/cost-summary", response_model=EvalBatchCostSummaryView)
def get_eval_batch_cost_summary(
    batch_id: str,
    principal: Principal = Depends(require_role("admin")),
    db: Session = Depends(get_db_session),
) -> EvalBatchCostSummaryView:
    _set_rls_tenant(db, principal.tenant_id)
    rows = db.execute(
        text(
            """
            SELECT rc.*
            FROM app.run_costs rc
            JOIN app.runs r ON r.id = rc.run_id
            WHERE r.tenant_id = :tid AND (rc.eval_batch_id = :bid OR r.eval_batch_id = :bid)
            """
        ),
        {"tid": str(principal.tenant_id), "bid": batch_id},
    ).mappings().all()

    if not rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Eval batch {batch_id} not found",
        )

    pt = load_price_table()
    from decimal import Decimal

    tot_billed = Decimal("0")
    tot_notional = Decimal("0")
    tot_wasted = Decimal("0")
    any_null_b = False
    any_null_n = False
    sum_in = 0
    sum_out = 0
    sum_think = 0
    sum_calls = 0
    sum_errs = 0

    for r in rows:
        if r["billed_cost_usd"] is None:
            any_null_b = True
        else:
            tot_billed += Decimal(str(r["billed_cost_usd"]))
        if r["notional_cost_usd"] is None:
            any_null_n = True
        else:
            tot_notional += Decimal(str(r["notional_cost_usd"]))
        if r["wasted_cost_usd"] is not None:
            tot_wasted += Decimal(str(r["wasted_cost_usd"]))
        sum_in += int(r["input_tokens"])
        sum_out += int(r["output_tokens"])
        sum_think += int(r["thinking_tokens"])
        sum_calls += int(r["llm_calls"])
        sum_errs += int(r["provider_errors"])

    return EvalBatchCostSummaryView(
        batch_id=batch_id,
        total_runs=len(rows),
        total_billed_cost_usd=None if any_null_b else str(tot_billed),
        total_notional_cost_usd=None if any_null_n else str(tot_notional),
        total_wasted_cost_usd=str(tot_wasted),
        total_input_tokens=sum_in,
        total_output_tokens=sum_out,
        total_thinking_tokens=sum_think,
        total_llm_calls=sum_calls,
        total_provider_errors=sum_errs,
        price_table_version=str(rows[0].get("price_table_version") or pt.price_table_version),
    )
