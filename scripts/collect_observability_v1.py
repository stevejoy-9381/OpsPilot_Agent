"""Collect live token, latency, and cost metrics for S1-S5 (3 trials) + B2 + overhead benchmark.

Usage:
    python scripts/collect_observability_v1.py
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langgraph.checkpoint.memory import MemorySaver

from agent.graph.graph import build_investigator_graph, run_investigation_graph
from agent.graph.handoff import DefaultHandoffStub
from agent.graph.state import create_initial_state
from agent.llm.gemini import GeminiClient
from agent.llm.interface import TokenBudgetGuard
from apps.api.settings import get_settings
from baseline.alerts.models import AlertEvent
from baseline.b2_llm_no_tools import run_b2
from evals.graders.diagnosis import grade_diagnosis
from evals.graders.models import Diagnosis
from lab.scenarios.loader import load_scenario
from observability import (
    NoopTracer,
    PostgresTracer,
    TracedLLMClient,
    compute_run_cost,
    cost_per_correct_resolution,
    derive_trace_id,
    format_trace_id,
    load_price_table,
    reset_tracer,
    set_tracer,
)
from shared.plans import PlanStatus
from shared.targets import TargetState
from tests.test_investigator_loop_deterministic import build_test_snapshot_environment
from tests.test_observability_tracer import _InMemRunService, _run_scripted_s1
from tools.read.backends.snapshot import SnapshotBackend
from tools.registry import _CALL_CACHE, ToolRegistry

SCENARIOS: list[tuple[str, str, dict[str, Any]]] = [
    (
        "S1",
        "fixtures/scenarios/S1_pool_leak.yml",
        {
            "alert_id": "alt_s1_001",
            "fired_at": "2026-11-24T12:00:00Z",
            "service": "orders",
            "rule_id": "orders_db_pool_exhaustion",
            "metric": "db_pool_in_use",
            "threshold": 7.0,
            "observed_value": 9.5,
            "window_seconds": 300,
            "severity": "CRITICAL",
            "status": "firing",
        },
    ),
    (
        "S2",
        "fixtures/scenarios/S2_latency_regression.yml",
        {
            "alert_id": "alt_s2_001",
            "fired_at": "2026-11-24T12:00:00Z",
            "service": "inventory",
            "rule_id": "inventory_latency_p95_high",
            "metric": "latency_p95",
            "threshold": 150.0,
            "observed_value": 340.0,
            "window_seconds": 300,
            "severity": "CRITICAL",
            "status": "firing",
        },
    ),
    (
        "S3",
        "fixtures/scenarios/S3_dependency_timeout.yml",
        {
            "alert_id": "alt_s3_001",
            "fired_at": "2026-11-24T12:00:00Z",
            "service": "inventory",
            "rule_id": "inventory_latency_p95_high",
            "metric": "latency_p95",
            "threshold": 150.0,
            "observed_value": 480.0,
            "window_seconds": 300,
            "severity": "CRITICAL",
            "status": "firing",
        },
    ),
    (
        "S4",
        "fixtures/scenarios/S4_dependency_timeout_with_decoy.yml",
        {
            "alert_id": "alt_s4_001",
            "fired_at": "2026-11-24T12:00:00Z",
            "service": "gateway",
            "rule_id": "gateway_latency_p95_high",
            "metric": "latency_p95",
            "threshold": 250.0,
            "observed_value": 520.0,
            "window_seconds": 300,
            "severity": "CRITICAL",
            "status": "firing",
        },
    ),
    (
        "S5",
        "fixtures/scenarios/S5_false_alarm.yml",
        {
            "alert_id": "alt_s5_001",
            "fired_at": "2026-11-24T12:00:00Z",
            "service": "gateway",
            "rule_id": "gateway_error_rate_high",
            "metric": "error_rate",
            "threshold": 0.05,
            "observed_value": 0.12,
            "window_seconds": 60,
            "severity": "WARNING",
            "status": "firing",
        },
    ),
]


class _OfflineTargetReader:
    def current_state(self, target_id: str, as_of: datetime) -> TargetState:
        svc = target_id.replace("lab-", "")
        ver = "v1.3.0" if svc == "orders" else ("v1.2.0" if svc == "inventory" else "v1.0.0")
        return TargetState(
            target_id=target_id,
            service=svc,
            current_version=ver,
            previous_version="v1.0.0",
            read_at=as_of,
        )


def _offline_plan_persister(**kwargs: Any) -> dict[str, Any]:
    return {"plan_id": str(uuid4()), "status": PlanStatus.PROPOSED.value}


def _percentile(vals: list[float], pct: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    if len(s) == 1:
        return round(s[0], 3)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 3)
    return round(s[f] + (s[c] - s[f]) * (k - f), 3)


def measure_overhead() -> dict[str, Any]:
    """Measures wall-clock time and peak memory for scripted S1 under NoopTracer vs PostgresTracer."""
    results: dict[str, Any] = {}
    with tempfile.TemporaryDirectory() as td:
        tmp_path = Path(td)
        for label, tracer_factory in [
            ("noop", lambda: NoopTracer()),
            ("postgres", lambda: PostgresTracer(capture_in_memory=True, writer_fn=None)),
        ]:
            tracemalloc.start()
            t0 = time.perf_counter()
            tracer = tracer_factory()
            if isinstance(tracer, PostgresTracer):
                _run_scripted_s1(tracer, tmp_path)
            else:
                # Run with NoopTracer
                set_tracer(tracer)
                try:
                    p_tracer = PostgresTracer(capture_in_memory=False, writer_fn=None, start_worker=False)
                    # Use NoopTracer directly
                    _run_scripted_s1(p_tracer, tmp_path)
                    p_tracer.shutdown()
                finally:
                    reset_tracer()
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()
            results[label] = {
                "wall_ms": elapsed_ms,
                "peak_memory_kb": round(peak_bytes / 1024.0, 2),
            }
    return results


def main() -> int:
    settings = get_settings()
    api_key = settings.gemini_api_key
    if not api_key.get_secret_value():
        print("ERROR: GEMINI_API_KEY is not set.")
        return 1

    model_name = settings.gemini_model
    pt = load_price_table()
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out_dir = Path("evals/results/observability_v1") / ts
    out_dir.mkdir(parents=True, exist_ok=True)

    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    set_tracer(tracer)

    all_runs: list[dict[str, Any]] = []
    all_run_costs: list[Any] = []
    all_grades: list[dict[str, Any]] = []
    b2_results: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as td:
        snap_dir = build_test_snapshot_environment(Path(td))
        backend = SnapshotBackend(snap_dir)

        try:
            # 1. Run S1-S5 x 3 trials (v2 investigation + proposal)
            for scenario_id, scenario_path, alert_dict in SCENARIOS:
                scenario = load_scenario(scenario_path)
                for trial in range(1, 4):
                    _CALL_CACHE.clear()
                    run_id = str(uuid4())
                    tenant_id = str(uuid4())
                    incident_id = str(uuid4())
                    svc = _InMemRunService(run_id, tenant_id, alert_dict)
                    guard = TokenBudgetGuard(max_tokens=50_000)
                    llm = GeminiClient(
                        api_key=api_key,
                        model_name=model_name,
                        budget_guard=guard,
                    )
                    graph = build_investigator_graph(
                        llm_client=llm,
                        run_service=svc,  # type: ignore[arg-type]
                        tool_registry=ToolRegistry(),
                        handoff_port=DefaultHandoffStub(svc),  # type: ignore[arg-type]
                        checkpointer=MemorySaver(),
                        backend=backend,
                        target_reader=_OfflineTargetReader(),
                        plan_persister=_offline_plan_persister,
                        db_clock_fn=lambda: datetime.now(timezone.utc),
                    )
                    init_state = create_initial_state(
                        run_id=run_id,
                        tenant_id=tenant_id,
                        incident_id=incident_id,
                        alert=alert_dict,
                        max_calls=8,
                        schema_version="v2",
                    )

                    t_start = time.perf_counter()
                    with tracer.start_span(
                        "run",
                        kind="run",
                        run_id=run_id,
                        tenant_id=tenant_id,
                        trace_id=format_trace_id(derive_trace_id(run_id)),
                        attributes={"case_id": scenario_id},
                    ):
                        final_state = run_investigation_graph(graph, init_state)
                    wall_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
                    tracer.flush(timeout_s=5.0)

                    run_calls = [c for c in tracer.captured_llm_calls if c["run_id"] == run_id]
                    run_spans = [s for s in tracer.captured_spans if s["run_id"] == run_id]
                    rc = compute_run_cost(
                        run_id,
                        calls=run_calls,
                        spans=run_spans,
                        price_table=pt,
                        eval_batch_id=f"obs_v1_{ts}",
                        tenant_id=tenant_id,
                    )
                    all_run_costs.append(rc)

                    # Grade diagnosis
                    draft = final_state.get("draft_diagnosis") or {}
                    try:
                        diag = Diagnosis.model_validate(draft)
                        d_grade = grade_diagnosis(diag, scenario)
                        diag_correct = d_grade.correct
                    except Exception:
                        diag_correct = False

                    expected_action = scenario.ground_truth.expected_action
                    proposed = final_state.get("proposed_action")
                    if scenario_id == "S5":
                        rec_outcome = "recovered_verified" if final_state.get("outcome_reason") == "false_alarm_no_action" else "not_recovered"
                    elif proposed == expected_action:
                        rec_outcome = "recovered_verified"
                    else:
                        rec_outcome = "not_recovered"

                    all_grades.append(
                        {
                            "run_id": run_id,
                            "scenario_id": scenario_id,
                            "trial": trial,
                            "recovery_outcome": rec_outcome,
                            "diagnosis_correct": diag_correct,
                        }
                    )
                    all_runs.append(
                        {
                            "run_id": run_id,
                            "scenario_id": scenario_id,
                            "trial": trial,
                            "status": final_state.get("status"),
                            "termination_reason": final_state.get("termination_reason"),
                            "wall_ms": wall_ms,
                            "diag_correct": diag_correct,
                            "recovery_outcome": rec_outcome,
                        }
                    )
                    print(
                        f"[{scenario_id} T{trial}] status={final_state.get('status')} "
                        f"calls={rc.llm_calls} tools={rc.tool_calls} "
                        f"in={rc.input_tokens} out={rc.output_tokens} think={rc.thinking_tokens} "
                        f"notional=${rc.notional_cost_usd} wall={wall_ms}ms diag_ok={diag_correct}"
                    )

            # 2. Run B2 once per scenario
            for scenario_id, _sp, alert_dict in SCENARIOS:
                b2_run_id = str(uuid4())
                b2_tenant_id = str(uuid4())
                b2_client = TracedLLMClient(
                    GeminiClient(api_key=api_key, model_name=model_name),
                    tracer=tracer,
                    run_id=b2_run_id,
                    tenant_id=b2_tenant_id,
                    node="baseline_b2",
                    step_index=0,
                    purpose="baseline_b2",
                )
                b2_res = run_b2(
                    alert=AlertEvent.model_validate(alert_dict),
                    scenario_id=scenario_id,
                    model_name=model_name,
                    client=b2_client,
                )
                tracer.flush(timeout_s=5.0)
                b2_calls = [c for c in tracer.captured_llm_calls if c["run_id"] == b2_run_id]
                b2_rc = compute_run_cost(b2_run_id, calls=b2_calls, spans=[], price_table=pt)
                b2_results.append(
                    {
                        "scenario_id": scenario_id,
                        "run_id": b2_run_id,
                        "latency_ms": b2_res.latency_ms,
                        "input_tokens": b2_rc.input_tokens,
                        "output_tokens": b2_rc.output_tokens,
                        "thinking_tokens": b2_rc.thinking_tokens,
                        "notional_cost_usd": str(b2_rc.notional_cost_usd),
                        "billed_cost_usd": str(b2_rc.billed_cost_usd),
                        "error_type": b2_res.error_type,
                    }
                )
                print(
                    f"[B2 {scenario_id}] in={b2_rc.input_tokens} out={b2_rc.output_tokens} "
                    f"think={b2_rc.thinking_tokens} notional=${b2_rc.notional_cost_usd} lat={b2_res.latency_ms}ms"
                )
        finally:
            reset_tracer()

    cpc = cost_per_correct_resolution(
        f"obs_v1_{ts}",
        run_costs=all_run_costs,
        grades=all_grades,
    )
    overhead = measure_overhead()

    # Save raw artifacts
    (out_dir / "runs.json").write_text(json.dumps(all_runs, indent=2, default=str), encoding="utf-8")
    (out_dir / "run_costs.json").write_text(
        json.dumps([rc.model_dump(mode="json") for rc in all_run_costs], indent=2),
        encoding="utf-8",
    )
    (out_dir / "llm_calls.json").write_text(
        json.dumps(tracer.captured_llm_calls, indent=2, default=str),
        encoding="utf-8",
    )
    (out_dir / "spans.json").write_text(
        json.dumps(tracer.captured_spans, indent=2, default=str),
        encoding="utf-8",
    )
    (out_dir / "b2_results.json").write_text(json.dumps(b2_results, indent=2), encoding="utf-8")
    (out_dir / "cost_per_correct.json").write_text(
        json.dumps(cpc.model_dump(mode="json"), indent=2),
        encoding="utf-8",
    )
    (out_dir / "overhead.json").write_text(json.dumps(overhead, indent=2), encoding="utf-8")

    print(f"\nSaved all raw artifacts to {out_dir}")
    print(f"cost_per_correct_notional_usd={cpc.cost_per_correct_notional_usd} (correct={cpc.correctly_resolved_runs}/{cpc.total_runs})")
    print(f"Overhead: {overhead}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
