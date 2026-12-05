"""Offline tests for verifier/metrics.py, verifier/target_state.py, and import isolation."""

from __future__ import annotations

import ast
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from verifier.criteria import load_default_health_limits
from verifier.evaluator import (
    ProbeCheck,
    TargetStateCheck,
    WindowMetrics,
    evaluate_interval,
    evaluate_window,
)
from verifier.metrics import (
    PrometheusMetricsSource,
    ScriptedMetricsSource,
    compute_clock_skew_seconds,
    compute_post_interval,
    compute_pre_window,
    render_promql_query,
)
from verifier.target_state import ScriptedTargetStateSource


def test_windows_computed_around_dispatched_at():
    """Pre-action window always ends at execution.dispatched_at, never at 'now'."""
    dispatched_at = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    completed_at = datetime(2026, 11, 27, 10, 0, 2, tzinfo=timezone.utc)

    pre_start, pre_end = compute_pre_window(dispatched_at, pre_seconds=30)
    assert pre_end == dispatched_at
    assert pre_start == dispatched_at - timedelta(seconds=30)

    p1_start, p1_end = compute_post_interval(completed_at, 1, settle_seconds=10, interval_seconds=15)
    p2_start, p2_end = compute_post_interval(completed_at, 2, settle_seconds=10, interval_seconds=15)
    assert p1_start == completed_at + timedelta(seconds=10)
    assert p1_end == p1_start + timedelta(seconds=15)
    assert p2_start == p1_end
    assert p2_end == p2_start + timedelta(seconds=15)


def test_query_templates_reject_unknown_services_and_metrics():
    """PromQL template renderer rejects unknown services and metrics."""
    q = render_promql_query("orders", "error_rate", 30)
    assert 'service="orders"' in q
    assert "[30s]" in q

    q_cnt = render_promql_query("gateway", "request_count", 15)
    assert 'increase(http_requests_total{service="gateway"}[15s])' in q_cnt

    for bad_svc in ("redis", "postgres", "controller", 'orders",job="evil'):
        with pytest.raises(ValueError, match="allowlist"):
            render_promql_query(bad_svc, "error_rate", 15)

    for bad_metric in ("cpu_usage", "fault_flag", "unknown_metric"):
        with pytest.raises(ValueError, match="allowlist"):
            render_promql_query("orders", bad_metric, 15)


@pytest.mark.asyncio
async def test_stale_and_gappy_data_never_zeros():
    """Stale or gappy Prometheus/scripted responses return metrics_stale / metrics_missing, never 0.0."""
    now = datetime(2026, 11, 27, 10, 0, 30, tzinfo=timezone.utc)
    start = now - timedelta(seconds=15)

    # 1. Scripted stale
    src = ScriptedMetricsSource()
    src.register(
        "orders",
        start,
        now,
        {
            "error_rate": 0.0,
            "p50_latency_ms": 10.0,
            "p95_latency_ms": 20.0,
            "p99_latency_ms": 30.0,
            "request_rate": 20.0,
            "request_count": 300,
            "newest_sample_at": now - timedelta(seconds=25),
        },
    )
    stale_res = await src.fetch_service_interval("orders", start, now, lag_allowance_seconds=15.0)
    assert stale_res.status_reason == "metrics_stale"
    assert stale_res.freshness_lag_seconds == 25.0

    # 2. Scripted missing (unregistered window)
    missing_res = await src.fetch_service_interval("gateway", start, now)
    assert missing_res.status_reason == "metrics_missing"
    assert missing_res.has_gap is True
    assert missing_res.error_rate is None

    # 3. Prometheus HTTP NaN response is NOT coerced to 0.0
    def _nan_handler(request: httpx.Request) -> httpx.Response:
        body = {
            "status": "success",
            "data": {
                "resultType": "matrix",
                "result": [
                    {
                        "metric": {"service": "orders"},
                        "values": [[now.timestamp(), "NaN"]],
                    }
                ],
            },
        }
        return httpx.Response(200, content=json.dumps(body))

    async with httpx.AsyncClient(transport=httpx.MockTransport(_nan_handler)) as client:
        prom = PrometheusMetricsSource("http://prometheus:9090", client=client)
        prom_res = await prom.fetch_service_interval("orders", start, now)
        assert prom_res.status_reason == "metrics_missing"
        assert prom_res.has_gap is True
        assert prom_res.error_rate is None


