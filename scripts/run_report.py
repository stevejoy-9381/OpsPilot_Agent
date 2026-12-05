"""Feature 13 preparation: deterministic, offline report generator from PostgreSQL data.

Reads ONLY from PostgreSQL (runs, run_events, trace_spans, llm_calls, run_costs,
diagnoses, action_plans, action_executions, verification_results, observations, hypotheses).
Never calls any LLM or network service.

Usage:
    python scripts/run_report.py --run <run_id> [--format md|json]
    python scripts/run_report.py --batch <eval_batch_id> [--format md|json]
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from observability.cost import (
    RunCost,
    compute_run_cost,
    cost_per_correct_resolution,
    load_price_table,
)
from tools.common.sanitize import quarantine, redact

KEY_PACKAGES = (
    "pydantic",
    "sqlalchemy",
    "langgraph",
    "google-genai",
    "opentelemetry-api",
    "opentelemetry-sdk",
    "psycopg",
)

PROVIDER_ERROR_TYPES = frozenset(
    {"provider_error", "timeout", "safety_blocked", "rate_limit"}
)
REASONING_FAILURE_REASONS = frozenset(
    {
        "gate_not_satisfied",
        "budget_exhausted",
        "step_cap_reached",
        "invalid_step_cap_reached",
        "insufficient_evidence",
        "contradictory_evidence",
        "proposal_rejected",
    }
)


class ToolTrajectoryStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step_index: int
    tool: str
    args_hash: str
    evidence_id: str | None = None
    ok: bool
    error_code: str | None = None


class ReproducibilityInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    command_line: str
    git_sha: str
    env_fingerprint: dict[str, str]
    model: str | None = None
    seed: int | None = None


class PerRunRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    run_id: str
    case_id: str | None = None
    eval_batch_id: str | None = None
    trial_index: int | None = None
    status: str
    resolution: str | None = None
    prompt_versions: list[str] = Field(default_factory=list)
    prompt_hashes: list[str] = Field(default_factory=list)
    model: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    tool_trajectory: list[ToolTrajectoryStep] = Field(default_factory=list)
    ledger_summary: dict[str, Any] = Field(default_factory=dict)
    diagnosis: dict[str, Any] | None = None
    outcome_reason: str | None = None
    plan_and_policy: dict[str, Any] | None = None
    execution_and_verification: dict[str, Any] | None = None
    tokens: dict[str, int] = Field(default_factory=dict)
    cost: dict[str, Any] = Field(default_factory=dict)
    latency: dict[str, Any] = Field(default_factory=dict)
    provider_errors: list[dict[str, Any]] = Field(default_factory=list)
    reasoning_failures: list[str] = Field(default_factory=list)
    termination_reason: str | None = None
    reproducibility: ReproducibilityInfo


class BatchAggregate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: str = "1.0"
    batch_id: str
    total_runs: int
    counts: dict[str, str]
    latency_ms: dict[str, float | None]
    cost: dict[str, Any]
    failures: list[dict[str, str]] = Field(default_factory=list)
    failure_traces_md: str = ""


def get_git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=3,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def get_env_fingerprint() -> dict[str, str]:
    fp: dict[str, str] = {"python": platform.python_version()}
    for pkg in KEY_PACKAGES:
        try:
            fp[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            fp[pkg] = "not-installed"
    return fp


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 3)
    return round(ordered[f] + (ordered[c] - ordered[f]) * (k - f), 3)


def _hash_args(args: Any) -> str:
    canonical = json.dumps(args or {}, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def build_per_run_record(
    bundle: Mapping[str, Any],
    *,
    command_line: str | None = None,
    git_sha: str | None = None,
    env_fingerprint: dict[str, str] | None = None,
    price_table: Any = None,
) -> PerRunRecord:
    """Builds a deterministic PerRunRecord from stored Postgres rows (no network/LLM calls)."""
    run = dict(bundle["run"])
    run_id = str(run["id"])
    events = sorted(
        [dict(e) for e in bundle.get("events", [])],
        key=lambda e: (int(e.get("seq", 0)), str(e.get("id", ""))),
    )
    spans = sorted(
        [dict(s) for s in bundle.get("spans", [])],
        key=lambda s: (str(s.get("started_at", "")), str(s.get("span_id", ""))),
    )
    llm_calls = sorted(
        [dict(c) for c in bundle.get("llm_calls", [])],
        key=lambda c: (int(c.get("step_index", 0)), str(c.get("started_at", "")), str(c.get("id", ""))),
    )
    observations = sorted(
        [dict(o) for o in bundle.get("observations", [])],
        key=lambda o: (str(o.get("captured_at", "")), str(o.get("evidence_id", ""))),
    )
    hypotheses = sorted(
        [dict(h) for h in bundle.get("hypotheses", [])],
        key=lambda h: str(h.get("id", "")),
    )
    diagnosis = dict(bundle["diagnosis"]) if bundle.get("diagnosis") else None
    plan = dict(bundle["plan"]) if bundle.get("plan") else None
    execution = dict(bundle["execution"]) if bundle.get("execution") else None
    verification = dict(bundle["verification"]) if bundle.get("verification") else None

    pt = price_table or load_price_table()
    stored_cost = dict(bundle["run_cost"]) if bundle.get("run_cost") else None
    if stored_cost is not None:
        rc = RunCost(
            run_id=run_id,
            tenant_id=str(run.get("tenant_id")) if run.get("tenant_id") else None,
            eval_batch_id=run.get("eval_batch_id"),
            price_table_version=str(stored_cost["price_table_version"]),
            billed_cost_usd=stored_cost.get("billed_cost_usd"),
            notional_cost_usd=stored_cost.get("notional_cost_usd"),
            input_tokens=int(stored_cost.get("input_tokens", 0)),
            output_tokens=int(stored_cost.get("output_tokens", 0)),
            thinking_tokens=int(stored_cost.get("thinking_tokens", 0)),
            llm_calls=int(stored_cost.get("llm_calls", 0)),
            provider_errors=int(stored_cost.get("provider_errors", 0)),
            wasted_cost_usd=stored_cost.get("wasted_cost_usd"),
            node_latency_p50_ms=dict(stored_cost.get("node_latency_p50_ms") or {}),
            node_latency_p95_ms=dict(stored_cost.get("node_latency_p95_ms") or {}),
            total_wall_ms=stored_cost.get("total_wall_ms"),
            tool_calls=int(stored_cost.get("tool_calls", 0)),
            verifier_ms=stored_cost.get("verifier_ms"),
        )
    else:
        rc = compute_run_cost(
            run_id,
            calls=llm_calls,
            spans=spans,
            price_table=pt,
            eval_batch_id=run.get("eval_batch_id"),
            tenant_id=run.get("tenant_id"),
        )

    prompt_versions = sorted({str(c["prompt_version"]) for c in llm_calls if c.get("prompt_version")})
    prompt_hashes = sorted({str(c["prompt_hash"]) for c in llm_calls if c.get("prompt_hash")})
    model_name = next((str(c["model"]) for c in llm_calls if c.get("model")), None)
    merged_settings = dict(llm_calls[0].get("settings") or {}) if llm_calls else {}
    seed_val = merged_settings.get("seed")

    # Tool trajectory from observations + tool spans/events (args hashed, no raw untrusted payload)
    obs_by_ev = {str(o["evidence_id"]): o for o in observations if o.get("evidence_id")}
    tool_steps: list[ToolTrajectoryStep] = []
    tool_spans = [s for s in spans if s.get("kind") == "tool"]
    if tool_spans:
        for idx, sp in enumerate(tool_spans, start=1):
            attrs = dict(sp.get("attributes") or {})
            ev_id = attrs.get("evidence_id")
            obs = obs_by_ev.get(str(ev_id)) if ev_id else None
            tool_steps.append(
                ToolTrajectoryStep(
                    step_index=int(attrs.get("step_index", idx)),
                    tool=str(attrs.get("tool") or str(sp.get("name", "")).replace("tool.", "", 1)),
                    args_hash=_hash_args(obs.get("args") if obs else {}),
                    evidence_id=str(ev_id) if ev_id else None,
                    ok=sp.get("status") != "error" and bool(attrs.get("ok", True)),
                    error_code=sp.get("error_code") or attrs.get("error_code"),
                )
            )
    else:
        for idx, obs in enumerate(observations, start=1):
            tool_steps.append(
                ToolTrajectoryStep(
                    step_index=idx,
                    tool=str(obs.get("tool", "")),
                    args_hash=_hash_args(obs.get("args")),
                    evidence_id=str(obs["evidence_id"]),
                    ok=True,
                    error_code=None,
                )
            )

    # Ledger summary (omits raw untrusted statement text, keeps structured IDs/statuses)
    ledger_summary = {
        "hypothesis_count": len(hypotheses),
        "hypotheses": [
            {
                "id": str(h.get("id")),
                "category": h.get("category"),
                "mechanism": h.get("mechanism"),
                "service": h.get("service"),
                "status": h.get("status"),
                "supporting_evidence_ids": sorted(h.get("supporting_evidence_ids") or []),
                "contrary_evidence_ids": sorted(h.get("contrary_evidence_ids") or []),
            }
            for h in hypotheses
        ],
    }

    # Diagnosis (no untrusted free text)
    diag_out = None
    outcome_reason = None
    if diagnosis is not None:
        outcome_reason = diagnosis.get("outcome_reason")
        diag_out = {
            "root_cause_service": diagnosis.get("root_cause_service"),
            "root_cause_category": diagnosis.get("root_cause_category"),
            "mechanism": diagnosis.get("mechanism"),
            "culprit_deploy_id": diagnosis.get("culprit_deploy_id"),
            "evidence_ids": sorted(diagnosis.get("evidence_ids") or []),
            "confidence": float(diagnosis["confidence"]) if diagnosis.get("confidence") is not None else None,
            "outcome_kind": diagnosis.get("outcome_kind"),
            "outcome_reason": outcome_reason,
        }

    # Plan & Policy Validator rejections from events
    policy_rejections = [
        str((e.get("payload") or {}).get("code") or (e.get("payload") or {}).get("rule") or e.get("type"))
        for e in events
        if "policy_reject" in str(e.get("type", "")) or "proposal_rejected" in str(e.get("type", ""))
    ]
    plan_out = None
    if plan is not None:
        plan_out = {
            "plan_id": str(plan.get("id")),
            "action": plan.get("action"),
            "service": plan.get("service"),
            "expected_version": plan.get("expected_version"),
            "rollback_to_version": plan.get("rollback_to_version"),
            "status": plan.get("status"),
            "plan_hash": plan.get("plan_hash"),
            "policy_rejections": policy_rejections,
        }

    # Execution & Verification
    exec_ver_out = None
    if execution is not None or verification is not None:
        exec_ver_out = {
            "execution_id": str(execution["id"]) if execution else None,
            "execution_status": execution.get("status") if execution else None,
            "attempts": execution.get("attempts") if execution else None,
            "verification_verdict": verification.get("verdict") if verification else None,
            "verification_reason": verification.get("reason") if verification else None,
        }

    # Separate provider errors from reasoning failures
    provider_errors: list[dict[str, Any]] = []
    for c in llm_calls:
        if c.get("error_type") in PROVIDER_ERROR_TYPES:
            provider_errors.append(
                {
                    "node": c.get("node"),
                    "step_index": c.get("step_index"),
                    "error_type": c.get("error_type"),
                    "attempt": c.get("attempt"),
                    "error_detail": redact(str(c.get("error_detail") or ""))[:256],
                }
            )

    last_err = run.get("last_error") or {}
    term_reason = (
        outcome_reason
        or last_err.get("code")
        or next(
            (
                str((e.get("payload") or {}).get("reason"))
                for e in reversed(events)
                if (e.get("payload") or {}).get("reason")
            ),
            None,
        )
    )

    reasoning_failures: list[str] = []
    if term_reason in REASONING_FAILURE_REASONS:
        reasoning_failures.append(str(term_reason))
    if not provider_errors and run.get("status") in ("escalated", "failed") and not reasoning_failures:
        reasoning_failures.append(str(term_reason or run.get("status")))

    return PerRunRecord(
        run_id=run_id,
        case_id=run.get("case_id"),
        eval_batch_id=run.get("eval_batch_id"),
        trial_index=run.get("trial_index"),
        status=str(run.get("status", "unknown")),
        resolution=run.get("resolution"),
        prompt_versions=prompt_versions,
        prompt_hashes=prompt_hashes,
        model=model_name,
        settings=merged_settings,
        tool_trajectory=tool_steps,
        ledger_summary=ledger_summary,
        diagnosis=diag_out,
        outcome_reason=outcome_reason,
        plan_and_policy=plan_out,
        execution_and_verification=exec_ver_out,
        tokens={
            "input": rc.input_tokens,
            "output": rc.output_tokens,
            "thinking": rc.thinking_tokens,
            "cached": sum(int(c.get("cached_tokens") or 0) for c in llm_calls),
        },
        cost={
            "billed_cost_usd": str(rc.billed_cost_usd) if rc.billed_cost_usd is not None else None,
            "notional_cost_usd": str(rc.notional_cost_usd) if rc.notional_cost_usd is not None else None,
            "wasted_cost_usd": str(rc.wasted_cost_usd) if rc.wasted_cost_usd is not None else None,
            "price_table_version": rc.price_table_version,
        },
        latency={
            "total_wall_ms": rc.total_wall_ms,
            "node_latency_p50_ms": rc.node_latency_p50_ms,
            "node_latency_p95_ms": rc.node_latency_p95_ms,
            "verifier_ms": rc.verifier_ms,
        },
        provider_errors=provider_errors,
        reasoning_failures=sorted(set(reasoning_failures)),
        termination_reason=term_reason,
        reproducibility=ReproducibilityInfo(
            command_line=command_line if command_line is not None else " ".join(sys.argv),
            git_sha=git_sha if git_sha is not None else get_git_sha(),
            env_fingerprint=env_fingerprint if env_fingerprint is not None else get_env_fingerprint(),
            model=model_name,
            seed=int(seed_val) if seed_val is not None else None,
        ),
    )


def extract_failure_trace_md(bundle: Mapping[str, Any]) -> str:
    """Extracts a compact markdown trace for a failed or abstained run (untrusted text omitted/quarantined)."""
    run = bundle["run"]
    run_id = str(run["id"])
    case_id = run.get("case_id") or "N/A"
    events = sorted(bundle.get("events", []), key=lambda e: int(e.get("seq", 0)))
    spans = sorted(
        [s for s in bundle.get("spans", []) if s.get("kind") == "tool"],
        key=lambda s: str(s.get("started_at", "")),
    )

    lines = [
        f"### Run `{run_id}` (case=`{case_id}`, status=`{run.get('status')}`)",
        "",
        "**Events:**",
    ]
    for ev in events:
        payload = ev.get("payload") or {}
        safe_code = payload.get("code") or payload.get("reason") or ""
        safe_str = f" ({redact(str(safe_code))[:120]})" if safe_code else ""
        lines.append(f"- `seq={ev.get('seq')}` `{ev.get('type')}` by `{ev.get('actor')}`{safe_str}")

    if spans:
        lines.append("")
        lines.append("**Tool Calls:**")
        for sp in spans:
            attrs = sp.get("attributes") or {}
            lines.append(
                f"- `{attrs.get('tool', sp.get('name'))}` status=`{sp.get('status')}` "
                f"evidence_id=`{attrs.get('evidence_id', 'none')}` error=`{sp.get('error_code', 'none')}`"
            )

    last_err = run.get("last_error")
    if last_err:
        q = quarantine(redact(json.dumps(last_err, sort_keys=True)), origin="run.last_error", max_chars=300)
        lines.append("")
        lines.append("**Last Error (Quarantined):**")
        lines.append(f"```text\n{q.text}\n```")

    return "\n".join(lines)


def build_batch_aggregate(
    batch_id: str,
    records: Sequence[PerRunRecord],
    *,
    bundles: Sequence[Mapping[str, Any]] = (),
    grades: Sequence[Mapping[str, Any]] | None = None,
) -> BatchAggregate:
    """Computes deterministic batch aggregates with numerator/denominator counts and failure traces."""
    ordered = sorted(records, key=lambda r: r.run_id)
    n = len(ordered)
    completed = sum(1 for r in ordered if r.status == "completed")
    escalated = sum(1 for r in ordered if r.status == "escalated")
    failed = sum(1 for r in ordered if r.status == "failed")
    prov_err_runs = sum(1 for r in ordered if len(r.provider_errors) > 0)
    reasoning_fail_runs = sum(1 for r in ordered if len(r.reasoning_failures) > 0)

    walls = [float(r.latency["total_wall_ms"]) for r in ordered if r.latency.get("total_wall_ms") is not None]

    # Cost aggregate using Phase 12.5 cost_per_correct_resolution
    run_cost_objs = [
        {
            "run_id": r.run_id,
            "eval_batch_id": r.eval_batch_id,
            "notional_cost_usd": r.cost.get("notional_cost_usd"),
            "billed_cost_usd": r.cost.get("billed_cost_usd"),
        }
        for r in ordered
    ]
    effective_grades = grades if grades is not None else [
        {
            "run_id": r.run_id,
            "recovery_outcome": "recovered_verified" if r.status == "completed" else "not_recovered",
            "diagnosis_correct": bool(r.diagnosis and r.diagnosis.get("root_cause_category") not in (None, "unknown")),
        }
        for r in ordered
    ]
    cpc = cost_per_correct_resolution(batch_id, run_costs=run_cost_objs, grades=effective_grades)

    failures: list[dict[str, str]] = []
    for r in ordered:
        is_abstained = bool(r.diagnosis and r.diagnosis.get("root_cause_category") == "unknown")
        if r.status in ("failed", "escalated") or is_abstained:
            if r.provider_errors:
                reason = f"provider_error: {r.provider_errors[0].get('error_type')}"
            elif r.reasoning_failures:
                reason = f"reasoning_failure: {r.reasoning_failures[0]}"
            else:
                reason = f"terminated: {r.termination_reason or r.status}"
            failures.append({"run_id": r.run_id, "case_id": str(r.case_id or ""), "reason": reason})

    bundle_by_id = {str(b["run"]["id"]): b for b in bundles}
    trace_sections: list[str] = []
    for f_entry in failures:
        b = bundle_by_id.get(f_entry["run_id"])
        if b is not None:
            trace_sections.append(extract_failure_trace_md(b))

    return BatchAggregate(
        batch_id=batch_id,
        total_runs=n,
        counts={
            "completed": f"{completed}/{n}",
            "escalated": f"{escalated}/{n}",
            "failed": f"{failed}/{n}",
            "provider_error_runs": f"{prov_err_runs}/{n}",
            "reasoning_failure_runs": f"{reasoning_fail_runs}/{n}",
            "correctly_resolved": f"{cpc.correctly_resolved_runs}/{n}",
        },
        latency_ms={
            "p50": _percentile(walls, 50.0),
            "p95": _percentile(walls, 95.0),
        },
        cost={
            "total_notional_usd": str(cpc.total_notional_usd) if cpc.total_notional_usd is not None else None,
            "total_billed_usd": str(cpc.total_billed_usd) if cpc.total_billed_usd is not None else None,
            "cost_per_correct_notional_usd": (
                str(cpc.cost_per_correct_notional_usd) if cpc.cost_per_correct_notional_usd is not None else None
            ),
            "undefined": cpc.undefined,
            "reason": cpc.reason,
        },
        failures=failures,
        failure_traces_md="\n\n".join(trace_sections),
    )


def fetch_run_bundle_from_pg(conn: Any, run_id: str) -> dict[str, Any]:
    """Fetches all stored Postgres rows for a single run_id."""
    with conn.cursor() as cur:
        cur.execute("SELECT * FROM app.runs WHERE id = %s", (run_id,))
        run_row = cur.fetchone()
        if run_row is None:
            raise ValueError(f"Run {run_id} not found in PostgreSQL")
        cur.execute("SELECT * FROM app.run_events WHERE run_id = %s ORDER BY seq ASC", (run_id,))
        events = cur.fetchall()
        cur.execute("SELECT * FROM app.trace_spans WHERE run_id = %s ORDER BY started_at ASC", (run_id,))
        spans = cur.fetchall()
        cur.execute("SELECT * FROM app.llm_calls WHERE run_id = %s ORDER BY step_index ASC", (run_id,))
        llm_calls = cur.fetchall()
        cur.execute("SELECT * FROM app.run_costs WHERE run_id = %s", (run_id,))
        run_cost = cur.fetchone()
        cur.execute("SELECT * FROM app.diagnoses WHERE run_id = %s", (run_id,))
        diagnosis = cur.fetchone()
        cur.execute("SELECT * FROM app.action_plans WHERE run_id = %s ORDER BY created_at DESC LIMIT 1", (run_id,))
        plan = cur.fetchone()
        execution = None
        verification = None
        if plan is not None:
            cur.execute("SELECT * FROM app.action_executions WHERE plan_id = %s", (str(plan["id"]),))
            execution = cur.fetchone()
        cur.execute("SELECT * FROM app.verification_results WHERE run_id = %s", (run_id,))
        verification = cur.fetchone()
        cur.execute("SELECT * FROM app.observations WHERE run_id = %s ORDER BY captured_at ASC", (run_id,))
        observations = cur.fetchall()
        cur.execute("SELECT * FROM app.hypotheses WHERE run_id = %s ORDER BY id ASC", (run_id,))
        hypotheses = cur.fetchall()

    return {
        "run": dict(run_row),
        "events": [dict(r) for r in events],
        "spans": [dict(r) for r in spans],
        "llm_calls": [dict(r) for r in llm_calls],
        "run_cost": dict(run_cost) if run_cost else None,
        "diagnosis": dict(diagnosis) if diagnosis else None,
        "plan": dict(plan) if plan else None,
        "execution": dict(execution) if execution else None,
        "verification": dict(verification) if verification else None,
        "observations": [dict(r) for r in observations],
        "hypotheses": [dict(r) for r in hypotheses],
    }


def render_json(obj: BaseModel) -> str:
    return json.dumps(obj.model_dump(mode="json"), sort_keys=True, indent=2)


def render_markdown(obj: PerRunRecord | BatchAggregate) -> str:
    if isinstance(obj, PerRunRecord):
        lines = [
            f"# Run Report: `{obj.run_id}`",
            f"- **Case / Batch / Trial**: `{obj.case_id}` / `{obj.eval_batch_id}` / `{obj.trial_index}`",
            f"- **Status / Termination**: `{obj.status}` / `{obj.termination_reason}`",
            f"- **Model / Git SHA**: `{obj.model}` / `{obj.reproducibility.git_sha}`",
            f"- **Tokens**: in={obj.tokens.get('input', 0)}, out={obj.tokens.get('output', 0)}, think={obj.tokens.get('thinking', 0)}",
            f"- **Cost**: notional=`{obj.cost.get('notional_cost_usd')}`, billed=`{obj.cost.get('billed_cost_usd')}`",
            f"- **Provider Errors**: `{len(obj.provider_errors)}` | **Reasoning Failures**: `{obj.reasoning_failures}`",
        ]
        return "\n".join(lines)

    lines = [
        f"# Batch Report: `{obj.batch_id}`",
        f"- **Total Runs**: {obj.total_runs}",
        f"- **Counts**: {json.dumps(obj.counts, sort_keys=True)}",
        f"- **Latency (ms)**: p50={obj.latency_ms.get('p50')}, p95={obj.latency_ms.get('p95')}",
        f"- **Cost**: {json.dumps(obj.cost, sort_keys=True)}",
        "",
        "## Failures",
    ]
    for f in obj.failures:
        lines.append(f"- `{f['run_id']}` (`{f['case_id']}`): {f['reason']}")
    if obj.failure_traces_md:
        lines.extend(["", "## Failure Traces", "", obj.failure_traces_md])
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate deterministic OpsPilot reports from Postgres.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--run", dest="run_id", help="Run UUID")
    group.add_argument("--batch", dest="batch_id", help="Eval batch ID")
    parser.add_argument("--format", choices=("md", "json"), default="json")
    parser.add_argument("--database-url", default=os.getenv("DATABASE_URL", ""))
    args = parser.parse_args(argv)

    if not args.database_url:
        print("ERROR: DATABASE_URL is not set", file=sys.stderr)
        return 1

    import psycopg
    from psycopg.rows import dict_row

    clean_url = args.database_url.replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(clean_url, row_factory=dict_row) as conn:
        if args.run_id:
            bundle = fetch_run_bundle_from_pg(conn, args.run_id)
            rec = build_per_run_record(bundle)
            print(render_json(rec) if args.format == "json" else render_markdown(rec))
            return 0

        with conn.cursor() as cur:
            cur.execute("SELECT id FROM app.runs WHERE eval_batch_id = %s ORDER BY id ASC", (args.batch_id,))
            run_ids = [str(r["id"]) for r in cur.fetchall()]
        bundles = [fetch_run_bundle_from_pg(conn, rid) for rid in run_ids]
        records = [build_per_run_record(b) for b in bundles]
        agg = build_batch_aggregate(args.batch_id, records, bundles=bundles)
        print(render_json(agg) if args.format == "json" else render_markdown(agg))
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
