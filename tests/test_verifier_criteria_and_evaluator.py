"""Tests for pure deterministic verifier/criteria.py and verifier/evaluator.py."""

from __future__ import annotations

import builtins
import math
import random
import sys
from pathlib import Path
from typing import Any

import pytest

from verifier.criteria import (
    DEFAULT_RULES_PATH,
    HealthLimits,
    derive_health_limits,
    load_default_health_limits,
)
from verifier.evaluator import (
    IntervalAssessment,
    ProbeCheck,
    ServiceMetricSnapshot,
    TargetStateCheck,
    WindowMetrics,
    evaluate_interval,
    evaluate_window,
)


def _snap(
    *,
    error_rate: float | None = 0.0,
    p95_latency_ms: float | None = 30.0,
    rps: float | None = 20.0,
    
    request_count: int | None = 300,
) -> ServiceMetricSnapshot:
    return ServiceMetricSnapshot(
        error_rate=error_rate,
        p95_latency_ms=p95_latency_ms,
        rps=rps,
        request_count=request_count,
    )


def _win(
    *,
    gw_err: float | None = 0.0,
    gw_p95: float | None = 35.0,
    tgt_err: float | None = 0.0,
    tgt_p95: float | None = 25.0,
    rps: float | None = 20.0,
    req_count: int | None = 300,
    lag: float | None = 0.0,
    skew: float | None = 0.0,
) -> WindowMetrics:
    return WindowMetrics(
        gateway=_snap(error_rate=gw_err, p95_latency_ms=gw_p95, rps=rps, request_count=req_count),
        target=_snap(error_rate=tgt_err, p95_latency_ms=tgt_p95, rps=rps, request_count=req_count),
        prometheus_lag_seconds=lag,
        clock_skew_seconds=skew,
    )


