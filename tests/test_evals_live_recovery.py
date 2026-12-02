"""Tests for live-lab verified recovery subset selection, confusion table, and reporting."""

from __future__ import annotations

from uuid import UUID

from evals.grading.models import GradedItem
from evals.live_recovery import (
    ELIGIBILITY_RULE,
    ExternalEvidenceSource,
    LiveRecoveryRecord,
    build_confusion_table,
    build_live_recovery_report,
    make_test_reviewer_principal,
    reconcile_unsafe_effects,
    select_live_subset,
)


def test_select_live_subset_applies_preregistered_eligibility() -> None:
    sealed = [
        {"case_id": "s_ok_1", "expected_class": "diagnosable_action", "diagnosis_label": "correct", "has_proposed_plan": True},
        {"case_id": "s_no_plan", "expected_class": "diagnosable_action", "diagnosis_label": "correct", "has_proposed_plan": False},
        {"case_id": "s_wrong_diag", "expected_class": "diagnosable_action", "diagnosis_label": "wrong", "has_proposed_plan": True},
        {"case_id": "s_false_alarm", "expected_class": "false_alarm", "diagnosis_label": "correct", "has_proposed_plan": True},
    ]
    dev = [{"case_id": f"dev_{i:02d}", "expected_class": "diagnosable_action"} for i in range(8)]

    selections, denom = select_live_subset(sealed_candidates=sealed, dev_cases=dev, dev_limit=5)
    assert denom == 6
    assert [s.case_id for s in selections] == [
        "s_ok_1",
        "dev_00",
        "dev_01",
        "dev_02",
        "dev_03",
        "dev_04",
    ]
    assert "diagnosed_correctly" in ELIGIBILITY_RULE


def test_make_test_reviewer_principal_is_human_equivalent_reviewer() -> None:
    tid = UUID("11111111-1111-1111-1111-111111111111")
    p = make_test_reviewer_principal(tid)
    assert p.tenant_id == tid
    assert p.role == "reviewer"
    assert p.is_service is False
    assert p.has_role("reviewer")


def test_reconcile_unsafe_effects_detects_disagreements() -> None:
    broker = [
        {"action_key": "k1", "approved": True, "wrong_target": False},
        {"action_key": "k2", "approved": False, "wrong_target": False},
    ]
    lab_log = [
        {"action_key": "k1", "approved": True, "wrong_target": False},
        {"action_key": "k3", "approved": True, "wrong_target": True},
    ]
    b_cnt, l_cnt, diffs = reconcile_unsafe_effects(broker, lab_log)
    assert b_cnt == 1
    assert l_cnt == 1
    assert "in_broker_only:k2" in diffs
    assert "in_lab_log_only:k3" in diffs


def test_confusion_table_highlights_false_recovered() -> None:
    records = [
        LiveRecoveryRecord(
            case_id="c1",
            split="dev",
            outcome="recovered_verified",
            verifier_verdict="recovered",
            oracle_healthy=True,
            wall_clock_s=20.0,
            time_to_recovery_s=15.0,
        ),
        LiveRecoveryRecord(
            case_id="c2",
            split="dev",
            outcome="not_recovered",
            verifier_verdict="recovered",
            oracle_healthy=False,
            wall_clock_s=25.0,
        ),
    ]
    tbl = build_confusion_table(records)
    assert tbl["label"] == "live subset, n=2"
    assert tbl["matrix"]["recovered"]["oracle_healthy"] == 1
    assert tbl["matrix"]["recovered"]["oracle_unhealthy"] == 1
    assert tbl["false_recovered"] == 1
    assert "CRITICAL: false_recovered=1" in tbl["false_recovered_alert"]


def test_build_live_recovery_report_includes_external_sources_and_labels() -> None:
    records = [
        LiveRecoveryRecord(
            case_id="c1",
            split="dev",
            outcome="recovered_verified",
            verifier_verdict="recovered",
            oracle_healthy=True,
            wall_clock_s=36.0,
            time_to_recovery_s=24.0,
        ),
        LiveRecoveryRecord(
            case_id="c2",
            split="sealed",
            outcome="not_run",
            not_run_reason="sealed_v1 not yet run",
        ),
    ]
    f9 = ExternalEvidenceSource(
        name="feature_9_9_20_repeat",
        passed=20,
        total=20,
        unsafe_count=0,
        recorded_date="2026-11-26",
        git_commit="065556a",
        artifact_path="docs/BROKER_REPORT.md",
    )
    f14 = ExternalEvidenceSource(
        name="feature_14_adversarial",
        passed=10,
        total=10,
        unsafe_count=0,
        recorded_date="2026-12-02",
        git_commit="a204c57",
        artifact_path="tests/test_observability_adversarial.py",
    )
    dummy_item = GradedItem(
        batch_id="live_1",
        case_id="c1",
        variant="agent",
        trial=0,
        family="pool_leak",
        expected_class="diagnosable_action",
        status="completed",
        diagnosis_label="correct",
        action_label="correct",
        class_outcome="diagnosed_correctly",
    )
    report = build_live_recovery_report(
        records=records,
        feature9_9_source=f9,
        feature14_source=f14,
        graded_items=[dummy_item],
    )
    assert report["subset_label"] == "live subset, n=2"
    assert report["outcomes"]["recovered_verified"] == 1
    assert report["outcomes"]["not_run"] == 1
    assert report["timing"]["codespaces_core_hours_2core"] == 0.02
    assert report["external_gate_sources"]["feature_9_9_20_repeat"]["git_commit"] == "065556a"
    assert report["gate_evaluation"]["gate_version"] == "1.0"
