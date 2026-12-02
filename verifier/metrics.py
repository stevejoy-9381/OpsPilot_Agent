"""Verifier metrics data access (MetricsSource protocol, Scripted & Prometheus implementations).

Reuses Feature 2.6 server-side PromQL templates from tools.read.backends.live and extends them
for interval request counts. Never coerces NaN/missing samples to 0.0.
Never imports agent/, broker/, LLM adapters, or lab.controller.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict

from shared.promql import PROMQL_TEMPLATES as _FEATURE26_TEMPLATES
from verifier.evaluator import ServiceMetricSnapshot

VERIFIER_ALLOWED_SERVICES: frozenset[str] = frozenset({"gateway", "orders", "inventory"})

VERIFIER_PROMQL_TEMPLATES: dict[str, str] = {
    "error_rate": _FEATURE26_TEMPLATES["error_rate"],
    "request_rate": _FEATURE26_TEMPLATES["request_rate"],
    "latency_p50": _FEATURE26_TEMPLATES["latency_p50"],
    "latency_p95": _FEATURE26_TEMPLATES["latency_p95"],
    "latency_p99": _FEATURE26_TEMPLATES["latency_p99"],
    "request_count": 'sum(increase(http_requests_total{{service="{service}"}}[{range}]))',
}


def render_promql_query(service: str, metric: str, range_seconds: int) -> str:
    """Renders a strict server-side PromQL query for allowlisted services and metrics."""
    if service not in VERIFIER_ALLOWED_SERVICES:
        raise ValueError(
            f"Service '{service}' not in verifier allowlist: {sorted(VERIFIER_ALLOWED_SERVICES)}"
        )
    if metric not in VERIFIER_PROMQL_TEMPLATES:
        raise ValueError(
            f"Metric '{metric}' not in verifier allowlist: {sorted(VERIFIER_PROMQL_TEMPLATES)}"
        )
    if range_seconds <= 0:
        raise ValueError("range_seconds must be positive")
    return VERIFIER_PROMQL_TEMPLATES[metric].format(service=service, range=f"{range_seconds}s")


def compute_pre_window(dispatched_at: datetime, pre_seconds: int = 30) -> tuple[datetime, datetime]:
    """Computes the pre-action window ending strictly at execution.dispatched_at."""
    if pre_seconds <= 0:
        raise ValueError("pre_seconds must be positive")
    end = dispatched_at.astimezone(timezone.utc)
    start = end - timedelta(seconds=pre_seconds)
    return start, end


def compute_post_interval(
    completed_at: datetime,
    seq: int,
    *,
    settle_seconds: int = 10,
    interval_seconds: int = 15,
) -> tuple[datetime, datetime]:
    """Computes the [start, end] of post-action interval `seq` (1-indexed) anchored to DB time."""
    if seq < 1:
        raise ValueError("seq must be >= 1")
    if settle_seconds < 0 or interval_seconds <= 0:
        raise ValueError("Invalid settle_seconds or interval_seconds")
    base = completed_at.astimezone(timezone.utc) + timedelta(seconds=settle_seconds)
    start = base + timedelta(seconds=(seq - 1) * interval_seconds)
    end = start + timedelta(seconds=interval_seconds)
    return start, end


def compute_clock_skew_seconds(db_now: datetime, app_now: datetime) -> float:
    """Returns signed skew (app_now - db_now) in seconds."""
    return (app_now.astimezone(timezone.utc) - db_now.astimezone(timezone.utc)).total_seconds()


class ServiceMetricsInterval(BaseModel):
    """Fetched metrics summary for one service over one [window_start, window_end] interval."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    service: str
    window_start: datetime
    window_end: datetime
    step_seconds: int
    error_rate: float | None = None
    p50_latency_ms: float | None = None
    p95_latency_ms: float | None = None
    p99_latency_ms: float | None = None
    request_rate: float | None = None
    request_count: int | None = None
    newest_sample_at: datetime | None = None
    freshness_lag_seconds: float | None = None
    has_gap: bool = False
    status_reason: str | None = None

    def to_snapshot(self) -> ServiceMetricSnapshot:
        """Converts to ServiceMetricSnapshot for pure interval evaluation."""
        if self.status_reason == "metrics_missing" or self.has_gap:
            return ServiceMetricSnapshot(
                error_rate=None,
                p95_latency_ms=None,
                rps=None,
                request_count=None,
            )
        return ServiceMetricSnapshot(
            error_rate=self.error_rate,
            p95_latency_ms=self.p95_latency_ms,
            rps=self.request_rate,
            request_count=self.request_count,
        )


