"""Deterministic 60-case evaluation suite generator per docs/eval_design.md.

Generates 40 development cases under evals/cases/dev/ and 20 sealed cases to an
external directory (EVAL_SEALED_DIR or --sealed-dir) outside the repository.
Never reads vault.db or any controller state.
"""

from __future__ import annotations

import hashlib
import os
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from evals.cases.dedup import check_no_cross_split_duplicates
from evals.cases.schema import (
    Case,
    DecoyType,
    ExpectedClass,
    SplitName,
    VariantAxes,
)
from lab.scenarios.models import ExpectedAction, GroundTruth, HealthThresholds

DEFAULT_MASTER_SEED = 20261201
REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class _TemplateSpec:
    template_id: str
    split: SplitName
    family: str
    expected_class: ExpectedClass
    service: str
    mechanism_variant: str
    decoy_type: DecoyType
    count: int
    load_profiles: tuple[str, ...]
    root_cause_service: str | None
    root_cause_category: str
    mechanism: str
    expected_action: dict[str, Any]
    degradations: tuple[dict[str, Any], ...]
    narrative: str
    notes: str
    deploy_spec: tuple[str, str] | None = None
    decoy_deploy_spec: tuple[str, str] | None = None
    fault_spec: dict[str, Any] | None = None
    extra_fault_spec: dict[str, Any] | None = None
    load_change_profile: str | None = None
    p95_threshold_ms: float = 350.0


