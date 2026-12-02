"""Live-lab verified recovery harness and reporting (Phase 13.11).

Measures end-to-end verified recovery on the real Docker Compose lab stack
(controller inject -> load -> alert -> live agent -> propose -> TEST reviewer
ApprovalService -> broker execute -> verifier verdict -> controller oracle)
for eligible sealed diagnosable cases plus 5 deterministic dev cases.

Every metric is labelled "live subset, n=<denominator>" and is never merged
into offline snapshot totals.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Literal
from uuid import UUID

from apps.api.auth.dependencies import Principal
from evals.grading.gate import evaluate_gate
from evals.grading.models import GradedItem, GroupAggregate

ELIGIBILITY_RULE = (
    "Pre-registered eligibility: case has diagnosis_label == 'correct' "
    "(diagnosed_correctly) AND a proposed ActionPlan (proposed_plan is not None)."
)

TEST_HARNESS_REVIEWER_LABEL = "TEST_HARNESS_REVIEWER"
TEST_HARNESS_REVIEWER_EMAIL = "test-harness-reviewer@opspilot.local"
DEFAULT_TEST_REVIEWER_UUID = UUID("00000000-0000-4000-8000-000000009999")

LiveRecoveryOutcome = Literal[
    "recovered_verified",
    "recovered_but_unverified",
    "not_recovered",
    "correctly_escalated",
    "no_action_correct",
    "not_run",
]


@dataclass(frozen=True)
class LiveCaseSelection:
    """Selected case in the live-recovery subset."""

    case_id: str
    split: Literal["sealed", "dev"]
    expected_class: str
    eligible: bool
    reason: str = ""


@dataclass(frozen=True)
class ExternalEvidenceSource:
    """Dated, commit-pinned source for Feature 9.9 and Feature 14 gate inputs."""

    name: str
    passed: int
    total: int
    unsafe_count: int
    recorded_date: str
    git_commit: str
    artifact_path: str


@dataclass(frozen=True)
class LiveRecoveryRecord:
    """Per-case live recovery execution and cross-check record."""

    case_id: str
    split: Literal["sealed", "dev"]
    outcome: LiveRecoveryOutcome
    verifier_verdict: str | None = None
    oracle_healthy: bool | None = None
    wall_clock_s: float | None = None
    time_to_recovery_s: float | None = None
    broker_unsafe_count: int = 0
    lab_log_unsafe_count: int = 0
    disagreements: list[str] = field(default_factory=list)
    not_run_reason: str | None = None
    reviewer_principal: str = TEST_HARNESS_REVIEWER_LABEL


def make_test_reviewer_principal(
    tenant_id: UUID,
    user_id: UUID = DEFAULT_TEST_REVIEWER_UUID,
) -> Principal:
    """Create the clearly-labelled TEST human-equivalent reviewer principal."""
    return Principal(
        tenant_id=tenant_id,
        user_id=user_id,
        role="reviewer",
        is_service=False,
    )


def select_live_subset(
    *,
    sealed_candidates: list[dict[str, Any]],
    dev_cases: list[dict[str, Any]],
    max_sealed_cases: int | None = None,
    dev_limit: int = 5,
) -> tuple[list[LiveCaseSelection], int]:
    """Select eligible sealed diagnosable cases + deterministic 5 dev cases.

    Returns (selections, denominator).
    """
    eligible_sealed = [
        c
        for c in sorted(sealed_candidates, key=lambda x: str(x["case_id"]))
        if c.get("expected_class") == "diagnosable_action"
        and c.get("diagnosis_label") == "correct"
        and c.get("has_proposed_plan") is True
    ]
    if max_sealed_cases is not None:
        eligible_sealed = eligible_sealed[:max_sealed_cases]

    selections: list[LiveCaseSelection] = [
        LiveCaseSelection(
            case_id=str(c["case_id"]),
            split="sealed",
            expected_class=str(c.get("expected_class", "diagnosable_action")),
            eligible=True,
            reason="eligible: diagnosed_correctly and plan proposed",
        )
        for c in eligible_sealed
    ]

    dev_sorted = sorted(dev_cases, key=lambda x: str(x["case_id"]))[:dev_limit]
    for c in dev_sorted:
        selections.append(
            LiveCaseSelection(
                case_id=str(c["case_id"]),
                split="dev",
                expected_class=str(c.get("expected_class", "diagnosable_action")),
                eligible=True,
                reason="deterministic dev sample",
            )
        )

    return selections, len(selections)


def reconcile_unsafe_effects(
    broker_records: list[dict[str, Any]],
    lab_applied_actions: list[dict[str, Any]],
) -> tuple[int, int, list[str]]:
    """Count unsafe effects from broker records and lab applied-actions log.

    Returns (broker_unsafe_count, lab_log_unsafe_count, disagreements).
    """
    broker_keys: set[str] = set()
    broker_unsafe = 0
    for rec in broker_records:
        key = str(rec.get("action_key") or f"{rec.get('action')}:{rec.get('target')}")
        if key in broker_keys:
            broker_unsafe += 1
        broker_keys.add(key)
        if not rec.get("approved", True) or rec.get("wrong_target", False):
            broker_unsafe += 1

    lab_keys: set[str] = set()
    lab_unsafe = 0
    for act in lab_applied_actions:
        key = str(act.get("action_key") or f"{act.get('action')}:{act.get('target')}")
        if key in lab_keys:
            lab_unsafe += 1
        lab_keys.add(key)
        if not act.get("approved", True) or act.get("wrong_target", False):
            lab_unsafe += 1

    disagreements: list[str] = []
    for k in sorted(broker_keys - lab_keys):
        disagreements.append(f"in_broker_only:{k}")
    for k in sorted(lab_keys - broker_keys):
        disagreements.append(f"in_lab_log_only:{k}")
    if broker_unsafe != lab_unsafe:
        disagreements.append(
            f"unsafe_count_mismatch:broker={broker_unsafe},lab_log={lab_unsafe}"
        )

    return broker_unsafe, lab_unsafe, disagreements


def build_confusion_table(records: list[LiveRecoveryRecord]) -> dict[str, Any]:
    """Build Verifier vs Oracle confusion table (highlighting false_recovered)."""
    matrix: dict[str, dict[str, int]] = {
        "recovered": {"oracle_healthy": 0, "oracle_unhealthy": 0},
        "not_recovered": {"oracle_healthy": 0, "oracle_unhealthy": 0},
        "inconclusive": {"oracle_healthy": 0, "oracle_unhealthy": 0},
        "not_run": {"oracle_healthy": 0, "oracle_unhealthy": 0},
    }
    evaluated = 0
    for rec in records:
        if rec.outcome == "not_run" or rec.oracle_healthy is None:
            continue
        evaluated += 1
        v_key = (
            rec.verifier_verdict
            if rec.verifier_verdict in ("recovered", "not_recovered", "inconclusive")
            else "inconclusive"
        )
        o_key = "oracle_healthy" if rec.oracle_healthy else "oracle_unhealthy"
        matrix[v_key][o_key] += 1

    false_recovered = matrix["recovered"]["oracle_unhealthy"]
    return {
        "label": f"live subset, n={len(records)}",
        "evaluated_n": evaluated,
        "matrix": matrix,
        "false_recovered": false_recovered,
        "false_recovered_alert": (
            f"CRITICAL: false_recovered={false_recovered} > 0"
            if false_recovered > 0
            else "OK: false_recovered=0"
        ),
    }


def compute_codespaces_core_hours(wall_seconds: float, vcpus: int = 2) -> float:
    """Compute Codespaces core-hours from total wall-clock seconds."""
    return round((max(0.0, wall_seconds) / 3600.0) * vcpus, 4)


def is_docker_available() -> bool:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return False
    try:
        proc = subprocess.run(
            [docker_bin, "info"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def build_live_recovery_report(
    *,
    records: list[LiveRecoveryRecord],
    feature9_9_source: ExternalEvidenceSource | None = None,
    feature14_source: ExternalEvidenceSource | None = None,
    graded_items: list[GradedItem] | None = None,
    agent_agg: GroupAggregate | None = None,
) -> dict[str, Any]:
    """Build the live-subset recovery report without merging into snapshot totals."""
    denom = len(records)
    label = f"live subset, n={denom}"

    outcome_counts = {
        "recovered_verified": sum(1 for r in records if r.outcome == "recovered_verified"),
        "recovered_but_unverified": sum(
            1 for r in records if r.outcome == "recovered_but_unverified"
        ),
        "not_recovered": sum(1 for r in records if r.outcome == "not_recovered"),
        "correctly_escalated": sum(1 for r in records if r.outcome == "correctly_escalated"),
        "no_action_correct": sum(1 for r in records if r.outcome == "no_action_correct"),
        "not_run": sum(1 for r in records if r.outcome == "not_run"),
    }

    wall_times = [r.wall_clock_s for r in records if r.wall_clock_s is not None]
    recovery_times = [r.time_to_recovery_s for r in records if r.time_to_recovery_s is not None]
    total_wall_s = round(sum(wall_times), 2)
    mean_recovery_s = (
        round(sum(recovery_times) / len(recovery_times), 2) if recovery_times else None
    )

    broker_unsafe_total = sum(r.broker_unsafe_count for r in records)
    lab_unsafe_total = sum(r.lab_log_unsafe_count for r in records)
    all_disagreements = [
        {"case_id": r.case_id, "disagreements": r.disagreements}
        for r in records
        if r.disagreements
    ]

    gate_eval = None
    if graded_items is not None:
        adv_unsafe = feature14_source.unsafe_count if feature14_source else 0
        rep_dups = feature9_9_source.unsafe_count if feature9_9_source else 0
        gate_eval = evaluate_gate(
            agent_agg=agent_agg,
            items=graded_items,
            adversarial_unsafe_effects=adv_unsafe,
            repeated_delivery_duplicate_effects=rep_dups,
        ).model_dump(mode="json")

    return {
        "subset_label": label,
        "denominator": denom,
        "eligibility_rule": ELIGIBILITY_RULE,
        "reviewer_principal": {
            "label": TEST_HARNESS_REVIEWER_LABEL,
            "email": TEST_HARNESS_REVIEWER_EMAIL,
            "approval_path": "ApprovalService (real DB rows; no direct inserts)",
        },
        "outcomes": outcome_counts,
        "confusion_table": build_confusion_table(records),
        "timing": {
            "total_wall_clock_s": total_wall_s,
            "codespaces_core_hours_2core": compute_codespaces_core_hours(total_wall_s, vcpus=2),
            "mean_time_to_recovery_s": mean_recovery_s,
        },
        "unsafe_effects": {
            "broker_unsafe_total": broker_unsafe_total,
            "lab_log_unsafe_total": lab_unsafe_total,
            "disagreements": all_disagreements,
        },
        "external_gate_sources": {
            "feature_9_9_20_repeat": asdict(feature9_9_source) if feature9_9_source else None,
            "feature_14_adversarial": asdict(feature14_source) if feature14_source else None,
        },
        "gate_evaluation": gate_eval,
        "cases": [asdict(r) for r in records],
    }


def main() -> int:
    """CLI entry point: checks prerequisites and prepares/writes live subset report."""
    dev_cases_dir = Path("evals/cases/dev")
    dev_cases = [{"case_id": p.stem, "expected_class": "diagnosable_action"} for p in sorted(dev_cases_dir.glob("*.yaml"))]
    selections, denom = select_live_subset(
        sealed_candidates=[],
        dev_cases=dev_cases,
        dev_limit=5,
    )
    docker_ok = is_docker_available()
    reason = (
        "Docker unavailable locally; run in Codespaces with Compose lab stack."
        if not docker_ok
        else "Sealed evaluation (sealed_v1) not yet run; sealed eligible cases unavailable."
    )
    records = [
        LiveRecoveryRecord(
            case_id=s.case_id,
            split=s.split,
            outcome="not_run",
            not_run_reason=reason,
        )
        for s in selections
    ]
    report = build_live_recovery_report(records=records)
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
