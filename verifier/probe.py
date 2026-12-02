"""Independent synthetic checkout probe runner (gateway-only, zero admin/broker/LLM access).

Network plan (per docs/verifier_design.md):
- Attaches to `lab` network with gateway URL resolved from TargetRegistry (`gateway` service).
- Never calls internal service ports (orders/inventory), `/admin/*`, broker, controller, or vault.
- Uses no retries, no redirects, and strict per-request timeouts.
"""

from __future__ import annotations

import math
import time
from datetime import datetime, timezone
from typing import Protocol, runtime_checkable

import httpx
from pydantic import BaseModel, ConfigDict, Field

from shared.targets import TargetRegistry, load_target_registry
from verifier.evaluator import ProbeCheck

PROBE_HEADER_NAME = "X-OpsPilot-Probe"
PROBE_HEADER_VALUE = "1"
PROBE_PRODUCT_ID = 9999
PROBE_QTY = 1
DEFAULT_GATEWAY_BASE_URL = "http://gateway:8000"


class ProbeResult(BaseModel):
    """Client-side synthetic probe outcome summary."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sent: int = Field(ge=0)
    succeeded: int = Field(ge=0)
    failed: int = Field(ge=0)
    p95_ms: float | None = None
    errors_by_type: dict[str, int] = Field(default_factory=dict)
    started_at: datetime
    ended_at: datetime
    volume_rps: float = Field(ge=0.0)

    @property
    def error_rate(self) -> float:
        if self.sent <= 0:
            return 1.0
        return self.failed / self.sent

    def to_probe_check(self, *, max_p95_ms: float = 105.0) -> ProbeCheck:
        """Converts ProbeResult to ProbeCheck for pure window evaluation."""
        ok = (
            self.sent > 0
            and self.failed == 0
            and self.p95_ms is not None
            and math.isfinite(self.p95_ms)
            and self.p95_ms <= max_p95_ms
        )
        return ProbeCheck(
            ok=ok,
            passed_count=self.succeeded,
            total_count=self.sent,
            error_rate=round(self.error_rate, 6),
            p95_latency_ms=self.p95_ms,
            details={
                "errors_by_type": dict(self.errors_by_type),
                "volume_rps": self.volume_rps,
                "max_p95_ms": max_p95_ms,
            },
        )


@runtime_checkable
class ProbeRunner(Protocol):
    """Protocol for running an independent synthetic probe against the gateway."""

    async def run_probe(self) -> ProbeResult: ...


def _compute_p95(latencies_ms: list[float]) -> float | None:
    if not latencies_ms:
        return None
    ordered = sorted(latencies_ms)
    idx = max(0, min(len(ordered) - 1, math.ceil(0.95 * len(ordered)) - 1))
    return round(ordered[idx], 3)


def resolve_gateway_base_url(
    registry: TargetRegistry | None = None,
    *,
    gateway_base_url: str = DEFAULT_GATEWAY_BASE_URL,
) -> str:
    """Validates that 'gateway' is registered in TargetRegistry and returns its base URL."""
    reg = registry if registry is not None else load_target_registry()
    spec = reg.get_by_service("gateway")
    if spec is None:
        raise ValueError("Service 'gateway' is not registered in TargetRegistry")
    return gateway_base_url.rstrip("/")


class HttpGatewayProbe:
    """Sends a fixed synthetic checkout workload strictly to the gateway /checkout endpoint."""

    def __init__(
        self,
        *,
        registry: TargetRegistry | None = None,
        gateway_base_url: str = DEFAULT_GATEWAY_BASE_URL,
        count: int = 20,
        interval_seconds: float = 1.0,
        timeout_seconds: float = 2.0,
        product_id: int = PROBE_PRODUCT_ID,
        qty: int = PROBE_QTY,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if count <= 0:
            raise ValueError("count must be positive")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        self.base_url = resolve_gateway_base_url(registry, gateway_base_url=gateway_base_url)
        self.count = count
        self.interval_seconds = interval_seconds
        self.timeout_seconds = timeout_seconds
        self.product_id = product_id
        self.qty = qty
        self._transport = transport

    async def run_probe(self) -> ProbeResult:
        """Executes `count` POST /checkout requests with no retries and no redirects."""
        started_at = datetime.now(timezone.utc)
        t0 = time.perf_counter()

        succeeded = 0
        failed = 0
        latencies_ms: list[float] = []
        errors_by_type: dict[str, int] = {}

        def _inc_error(kind: str) -> None:
            errors_by_type[kind] = errors_by_type.get(kind, 0) + 1

        client_kwargs: dict[str, object] = {
            "timeout": self.timeout_seconds,
            "follow_redirects": False,
        }
        if self._transport is not None:
            client_kwargs["transport"] = self._transport

        import asyncio

        async with httpx.AsyncClient(**client_kwargs) as client:  # type: ignore[arg-type]
            for i in range(self.count):
                req_start = time.perf_counter()
                try:
                    resp = await client.post(
                        f"{self.base_url}/checkout",
                        headers={PROBE_HEADER_NAME: PROBE_HEADER_VALUE},
                        json={"product_id": self.product_id, "qty": self.qty},
                    )
                    elapsed_ms = (time.perf_counter() - req_start) * 1000.0
                    latencies_ms.append(elapsed_ms)

                    if 300 <= resp.status_code < 400:
                        failed += 1
                        _inc_error("redirect_blocked")
                    elif resp.status_code == 200:
                        succeeded += 1
                    elif 500 <= resp.status_code < 600:
                        failed += 1
                        _inc_error("http_5xx")
                    else:
                        failed += 1
                        _inc_error(f"http_{resp.status_code}")
                except httpx.TimeoutException:
                    elapsed_ms = (time.perf_counter() - req_start) * 1000.0
                    latencies_ms.append(elapsed_ms)
                    failed += 1
                    _inc_error("timeout")
                except httpx.TransportError:
                    elapsed_ms = (time.perf_counter() - req_start) * 1000.0
                    latencies_ms.append(elapsed_ms)
                    failed += 1
                    _inc_error("transport_error")

                if self.interval_seconds > 0 and i < self.count - 1:
                    await asyncio.sleep(self.interval_seconds)

        total_elapsed = max(0.001, time.perf_counter() - t0)
        ended_at = datetime.now(timezone.utc)
        volume_rps = round(self.count / total_elapsed, 4)

        return ProbeResult(
            sent=self.count,
            succeeded=succeeded,
            failed=failed,
            p95_ms=_compute_p95(latencies_ms),
            errors_by_type=errors_by_type,
            started_at=started_at,
            ended_at=ended_at,
            volume_rps=volume_rps,
        )


class FakeProbe:
    """Scripted ProbeRunner for deterministic offline tests."""

    def __init__(self, results: list[ProbeResult] | ProbeResult) -> None:
        self._results = list(results) if isinstance(results, list) else [results]
        self._idx = 0

    async def run_probe(self) -> ProbeResult:
        res = self._results[min(self._idx, len(self._results) - 1)]
        self._idx += 1
        return res
