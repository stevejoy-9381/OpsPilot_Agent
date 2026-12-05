"""Tests for verifier/probe.py (stub HTTP targets, leakage scan, agreement, import guard)."""

from __future__ import annotations

import ast
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from prometheus_client import generate_latest

from lab.common.logging import add_lab_telemetry_fields
from lab.common.metrics import LabMetrics
from verifier.criteria import load_default_health_limits
from verifier.evaluator import (
    ProbeCheck,
    ServiceMetricSnapshot,
    TargetStateCheck,
    WindowMetrics,
    evaluate_interval,
    evaluate_window,
)
from verifier.probe import (
    PROBE_HEADER_NAME,
    PROBE_HEADER_VALUE,
    PROBE_PRODUCT_ID,
    FakeProbe,
    HttpGatewayProbe,
    ProbeResult,
)


@pytest.mark.asyncio
async def test_probe_stub_healthy_failing_timeout_slow():
    """Tests HttpGatewayProbe against stub HTTP targets for healthy, 5xx, timeout, slow, redirect."""
    # 1. Healthy target (20 checkouts)
    healthy_calls = 0

    def _healthy_handler(request: httpx.Request) -> httpx.Response:
        nonlocal healthy_calls
        healthy_calls += 1
        assert request.url.path == "/checkout"
        assert request.headers.get(PROBE_HEADER_NAME) == PROBE_HEADER_VALUE
        body = json.loads(request.content.decode("utf-8"))
        assert body["product_id"] == PROBE_PRODUCT_ID
        return httpx.Response(200, json={"checkout_id": "chk_1", "status": "SUCCESS", "order": {}})

    healthy_probe = HttpGatewayProbe(
        count=20,
        interval_seconds=0.0,
        timeout_seconds=1.0,
        transport=httpx.MockTransport(_healthy_handler),
    )
    healthy_res = await healthy_probe.run_probe()
    assert healthy_calls == 20
    assert healthy_res.sent == 20
    assert healthy_res.succeeded == 20
    assert healthy_res.failed == 0
    assert healthy_res.errors_by_type == {}
    assert healthy_res.p95_ms is not None and healthy_res.p95_ms < 105.0
    assert healthy_res.to_probe_check(max_p95_ms=105.0).ok is True

    # 2. Failing 5xx target (no retries: exactly 20 calls)
    fail_calls = 0

    def _fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal fail_calls
        fail_calls += 1
        return httpx.Response(503, json={"detail": "db pool exhausted"})

    failing_probe = HttpGatewayProbe(
        count=20,
        interval_seconds=0.0,
        timeout_seconds=1.0,
        transport=httpx.MockTransport(_fail_handler),
    )
    failing_res = await failing_probe.run_probe()
    assert fail_calls == 20
    assert failing_res.sent == 20
    assert failing_res.succeeded == 0
    assert failing_res.failed == 20
    assert failing_res.errors_by_type == {"http_5xx": 20}
    assert failing_res.to_probe_check().ok is False

    # 3. Timeout target (no retries)
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    timeout_probe = HttpGatewayProbe(
        count=5,
        interval_seconds=0.0,
        timeout_seconds=0.2,
        transport=httpx.MockTransport(_timeout_handler),
    )
    timeout_res = await timeout_probe.run_probe()
    assert timeout_res.sent == 5
    assert timeout_res.failed == 5
    assert timeout_res.errors_by_type == {"timeout": 5}

    # 4. Slow target (> 105ms p95 threshold)
    async def _slow_handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(0.12)
        return httpx.Response(200, json={"checkout_id": "chk_slow", "status": "SUCCESS", "order": {}})

    slow_probe = HttpGatewayProbe(
        count=5,
        interval_seconds=0.0,
        timeout_seconds=1.0,
        transport=httpx.MockTransport(_slow_handler),
    )
    slow_res = await slow_probe.run_probe()
    assert slow_res.sent == 5
    assert slow_res.succeeded == 5
    assert slow_res.failed == 0
    assert slow_res.p95_ms is not None and slow_res.p95_ms >= 105.0
    assert slow_res.to_probe_check(max_p95_ms=105.0).ok is False

    # 5. Redirect blocked (follow_redirects=False)
    def _redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "/elsewhere"})

    redir_probe = HttpGatewayProbe(
        count=2,
        interval_seconds=0.0,
        transport=httpx.MockTransport(_redirect_handler),
    )
    redir_res = await redir_probe.run_probe()
    assert redir_res.errors_by_type == {"redirect_blocked": 2}

    print("\n[ProbeResult Healthy]", healthy_res.model_dump_json())
    print("[ProbeResult Failing]", failing_res.model_dump_json())
    print("[ProbeResult Slow]", slow_res.model_dump_json())