def test_health_limits_derivation_and_file_access_guard(monkeypatch: pytest.MonkeyPatch):
    """Proves HealthLimits only reads baseline/alerts/rules.yaml, never scenarios/vault/oracle."""
    opened_paths: list[str] = []
    real_path_open = Path.open
    real_builtin_open = builtins.open

    def guarded_path_open(self: Path, *args: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
        resolved = str(self.resolve()).replace("\\", "/")
        opened_paths.append(resolved)
        if any(bad in resolved for bad in ("scenarios", "vault", "oracle")):
            raise AssertionError(f"Forbidden file access by verifier.criteria: {resolved}")
        return real_path_open(self, *args, **kwargs)

    def guarded_builtin_open(file: Any, *args: Any, **kwargs: Any):  # type: ignore[no-untyped-def]
        s = str(file).replace("\\", "/")
        opened_paths.append(s)
        if any(bad in s for bad in ("scenarios", "vault", "oracle")):
            raise AssertionError(f"Forbidden builtin open by verifier.criteria: {s}")
        return real_builtin_open(file, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded_path_open)
    monkeypatch.setattr(builtins, "open", guarded_builtin_open)

    limits = load_default_health_limits()
    assert limits.services["gateway"].error_rate_max == 0.005
    assert limits.services["gateway"].p95_latency_ms_max == 105.0
    assert limits.services["orders"].error_rate_max == 0.005
    assert limits.services["orders"].p95_latency_ms_max == 75.0
    assert limits.services["inventory"].error_rate_max == 0.005
    assert limits.services["inventory"].p95_latency_ms_max == 45.0
    assert limits.verifier_version.startswith("v1:")

    # Determinism check: calling again produces identical verifier_version
    limits2 = load_default_health_limits()
    assert limits.verifier_version == limits2.verifier_version

    # Only baseline/alerts/rules.yaml was opened (once per call)
    expected_rules_path = str(DEFAULT_RULES_PATH.resolve()).replace("\\", "/")
    assert len(opened_paths) == 2
    assert set(opened_paths) == {expected_rules_path}

    # Neither verifier.criteria nor verifier.evaluator imports lab.controller.oracle or vault
    import subprocess

    for mod in list(sys.modules):
        if mod.startswith("verifier."):
            assert "oracle" not in mod and "vault" not in mod
    subprocess.check_call(
        [
            sys.executable,
            "-c",
            "import sys, verifier.criteria, verifier.evaluator; assert 'lab.controller.oracle' not in sys.modules",
        ]
    )


def test_hand_built_series_table():
    """Table-driven verification of all required scenarios and precedence conflicts."""
    limits: HealthLimits = load_default_health_limits()
    pre_bad = _win(gw_err=0.25, gw_p95=450.0, tgt_err=0.30, tgt_p95=400.0, rps=20.0, req_count=600)
    pre_too_few = _win(
        gw_err=0.25, gw_p95=450.0, tgt_err=0.30, tgt_p95=400.0, rps=20.0, req_count=10
    )

    good = evaluate_interval(pre_bad, _win(), limits, target_service="orders")
    bad_unimproved = evaluate_interval(
        pre_bad,
        _win(gw_err=0.20, gw_p95=400.0, tgt_err=0.25, tgt_p95=380.0),
        limits,
        target_service="orders",
    )
    low_load = evaluate_interval(
        pre_bad,
        _win(gw_err=0.0, gw_p95=30.0, tgt_err=0.0, tgt_p95=20.0, rps=9.0, req_count=135),
        limits,
        target_service="orders",
    )
    nan_gap = evaluate_interval(
        pre_bad,
        _win(gw_err=math.nan),
        limits,
        target_service="orders",
    )
    stale_lag = evaluate_interval(
        pre_bad,
        _win(lag=25.0),
        limits,
        target_service="orders",
    )
    pre_few = evaluate_interval(pre_too_few, _win(), limits, target_service="orders")

    ok_state = TargetStateCheck(ok=True)
    bad_state = TargetStateCheck(ok=False, reason="version_mismatch")
    ok_probe = ProbeCheck(ok=True, passed_count=5, total_count=5, p95_latency_ms=30.0)
    bad_probe = ProbeCheck(ok=False, passed_count=0, total_count=5, p95_latency_ms=500.0)

    cases: list[tuple[str, Any, tuple[str, str]]] = [
        (
            "1_clean_recovery",
            evaluate_window([good, good], ok_state, ok_probe, limits),
            ("recovered", "verified_recovery"),
        ),
        (
            "2_slow_recovery",
            evaluate_window([bad_unimproved, good, good], ok_state, ok_probe, limits),
            ("recovered", "verified_recovery"),
        ),
        (
            "3_no_improvement_probe_failed",
            evaluate_window([bad_unimproved, bad_unimproved], ok_state, bad_probe, limits),
            ("not_recovered", "probe_failed"),
        ),
        (
            "4_improvement_then_relapse",
            evaluate_window(
                [
                    good,
                    evaluate_interval(
                        pre_bad,
                        _win(gw_err=0.0, gw_p95=400.0, tgt_err=0.0, tgt_p95=380.0),
                        limits,
                        target_service="orders",
                    ),
                ],
                ok_state,
                ok_probe,
                limits,
            ),
            ("not_recovered", "relapse_detected"),
        ),
        (
            "5_traffic_halves_load_not_comparable",
            evaluate_window([low_load, low_load], ok_state, ok_probe, limits),
            ("inconclusive", "load_not_comparable"),
        ),
        (
            "6_one_good_interval_only",
            evaluate_window([good], ok_state, ok_probe, limits, deadline_reached=False),
            ("inconclusive", "insufficient_samples"),
        ),
        (
            "7_one_good_interval_deadline",
            evaluate_window([good], ok_state, ok_probe, limits, deadline_reached=True),
            ("inconclusive", "deadline_exceeded"),
        ),
        (
            "8_nan_gap_in_middle",
            evaluate_window([good, nan_gap, good], ok_state, ok_probe, limits),
            ("inconclusive", "metrics_missing"),
        ),
        (
            "9_stale_prometheus_lag",
            evaluate_window([good, stale_lag], ok_state, ok_probe, limits),
            ("inconclusive", "metrics_stale"),
        ),
        (
            "10_probe_fails_metrics_fine",
            evaluate_window([good, good], ok_state, bad_probe, limits),
            ("inconclusive", "probe_metrics_disagree"),
        ),
        (
            "11_probe_passes_metrics_unhealthy",
            evaluate_window([bad_unimproved, bad_unimproved], ok_state, ok_probe, limits),
            ("inconclusive", "probe_metrics_disagree"),
        ),
        (
            "12_metrics_healthy_target_state_unexpected",
            evaluate_window([good, good], bad_state, ok_probe, limits),
            ("not_recovered", "target_state_unexpected"),
        ),
        (
            "13_pre_window_too_few_samples",
            evaluate_window([pre_few, pre_few], ok_state, ok_probe, limits),
            ("inconclusive", "insufficient_samples"),
        ),
        (
            "14_missing_required_input_fail_closed",
            evaluate_window([good, good], None, ok_probe, limits),
            ("inconclusive", "verifier_error"),
        ),
        (
            "15_internal_exception_fail_closed",
            evaluate_window("not-a-list", ok_state, ok_probe, limits),  # type: ignore[arg-type]
            ("inconclusive", "verifier_error"),
        ),
        (
            "16_prec_target_state_beats_metrics_missing",
            evaluate_window([nan_gap], bad_state, ok_probe, limits),
            ("not_recovered", "target_state_unexpected"),
        ),
        (
            "17_prec_metrics_missing_beats_stale",
            evaluate_window([stale_lag, nan_gap], ok_state, ok_probe, limits),
            ("inconclusive", "metrics_missing"),
        ),
        (
            "18_prec_stale_beats_load_not_comparable",
            evaluate_window([low_load, stale_lag], ok_state, ok_probe, limits),
            ("inconclusive", "metrics_stale"),
        ),
        (
            "19_prec_load_not_comparable_beats_insufficient_samples",
            evaluate_window([pre_few, low_load], ok_state, ok_probe, limits),
            ("inconclusive", "load_not_comparable"),
        ),
        (
            "20_prec_insufficient_samples_beats_no_improvement",
            evaluate_window([bad_unimproved, pre_few], ok_state, bad_probe, limits),
            ("inconclusive", "insufficient_samples"),
        ),
    ]

    print("\n| Case | Expected | Actual |")
    print("| :--- | :--- | :--- |")
    for name, res, expected in cases:
        actual = (res.verdict, res.reason)
        print(f"| {name} | {expected[0]} / {expected[1]} | {actual[0]} / {actual[1]} |")
        assert actual == expected, f"{name}: expected {expected}, got {actual}"


def test_property_random_series_never_false_recovered():
    """Random series can NEVER yield recovered unless state_ok, probe_ok, and N healthy comparable intervals hold."""
    limits = derive_health_limits(
        {
            "rules": [
                {"service": "gateway", "metric": "error_rate", "threshold": 0.05},
                {"service": "gateway", "metric": "latency_p95", "threshold": 0.25},
                {"service": "inventory", "metric": "latency_p95", "threshold": 0.15},
            ]
        }
    )
    rng = random.Random(20261127)
    pre = _win(gw_err=0.25, gw_p95=450.0, tgt_err=0.25, tgt_p95=400.0, rps=20.0, req_count=600)

    recovered_count = 0
    for _ in range(1000):
        n_intervals = rng.randint(0, 5)
        assessments: list[IntervalAssessment] = []
        for _ in range(n_intervals):
            err_choice = rng.choice([0.0, 0.002, 0.10, None, math.nan])
            p95_choice = rng.choice([25.0, 40.0, 200.0, None, math.inf])
            rps_choice = rng.choice([20.0, 15.0, 5.0, 0.0, None])
            cnt_choice = rng.choice([300, 100, 10, None])
            lag_choice = rng.choice([0.0, 5.0, 20.0])
            wm = WindowMetrics(
                gateway=_snap(
                    error_rate=err_choice,
                    p95_latency_ms=p95_choice,
                    rps=rps_choice,
                    request_count=cnt_choice,
                ),
                target=_snap(
                    error_rate=err_choice,
                    p95_latency_ms=p95_choice,
                    rps=rps_choice,
                    request_count=cnt_choice,
                ),
                prometheus_lag_seconds=lag_choice,
                clock_skew_seconds=0.0,
            )
            assessments.append(evaluate_interval(pre, wm, limits, target_service="orders"))

        state_check = TargetStateCheck(ok=rng.choice([True, False]))
        probe = ProbeCheck(ok=rng.choice([True, False]))
        deadline_reached = rng.choice([True, False])

        res = evaluate_window(
            assessments,
            state_check,
            probe,
            limits,
            deadline_reached=deadline_reached,
        )

        if res.verdict == "recovered":
            recovered_count += 1
            assert state_check.ok is True
            assert probe.ok is True
            assert len(assessments) >= limits.windows.required_consecutive
            # Last N intervals must all be healthy and comparable
            tail = assessments[-limits.windows.required_consecutive :]
            assert all(a.healthy and a.comparable_load and not a.reasons for a in tail)

    assert recovered_count >= 0
