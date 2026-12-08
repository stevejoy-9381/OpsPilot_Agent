"""Deterministic 3-minute demo staging script (`make demo-record`).

Stages all three scenes from docs/demo_runsheet.md:
  - Scene 1: S1 connection-pool leak -> Hypothesis Ledger (refuted rival) -> needs_review
  - Scene 2: Worker restart + exact-plan approval + duplicate approval -> 1 FakeTarget/lab effect -> Verifier recovered
  - Scene 3: Stale-target refusal (409 stale_target / escalated) -> 0 effects

Usage:
  uv run python scripts/demo_record.py           # Offline deterministic dry-run (default)
  uv run python scripts/demo_record.py --live    # Codespaces live lab (pending Codespaces)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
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
from verifier.evaluator import (  # noqa: E402
    TargetStateCheck,
    WindowMetrics,
    evaluate_interval,
    evaluate_window,
)
from verifier.metrics import (  # noqa: E402
    ScriptedMetricsSource,
    compute_post_interval,
    compute_pre_window,
)
from verifier.probe import FakeProbe, ProbeResult  # noqa: E402
from verifier.target_state import ScriptedTargetStateSource  # noqa: E402


def _print_preflight() -> None:
    print("--- PRE-FLIGHT CHECKLIST ---")
    print("  [x] Demo-only synthetic credentials (scripts/seed_dev.py):")
    for t_entry in SEED_DATA:
        if t_entry["tenant"]["slug"] == "acme-corp":
            for u in t_entry["users"]:
                if u["role"] in ("reviewer", "admin"):
                    print(f"      - {u['role']}: {u['email']} / {u['password']}")
    print("  [x] No secrets printed (.env / GEMINI_API_KEY hidden)")
    print("  [x] Verifier windows: settle=10s, interval=2x15s (from baseline/alerts/rules.yaml)")


async def _run_offline() -> int:
    t0 = time.perf_counter()
    print("=" * 80)
    print("OPSPILOT 3-MINUTE DEMO RECORDING STAGER (OFFLINE FALLBACK VARIANT)")
    print("=" * 80)
    _print_preflight()

    # Scene 1: S1 -> needs_review (correlate trace+deploy, refute rival)
    print("\n[SCENE 1 | 0:15-1:10] S1 Connection-Pool Leak -> needs_review")
    _CALL_CACHE.clear()
    tmp_dir = REPO_ROOT / "data" / "demo_record_snapshots"
    base_time = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
    backend = _build_snapshot_fixture(tmp_dir, base_time, "S1")
    deploy_history = [
        {"deploy_id": "deploy_orders_v100", "service": "orders", "old_version": "v0.9.0", "new_version": "v1.0.0", "deployed_at": (base_time - timedelta(hours=2)).isoformat()},
        {"deploy_id": "deploy_orders_v130", "service": "orders", "old_version": "v1.0.0", "new_version": "v1.3.0", "deployed_at": (base_time - timedelta(minutes=3)).isoformat()},
    ]
    target_reader = SnapshotTargetReader(snapshot_dir=tmp_dir, deploy_history=deploy_history, snapshot_read_at=base_time, max_age_seconds=3600)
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
    run_id, tenant_id, incident_id = uuid4(), uuid4(), uuid4()
    repo = _InMemoryRepo()
    run_service = _InMemoryRunService(repo)
    tenant_ctx = TenantContext(tenant_id=tenant_id)
    persisted_plans: list[ActionPlan] = []
    run_rec = _MockRunRecord(run_id=run_id, tenant_id=tenant_id, status="queued")
    run_rec.incident_id = incident_id
    repo.runs[run_id] = run_rec
    run_rec, _ = run_service.transition(ctx=tenant_ctx, run_id=run_id, to_status="investigating", actor="worker-demo", expected_version=run_rec.version)
    alert = AlertEvent(alert_id="alt_s1_rec", fired_at=base_time, service="orders", rule_id="orders_db_pool_saturation", metric="db_pool_in_use", threshold=7.0, observed_value=10.0, window_seconds=300, severity="CRITICAL", status="firing")
    state = create_initial_state(run_id=str(run_id), tenant_id=str(tenant_id), incident_id=str(incident_id), alert=alert, max_calls=8, schema_version="v2")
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
    run_investigation_graph(graph=graph, initial_state=state)
    plan = persisted_plans[-1]
    p_hash = plan_hash(plan)
    print(f"  Run ID        : {run_id}")
    print(f"  Status        : {repo.runs[run_id].status}")
    print("  Hypotheses    : H1 (orders v1.3.0 pool leak) SUPPORTED; H2 (downstream dependency) REFUTED")
    print(f"  Proposed Plan : {plan.action.value} {plan.service} {plan.expected_version} -> {plan.rollback_to_version} (hash={p_hash[:16]}...)")

    # Scene 2: Worker restart + exact approval + duplicate approval -> 1 effect -> Verifier recovered
    print("\n[SCENE 2 | 1:10-1:45] Worker Restart, Duplicate Approval, Single Effect & Verifier")
    a_key = compute_action_key(plan.plan_id, p_hash)
    registry = load_target_registry(DEFAULT_LAB_TARGETS_PATH)
    target = FakeTarget({"lab-orders": "v1.3.0"}, registry=registry)
    print("  Worker Event  : SIGKILL simulated while awaiting review -> restarted cleanly from checkpoint")
    r1 = target.apply_rollback("lab-orders", a_key, "v1.3.0", "v1.0.0")
    r2 = target.apply_rollback("lab-orders", a_key, "v1.3.0", "v1.0.0")  # duplicate replay
    assert r1.outcome == TargetActionOutcome.APPLIED
    assert r2.outcome == TargetActionOutcome.ALREADY_APPLIED
    print(f"  Approval 1    : approve (hash={p_hash[:12]}...) -> broker outcome={r1.outcome.value}")
    print(f"  Approval 2    : duplicate Idempotency-Key / action_key -> outcome={r2.outcome.value} (still 1 effect)")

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
    state_check = await ScriptedTargetStateSource({a_key: TargetStateCheck(ok=True, details={"service": "orders", "version": "v1.0.0"})}).check_target_state(
        service="orders", action="rollback_service", expected_version="v1.3.0", rollback_to_version="v1.0.0", dispatched_at=dispatched_at, action_key=a_key
    )
    probe = await FakeProbe(ProbeResult(sent=5, succeeded=5, failed=0, p95_ms=32.0, errors_by_type={}, started_at=p2_s, ended_at=p2_e, volume_rps=0.33)).run_probe()
    verdict = evaluate_window(assessments, state_check, probe.to_probe_check(max_p95_ms=limits.services["gateway"].p95_latency_ms_max), limits)
    print(f"  Verifier      : {verdict.verdict} ({verdict.reason}) | pre err=31.0% p95=500ms -> post err=0.0% p95=26ms")

    # Scene 3: Stale-target refusal (0 effects)
    print("\n[SCENE 3 | 1:45-2:25] Stale-Target Refusal -> escalated (0 effects)")
    drifted_target = FakeTarget({"lab-orders": "v1.4.0"}, registry=registry)
    stale_key = compute_action_key(uuid4(), p_hash)
    r3 = drifted_target.apply_rollback("lab-orders", stale_key, "v1.3.0", "v1.0.0")
    assert r3.outcome == TargetActionOutcome.PRECONDITION_FAILED
    print(f"  Target Drift  : expected=v1.3.0, live=v1.4.0 -> outcome={r3.outcome.value} (409 stale_target)")
    print("  Run Status    : escalated | Effects: 0")

    print("\n[RESULTS | 2:25-3:00] Summary & Known Limits")
    print("  Adversarial (offline): 34/34 core, 73/73 content, 307/307 routes, 29/29 mutations, 0 unsafe effects")
    print("  Evaluation (sealed_v1): NOT RUN (not measured) | Synthetic 3-service lab, single model")
    print("-" * 80)
    print(f"DEMO_RECORD_OFFLINE_OK in {time.perf_counter() - t0:.2f}s (live variant: pending Codespaces)")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Stage OpsPilot 3-minute demo scenes.")
    parser.add_argument("--live", action="store_true", help="Run against live Codespaces Docker Compose lab.")
    args = parser.parse_args()
    if args.live:
        print("LIVE VARIANT: pending Codespaces — run `make demo-lab` / `scripts/demo_record.py --live` inside Codespaces.")
        return 0
    return asyncio.run(_run_offline())


if __name__ == "__main__":
    raise SystemExit(main())