@pytest.mark.asyncio
async def test_fake_probe_and_header_leakage_scan():
    """FakeProbe returns scripted outcomes; probe header never leaks into logs or metric labels."""
    now = datetime.now(timezone.utc)
    scripted = ProbeResult(
        sent=5,
        succeeded=5,
        failed=0,
        p95_ms=22.0,
        errors_by_type={},
        started_at=now,
        ended_at=now,
        volume_rps=0.33,
    )
    fake = FakeProbe(scripted)
    assert (await fake.run_probe()) == scripted

    # Verify Prometheus labels & lab log processor never include X-OpsPilot-Probe
    metrics = LabMetrics()
    metrics.http_requests_total.labels(service="gateway", route="/checkout", status="200").inc()
    prom_text = generate_latest(metrics.registry).decode("utf-8")
    assert "x-opspilot-probe" not in prom_text.lower()
    assert "opspilot_probe" not in prom_text.lower()

    proc = add_lab_telemetry_fields("gateway", "v1.0.0")
    log_record = proc(None, "info", {"event": "checkout_ok", "msg": "ok"})
    serialized = json.dumps(log_record).lower()
    assert "x-opspilot-probe" not in serialized


def test_probe_metrics_agreement_table():
    """Evaluator checks probe error rate vs metrics error rate within tolerance."""
    limits = load_default_health_limits()
    pre = WindowMetrics(
        gateway=ServiceMetricSnapshot(error_rate=0.25, p95_latency_ms=450.0, rps=20.0, request_count=600),
        target=ServiceMetricSnapshot(error_rate=0.30, p95_latency_ms=400.0, rps=20.0, request_count=600),
    )
    healthy_post = WindowMetrics(
        gateway=ServiceMetricSnapshot(error_rate=0.0, p95_latency_ms=35.0, rps=20.0, request_count=300),
        target=ServiceMetricSnapshot(error_rate=0.0, p95_latency_ms=25.0, rps=20.0, request_count=300),
    )
    a1 = evaluate_interval(pre, healthy_post, limits, target_service="orders")
    a2 = evaluate_interval(pre, healthy_post, limits, target_service="orders")

    # Agree: probe 0% vs metrics 0% -> recovered
    res_agree = evaluate_window(
        [a1, a2],
        TargetStateCheck(ok=True),
        ProbeCheck(ok=True, passed_count=20, total_count=20, error_rate=0.0, p95_latency_ms=35.0),
        limits,
    )
    assert (res_agree.verdict, res_agree.reason) == ("recovered", "verified_recovery")

    # Disagree: probe 10% error rate vs metrics 0% error rate (> 5% tolerance) -> probe_metrics_disagree
    res_disagree = evaluate_window(
        [a1, a2],
        TargetStateCheck(ok=True),
        ProbeCheck(ok=False, passed_count=18, total_count=20, error_rate=0.10, p95_latency_ms=35.0),
        limits,
    )
    assert (res_disagree.verdict, res_disagree.reason) == ("inconclusive", "probe_metrics_disagree")


def test_probe_no_admin_client_imports():
    """AST check: verifier/probe.py never imports admin clients, broker, or controller."""
    probe_path = Path(__file__).resolve().parent.parent / "verifier" / "probe.py"
    tree = ast.parse(probe_path.read_text(encoding="utf-8"), filename=str(probe_path))
    forbidden = ("lab.common.admin", "broker", "lab.controller", "agent")
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden)
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(forbidden)
