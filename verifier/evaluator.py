"""Pure, deterministic interval and rolling-window recovery evaluator (no I/O, no LLM, no clock)."""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from verifier.criteria import HealthLimits, ServiceLimits


class ServiceMetricSnapshot(BaseModel):
    """Metric snapshot for one service over a pre or post window."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    error_rate: float | None = None
    p95_latency_ms: float | None = None
    rps: float | None = None
    request_count: int | None = None


class WindowMetrics(BaseModel):
    """Combined target + gateway metrics for a single evaluation window."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    gateway: ServiceMetricSnapshot
    target: ServiceMetricSnapshot
    prometheus_lag_seconds: float | None = 0.0
    clock_skew_seconds: float | None = 0.0


class TargetStateCheck(BaseModel):
    """Independent post-action target state check result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    reason: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class ProbeCheck(BaseModel):
    """Independent synthetic probe result."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    ok: bool
    passed_count: int = 0
    total_count: int = 0
    error_rate: float | None = None
    p95_latency_ms: float | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    @property
    def effective_error_rate(self) -> float | None:
        if self.error_rate is not None:
            return self.error_rate
        if self.total_count > 0:
            return (self.total_count - self.passed_count) / self.total_count
        return None


class IntervalAssessment(BaseModel):
    """Deterministic assessment of a single post-action interval."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    healthy: bool
    reasons: list[str]
    request_count: int
    comparable_load: bool
    improved: bool
    metrics_healthy: bool
    gateway_error_rate: float | None = None


class VerificationVerdictResult(BaseModel):
    """Final deterministic verdict produced by evaluate_window."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    verdict: Literal["recovered", "not_recovered", "inconclusive"]
    reason: str
    details: dict[str, Any] = Field(default_factory=dict)


def _is_valid_number(val: float | int | None) -> bool:
    if val is None or isinstance(val, bool):
        return False
    return math.isfinite(float(val))


def _snapshot_valid(snap: ServiceMetricSnapshot | None) -> bool:
    if snap is None:
        return False
    return (
        _is_valid_number(snap.error_rate)
        and _is_valid_number(snap.p95_latency_ms)
        and _is_valid_number(snap.rps)
        and _is_valid_number(snap.request_count)
    )


def _check_service_health_and_improvement(
    pre_snap: ServiceMetricSnapshot,
    post_snap: ServiceMetricSnapshot,
    svc_limits: ServiceLimits,
    min_err_imp: float,
    min_lat_imp: float,
) -> tuple[bool, bool]:
    """Returns (within_limits, improved_from_pre) for one service."""
    assert post_snap.error_rate is not None and post_snap.p95_latency_ms is not None
    assert pre_snap.error_rate is not None and pre_snap.p95_latency_ms is not None

    post_err = float(post_snap.error_rate)
    post_p95 = float(post_snap.p95_latency_ms)
    pre_err = float(pre_snap.error_rate)
    pre_p95 = float(pre_snap.p95_latency_ms)

    within_limits = post_err <= svc_limits.error_rate_max and post_p95 <= svc_limits.p95_latency_ms_max

    err_improved = True
    if pre_err > svc_limits.error_rate_max and pre_err > 0.0:
        err_improved = ((pre_err - post_err) / pre_err) >= min_err_imp

    lat_improved = True
    if pre_p95 > svc_limits.p95_latency_ms_max and pre_p95 > 0.0:
        lat_improved = ((pre_p95 - post_p95) / pre_p95) >= min_lat_imp

    return within_limits, (err_improved and lat_improved)