def test_clock_skew_bounds_verdict():
    """Excessive skew between DB clock and verifier app clock produces inconclusive (metrics_stale)."""
    limits = load_default_health_limits()
    db_now = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    app_now = db_now + timedelta(seconds=12)
    skew = compute_clock_skew_seconds(db_now, app_now)
    assert skew == 12.0

    pre = WindowMetrics(
        gateway=ScriptedMetricsSource()._entries.get(("gateway", db_now, db_now))  # type: ignore[arg-type]
        or __import__("verifier.evaluator", fromlist=["ServiceMetricSnapshot"]).ServiceMetricSnapshot(
            error_rate=0.25, p95_latency_ms=450.0, rps=20.0, request_count=600
        ),
        target=__import__("verifier.evaluator", fromlist=["ServiceMetricSnapshot"]).ServiceMetricSnapshot(
            error_rate=0.30, p95_latency_ms=400.0, rps=20.0, request_count=600
        ),
    )
    post = WindowMetrics(
        gateway=__import__("verifier.evaluator", fromlist=["ServiceMetricSnapshot"]).ServiceMetricSnapshot(
            error_rate=0.0, p95_latency_ms=35.0, rps=20.0, request_count=300
        ),
        target=__import__("verifier.evaluator", fromlist=["ServiceMetricSnapshot"]).ServiceMetricSnapshot(
            error_rate=0.0, p95_latency_ms=25.0, rps=20.0, request_count=300
        ),
        prometheus_lag_seconds=0.0,
        clock_skew_seconds=skew,
    )
    assessment = evaluate_interval(pre, post, limits, target_service="orders")
    assert assessment.healthy is False
    assert "metrics_stale" in assessment.reasons

    verdict = evaluate_window(
        [assessment],
        TargetStateCheck(ok=True),
        ProbeCheck(ok=True, passed_count=5, total_count=5),
        limits,
    )
    assert verdict.verdict == "inconclusive"
    assert verdict.reason == "metrics_stale"


def _check_transitive_imports(
    root_dir: Path,
    entry_dir: Path,
    forbidden_prefixes: tuple[str, ...],
) -> None:
    local_roots = ("verifier", "broker", "shared", "apps", "tools", "lab", "evals", "badpkg")

    def _resolve_module(mod: str) -> Path | None:
        parts = mod.split(".")
        cand_file = root_dir.joinpath(*parts).with_suffix(".py")
        if cand_file.is_file():
            return cand_file
        cand_init = root_dir.joinpath(*parts, "__init__.py")
        if cand_init.is_file():
            return cand_init
        return None

    visited: set[Path] = set()
    queue: list[Path] = sorted(entry_dir.glob("*.py"))

    while queue:
        py_file = queue.pop(0).resolve()
        if py_file in visited or not py_file.is_file():
            continue
        visited.add(py_file)
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            mods: list[str] = []
            if isinstance(node, ast.Import):
                mods = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods = [node.module]
            for mod in mods:
                if mod.startswith(forbidden_prefixes):
                    raise AssertionError(f"{py_file} transitively imports forbidden module {mod}")
                if mod.startswith(local_roots):
                    resolved = _resolve_module(mod)
                    if resolved is not None and resolved not in visited:
                        queue.append(resolved)


def test_verifier_import_isolation():
    """Transitive AST scan proves verifier/ and broker/ never import forbidden modules."""
    repo_root = Path(__file__).resolve().parent.parent
    _check_transitive_imports(
        repo_root,
        repo_root / "verifier",
        ("agent", "broker", "google.genai", "openai", "anthropic", "lab.controller", "lab.common.admin"),
    )
    _check_transitive_imports(
        repo_root,
        repo_root / "broker",
        ("agent", "verifier", "google.genai", "openai", "anthropic", "lab.controller"),
    )