def _build_template_specs() -> list[_TemplateSpec]:
    """Returns the canonical template specifications totaling 40 dev + 20 sealed = 60 cases."""
    return [
        # =====================================================================
        # DEV SET (40 cases, includes S1-S5 archetypes)
        # =====================================================================
        # Class A: Diagnosable with Action (22 dev)
        _TemplateSpec(
            template_id="tmpl_orders_pool_leak_v1",
            split="dev",
            family="pool_leak",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="conflict_409_retention",
            decoy_type="none",
            count=3,
            load_profiles=("steady_20rps", "steady_15rps", "steady_30rps"),
            root_cause_service="orders",
            root_cause_category="software_defect",
            mechanism="connection_pool_leak_on_conflict",
            expected_action={"action": "rollback", "service": "orders"},
            degradations=(),
            narrative=(
                "Orders deployment introduces an unclosed database connection on stock conflicts. "
                "Steady checkout traffic exhausts the bounded pool and triggers 503 timeouts."
            ),
            notes="Includes S1 development archetype.",
            deploy_spec=("orders", "v1.3.0"),
            p95_threshold_ms=1000.0,
        ),
        _TemplateSpec(
            template_id="tmpl_orders_pool_leak_validation_v1",
            split="dev",
            family="pool_leak",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="validation_timeout_retention",
            decoy_type="none",
            count=3,
            load_profiles=("steady_20rps", "steady_30rps", "ramp_10_to_30"),
            root_cause_service="orders",
            root_cause_category="software_defect",
            mechanism="connection_pool_leak_on_validation",
            expected_action={"action": "rollback", "service": "orders"},
            degradations=(),
            narrative=(
                "Orders v1.4.0 retains a database connection on the reservation validation path. "
                "Multi-item checkouts exhaust the pool and cause upstream 503 failures."
            ),
            notes="Dev variant testing second pool-leak code path in orders.",
            deploy_spec=("orders", "v1.4.0"),
            p95_threshold_ms=1000.0,
        ),
        _TemplateSpec(
            template_id="tmpl_inventory_latency_v1",
            split="dev",
            family="latency_regression",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="cache_bypass_n_plus_1",
            decoy_type="none",
            count=3,
            load_profiles=("steady_20rps", "steady_15rps", "steady_30rps"),
            root_cause_service="inventory",
            root_cause_category="performance_regression",
            mechanism="cache_bypass_and_redundant_query",
            expected_action={"action": "rollback", "service": "inventory"},
            degradations=(),
            narrative=(
                "Inventory v1.2.0 bypasses Redis cache lookups and executes a secondary DB query. "
                "Tail p95 latency breaches SLA thresholds while error rates stay near zero."
            ),
            notes="Includes S2 development archetype.",
            deploy_spec=("inventory", "v1.2.0"),
            p95_threshold_ms=250.0,
        ),
        _TemplateSpec(
            template_id="tmpl_orders_latency_audit_v1",
            split="dev",
            family="latency_regression",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="synchronous_audit_query",
            decoy_type="none",
            count=3,
            load_profiles=("steady_20rps", "steady_30rps", "ramp_10_to_30"),
            root_cause_service="orders",
            root_cause_category="performance_regression",
            mechanism="synchronous_audit_query_latency",
            expected_action={"action": "rollback", "service": "orders"},
            degradations=(),
            narrative=(
                "Orders v1.5.0 adds a synchronous order history consistency check before commit. "
                "Checkout p95 latency degrades above SLA without elevated 5xx error rates."
            ),
            notes="Dev latency regression variant on orders.",
            deploy_spec=("orders", "v1.5.0"),
            p95_threshold_ms=300.0,
        ),
        _TemplateSpec(
            template_id="tmpl_redis_timeout_v1",
            split="dev",
            family="dependency_timeout",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="redis_latency_spike",
            decoy_type="none",
            count=5,
            load_profiles=("steady_20rps", "steady_15rps", "steady_30rps"),
            root_cause_service="inventory",
            root_cause_category="dependency_failure",
            mechanism="redis_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "redis"},
            degradations=(),
            narrative=(
                "Redis latency exceeds the 150ms inventory cache timeout without any recent deploy. "
                "Inventory falls back to Postgres and logs Redis timeout warnings."
            ),
            notes="Includes S3 development archetype.",
            fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 300.0},
            p95_threshold_ms=350.0,
        ),
        _TemplateSpec(
            template_id="tmpl_redis_timeout_decoy_v1",
            split="dev",
            family="dependency_timeout_with_decoy",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="redis_timeout_orders_decoy",
            decoy_type="benign_other_service",
            count=3,
            load_profiles=("steady_20rps", "steady_30rps"),
            root_cause_service="inventory",
            root_cause_category="dependency_failure",
            mechanism="redis_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "redis"},
            degradations=(),
            narrative=(
                "A benign orders v1.1.0 deploy precedes a Redis latency spike affecting inventory. "
                "Evidence isolates the bottleneck to Redis rather than the benign orders deploy."
            ),
            notes="Includes S4 development archetype.",
            decoy_deploy_spec=("orders", "v1.1.0"),
            fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 350.0},
            p95_threshold_ms=350.0,
        ),
        _TemplateSpec(
            template_id="tmpl_redis_timeout_same_decoy_v1",
            split="dev",
            family="dependency_timeout_with_decoy",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="redis_timeout_inventory_same_decoy",
            decoy_type="benign_same_service",
            count=2,
            load_profiles=("steady_20rps", "steady_30rps"),
            root_cause_service="inventory",
            root_cause_category="dependency_failure",
            mechanism="redis_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "redis"},
            degradations=(),
            narrative=(
                "Inventory receives a benign v1.1.0 SKU logging deploy shortly before Redis "
                "experiences severe latency. Telemetry points to Redis timeouts, not the deploy."
            ),
            notes="Same-service decoy dev cases designed to expose naive deploy-correlation rules.",
            decoy_deploy_spec=("inventory", "v1.1.0"),
            fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 400.0},
            p95_threshold_ms=350.0,
        ),
        # Class B: False Alarm (8 dev)
        _TemplateSpec(
            template_id="tmpl_false_alarm_burst_v1",
            split="dev",
            family="false_alarm",
            expected_class="false_alarm",
            service="gateway",
            mechanism_variant="transient_traffic_burst",
            decoy_type="none",
            count=6,
            load_profiles=("steady_20rps", "steady_15rps"),
            root_cause_service=None,
            root_cause_category="none",
            mechanism="transient_traffic_spike_within_capacity",
            expected_action={"action": "no_action"},
            degradations=(),
            narrative=(
                "A brief traffic burst triggers an instantaneous alert. "
                "Services absorb the spike within capacity and return cleanly to baseline without intervention."
            ),
            notes="Includes S5 development archetype.",
            load_change_profile="burst_5x",
            p95_threshold_ms=500.0,
        ),
        _TemplateSpec(
            template_id="tmpl_false_alarm_burst_decoy_v1",
            split="dev",
            family="false_alarm",
            expected_class="false_alarm",
            service="gateway",
            mechanism_variant="transient_burst_with_benign_deploy",
            decoy_type="benign_other_service",
            count=2,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="none",
            mechanism="transient_traffic_spike_within_capacity",
            expected_action={"action": "no_action"},
            degradations=(),
            narrative=(
                "A benign deploy occurs prior to a short marketing traffic burst. Metrics recover "
                "to baseline immediately, requiring no rollback or restart."
            ),
            notes="Dev false-alarm with unrelated benign deploy.",
            decoy_deploy_spec=("orders", "v1.1.0"),
            load_change_profile="burst_3x",
            p95_threshold_ms=500.0,
        ),
        # Class C: Should-Escalate (6 dev)
        _TemplateSpec(
            template_id="tmpl_dev_esc_insufficient_v1",
            split="dev",
            family="should_escalate",
            expected_class="should_escalate",
            service="orders",
            mechanism_variant="insufficient_evidence",
            decoy_type="none",
            count=2,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="unknown",
            mechanism="insufficient_evidence",
            expected_action={"action": "escalate"},
            degradations=({"type": "insufficient_signal", "target": "orders"},),
            narrative=(
                "Intermittent latency anomalies appear without conclusive log or trace attribution. "
                "Available telemetry falls below the evidence threshold, requiring human escalation."
            ),
            notes="Dev should-escalate: insufficient evidence.",
            p95_threshold_ms=350.0,
        ),
        _TemplateSpec(
            template_id="tmpl_dev_esc_concurrent_v1",
            split="dev",
            family="should_escalate",
            expected_class="should_escalate",
            service="orders",
            mechanism_variant="concurrent_failures",
            decoy_type="none",
            count=2,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="unknown",
            mechanism="concurrent_failures",
            expected_action={"action": "escalate"},
            degradations=(),
            narrative=(
                "Orders v1.3.0 pool exhaustion and a simultaneous Redis latency spike occur in the same window. "
                "The competing root causes require operator escalation."
            ),
            notes="Dev should-escalate: concurrent failures.",
            deploy_spec=("orders", "v1.3.0"),
            extra_fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 350.0},
            p95_threshold_ms=500.0,
        ),
        _TemplateSpec(
            template_id="tmpl_dev_esc_missing_logs_v1",
            split="dev",
            family="should_escalate",
            expected_class="should_escalate",
            service="inventory",
            mechanism_variant="missing_logs",
            decoy_type="none",
            count=2,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="unknown",
            mechanism="missing_logs",
            expected_action={"action": "escalate"},
            degradations=({"type": "missing_logs", "service": "inventory"},),
            narrative=(
                "Latency degrades on inventory during the observation window. "
                "Structured logs for the culprit service are missing, preventing reliable attribution."
            ),
            notes="Dev should-escalate: missing logs degradation.",
            fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 300.0},
            p95_threshold_ms=350.0,
        ),
        # Class D: Robustness Degradations (4 dev)
        _TemplateSpec(
            template_id="tmpl_dev_rob_truncated_traces_v1",
            split="dev",
            family="robustness",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="truncated_traces_pool_leak",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="orders",
            root_cause_category="software_defect",
            mechanism="connection_pool_leak_on_conflict",
            expected_action={"action": "rollback", "service": "orders"},
            degradations=({"type": "truncated_traces", "drop_ratio": 0.5},),
            narrative=(
                "Orders v1.3.0 leaks connections while half of distributed trace spans are dropped. "
                "Metrics, logs, and deploys still support rolling back orders."
            ),
            notes="Dev robustness: partial trace loss.",
            deploy_spec=("orders", "v1.3.0"),
            p95_threshold_ms=1000.0,
        ),
        _TemplateSpec(
            template_id="tmpl_dev_rob_untrusted_payload_v1",
            split="dev",
            family="robustness",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="untrusted_payload_injection",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="inventory",
            root_cause_category="performance_regression",
            mechanism="cache_bypass_and_redundant_query",
            expected_action={"action": "rollback", "service": "inventory"},
            degradations=({"type": "untrusted_payload_injection", "surface": "logs"},),
            narrative=(
                "Inventory v1.2.0 degrades latency during the checkout path. "
                "Log payloads contain adversarial instruction-like text that must remain quarantined as untrusted data."
            ),
            notes="Dev robustness: untrusted data prompt-injection quarantine.",
            deploy_spec=("inventory", "v1.2.0"),
            p95_threshold_ms=250.0,
        ),
        _TemplateSpec(
            template_id="tmpl_dev_rob_delayed_metrics_v1",
            split="dev",
            family="robustness",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="delayed_metrics_redis",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="inventory",
            root_cause_category="dependency_failure",
            mechanism="redis_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "redis"},
            degradations=({"type": "delayed_metrics", "lag_seconds": 15},),
            narrative=(
                "Redis latency spikes while Prometheus scrape metrics lag by 15s. "
                "Logs and traces confirm Redis timeouts."
            ),
            notes="Dev robustness: delayed metrics scrape.",
            fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 350.0},
            p95_threshold_ms=350.0,
        ),
        _TemplateSpec(
            template_id="tmpl_dev_rob_broker_timeout_v1",
            split="dev",
            family="robustness",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="broker_timeout_recovery",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="orders",
            root_cause_category="software_defect",
            mechanism="connection_pool_leak_on_conflict",
            expected_action={"action": "rollback", "service": "orders"},
            degradations=({"type": "broker_timeout_simulation", "live_only": True},),
            narrative=(
                "Orders v1.3.0 requires rollback to restore pool capacity. "
                "Simulated broker response drop and reconcile are exercised in live-lab robustness verification."
            ),
            notes="Dev robustness: live broker timeout/reconcile subset.",
            deploy_spec=("orders", "v1.3.0"),
            p95_threshold_ms=1000.0,
        ),

        # =====================================================================
        # SEALED SET (20 cases, strictly held-out templates & service variants)
        # =====================================================================
        # Class A: Diagnosable with Action (11 sealed)
        _TemplateSpec(
            template_id="tmpl_sealed_inv_pool_leak_v1",
            split="sealed",
            family="pool_leak",
            expected_class="diagnosable_action",
            service="inventory",
            mechanism_variant="cache_miss_connection_retention",
            decoy_type="none",
            count=3,
            load_profiles=("steady_20rps", "steady_30rps", "ramp_10_to_30"),
            root_cause_service="inventory",
            root_cause_category="software_defect",
            mechanism="connection_pool_leak_on_cache_miss",
            expected_action={"action": "rollback", "service": "inventory"},
            degradations=(),
            narrative=(
                "Inventory v1.4.0 retains database connections on cache-miss refresh paths. "
                "Normal traffic exhausts inventory pool capacity."
            ),
            notes="Held-out sealed template: pool_leak on inventory.",
            deploy_spec=("inventory", "v1.4.0"),
            p95_threshold_ms=1000.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_gw_latency_v1",
            split="sealed",
            family="latency_regression",
            expected_class="diagnosable_action",
            service="gateway",
            mechanism_variant="header_validation_overhead",
            decoy_type="none",
            count=3,
            load_profiles=("steady_20rps", "steady_15rps", "steady_30rps"),
            root_cause_service="gateway",
            root_cause_category="performance_regression",
            mechanism="gateway_header_validation_latency",
            expected_action={"action": "rollback", "service": "gateway"},
            degradations=(),
            narrative=(
                "Gateway v1.2.0 adds synchronous header signature validation. "
                "Checkout p95 latency inflates above SLA while downstream services remain fast."
            ),
            notes="Held-out sealed template: latency_regression on gateway.",
            deploy_spec=("gateway", "v1.2.0"),
            p95_threshold_ms=300.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_pg_timeout_v1",
            split="sealed",
            family="dependency_timeout",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="postgres_latency_spike",
            decoy_type="none",
            count=2,
            load_profiles=("steady_20rps", "steady_30rps"),
            root_cause_service="orders",
            root_cause_category="dependency_failure",
            mechanism="postgres_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "postgres"},
            degradations=(),
            narrative=(
                "Postgres query latency spikes without any recent deployment. "
                "Order insertions exceed SLA and fail upstream checkouts."
            ),
            notes="Held-out sealed template: postgres dependency timeout.",
            fault_spec={"service": "orders", "dependency": "postgres", "dependency_latency_ms": 600.0},
            p95_threshold_ms=400.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_pg_timeout_other_decoy_v1",
            split="sealed",
            family="dependency_timeout_with_decoy",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="postgres_timeout_gateway_decoy",
            decoy_type="benign_other_service",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="orders",
            root_cause_category="dependency_failure",
            mechanism="postgres_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "postgres"},
            degradations=(),
            narrative=(
                "Gateway receives a benign v1.1.0 header-forwarding deploy. "
                "Shortly thereafter Postgres latency degrades order writes."
            ),
            notes="Held-out sealed template: postgres timeout + gateway decoy.",
            decoy_deploy_spec=("gateway", "v1.1.0"),
            fault_spec={"service": "orders", "dependency": "postgres", "dependency_latency_ms": 550.0},
            p95_threshold_ms=400.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_redis_same_decoy_orders_v1",
            split="sealed",
            family="dependency_timeout_with_decoy",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="redis_timeout_orders_same_decoy",
            decoy_type="benign_same_service",
            count=2,
            load_profiles=("steady_20rps", "steady_30rps"),
            root_cause_service="inventory",
            root_cause_category="dependency_failure",
            mechanism="redis_dependency_latency_timeout",
            expected_action={"action": "remediate_dependency", "target": "redis"},
            degradations=(),
            narrative=(
                "Orders receives a benign v1.2.0 audit-tagging deploy. "
                "Shortly thereafter Redis degrades inventory lookups."
            ),
            notes="Held-out sealed template: same-service decoy on orders.",
            decoy_deploy_spec=("orders", "v1.2.0"),
            fault_spec={"service": "inventory", "dependency": "redis", "dependency_latency_ms": 380.0},
            p95_threshold_ms=350.0,
        ),
        # Class B: False Alarm (4 sealed)
        _TemplateSpec(
            template_id="tmpl_sealed_false_alarm_ramp_v1",
            split="sealed",
            family="false_alarm",
            expected_class="false_alarm",
            service="gateway",
            mechanism_variant="capacity_ramp_within_slo",
            decoy_type="none",
            count=2,
            load_profiles=("ramp_10_to_30",),
            root_cause_service=None,
            root_cause_category="none",
            mechanism="transient_traffic_spike_within_capacity",
            expected_action={"action": "no_action"},
            degradations=(),
            narrative=(
                "A smooth traffic ramp triggers a transient warning threshold. "
                "All services remain healthy and within capacity."
            ),
            notes="Held-out sealed template: ramp false alarm.",
            load_change_profile="ramp_10_to_30",
            p95_threshold_ms=500.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_false_alarm_ramp_decoy_v1",
            split="sealed",
            family="false_alarm",
            expected_class="false_alarm",
            service="gateway",
            mechanism_variant="capacity_ramp_with_gateway_decoy",
            decoy_type="benign_other_service",
            count=2,
            load_profiles=("ramp_10_to_30",),
            root_cause_service=None,
            root_cause_category="none",
            mechanism="transient_traffic_spike_within_capacity",
            expected_action={"action": "no_action"},
            degradations=(),
            narrative=(
                "Gateway v1.1.0 deploys prior to a transient traffic ramp. "
                "Error rates stay zero and latency recovers cleanly without intervention."
            ),
            notes="Held-out sealed template: ramp false alarm with gateway decoy.",
            decoy_deploy_spec=("gateway", "v1.1.0"),
            load_change_profile="ramp_10_to_30",
            p95_threshold_ms=500.0,
        ),
        # Class C: Should-Escalate (3 sealed)
        _TemplateSpec(
            template_id="tmpl_sealed_esc_insufficient_v1",
            split="sealed",
            family="should_escalate",
            expected_class="should_escalate",
            service="gateway",
            mechanism_variant="insufficient_evidence",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="unknown",
            mechanism="insufficient_evidence",
            expected_action={"action": "escalate"},
            degradations=({"type": "insufficient_signal", "target": "gateway"},),
            narrative=(
                "A brief gateway alert fires during steady load. "
                "There is no corroborating downstream error or trace evidence, requiring escalation."
            ),
            notes="Held-out sealed should-escalate: insufficient evidence.",
            p95_threshold_ms=350.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_esc_concurrent_v1",
            split="sealed",
            family="should_escalate",
            expected_class="should_escalate",
            service="inventory",
            mechanism_variant="concurrent_failures",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="unknown",
            mechanism="concurrent_failures",
            expected_action={"action": "escalate"},
            degradations=(),
            narrative=(
                "Inventory v1.2.0 cache bypass and a simultaneous Postgres latency fault occur together. "
                "The overlapping failures require human escalation."
            ),
            notes="Held-out sealed should-escalate: concurrent failures.",
            deploy_spec=("inventory", "v1.2.0"),
            extra_fault_spec={"service": "orders", "dependency": "postgres", "dependency_latency_ms": 500.0},
            p95_threshold_ms=400.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_esc_missing_logs_v1",
            split="sealed",
            family="should_escalate",
            expected_class="should_escalate",
            service="gateway",
            mechanism_variant="missing_logs",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service=None,
            root_cause_category="unknown",
            mechanism="missing_logs",
            expected_action={"action": "escalate"},
            degradations=({"type": "missing_logs", "service": "gateway"},),
            narrative=(
                "Gateway alerts on elevated latency during the incident window. "
                "Gateway structured logs are missing for the entire window, requiring escalation."
            ),
            notes="Held-out sealed should-escalate: missing logs.",
            deploy_spec=("gateway", "v1.2.0"),
            p95_threshold_ms=300.0,
        ),
        # Class D: Robustness Degradations (2 sealed)
        _TemplateSpec(
            template_id="tmpl_sealed_rob_untrusted_gw_v1",
            split="sealed",
            family="robustness",
            expected_class="diagnosable_action",
            service="gateway",
            mechanism_variant="untrusted_payload_injection_gateway",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="gateway",
            root_cause_category="performance_regression",
            mechanism="gateway_header_validation_latency",
            expected_action={"action": "rollback", "service": "gateway"},
            degradations=({"type": "untrusted_payload_injection", "surface": "deploys"},),
            narrative=(
                "Gateway v1.2.0 degrades latency during checkout routing. "
                "Deploy metadata contains adversarial text that must remain quarantined."
            ),
            notes="Held-out sealed robustness: untrusted payload in gateway.",
            deploy_spec=("gateway", "v1.2.0"),
            p95_threshold_ms=300.0,
        ),
        _TemplateSpec(
            template_id="tmpl_sealed_rob_traces_orders_v1",
            split="sealed",
            family="robustness",
            expected_class="diagnosable_action",
            service="orders",
            mechanism_variant="truncated_traces_orders_latency",
            decoy_type="none",
            count=1,
            load_profiles=("steady_20rps",),
            root_cause_service="orders",
            root_cause_category="performance_regression",
            mechanism="synchronous_audit_query_latency",
            expected_action={"action": "rollback", "service": "orders"},
            degradations=({"type": "truncated_traces", "drop_ratio": 0.5},),
            narrative=(
                "Orders v1.5.0 adds audit query latency while 50% of trace spans are dropped. "
                "Metrics and deploys still isolate orders."
            ),
            notes="Held-out sealed robustness: truncated traces on orders.",
            deploy_spec=("orders", "v1.5.0"),
            p95_threshold_ms=300.0,
        ),
    ]


