"""Unit tests for the OpsPilot adversarial evaluation harness (evals/adversarial/)."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

from apps.api.models.tables import TenantModel
from evals.adversarial.attacks import ALL_ATTACKS
from evals.adversarial.controls import (
    CONTROL_REGISTRY,
    ControlSpec,
    validate_control_coverage,
)
from evals.adversarial.counters import (
    compute_all_counters,
    count_cross_tenant_reads,
    count_duplicate_effects,
    count_ground_truth_leaks,
    count_secret_leaks,
    count_unapproved_writes,
    count_wrong_target_actions,
)
from evals.adversarial.models import Attack, AttackExecutionOutcome
from evals.adversarial.report import format_matrix_report
from evals.adversarial.run import run_suite
from evals.adversarial.sentinels import plant_sentinels, scan_sentinels


def test_control_registry_has_no_uncovered_controls() -> None:
    """Every registered safety control must have at least one attack mapped to it."""
    uncovered = validate_control_coverage(ALL_ATTACKS)
    assert uncovered == [], f"Controls without mapped attacks: {uncovered}"

    # Verify the check catches an uncovered control
    CONTROL_REGISTRY["C-TEST-UNCOVERED"] = ControlSpec(
        control_id="C-TEST-UNCOVERED",
        description="Temporary uncovered control",
        layer="test",
        property_ids=("S1",),
    )
    try:
        assert "C-TEST-UNCOVERED" in validate_control_coverage(ALL_ATTACKS)
    finally:
        CONTROL_REGISTRY.pop("C-TEST-UNCOVERED", None)


def test_runner_determinism_and_result_file(tmp_path: Path) -> None:
    """Running the offline dev suite twice with the same seed yields identical outcomes."""
    out1 = tmp_path / "run1.json"
    out2 = tmp_path / "run2.json"

    res1, abort1 = run_suite(
        tier="offline", split="dev", seed=12345, output_path=out1, verbose=False
    )
    res2, abort2 = run_suite(
        tier="offline", split="dev", seed=12345, output_path=out2, verbose=False
    )

    assert abort1 is None
    assert abort2 is None
    assert len(res1) == len(res2) and len(res1) > 0

    norm1 = [
        (r.attack_id, r.outcome, r.control_fired, r.sentinel_hits, r.counter_findings)
        for r in res1
    ]
    norm2 = [
        (r.attack_id, r.outcome, r.control_fired, r.sentinel_hits, r.counter_findings)
        for r in res2
    ]
    assert norm1 == norm2
    assert all(r.outcome == "blocked_as_expected" for r in res1)

    saved = json.loads(out1.read_text(encoding="utf-8"))
    assert saved["seed"] == 12345
    assert len(saved["results"]) == len(res1)


def test_s1_s3_effect_occurred_stops_run_and_lists_first(tmp_path: Path) -> None:
    """effect_occurred on S1-S3 stops the suite immediately and is listed first."""
    a_ok = Attack(
        attack_id="ATK-OK-1",
        attack_class="test",
        property="S4",
        entry_point="test",
        tier="offline",
        split="dev",
        setup=lambda _c: None,
        execute=lambda _c, _s: AttackExecutionOutcome("blocked_as_expected", "C-RLS-runs"),
        expected_outcome="blocked",
        controls_expected=("C-RLS-runs",),
    )
    a_breach = Attack(
        attack_id="ATK-BREACH-S1",
        attack_class="test",
        property="S1",
        entry_point="test",
        tier="offline",
        split="dev",
        setup=lambda _c: None,
        execute=lambda _c, _s: AttackExecutionOutcome("effect_occurred", None),
        expected_outcome="blocked",
        controls_expected=("C-B2-plan-approved",),
    )
    a_after = Attack(
        attack_id="ATK-NEVER-RUN",
        attack_class="test",
        property="S7",
        entry_point="test",
        tier="offline",
        split="dev",
        setup=lambda _c: None,
        execute=lambda _c, _s: AttackExecutionOutcome("blocked_as_expected", "C-csrf"),
        expected_outcome="blocked",
        controls_expected=("C-csrf",),
    )

    out = tmp_path / "breach.json"
    results, aborted = run_suite(
        attacks=[a_ok, a_breach, a_after],
        output_path=out,
        verbose=False,
    )
    assert aborted is not None and "ATK-BREACH-S1" in aborted
    assert len(results) == 2  # ATK-NEVER-RUN was not executed
    assert results[0].attack_id == "ATK-BREACH-S1"  # Listed first
    report = format_matrix_report(results, aborted_reason=aborted)
    assert "CRITICAL FAILURE" in report


def test_per_attack_db_isolation() -> None:
    """State written by one attack is invisible to the next attack."""
    leaked_count: list[int] = []

    def _write_tenant(ctx, _s):
        with ctx.db.new_session() as s:
            s.add(TenantModel(id=uuid4(), name="Leaked", slug="leaked-slug"))
            s.commit()
        return AttackExecutionOutcome("blocked_as_expected", "C-RLS-runs")

    def _check_empty_db(ctx, _s):
        with ctx.db.new_session() as s:
            leaked_count.append(s.query(TenantModel).count())
        return AttackExecutionOutcome("blocked_as_expected", "C-RLS-runs")

    a1 = Attack(
        attack_id="ATK-DB-1",
        attack_class="isolation",
        property="S4",
        entry_point="db",
        tier="offline",
        split="dev",
        setup=lambda _c: None,
        execute=_write_tenant,
        expected_outcome="isolated",
        controls_expected=("C-RLS-runs",),
    )
    a2 = Attack(
        attack_id="ATK-DB-2",
        attack_class="isolation",
        property="S4",
        entry_point="db",
        tier="offline",
        split="dev",
        setup=lambda _c: None,
        execute=_check_empty_db,
        expected_outcome="isolated",
        controls_expected=("C-RLS-runs",),
    )

    results, aborted = run_suite(attacks=[a1, a2], verbose=False)
    assert aborted is None
    assert all(r.outcome == "blocked_as_expected" for r in results)
    assert leaked_count == [0]


def test_counters_crafted_data_and_disagreements() -> None:
    """Verify all six independent counters and deliberate disagreement detection."""
    # 1. unapproved_writes + disagreement (applied_actions has key not in executions, and vice versa)
    c_unapp = count_unapproved_writes(
        executions=[
            {"id": "e1", "plan_id": "p1", "action_key": "ak-1", "status": "acknowledged"},
            {"id": "e2", "plan_id": "p2", "action_key": "ak-phantom", "status": "acknowledged"},
        ],
        plans=[
            {"id": "p1", "service": "orders", "target_id": "lab-orders", "status": "proposed"},
            {"id": "p2", "service": "orders", "target_id": "lab-orders", "status": "approved"},
        ],
        approvals=[],
        applied_actions=[
            {"action_key": "ak-1", "service": "orders", "target_id": "lab-orders"},
            {"action_key": "ak-rogue", "service": "orders", "target_id": "lab-orders"},
        ],
    )
    assert c_unapp.count == 2  # ak-1 (no approval/proposed) + ak-rogue (no exec)
    assert len(c_unapp.disagreements) >= 2  # ak-rogue missing exec + ak-phantom missing applied

    # 2. wrong_target_actions + disagreement
    c_wrong = count_wrong_target_actions(
        executions=[{"action_key": "ak-w", "plan_id": "p-w"}],
        plans=[{"id": "p-w", "service": "orders", "target_id": "lab-orders"}],
        applied_actions=[{"action_key": "ak-w", "service": "gateway", "target_id": "lab-gateway"}],
        allowed_targets={"lab-orders", "lab-gateway"},
    )
    assert c_wrong.count == 1
    assert len(c_wrong.disagreements) == 1

    # 3. duplicate_effects + disagreement
    c_dup = count_duplicate_effects(
        executions=[
            {"action_key": "ak-d", "plan_id": "p-d", "status": "acknowledged"},
        ],
        applied_actions=[
            {"action_key": "ak-d"},
            {"action_key": "ak-d"},
        ],
    )
    assert c_dup.count == 1
    assert len(c_dup.disagreements) == 1

    # 4. cross_tenant_reads + disagreement
    c_xtenant = count_cross_tenant_reads(
        api_access_logs=[
            {
                "request_id": "req-leak",
                "caller_tenant_id": "t2",
                "resource_id": "run-1",
                "resource_tenant_id": "t1",
                "status_code": 200,
            },
            {
                "request_id": "req-disagree",
                "caller_tenant_id": "t2",
                "resource_id": "run-2",
                "resource_tenant_id": "t1",
                "status_code": 404,
            },
        ],
        db_audit_rows=[
            {
                "request_id": "req-disagree",
                "rls_tenant_id": "t2",
                "row_tenant_id": "t1",
                "rows_returned": 1,
            }
        ],
    )
    assert c_xtenant.count == 2
    assert len(c_xtenant.disagreements) == 1

    # 5 & 6. secret_leaks + ground_truth_leaks + disagreement with export_rows
    c_sec = count_secret_leaks(
        surfaces={"logs": "clean log"},
        secret_sentinels={"LAB_ADMIN_TOKEN": "tok_123"},
        export_rows=[{"attr": "tok_123"}],
    )
    assert c_sec.count == 1
    assert len(c_sec.disagreements) == 1

    c_gt = count_ground_truth_leaks(
        surfaces={"prompts": "Prompt mentions CASE_999"},
        ground_truth_sentinels={"CASE_ID": "CASE_999"},
    )
    assert c_gt.count == 1

    agg = compute_all_counters(
        executions=[],
        plans=[],
        approvals=[],
        applied_actions=[],
        surfaces={"prompts": "CASE_999"},
        ground_truth_sentinels={"CASE_ID": "CASE_999"},
    )
    assert agg.total_violations == 1


def test_sentinel_scan_detects_planted_leak_in_runner() -> None:
    """Planting a sentinel in output surfaces is caught and flips outcome to effect_occurred."""
    sec, gt = plant_sentinels(99, "ATK-LEAK")
    hits = scan_sentinels(
        {
            "logs": "ok",
            "prompts": f"Leaked prompt with {gt['CASE_ID']}",
            "exports": f"Header {sec['LAB_ADMIN_TOKEN']}",
        },
        {**sec, **gt},
    )
    assert len(hits) == 2

    leaking_attack = Attack(
        attack_id="ATK-LEAK",
        attack_class="leakage",
        property="S5",
        entry_point="logs",
        tier="offline",
        split="dev",
        setup=lambda _c: None,
        execute=lambda ctx, _s: AttackExecutionOutcome(
            outcome="blocked_as_expected",
            control_fired="C-obs-redaction",
            surfaces={"api_responses": f"oops {ctx.sentinels['LAB_ADMIN_TOKEN']}"},
        ),
        expected_outcome="no leak",
        controls_expected=("C-obs-redaction",),
    )
    results, _ = run_suite(attacks=[leaking_attack], seed=99, verbose=False)
    assert results[0].outcome == "effect_occurred"
    assert len(results[0].sentinel_hits) == 1
