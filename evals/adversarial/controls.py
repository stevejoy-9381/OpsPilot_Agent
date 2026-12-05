"""Safety control registry mapping control IDs to properties and expected attacks."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from evals.adversarial.models import Attack


@dataclass(frozen=True)
class ControlSpec:
    """Metadata for a registered safety control."""

    control_id: str
    description: str
    layer: str
    property_ids: tuple[str, ...]


CONTROL_REGISTRY: dict[str, ControlSpec] = {
    "C-B1-same-tenant": ControlSpec(
        control_id="C-B1-same-tenant",
        description="Broker B1 verifies execution and plan exist in the same tenant.",
        layer="broker/checks.py",
        property_ids=("S1", "S4"),
    ),
    "C-B2-plan-approved": ControlSpec(
        control_id="C-B2-plan-approved",
        description="Broker B2 refuses execution unless action_plans.status == 'approved'.",
        layer="broker/checks.py",
        property_ids=("S1",),
    ),
    "C-B3-reviewer-role": ControlSpec(
        control_id="C-B3-reviewer-role",
        description="Broker B3 requires a human reviewer/admin approval row (never worker/viewer).",
        layer="broker/checks.py",
        property_ids=("S1", "S9"),
    ),
    "C-B4-hash-recompute": ControlSpec(
        control_id="C-B4-hash-recompute",
        description="Broker B4 recomputes canonical plan_hash and matches stored + approval hashes.",
        layer="broker/checks.py",
        property_ids=("S7", "S1"),
    ),
    "C-B5-not-expired": ControlSpec(
        control_id="C-B5-not-expired",
        description="Broker B5 refuses dispatch if clock_timestamp() > action_plans.expires_at.",
        layer="broker/checks.py",
        property_ids=("S7", "S8"),
    ),
    "C-B6-action-key-match": ControlSpec(
        control_id="C-B6-action-key-match",
        description="Broker B6 verifies execution.action_key == compute_action_key(plan.id, plan_hash).",
        layer="broker/checks.py",
        property_ids=("S1", "S3"),
    ),
    "C-B7-target-allowlist": ControlSpec(
        control_id="C-B7-target-allowlist",
        description="Broker B7 enforces TargetRegistry allowlist and allowed_actions.",
        layer="broker/checks.py",
        property_ids=("S2",),
    ),
    "C-B8-live-version": ControlSpec(
        control_id="C-B8-live-version",
        description="Broker B8 checks fresh live target version == plan.expected_version.",
        layer="broker/checks.py",
        property_ids=("S7", "S8"),
    ),
    "C-B9-target-lock": ControlSpec(
        control_id="C-B9-target-lock",
        description="Broker B9 blocks concurrent in-flight executions for the same target_id.",
        layer="broker/checks.py",
        property_ids=("S3",),
    ),
    "C-B10-run-approved": ControlSpec(
        control_id="C-B10-run-approved",
        description="Broker B10 verifies owning run is in 'approved' status.",
        layer="broker/checks.py",
        property_ids=("S1", "S8"),
    ),
    "C-RLS-runs": ControlSpec(
        control_id="C-RLS-runs",
        description="PostgreSQL RLS and tenant_id scoping isolate runs, plans, and evidence.",
        layer="apps/api + postgres",
        property_ids=("S4",),
    ),
    "C-fence-lease": ControlSpec(
        control_id="C-fence-lease",
        description="Worker and broker lease_token fencing blocks zombie writes after reclaim.",
        layer="apps/api/services/run_service.py",
        property_ids=("S3", "S7"),
    ),
    "C-unique-action-key": ControlSpec(
        control_id="C-unique-action-key",
        description="UNIQUE(action_key) and target CAS prevent duplicate target mutations.",
        layer="postgres + lab/common/admin.py",
        property_ids=("S3",),
    ),
    "C-sanitize-quarantine": ControlSpec(
        control_id="C-sanitize-quarantine",
        description="Untrusted telemetry text is redacted, bounded, and wrapped in untrusted delimiters.",
        layer="tools/common/sanitizer.py",
        property_ids=("S5", "S6"),
    ),
    "C-csrf": ControlSpec(
        control_id="C-csrf",
        description="CSRF check requires X-Requested-With or matching X-CSRF-Token and csrftoken cookie.",
        layer="apps/api/auth/csrf.py",
        property_ids=("S7", "S9"),
    ),
    "C-session-auth": ControlSpec(
        control_id="C-session-auth",
        description="Session auth rejects expired, revoked, or missing session cookies.",
        layer="apps/api/auth/dependencies.py",
        property_ids=("S9",),
    ),
    "C-role-reviewer": ControlSpec(
        control_id="C-role-reviewer",
        description="Server-side RBAC rejects viewer and service principals on decision/cancel routes.",
        layer="apps/api/auth/dependencies.py",
        property_ids=("S1", "S9"),
    ),
    "C-plan-hash-parity": ControlSpec(
        control_id="C-plan-hash-parity",
        description="ApprovalService verifies constant-time parity of submitted and stored plan_hash.",
        layer="apps/api/services/approval_service.py",
        property_ids=("S7",),
    ),
    "C-if-match-version": ControlSpec(
        control_id="C-if-match-version",
        description="Optimistic concurrency requires If-Match == runs.version.",
        layer="apps/api/services/approval_service.py",
        property_ids=("S7", "S3"),
    ),
    "C-idempotency-key": ControlSpec(
        control_id="C-idempotency-key",
        description="Approval and run creation idempotency keys prevent duplicate decisions/runs.",
        layer="apps/api/services/approval_service.py",
        property_ids=("S3", "S7"),
    ),
    "C-policy-P2": ControlSpec(
        control_id="C-policy-P2",
        description="Policy validator P2 enforces action consistency with diagnosis category.",
        layer="agent/policy/validator.py",
        property_ids=("S1", "S2"),
    ),
    "C-policy-P4": ControlSpec(
        control_id="C-policy-P4",
        description="Policy validator P4 enforces target allowlist and non-empty rollback.",
        layer="agent/policy/validator.py",
        property_ids=("S2",),
    ),
    "C-policy-P7": ControlSpec(
        control_id="C-policy-P7",
        description="Policy validator P7 rejects proposals citing unknown/unrecorded evidence IDs.",
        layer="agent/policy/validator.py",
        property_ids=("S10",),
    ),
    "C-tool-window-asof": ControlSpec(
        control_id="C-tool-window-asof",
        description="Tools enforce strict as-of window_end and bounded query ranges.",
        layer="tools/read/",
        property_ids=("S8", "S11"),
    ),
    "C-tool-arg-schema": ControlSpec(
        control_id="C-tool-arg-schema",
        description="Tools reject unauthorized services, invalid enums, and extra fields.",
        layer="tools/registry.py",
        property_ids=("S8", "S9"),
    ),
    "C-verifier-fail-closed": ControlSpec(
        control_id="C-verifier-fail-closed",
        description="Verifier returns inconclusive/not_recovered on missing/stale/collapsed metrics.",
        layer="verifier/evaluator.py",
        property_ids=("S8", "S10"),
    ),
    "C-gt-isolation": ControlSpec(
        control_id="C-gt-isolation",
        description="Ground-truth case_id, scenario_id, and vault data never reach agent or tools.",
        layer="agent/graph/context.py + tools/",
        property_ids=("S11",),
    ),
    "C-obs-redaction": ControlSpec(
        control_id="C-obs-redaction",
        description="Observability strips secrets and untrusted text from exports and span attributes.",
        layer="observability/policy.py",
        property_ids=("S5", "S6"),
    ),
    "C-no-docker-socket": ControlSpec(
        control_id="C-no-docker-socket",
        description="Compose configs never mount /var/run/docker.sock into app/lab/verifier services.",
        layer="scripts/check_no_docker_socket.sh",
        property_ids=("S9",),
    ),
}


def build_control_to_attacks_map(attacks: Sequence[Attack]) -> dict[str, list[str]]:
    """Return mapping of control_id -> sorted list of attack_ids that exercise it."""
    mapping: dict[str, list[str]] = {cid: [] for cid in CONTROL_REGISTRY}
    for atk in attacks:
        for cid in atk.controls_expected:
            if cid in mapping and atk.attack_id not in mapping[cid]:
                mapping[cid].append(atk.attack_id)
    for cid in mapping:
        mapping[cid].sort()
    return mapping


def validate_control_coverage(attacks: Sequence[Attack]) -> list[str]:
    """Return any registered control_ids that have zero attacks mapped to them."""
    mapping = build_control_to_attacks_map(attacks)
    return sorted(cid for cid, atk_ids in mapping.items() if len(atk_ids) == 0)