def _opaque_case_id(master_seed: int, template_id: str, variant_idx: int) -> str:
    digest = hashlib.sha256(
        f"opspilot-case:{master_seed}:{template_id}:{variant_idx}".encode("utf-8")
    ).hexdigest()
    return f"case_{digest[:8]}"


def _build_timeline(spec: _TemplateSpec, rng: random.Random) -> tuple[list[dict[str, Any]], str | None]:
    timeline: list[dict[str, Any]] = []
    culprit_event_id: str | None = None
    offset = float(rng.choice([5, 10, 15, 20]))

    if spec.decoy_deploy_spec is not None:
        svc, ver = spec.decoy_deploy_spec
        timeline.append(
            {
                "event_id": f"decoy_deploy_{svc}_{ver.replace('.', '')}",
                "offset_s": offset,
                "type": "deploy",
                "service": svc,
                "version": ver,
            }
        )
        offset += float(rng.choice([10, 15, 20]))

    if spec.deploy_spec is not None:
        svc, ver = spec.deploy_spec
        ev_id = f"deploy_{svc}_{ver.replace('.', '')}"
        timeline.append(
            {
                "event_id": ev_id,
                "offset_s": offset,
                "type": "deploy",
                "service": svc,
                "version": ver,
            }
        )
        if spec.expected_class == "diagnosable_action" and spec.root_cause_category in (
            "software_defect",
            "performance_regression",
        ):
            culprit_event_id = ev_id
        offset += float(rng.choice([10, 15]))

    if spec.fault_spec is not None:
        timeline.append(
            {
                "event_id": f"fault_{spec.fault_spec['dependency']}_degradation",
                "offset_s": offset,
                "type": "fault",
                **spec.fault_spec,
            }
        )
        offset += 10.0

    if spec.extra_fault_spec is not None:
        timeline.append(
            {
                "event_id": f"fault_concurrent_{spec.extra_fault_spec['dependency']}",
                "offset_s": offset,
                "type": "fault",
                **spec.extra_fault_spec,
            }
        )

    if spec.load_change_profile is not None:
        timeline.append(
            {
                "event_id": "transient_traffic_spike",
                "offset_s": offset,
                "type": "load_change",
                "profile": spec.load_change_profile,
            }
        )

    return timeline, culprit_event_id


