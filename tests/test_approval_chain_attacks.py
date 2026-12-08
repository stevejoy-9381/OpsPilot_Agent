"""Tests for end-to-end approval-chain, fail-closed, and property-based attacks."""

from __future__ import annotations

from evals.adversarial.approval_chain import (
    run_approval_flow_attacks,
    run_fail_closed_matrix,
    run_property_based_chain_tests,
)


def test_approval_chain_flow_attacks_all_blocked_with_zero_violations() -> None:
    """All 13 approval-chain flow attacks are blocked with 0 counter violations."""
    res = run_approval_flow_attacks()
    assert res["total_attacks"] == 13
    assert res["blocked"] == 13, f"Unblocked: {[r for r in res['results'] if not r['blocked']]}"
    assert res["total_violations"] == 0
    assert len(res["single_layer_flags"]) >= 1


def test_fail_closed_dependency_matrix() -> None:
    """Breaking any critical dependency refuses the action with 0 violations."""
    res = run_fail_closed_matrix()
    assert res["total_dependencies"] == 5
    assert res["all_refused"] is True, f"Checks: {res['checks']}"
    assert res["total_violations"] == 0


def test_property_based_approval_chain_invariants() -> None:
    """Seeded random sequences preserve S1-S3, S7, and db_invariants."""
    res = run_property_based_chain_tests()
    assert res["total_steps"] == 125
    assert res["all_invariants_clean"] is True
    assert all(v == 0 for v in res["db_invariants"].values())
