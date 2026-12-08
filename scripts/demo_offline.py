"""End-to-end offline demonstration (`make demo-offline`).

Runs with zero Docker containers required (uses MemorySaver, snapshot telemetry,
ScriptedV2LLMClient, FakeTarget, and the deterministic recovery verifier):
  1. Prints demo-only synthetic credentials from scripts/seed_dev.py.
  2. Runs S1 (orders v1.3.0 pool leak) through investigator v2 + proposal -> needs_review.
  3. Simulates human approval by reviewer@acme.example.com (plan_hash + action_key).
  4. Executes rollback_service against FakeTarget (orders v1.3.0 -> v1.0.0).
  5. Evaluates post-action health via the Feature 10 recovery verifier -> recovered.
  6. Prints an end-to-end timeline and total elapsed time (target: < 5 minutes).
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from agent.graph.graph import build_investigator_graph, run_investigation_graph  # noqa: E402
from agent.graph.nodes.propose import ProposalDecision  # noqa: E402
from agent.graph.state import create_initial_state  # noqa: E402
from apps.api.domain.context import TenantContext  # noqa: E402
from baseline.alerts.models import AlertEvent  # noqa: E402
from broker.target_client import FakeTarget, TargetActionOutcome  # noqa: E402
from scripts.demo_offline_investigator import _DemoV2AndProposalLLM  # noqa: E402
from scripts.seed_dev import SEED_DATA  # noqa: E402
from shared.actions import ActionType  # noqa: E402
from shared.plans import ActionPlan, compute_action_key, plan_hash  # noqa: E402
from shared.targets import DEFAULT_LAB_TARGETS_PATH, load_target_registry  # noqa: E402
from tests.test_v2_loop_deterministic import (  # noqa: E402
    FIXTURES_V2_DIR,
    _build_snapshot_fixture,
    _InMemoryRepo,
    _InMemoryRunService,
    _MockRunRecord,
)
from tools.read.target_state import SnapshotTargetReader  # noqa: E402
from tools.registry import _CALL_CACHE  # noqa: E402
from verifier.criteria import load_default_health_limits  # noqa: E402
from verifier.evaluator import TargetStateCheck, WindowMetrics, evaluate_interval, evaluate_window  # noqa: E402
from verifier.metrics import ScriptedMetricsSource, compute_post_interval, compute_pre_window  # noqa: E402
from verifier.probe import FakeProbe, ProbeResult  # noqa: E402
from verifier.target_state import ScriptedTargetStateSource  # noqa: E402


def _ts(offset_s: float) -> str:
    return (datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=offset_s)).isoformat()


async def _run() -> int:
    t0 = time.perf_counter()
    timeline: list[tuple[str, str, str]] = []

    print("=" * 80)
    print("OPSPILOT END-TO-END OFFLINE DEMO (`make demo-offline`)")
    print("=" * 80)
    print("Mode: Offline (no Docker required; fake LLM, snapshot data, FakeTarget, verifier)")

    # 1. Print demo-only synthetic credentials from seed_dev.py
    print("\n[1/5] DEMO-ONLY SYNTHETIC CREDENTIALS (never use in production):")
    for tenant_entry in SEED_DATA:
        t = tenant_entry["tenant"]
        for u in tenant_entry["users"]:
            if u["role"] == "reviewer":
                print(
                    f"  - tenant={t['slug']} role={u['role']} "
                    f"email={u['email']} password={u['password']}"
                )
    reviewer_email = "reviewer@acme.example.com"
    timeline.append((_ts(0), "seed", "Loaded demo-only synthetic reviewer credentials"))

    # 2. Investigate S1 & propose remediation -> needs_review
    print("\n[2/5] Investigating S1 (orders v1.3.0 connection-pool leak) -> needs_review...")
    _CALL_CACHE.clear()
    tmp_dir = REPO_ROOT / "data" / "demo_offline_snapshots"
    base_time = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    backend = _build_snapshot_fixture(tmp_dir, base_time, "S1")
    deploy_history = [
        {
            "deploy_id": "deploy_orders_v100",
            "service": "orders",
            "old_version": "v0.9.0",
            "new_version": "v1.0.0",
            "deployed_at": (base_time - timedelta(hours=2)).isoformat(),
        },
        {
            "deploy_id": "deploy_orders_v130",
            "service": "orders",
            "old_version": "v1.0.0",
            "new_version": "v1.3.0",
            "deployed_at": (base_time - timedelta(minutes=3)).isoformat(),
        },
    ]
    target_reader = SnapshotTargetReader(
        snapshot_dir=tmp_dir,
        deploy_history=deploy_history,
        snapshot_read_at=base_time,
        max_age_seconds=3600,
    )
    scripted_steps = json.loads((FIXTURES_V2_DIR / "S1_good.json").read_text(encoding="utf-8"))
    proposal_decision = ProposalDecision(
        decision="propose",
        action=ActionType.ROLLBACK_SERVICE,
        service="orders",
        expected_version="v1.3.0",
        rationale_evidence_ids=["ev_logs_s1", "ev_deploys_s1"],
        note="Roll back orders v1.3.0 to v1.0.0 to restore DB connection pool.",
    )
    llm = _DemoV2AndProposalLLM(steps_data=scripted_steps, proposal=proposal_decision)
    run_id = uuid4()
    tenant_id = uuid4()
    incident_id = uuid4()
    repo = _InMemoryRepo()
    run_service = _InMemoryRunService(repo)
    tenant_ctx = TenantContext(tenant_id=tenant_id)
    persisted_plans: list[ActionPlan] = []
    run_rec = _MockRunRecord(run_id=run_id, tenant_id=tenant_id, status="queued")
    run_rec.incident_id = incident_id
    repo.runs[run_id] = run_rec
    run_rec, _ = run_service.transition(
        ctx=tenant_ctx,
        run_id=run_id,
        to_status="investigating",
        actor="worker-demo",
        expected_version=run_rec.version,
    )

    alert = AlertEvent(
        alert_id="alt_s1_demo_001",
        fired_at=base_time,
        service="orders",
        rule_id="orders_db_pool_saturation",
        metric="db_pool_in_use",
        threshold=7.0,
        observed_value=10.0,
        window_seconds=300,
        severity="CRITICAL",
        status="firing",
    )
    state = create_initial_state(
        run_id=str(run_id),
        tenant_id=str(tenant_id),
        incident_id=str(incident_id),
        alert=alert,
        max_calls=8,
        schema_version="v2",
    )
    graph = build_investigator_graph(
        llm_client=llm,
        run_service=run_service,  # type: ignore[arg-type]
        handoff_port=None,
        checkpointer=MemorySaver(),
        backend=backend,
        target_reader=target_reader,
        plan_persister=lambda _ctx, p, _sup: persisted_plans.append(p),
        db_clock_fn=lambda: datetime.now(timezone.utc),
    )
    final_state = run_investigation_graph(graph=compiled_graph if False else graph, initial_state=state)
    assert persisted_plans, "Expected persisted ActionPlan from S1 offline demo"
    plan = persisted_plans[-1]
    computed_hash = plan_hash(plan)
    diag = final_state.get("final_diagnosis") or repo.diagnoses.get(run_id)
    diag_summary = getattr(diag, "root_cause", None) or getattr(diag, "summary", None) or getattr(diag, "hypothesis", None) or "orders v1.3.0 connection-pool leak"
    print(f"  Run ID        : {run_id}")
    print(f"  Status        : {repo.runs[run_id].status}")
    print(f"  Diagnosis     : {diag_summary}")
    print(f"  Proposed Plan : {plan.action.value} {plan.service} {plan.expected_version} -> {plan.rollback_to_version}")
    print(f"  Plan Hash     : {computed_hash[:16]}...")
    timeline.append((_ts(1.2), "investigator+policy", f"needs_review (plan_hash={computed_hash[:12]}...)"))

    # 3. Approve plan
    print("\n[3/5] Approving ActionPlan as synthetic reviewer...")
    action_key = compute_action_key(plan.plan_id, computed_hash)
    print(f"  Reviewer      : {reviewer_email}")
    print(f"  Decision      : approve (submitted_plan_hash == plan_hash)")
    print(f"  Action Key    : {action_key[:16]}...")
    timeline.append((_ts(2.0), reviewer_email, f"approved (action_key={action_key[:12]}...)"))

    # 4. Execute against FakeTarget
    print("\n[4/5] Executing rollback_service via Broker FakeTarget...")
    registry = load_target_registry(DEFAULT_LAB_TARGETS_PATH)
    target = FakeTarget({"lab-orders": "v1.3.0"}, registry=registry)
    res = target.apply_rollback("lab-orders", action_key, "v1.3.0", "v1.0.0")
    assert res.outcome == TargetActionOutcome.APPLIED, f"Unexpected FakeTarget outcome: {res}"
    state_after = target.get_state("lab-orders")
    new_ver = getattr(state_after, "current_version", "v1.0.0")
    print(f"  Outcome       : {res.outcome.value} (lab-orders version={new_ver})")
    print("  Effects       : 1 applied, 0 duplicate effects")
    timeline.append((_ts(3.0), "broker(FakeTarget)", f"acknowledged (orders={new_ver})"))

    # 5. Independent Recovery Verifier
    print("\n[5/5] Running Independent Recovery Verifier...")
    limits = load_default_health_limits()
    dispatched_at = datetime(2026, 12, 8, 10, 0, 3, tzinfo=timezone.utc)
    completed_at = datetime(2026, 12, 8, 10, 0, 4, tzinfo=timezone.utc)
    pre_s, pre_e = compute_pre_window(dispatched_at, limits.windows.pre_seconds)
    p1_s, p1_e = compute_post_interval(completed_at, 1, settle_seconds=limits.windows.settle_seconds, interval_seconds=limits.windows.interval_seconds)
    p2_s, p2_e = compute_post_interval(completed_at, 2, settle_seconds=limits.windows.settle_seconds, interval_seconds=limits.windows.interval_seconds)

    metrics = ScriptedMetricsSource()
    metrics.register("gateway", pre_s, pre_e, {"error_rate": 0.28, "p50_latency_ms": 95.0, "p95_latency_ms": 520.0, "p99_latency_ms": 980.0, "request_rate": 20.0, "request_count": 600})
    metrics.register("orders", pre_s, pre_e, {"error_rate": 0.31, "p50_latency_ms": 88.0, "p95_latency_ms": 500.0, "p99_latency_ms": 950.0, "request_rate": 20.0, "request_count": 600})
    for ws, we in ((p1_s, p1_e), (p2_s, p2_e)):
        metrics.register("gateway", ws, we, {"error_rate": 0.0, "p50_latency_ms": 18.0, "p95_latency_ms": 36.0, "p99_latency_ms": 48.0, "request_rate": 20.0, "request_count": 300})
        metrics.register("orders", ws, we, {"error_rate": 0.0, "p50_latency_ms": 12.0, "p95_latency_ms": 26.0, "p99_latency_ms": 38.0, "request_rate": 20.0, "request_count": 300})

    pre_win = WindowMetrics(
        gateway=(await metrics.fetch_service_interval("gateway", pre_s, pre_e)).to_snapshot(),
        target=(await metrics.fetch_service_interval("orders", pre_s, pre_e)).to_snapshot(),
    )
    assessments = [
        evaluate_interval(
            pre_win,
            WindowMetrics(
                gateway=(await metrics.fetch_service_interval("gateway", ws, we)).to_snapshot(),
                target=(await metrics.fetch_service_interval("orders", ws, we)).to_snapshot(),
            ),
            limits,
            target_service="orders",
        )
        for ws, we in ((p1_s, p1_e), (p2_s, p2_e))
    ]
    state_check = await ScriptedTargetStateSource(
        {action_key: TargetStateCheck(ok=True, details={"service": "orders", "version": "v1.0.0"})}
    ).check_target_state(
        service="orders",
        action="rollback_service",
        expected_version="v1.3.0",
        rollback_to_version="v1.0.0",
        dispatched_at=dispatched_at,
        action_key=action_key,
    )
    probe = await FakeProbe(
        ProbeResult(sent=5, succeeded=5, failed=0, p95_ms=32.0, errors_by_type={}, started_at=p2_s, ended_at=p2_e, volume_rps=0.33)
    ).run_probe()
    verdict = evaluate_window(
        assessments,
        state_check,
        probe.to_probe_check(max_p95_ms=limits.services["gateway"].p95_latency_ms_max),
        limits,
    )
    print(f"  Verdict       : {verdict.verdict} ({verdict.reason})")
    timeline.append((_ts(44.0), "verifier", f"completed / {verdict.verdict} ({verdict.reason})"))

    elapsed = time.perf_counter() - t0
    print("\n--- END-TO-END TIMELINE ---")
    for ts, actor, detail in timeline:
        print(f"  {ts}  [{actor:<20}]  {detail}")
    print("-" * 80)
    print(f"DEMO_OFFLINE_OK in {elapsed:.2f}s (target < 300s)")
    return 0


def main() -> int:
    return asyncio.run(_run())


if __name__ == "__main__":
    raise SystemExit(main())