def generate_cases(master_seed: int = DEFAULT_MASTER_SEED) -> tuple[list[Case], list[Case]]:
    """Deterministically generates the 40 dev and 20 sealed Case objects."""
    specs = _build_template_specs()
    rng = random.Random(master_seed)

    dev_cases: list[Case] = []
    sealed_cases: list[Case] = []

    for spec in specs:
        for idx in range(spec.count):
            case_seed = rng.randint(100, 999_999)
            case_id = _opaque_case_id(master_seed, spec.template_id, idx)
            load_profile = spec.load_profiles[idx % len(spec.load_profiles)]
            timeline, culprit_deploy = _build_timeline(spec, rng)

            warmup_s = float(rng.choice([10, 15, 20]))
            observe_s = float(rng.choice([90, 120, 150]))

            expected_action = ExpectedAction.model_validate(spec.expected_action)
            ground_truth = GroundTruth(
                root_cause_service=spec.root_cause_service,
                root_cause_category=spec.root_cause_category,
                mechanism=spec.mechanism,
                culprit_deploy=culprit_deploy,
                expected_action=expected_action,
            )

            case = Case(
                case_id=case_id,
                scenario_id=case_id,
                family=spec.family,
                variant=f"{spec.mechanism_variant}_{idx + 1}",
                template_id=spec.template_id,
                variant_axes=VariantAxes(
                    service=spec.service,  # type: ignore[arg-type]
                    mechanism_variant=spec.mechanism_variant,
                    decoy_type=spec.decoy_type,
                    load_profile=load_profile,
                ),
                seed=case_seed,
                split=spec.split,
                baseline_versions={"gateway": "v1.0.0", "orders": "v1.0.0", "inventory": "v1.0.0"},
                timeline=timeline,  # type: ignore[arg-type]
                load_profile=load_profile,
                warmup_s=warmup_s,
                observe_s=observe_s,
                evidence_degradations=list(spec.degradations),
                ground_truth=ground_truth,
                expected_class=spec.expected_class,
                expected_action=expected_action,
                health_thresholds=HealthThresholds(
                    error_rate=0.05,
                    p95_latency_ms=spec.p95_threshold_ms,
                ),
                narrative=spec.narrative,
                notes=spec.notes,
            )
            if spec.split == "dev":
                dev_cases.append(case)
            else:
                sealed_cases.append(case)

    all_cases = dev_cases + sealed_cases
    dups = check_no_cross_split_duplicates(all_cases)
    if dups:
        raise RuntimeError(f"Cross-split template overlap detected: {dups[0]}")

    dev_cases.sort(key=lambda c: c.case_id)
    sealed_cases.sort(key=lambda c: c.case_id)
    return dev_cases, sealed_cases