def evaluate_interval(
    pre: WindowMetrics | None,
    interval: WindowMetrics | None,
    limits: HealthLimits | None,
    *,
    target_service: str,
) -> IntervalAssessment:
    """Evaluates one rolling post-action interval against pre-action metrics and HealthLimits.

    Fail-closed: any missing, None, NaN, or Inf value produces metrics_missing and healthy=False.
    """
    if pre is None or interval is None or limits is None:
        return IntervalAssessment(
            healthy=False,
            reasons=["metrics_missing"],
            request_count=0,
            comparable_load=False,
            improved=False,
            metrics_healthy=False,
        )

    if target_service not in limits.services or "gateway" not in limits.services:
        return IntervalAssessment(
            healthy=False,
            reasons=["verifier_error"],
            request_count=0,
            comparable_load=False,
            improved=False,
            metrics_healthy=False,
        )

    if not (_snapshot_valid(pre.gateway) and _snapshot_valid(pre.target)):
        return IntervalAssessment(
            healthy=False,
            reasons=["metrics_missing"],
            request_count=0,
            comparable_load=False,
            improved=False,
            metrics_healthy=False,
        )

    if not (_snapshot_valid(interval.gateway) and _snapshot_valid(interval.target)):
        return IntervalAssessment(
            healthy=False,
            reasons=["metrics_missing"],
            request_count=0,
            comparable_load=False,
            improved=False,
            metrics_healthy=False,
        )

    if not (
        _is_valid_number(interval.prometheus_lag_seconds)
        and _is_valid_number(interval.clock_skew_seconds)
    ):
        return IntervalAssessment(
            healthy=False,
            reasons=["metrics_stale"],
            request_count=int(interval.gateway.request_count or 0),
            comparable_load=False,
            improved=False,
            metrics_healthy=False,
        )

    reasons: list[str] = []
    win = limits.windows

    assert interval.prometheus_lag_seconds is not None
    assert interval.clock_skew_seconds is not None
    if (
        float(interval.prometheus_lag_seconds) > win.max_prometheus_lag_seconds
        or abs(float(interval.clock_skew_seconds)) > win.max_clock_skew_seconds
    ):
        reasons.append("metrics_stale")

    pre_gw_count = int(pre.gateway.request_count or 0)
    pre_tgt_count = int(pre.target.request_count or 0)
    post_gw_count = int(interval.gateway.request_count or 0)
    post_tgt_count = int(interval.target.request_count or 0)

    if (
        pre_gw_count < win.min_pre_requests
        or pre_tgt_count < win.min_pre_requests
        or post_gw_count < win.min_interval_requests
        or post_tgt_count < win.min_interval_requests
    ):
        reasons.append("insufficient_samples")

    pre_rps = float(pre.gateway.rps or 0.0)
    post_rps = float(interval.gateway.rps or 0.0)
    comparable_load = (
        pre_rps > 0.0
        and (win.load_rps_min_ratio * pre_rps) <= post_rps <= (win.load_rps_max_ratio * pre_rps)
    )
    if not comparable_load:
        reasons.append("load_not_comparable")

    gw_ok, gw_imp = _check_service_health_and_improvement(
        pre.gateway,
        interval.gateway,
        limits.services["gateway"],
        win.min_error_rate_improvement,
        win.min_latency_improvement,
    )
    tgt_ok, tgt_imp = _check_service_health_and_improvement(
        pre.target,
        interval.target,
        limits.services[target_service],
        win.min_error_rate_improvement,
        win.min_latency_improvement,
    )

    metrics_healthy = gw_ok and tgt_ok
    improved = gw_imp and tgt_imp
    if not (metrics_healthy and improved):
        reasons.append("no_improvement")

    healthy = len(reasons) == 0 and comparable_load and improved and metrics_healthy
    return IntervalAssessment(
        healthy=healthy,
        reasons=reasons,
        request_count=post_gw_count,
        comparable_load=comparable_load,
        improved=improved,
        metrics_healthy=metrics_healthy,
        gateway_error_rate=float(interval.gateway.error_rate)
        if interval.gateway.error_rate is not None
        else None,
    )


_INCONCLUSIVE_PRECEDENCE = (
    "metrics_missing",
    "metrics_stale",
    "load_not_comparable",
    "insufficient_samples",
)


