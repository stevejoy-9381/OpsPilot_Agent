"""Deterministic health limits derivation and verifier versioning (zero I/O in core logic).

Health limits are derived strictly from:
1. Committed baseline alert rules (baseline/alerts/rules.yaml), tuned on healthy 20 RPS traffic.
2. Committed healthy reference measurements (DEFAULT_HEALTHY_REFERENCE).

Never reads scenario files, lab_vault, or the controller oracle.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

FORMULA_VERSION = "v1"

DEFAULT_HEALTHY_REFERENCE: dict[str, dict[str, float]] = {
    "gateway": {"error_rate": 0.0, "p95_latency_ms": 35.0},
    "orders": {"error_rate": 0.0, "p95_latency_ms": 25.0, "db_pool_in_use": 2.0},
    "inventory": {"error_rate": 0.0, "p95_latency_ms": 15.0},
}

DEFAULT_RULES_PATH = Path(__file__).resolve().parent.parent / "baseline" / "alerts" / "rules.yaml"


class ServiceLimits(BaseModel):
    """Per-service upper bounds for post-recovery health."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    error_rate_max: float = Field(ge=0.0, le=1.0)
    p95_latency_ms_max: float = Field(gt=0.0)


class WindowConfig(BaseModel):
    """Verification rolling window and threshold parameters."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    pre_seconds: int = 30
    settle_seconds: int = 10
    interval_seconds: int = 15
    required_consecutive: int = 2
    deadline_seconds: int = 90
    min_pre_requests: int = 20
    min_interval_requests: int = 50
    load_rps_min_ratio: float = 0.50
    load_rps_max_ratio: float = 2.00
    min_error_rate_improvement: float = 0.50
    min_latency_improvement: float = 0.25
    max_prometheus_lag_seconds: float = 15.0
    max_clock_skew_seconds: float = 5.0
    probe_error_tolerance: float = 0.05


class ProbeConfig(BaseModel):
    """Synthetic checkout probe configuration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    requests_per_interval: int = 5
    product_id: int = 9999
    qty: int = 1


class HealthLimits(BaseModel):
    """Derived health limits and canonical verifier_version hash."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    formula_version: str = FORMULA_VERSION
    services: dict[str, ServiceLimits]
    windows: WindowConfig
    probe: ProbeConfig
    rules_sha256: str
    healthy_ref_sha256: str
    verifier_version: str


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def derive_health_limits(
    rules_data: dict[str, Any],
    healthy_ref: dict[str, dict[str, float]] | None = None,
    *,
    windows: WindowConfig | None = None,
    probe: ProbeConfig | None = None,
) -> HealthLimits:
    """Derives HealthLimits deterministically from parsed alert rules and healthy baseline.

    Formula (Phase 10.1):
    - error_rate_max(s) = min(0.10 * R_err(gateway), 0.01)
    - p95_latency_ms_max(s) = min(0.60 * R_p95_ms(s), 3.0 * B_p95_ms(s)),
      falling back to R_p95_ms(gateway) when service s has no dedicated latency rule.
    """
    ref = healthy_ref if healthy_ref is not None else DEFAULT_HEALTHY_REFERENCE
    win = windows if windows is not None else WindowConfig()
    prb = probe if probe is not None else ProbeConfig()

    rules_list = rules_data.get("rules", [])
    if not isinstance(rules_list, list) or not rules_list:
        raise ValueError("rules_data must contain a non-empty 'rules' list")

    rule_thresholds: dict[tuple[str, str], float] = {}
    for rule in rules_list:
        if not isinstance(rule, dict):
            continue
        svc = rule.get("service")
        metric = rule.get("metric")
        thresh = rule.get("threshold")
        if isinstance(svc, str) and isinstance(metric, str) and isinstance(thresh, (int, float)):
            rule_thresholds[(svc, metric)] = float(thresh)

    if ("gateway", "error_rate") not in rule_thresholds:
        raise ValueError("Missing required rule for ('gateway', 'error_rate')")
    if ("gateway", "latency_p95") not in rule_thresholds:
        raise ValueError("Missing required rule for ('gateway', 'latency_p95')")

    gw_err_rule = rule_thresholds[("gateway", "error_rate")]
    gw_p95_rule_ms = rule_thresholds[("gateway", "latency_p95")] * 1000.0
    err_limit = min(0.10 * gw_err_rule, 0.01)

    services: dict[str, ServiceLimits] = {}
    for svc in ("gateway", "orders", "inventory"):
        if svc not in ref or "p95_latency_ms" not in ref[svc]:
            raise ValueError(f"Healthy reference missing p95_latency_ms for service '{svc}'")
        svc_rule_ms = (
            rule_thresholds[(svc, "latency_p95")] * 1000.0
            if (svc, "latency_p95") in rule_thresholds
            else gw_p95_rule_ms
        )
        baseline_p95_ms = float(ref[svc]["p95_latency_ms"])
        p95_limit_ms = min(0.60 * svc_rule_ms, 3.0 * baseline_p95_ms)
        services[svc] = ServiceLimits(
            error_rate_max=round(err_limit, 6),
            p95_latency_ms_max=round(p95_limit_ms, 3),
        )

    rules_sha = _canonical_sha256(rules_data)
    ref_sha = _canonical_sha256(ref)
    version_digest = _canonical_sha256(
        {
            "formula_version": FORMULA_VERSION,
            "rules_sha256": rules_sha,
            "healthy_ref_sha256": ref_sha,
            "windows": win.model_dump(),
            "probe": prb.model_dump(),
        }
    )[:16]

    return HealthLimits(
        formula_version=FORMULA_VERSION,
        services=services,
        windows=win,
        probe=prb,
        rules_sha256=rules_sha,
        healthy_ref_sha256=ref_sha,
        verifier_version=f"{FORMULA_VERSION}:{version_digest}",
    )


def load_default_health_limits(
    rules_path: Path | None = None,
    *,
    windows: WindowConfig | None = None,
    probe: ProbeConfig | None = None,
) -> HealthLimits:
    """Loads baseline/alerts/rules.yaml and derives HealthLimits."""
    path = rules_path if rules_path is not None else DEFAULT_RULES_PATH
    with path.open("r", encoding="utf-8") as fh:
        rules_data = yaml.safe_load(fh)
    if not isinstance(rules_data, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return derive_health_limits(rules_data, windows=windows, probe=probe)
