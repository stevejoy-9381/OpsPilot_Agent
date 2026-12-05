"""Offline deterministic Feature 10 demo: S1 scripted verification & verdict."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from verifier.criteria import load_default_health_limits
from verifier.evaluator import TargetStateCheck, WindowMetrics, evaluate_interval, evaluate_window
from verifier.metrics import ScriptedMetricsSource, compute_post_interval, compute_pre_window
from verifier.probe import FakeProbe, ProbeResult
from verifier.target_state import ScriptedTargetStateSource


async def main() -> None:
    limits = load_default_health_limits()
    dispatched_at = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    completed_at = datetime(2026, 11, 27, 10, 0, 1, tzinfo=timezone.utc)

    pre_s, pre_e = compute_pre_window(dispatched_at, limits.windows.pre_seconds)
    p1_s, p1_e = compute_post_interval(completed_at, 1, settle_seconds=limits.windows.settle_seconds, interval_seconds=limits.windows.interval_seconds)
    p2_s, p2_e = compute_post_interval(completed_at, 2, settle_seconds=limits.windows.settle_seconds, interval_seconds=limits.windows.interval_seconds)

    metrics = ScriptedMetricsSource()
    metrics.register("gateway", pre_s, pre_e, {"error_rate": 0.28, "p50_latency_ms": 95.0, "p95_latency_ms": 520.0, "p99_latency_ms": 980.0, "request_rate": 20.0, "request_count": 600})
    metrics.register("orders", pre_s, pre_e, {"error_rate": 0.31, "p50_latency_ms": 88.0, "p95_latency_ms": 500.0, "p99_latency_ms": 950.0, "request_rate": 20.0, "request_count": 600})

    for ws, we in ((p1_s, p1_e), (p2_s, p2_e)):
        metrics.register("gateway", ws, we, {"error_rate": 0.0, "p50_latency_ms": 18.0, "p95_latency_ms": 36.0, "p99_latency_ms": 48.0, "request_rate": 20.0, "request_count": 300})
        metrics.register("orders", ws, we, {"error_rate": 0.0, "p50_latency_ms": 12.0, "p95_latency_ms": 26.0, "p99_latency_ms": 38.0, "request_rate": 20.0, "request_count": 300})

    pre_gw = await metrics.fetch_service_interval("gateway", pre_s, pre_e)
    pre_ord = await metrics.fetch_service_interval("orders", pre_s, pre_e)
    pre_win = WindowMetrics(gateway=pre_gw.to_snapshot(), target=pre_ord.to_snapshot())

    assessments = []
    for ws, we in ((p1_s, p1_e), (p2_s, p2_e)):
        gw = await metrics.fetch_service_interval("gateway", ws, we)
        ord_m = await metrics.fetch_service_interval("orders", ws, we)
        assessments.append(evaluate_interval(pre_win, WindowMetrics(gateway=gw.to_snapshot(), target=ord_m.to_snapshot()), limits, target_service="orders"))

    state_src = ScriptedTargetStateSource({"ak_demo": TargetStateCheck(ok=True, details={"service": "orders", "version": "v1.0.0"})})
    state = await state_src.check_target_state(service="orders", action="rollback_service", expected_version="v1.3.0", rollback_to_version="v1.0.0", dispatched_at=dispatched_at, action_key="ak_demo")
    probe = await FakeProbe(ProbeResult(sent=5, succeeded=5, failed=0, p95_ms=32.0, errors_by_type={}, started_at=p2_s, ended_at=p2_e, volume_rps=0.33)).run_probe()
    verdict = evaluate_window(assessments, state, probe.to_probe_check(max_p95_ms=limits.services["gateway"].p95_latency_ms_max), limits)

    print(f"OpsPilot Feature 10 Demo (verifier_version={limits.verifier_version})")
    print(f"  Pre-Window: {pre_s.isoformat()} -> {pre_e.isoformat()} (orders err={pre_ord.error_rate:.2%}, p95={pre_ord.p95_latency_ms}ms)")
    print(f"  Post Intervals: {len(assessments)} healthy comparable intervals")
    print(f"  Verdict: {verdict.verdict} ({verdict.reason})")


if __name__ == "__main__":
    asyncio.run(main())