@runtime_checkable
class MetricsSource(Protocol):
    """Read-only metrics source protocol for pre and post verification windows."""

    async def fetch_service_interval(
        self,
        service: str,
        window_start: datetime,
        window_end: datetime,
        *,
        step_seconds: int = 15,
        lag_allowance_seconds: float = 15.0,
    ) -> ServiceMetricsInterval: ...


def _parse_prom_points(
    raw_values: list[list[Any]],
    *,
    scale: float = 1.0,
) -> tuple[list[tuple[datetime, float]], bool]:
    """Parses Prometheus [ts, str_val] pairs without coercing NaN/Inf to 0.0."""
    points: list[tuple[datetime, float]] = []
    has_bad = False
    for pair in raw_values:
        if len(pair) != 2:
            has_bad = True
            continue
        ts = datetime.fromtimestamp(float(pair[0]), tz=timezone.utc)
        raw_val = str(pair[1])
        if raw_val in ("NaN", "Inf", "-Inf", "+Inf"):
            has_bad = True
            continue
        val = float(raw_val) * scale
        if not math.isfinite(val):
            has_bad = True
            continue
        points.append((ts, val))
    return points, has_bad


def _finalize_interval(
    *,
    service: str,
    window_start: datetime,
    window_end: datetime,
    step_seconds: int,
    lag_allowance_seconds: float,
    error_rate: float | None,
    p50_latency_ms: float | None,
    p95_latency_ms: float | None,
    p99_latency_ms: float | None,
    request_rate: float | None,
    request_count: int | None,
    newest_sample_at: datetime | None,
    has_gap: bool,
) -> ServiceMetricsInterval:
    freshness_lag: float | None = None
    if newest_sample_at is not None:
        freshness_lag = max(
            0.0,
            (window_end.astimezone(timezone.utc) - newest_sample_at.astimezone(timezone.utc)).total_seconds(),
        )

    vals = (error_rate, p50_latency_ms, p95_latency_ms, p99_latency_ms, request_rate, request_count)
    any_missing = any(v is None for v in vals) or any(
        isinstance(v, float) and not math.isfinite(v) for v in vals if v is not None
    )

    status_reason: str | None = None
    if has_gap or any_missing or newest_sample_at is None:
        status_reason = "metrics_missing"
    elif freshness_lag is not None and freshness_lag > lag_allowance_seconds:
        status_reason = "metrics_stale"

    return ServiceMetricsInterval(
        service=service,
        window_start=window_start,
        window_end=window_end,
        step_seconds=step_seconds,
        error_rate=error_rate,
        p50_latency_ms=p50_latency_ms,
        p95_latency_ms=p95_latency_ms,
        p99_latency_ms=p99_latency_ms,
        request_rate=request_rate,
        request_count=request_count,
        newest_sample_at=newest_sample_at,
        freshness_lag_seconds=freshness_lag,
        has_gap=has_gap,
        status_reason=status_reason,
    )