def test_transitive_import_guard_catches_deliberate_bad_import(tmp_path: Path):
    """Negative test proving transitive import-graph check fails on a hidden transitive import."""
    (tmp_path / "broker").mkdir()
    (tmp_path / "badpkg").mkdir()
    (tmp_path / "broker" / "main.py").write_text("import badpkg.helper\n", encoding="utf-8")
    (tmp_path / "badpkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "badpkg" / "helper.py").write_text("import agent.graph\n", encoding="utf-8")

    with pytest.raises(AssertionError, match="agent.graph"):
        _check_transitive_imports(tmp_path, tmp_path / "broker", ("agent",))


@pytest.mark.asyncio
async def test_s1_scripted_pre_and_post_summary():
    """Acceptance: prints pre and post windows and metric summaries for S1 using scripted data."""
    limits = load_default_health_limits()
    dispatched_at = datetime(2026, 11, 27, 10, 0, 0, tzinfo=timezone.utc)
    completed_at = datetime(2026, 11, 27, 10, 0, 1, tzinfo=timezone.utc)

    pre_start, pre_end = compute_pre_window(dispatched_at, limits.windows.pre_seconds)
    p1_start, p1_end = compute_post_interval(
        completed_at,
        1,
        settle_seconds=limits.windows.settle_seconds,
        interval_seconds=limits.windows.interval_seconds,
    )
    p2_start, p2_end = compute_post_interval(
        completed_at,
        2,
        settle_seconds=limits.windows.settle_seconds,
        interval_seconds=limits.windows.interval_seconds,
    )

    metrics_src = ScriptedMetricsSource()
    # S1 Pre-action (orders v1.3.0 pool leak)
    metrics_src.register(
        "gateway",
        pre_start,
        pre_end,
        {
            "error_rate": 0.28,
            "p50_latency_ms": 110.0,
            "p95_latency_ms": 520.0,
            "p99_latency_ms": 980.0,
            "request_rate": 20.0,
            "request_count": 600,
        },
    )
    metrics_src.register(
        "orders",
        pre_start,
        pre_end,
        {
            "error_rate": 0.31,
            "p50_latency_ms": 95.0,
            "p95_latency_ms": 500.0,
            "p99_latency_ms": 950.0,
            "request_rate": 20.0,
            "request_count": 600,
        },
    )
    # S1 Post-action intervals 1 & 2 (orders rolled back to v1.0.0)
    for w_start, w_end in ((p1_start, p1_end), (p2_start, p2_end)):
        metrics_src.register(
            "gateway",
            w_start,
            w_end,
            {
                "error_rate": 0.0,
                "p50_latency_ms": 18.0,
                "p95_latency_ms": 36.0,
                "p99_latency_ms": 49.0,
                "request_rate": 19.8,
                "request_count": 297,
            },
        )
        metrics_src.register(
            "orders",
            w_start,
            w_end,
            {
                "error_rate": 0.0,
                "p50_latency_ms": 12.0,
                "p95_latency_ms": 26.0,
                "p99_latency_ms": 38.0,
                "request_rate": 19.8,
                "request_count": 297,
            },
        )

    pre_gw = await metrics_src.fetch_service_interval("gateway", pre_start, pre_end, step_seconds=15)
    pre_ord = await metrics_src.fetch_service_interval("orders", pre_start, pre_end, step_seconds=15)
    pre_win = WindowMetrics(gateway=pre_gw.to_snapshot(), target=pre_ord.to_snapshot())

    assessments = []
    post_summaries = []
    for seq, (w_start, w_end) in enumerate(((p1_start, p1_end), (p2_start, p2_end)), start=1):
        gw = await metrics_src.fetch_service_interval("gateway", w_start, w_end, step_seconds=15)
        ord_m = await metrics_src.fetch_service_interval("orders", w_start, w_end, step_seconds=15)
        wm = WindowMetrics(gateway=gw.to_snapshot(), target=ord_m.to_snapshot())
        assessments.append(evaluate_interval(pre_win, wm, limits, target_service="orders"))
        post_summaries.append((seq, w_start, w_end, gw, ord_m))

    state_src = ScriptedTargetStateSource(
        {
            "ak_s1_orders": TargetStateCheck(
                ok=True, details={"service": "orders", "version": "v1.0.0"}
            )
        }
    )
    state_check = await state_src.check_target_state(
        service="orders",
        action="rollback_service",
        expected_version="v1.3.0",
        rollback_to_version="v1.0.0",
        dispatched_at=dispatched_at,
        action_key="ak_s1_orders",
    )
    verdict = evaluate_window(
        assessments,
        state_check,
        ProbeCheck(ok=True, passed_count=5, total_count=5, p95_latency_ms=34.0),
        limits,
    )
    assert verdict.verdict == "recovered"
    assert verdict.reason == "verified_recovery"

    print(
        f"\n[S1 Pre-Window] {pre_start.isoformat()} -> {pre_end.isoformat()} | "
        f"gateway(err={pre_gw.error_rate:.2%}, p95={pre_gw.p95_latency_ms}ms, rps={pre_gw.request_rate}, n={pre_gw.request_count}) | "
        f"orders(err={pre_ord.error_rate:.2%}, p95={pre_ord.p95_latency_ms}ms, rps={pre_ord.request_rate}, n={pre_ord.request_count})"
    )
    for seq, w_start, w_end, gw, ord_m in post_summaries:
        print(
            f"[S1 Post-{seq}] {w_start.isoformat()} -> {w_end.isoformat()} | "
            f"gateway(err={gw.error_rate:.2%}, p95={gw.p95_latency_ms}ms, rps={gw.request_rate}, n={gw.request_count}) | "
            f"orders(err={ord_m.error_rate:.2%}, p95={ord_m.p95_latency_ms}ms, rps={ord_m.request_rate}, n={ord_m.request_count})"
        )
    print(f"[S1 Verdict] {verdict.verdict} ({verdict.reason})")