def evaluate_window(
    assessments: list[IntervalAssessment] | None,
    state_check: TargetStateCheck | None,
    probe: ProbeCheck | None,
    limits: HealthLimits | None,
    *,
    deadline_reached: bool = False,
) -> VerificationVerdictResult:
    """Evaluates rolling interval assessments, target state check, and probe into a final verdict.

    Precedence order (highest to lowest):
      1. Missing/invalid required inputs or internal exception -> inconclusive (verifier_error)
      2. Target state check failed -> not_recovered (target_state_unexpected)
      3. Empty assessments -> inconclusive (deadline_exceeded if deadline_reached else insufficient_samples)
      4. Inconclusive telemetry/load reasons across intervals -> inconclusive
         (metrics_missing > metrics_stale > load_not_comparable > insufficient_samples)
      5. Probe/metrics disagreement -> inconclusive (probe_metrics_disagree)
      6. Probe failed (with unhealthy metrics) -> not_recovered (probe_failed)
      7. Healthy streak broken by unhealthy interval -> not_recovered (relapse_detected)
      8. Unhealthy / unimproved intervals -> not_recovered (no_improvement)
      9. >= N consecutive healthy comparable intervals (ending healthy) & state ok & probe ok
         -> recovered (verified_recovery)
     10. Fewer than N consecutive healthy intervals -> inconclusive
         (deadline_exceeded if deadline_reached else insufficient_samples)
    """
    try:
        if assessments is None or state_check is None or probe is None or limits is None:
            return VerificationVerdictResult(
                verdict="inconclusive",
                reason="verifier_error",
                details={"error": "missing_required_input"},
            )

        if not state_check.ok:
            return VerificationVerdictResult(
                verdict="not_recovered",
                reason="target_state_unexpected",
                details={"state_check": state_check.model_dump()},
            )

        if not assessments:
            return VerificationVerdictResult(
                verdict="inconclusive",
                reason="deadline_exceeded" if deadline_reached else "insufficient_samples",
                details={"intervals_observed": 0},
            )

        all_reasons = {r for a in assessments for r in a.reasons}
        if "verifier_error" in all_reasons:
            return VerificationVerdictResult(
                verdict="inconclusive",
                reason="verifier_error",
                details={"interval_reasons": sorted(all_reasons)},
            )

        for inc_reason in _INCONCLUSIVE_PRECEDENCE:
            if inc_reason in all_reasons:
                return VerificationVerdictResult(
                    verdict="inconclusive",
                    reason=inc_reason,
                    details={"interval_reasons": sorted(all_reasons)},
                )

        # Track consecutive healthy streaks and relapse detection
        required = limits.windows.required_consecutive
        streak = 0
        max_streak = 0
        saw_healthy = False
        relapsed = False

        for item in assessments:
            if item.healthy and item.comparable_load:
                streak += 1
                saw_healthy = True
                if streak > max_streak:
                    max_streak = streak
            else:
                if saw_healthy:
                    relapsed = True
                streak = 0

        # Probe vs metrics disagreement:
        # 1. Probe passed, yet metrics never achieved a healthy streak (all unhealthy)
        # 2. Probe failed, yet latest N intervals had healthy metrics
        # 3. Probe error rate and latest metrics error rate diverge beyond tolerance
        metrics_all_unhealthy = all(not a.metrics_healthy for a in assessments)
        if probe.ok and metrics_all_unhealthy:
            return VerificationVerdictResult(
                verdict="inconclusive",
                reason="probe_metrics_disagree",
                details={"probe_ok": True, "metrics_all_unhealthy": True},
            )
        if (not probe.ok) and streak >= required:
            return VerificationVerdictResult(
                verdict="inconclusive",
                reason="probe_metrics_disagree",
                details={"probe_ok": False, "consecutive_healthy_metrics": streak},
            )
        probe_err = probe.effective_error_rate
        latest_metrics_err = assessments[-1].gateway_error_rate
        both_unhealthy = (not probe.ok) and (not assessments[-1].metrics_healthy)
        if (
            not both_unhealthy
            and probe_err is not None
            and latest_metrics_err is not None
            and abs(probe_err - latest_metrics_err) > limits.windows.probe_error_tolerance
        ):
            return VerificationVerdictResult(
                verdict="inconclusive",
                reason="probe_metrics_disagree",
                details={
                    "probe_error_rate": probe_err,
                    "metrics_error_rate": latest_metrics_err,
                    "tolerance": limits.windows.probe_error_tolerance,
                },
            )

        if not probe.ok:
            return VerificationVerdictResult(
                verdict="not_recovered",
                reason="probe_failed",
                details={"probe": probe.model_dump()},
            )

        if relapsed and streak < required:
            return VerificationVerdictResult(
                verdict="not_recovered",
                reason="relapse_detected",
                details={"max_streak": max_streak, "final_streak": streak},
            )

        if "no_improvement" in all_reasons and not saw_healthy:
            return VerificationVerdictResult(
                verdict="not_recovered",
                reason="no_improvement",
                details={"intervals_observed": len(assessments)},
            )

        if streak >= required and state_check.ok and probe.ok:
            return VerificationVerdictResult(
                verdict="recovered",
                reason="verified_recovery",
                details={
                    "intervals_healthy": streak,
                    "intervals_required": required,
                    "verifier_version": limits.verifier_version,
                },
            )

        return VerificationVerdictResult(
            verdict="inconclusive",
            reason="deadline_exceeded" if deadline_reached else "insufficient_samples",
            details={
                "intervals_healthy": streak,
                "intervals_required": required,
                "deadline_reached": deadline_reached,
            },
        )
    except Exception as exc:
        return VerificationVerdictResult(
            verdict="inconclusive",
            reason="verifier_error",
            details={"exception": type(exc).__name__, "message": str(exc)},
        )