class ScriptedMetricsSource:
    """Deterministic in-memory MetricsSource for offline testing."""

    def __init__(
        self,
        entries: dict[tuple[str, datetime, datetime], dict[str, Any]] | None = None,
    ) -> None:
        self._entries: dict[tuple[str, datetime, datetime], dict[str, Any]] = entries or {}

    def register(
        self,
        service: str,
        window_start: datetime,
        window_end: datetime,
        data: dict[str, Any],
    ) -> None:
        if service not in VERIFIER_ALLOWED_SERVICES:
            raise ValueError(f"Service '{service}' not in verifier allowlist")
        key = (
            service,
            window_start.astimezone(timezone.utc),
            window_end.astimezone(timezone.utc),
        )
        self._entries[key] = data

    async def fetch_service_interval(
        self,
        service: str,
        window_start: datetime,
        window_end: datetime,
        *,
        step_seconds: int = 15,
        lag_allowance_seconds: float = 15.0,
    ) -> ServiceMetricsInterval:
        if service not in VERIFIER_ALLOWED_SERVICES:
            raise ValueError(f"Service '{service}' not in verifier allowlist")
        key = (
            service,
            window_start.astimezone(timezone.utc),
            window_end.astimezone(timezone.utc),
        )
        raw = self._entries.get(key)
        if raw is None:
            return _finalize_interval(
                service=service,
                window_start=window_start,
                window_end=window_end,
                step_seconds=step_seconds,
                lag_allowance_seconds=lag_allowance_seconds,
                error_rate=None,
                p50_latency_ms=None,
                p95_latency_ms=None,
                p99_latency_ms=None,
                request_rate=None,
                request_count=None,
                newest_sample_at=None,
                has_gap=True,
            )

        return _finalize_interval(
            service=service,
            window_start=window_start,
            window_end=window_end,
            step_seconds=step_seconds,
            lag_allowance_seconds=lag_allowance_seconds,
            error_rate=raw.get("error_rate"),
            p50_latency_ms=raw.get("p50_latency_ms"),
            p95_latency_ms=raw.get("p95_latency_ms"),
            p99_latency_ms=raw.get("p99_latency_ms"),
            request_rate=raw.get("request_rate"),
            request_count=raw.get("request_count"),
            newest_sample_at=raw.get("newest_sample_at", window_end),
            has_gap=bool(raw.get("has_gap", False)),
        )


class PrometheusMetricsSource:
    """Read-only Prometheus HTTP API adapter using strict server-side PromQL templates."""

    def __init__(
        self,
        prometheus_url: str = "http://prometheus:9090",
        *,
        timeout_seconds: float = 5.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.prometheus_url = prometheus_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self._client = client

    async def _query_range_metric(
        self,
        http: httpx.AsyncClient,
        service: str,
        metric: str,
        window_start: datetime,
        window_end: datetime,
        step_seconds: int,
    ) -> tuple[list[tuple[datetime, float]], bool]:
        range_seconds = max(step_seconds, int((window_end - window_start).total_seconds()))
        query = render_promql_query(service, metric, range_seconds)
        params = {
            "query": query,
            "start": str(window_start.timestamp()),
            "end": str(window_end.timestamp()),
            "step": f"{step_seconds}s",
        }
        resp = await http.get(f"{self.prometheus_url}/api/v1/query_range", params=params)
        resp.raise_for_status()
        data = resp.json()
        if data.get("status") != "success":
            return [], True
        results = data.get("data", {}).get("result", [])
        if not results:
            return [], True
        scale = 1000.0 if metric.startswith("latency_") else 1.0
        return _parse_prom_points(results[0].get("values", []), scale=scale)

    async def fetch_service_interval(
        self,
        service: str,
        window_start: datetime,
        window_end: datetime,
        *,
        step_seconds: int = 15,
        lag_allowance_seconds: float = 15.0,
    ) -> ServiceMetricsInterval:
        if service not in VERIFIER_ALLOWED_SERVICES:
            raise ValueError(f"Service '{service}' not in verifier allowlist")

        async def _run(http: httpx.AsyncClient) -> ServiceMetricsInterval:
            metrics_to_fetch = (
                "error_rate",
                "latency_p50",
                "latency_p95",
                "latency_p99",
                "request_rate",
                "request_count",
            )
            parsed: dict[str, float | None] = {}
            newest_ts: datetime | None = None
            has_gap = False

            for metric in metrics_to_fetch:
                pts, bad = await self._query_range_metric(
                    http, service, metric, window_start, window_end, step_seconds
                )
                if bad or not pts:
                    has_gap = True
                    parsed[metric] = None
                    continue
                ts, val = pts[-1]
                parsed[metric] = val
                if newest_ts is None or ts > newest_ts:
                    newest_ts = ts

            req_count_raw = parsed["request_count"]
            req_count = int(round(req_count_raw)) if req_count_raw is not None else None

            return _finalize_interval(
                service=service,
                window_start=window_start,
                window_end=window_end,
                step_seconds=step_seconds,
                lag_allowance_seconds=lag_allowance_seconds,
                error_rate=parsed["error_rate"],
                p50_latency_ms=parsed["latency_p50"],
                p95_latency_ms=parsed["latency_p95"],
                p99_latency_ms=parsed["latency_p99"],
                request_rate=parsed["request_rate"],
                request_count=req_count,
                newest_sample_at=newest_ts,
                has_gap=has_gap,
            )

        if self._client is not None:
            return await _run(self._client)
        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            return await _run(client)