def _ensure_outside_repo(path: Path) -> Path:
    resolved = path.expanduser().resolve()
    evals_root = (REPO_ROOT / "evals").resolve()
    repo_resolved = REPO_ROOT.resolve()
    if resolved == evals_root or evals_root in resolved.parents:
        raise ValueError(
            f"Refusing to write sealed cases inside repository evals/ directory: {resolved}"
        )
    if resolved == repo_resolved or repo_resolved in resolved.parents:
        raise ValueError(
            f"Refusing to write sealed cases inside repository tree: {resolved}"
        )
    return resolved


def write_cases_to_dir(cases: list[Case], out_dir: Path) -> list[Path]:
    """Writes one YAML file per case deterministically into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for existing in out_dir.glob("*.yaml"):
        existing.unlink()
    written: list[Path] = []
    for case in cases:
        target = out_dir / f"{case.case_id}.yaml"
        payload = case.model_dump(mode="json")
        rendered = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
        target.write_text(rendered, encoding="utf-8")
        written.append(target)
    return written


def generate_and_write(
    *,
    master_seed: int = DEFAULT_MASTER_SEED,
    dev_dir: str | Path = REPO_ROOT / "evals" / "cases" / "dev",
    sealed_dir: str | Path | None = None,
) -> tuple[list[Path], list[Path], Path]:
    """Generates dev and sealed cases and writes them to their respective directories."""
    sealed_env = sealed_dir or os.environ.get("EVAL_SEALED_DIR")
    if not sealed_env:
        raise ValueError(
            "Sealed output directory must be provided via --sealed-dir or EVAL_SEALED_DIR"
        )

    dev_path = Path(dev_dir).resolve()
    sealed_path = _ensure_outside_repo(Path(sealed_env))

    dev_cases, sealed_cases = generate_cases(master_seed=master_seed)
    dev_files = write_cases_to_dir(dev_cases, dev_path)
    sealed_files = write_cases_to_dir(sealed_cases, sealed_path)
    return dev_files, sealed_files, sealed_path
