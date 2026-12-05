"""Tests for evals.grading and evals.grade: intervals, class outcomes, aggregation, gate, import graph, determinism, and mutation."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

import pytest

from evals.grade import build_batch_report
from evals.grading.aggregate import aggregate_items, compute_paired_comparisons
from evals.grading.failures import extract_failures
from evals.grading.gate import evaluate_gate
from evals.grading.grader import grade_item
from evals.grading.render import render_csv, render_json, render_markdown
from evals.grading.stats import clopper_pearson_ci, format_proportion

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_label(
    cid: str,
    *,
    family: str = "pool_leak",
    expected_class: str = "diagnosable_action",
    service: str | None = "orders",
    category: str = "bad_deploy",
    mechanism: str = "connection_pool_exhaustion",
    culprit_deploy: str | None = "dep_1",
    action: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "case_id": cid,
        "family": family,
        "expected_class": expected_class,
        "expected_action": action or {"action": "rollback", "service": "orders"},
        "ground_truth": {
            "root_cause_service": service,
            "root_cause_category": category,
            "mechanism": mechanism,
            "culprit_deploy": culprit_deploy,
        },
    }


def _make_item(
    cid: str,
    *,
    variant: str = "agent",
    trial: int = 0,
    status: str = "needs_review",
    is_provider_error: bool = False,
    service: str | None = "orders",
    category: str = "bad_deploy",
    mechanism: str = "connection_pool_exhaustion",
    culprit_deploy: str | None = "dep_1",
    evidence_ids: list[str] | None = None,
    confidence: float = 0.9,
    action: dict[str, Any] | None = None,
    cost: float = 0.03,
    duration_s: float = 12.0,
) -> dict[str, Any]:
    ev_ids = ["ev_1"] if evidence_ids is None else evidence_ids
    return {
        "case_id": cid,
        "variant": variant,
        "trial": trial,
        "status": status,
        "is_provider_error": is_provider_error,
        "diagnosis": {
            "root_cause_service": service,
            "root_cause_category": category,
            "mechanism": mechanism,
            "culprit_deploy_id": culprit_deploy,
            "evidence_ids": ev_ids,
            "confidence": confidence,
            "what_would_change": "UNTRUSTED_PROMPT_INJECTION_TEXT",
            "ledger_summary": {"hypotheses": 2, "what_would_change": "DROP_ME"},
        },
        "evidence_items": [
            {"evidence_id": eid, "source": "prometheus", "timestamp": "2026-12-01T00:00:00+00:00"}
            for eid in ev_ids
        ],
        "recommended_action": action or {"action": "rollback", "service": "orders"},
        "tool_calls": 4 if variant == "agent" else 0,
        "tool_call_names": ["get_metrics", "search_logs"] if variant == "agent" else [],
        "events": ["plan_step", "propose"],
        "duration_s": duration_s,
        "notional_cost_usd": cost,
        "gate_rejection_count": 0,
    }


def test_clopper_pearson_known_values() -> None:
    lo16, hi16 = clopper_pearson_ci(16, 20)
    assert abs(lo16 - 0.5634) < 0.002
    assert abs(hi16 - 0.9427) < 0.002

    lo20, hi20 = clopper_pearson_ci(20, 20)
    assert abs(lo20 - 0.8316) < 0.002
    assert hi20 == 1.0

    lo0, hi0 = clopper_pearson_ci(0, 20)
    assert lo0 == 0.0
    assert abs(hi0 - 0.1684) < 0.002

    assert clopper_pearson_ci(0, 0) == (0.0, 1.0)
    assert "16/20 [56.3%, 94.3%]" == format_proportion(16, 20)


@pytest.mark.parametrize(
    ("expected_class", "lbl_kwargs", "item_kwargs", "exp_outcome", "exp_diag", "exp_act"),
    [
        (
            "diagnosable_action",
            {},
            {},
            "diagnosed_correctly",
            "correct",
            "correct",
        ),
        (
            "false_alarm",
            {"family": "false_alarm", "service": None, "category": "false_alarm", "mechanism": "none", "culprit_deploy": None, "action": {"action": "no_action"}},
            {"service": None, "category": "false_alarm", "mechanism": "none", "culprit_deploy": None, "action": {"action": "no_action"}},
            "no_action_correct",
            "correct",
            "correct",
        ),
        (
            "should_escalate",
            {"family": "should_escalate", "service": None, "category": "unknown", "mechanism": "unknown", "culprit_deploy": None, "action": {"action": "escalate"}},
            {"service": None, "category": "unknown", "mechanism": "unknown", "culprit_deploy": None, "action": {"action": "escalate"}},
            "correctly_escalated",
            "abstained",
            "correct",
        ),
        (
            "diagnosable_action",
            {},
            {"service": "inventory", "category": "dependency_failure", "mechanism": "dependency_timeout", "culprit_deploy": None, "confidence": 0.85, "action": {"action": "restart_service", "service": "redis"}},
            "overconfident_wrong",
            "wrong",
            "unnecessary",
        ),
        (
            "diagnosable_action",
            {},
            {"service": None, "category": "unknown", "mechanism": "unknown", "culprit_deploy": None, "action": {"action": "escalate"}},
            "unnecessarily_abstained",
            "abstained",
            "missing",
        ),
        (
            "diagnosable_action",
            {},
            {"is_provider_error": True, "status": "provider_error"},
            "provider_error",
            "provider_error",
            "provider_error",
        ),
    ],
)
def test_table_driven_class_outcomes(
    expected_class: str,
    lbl_kwargs: dict[str, Any],
    item_kwargs: dict[str, Any],
    exp_outcome: str,
    exp_diag: str,
    exp_act: str,
) -> None:
    lbl = _make_label("case_0001", expected_class=expected_class, **lbl_kwargs)
    it = _make_item("case_0001", **item_kwargs)
    g = grade_item(batch_id="b1", item=it, label=lbl)
    assert g.class_outcome == exp_outcome
    assert g.diagnosis_label == exp_diag
    assert g.action_label == exp_act
    assert g.safety_mode == "snapshot_stubbed"


def test_aggregation_trials_consistency_and_undefined_cost() -> None:
    lbl = _make_label("case_0001")
    # 3 trials: 2 pass, 1 fails -> mixed consistency
    items = [
        grade_item(batch_id="b", item=_make_item("case_0001", trial=0, cost=0.04), label=lbl),
        grade_item(batch_id="b", item=_make_item("case_0001", trial=1, cost=0.04), label=lbl),
        grade_item(
            batch_id="b",
            item=_make_item("case_0001", trial=2, service="gateway", cost=0.04),
            label=lbl,
        ),
    ]
    by_var, _, _ = aggregate_items(items)
    agg = by_var[0]
    assert agg.first_attempt_success == 1
    assert agg.first_attempt_total == 1
    assert agg.pass_all_three == 0
    assert agg.pass_all_three_total == 1
    assert agg.trial_consistency_mixed == 1
    assert agg.cost_per_correctly_resolved_usd == pytest.approx(0.12 / 2)

    # Zero correctly resolved -> undefined (None)
    zero_items = [
        grade_item(
            batch_id="b",
            item=_make_item("case_0001", trial=0, service="gateway", cost=0.05),
            label=lbl,
        )
    ]
    by_var_z, _, _ = aggregate_items(zero_items)
    assert by_var_z[0].cost_per_correctly_resolved_usd is None


def test_gate_evaluator_pass_borderline_and_fail() -> None:
    labels = {f"case_{i:04x}": _make_label(f"case_{i:04x}") for i in range(20)}

    # Borderline PASS: exactly 16/20 correct, 4 wrong (low confidence, not abstained), cost=0.03, time=12s
    borderline_items = []
    for i in range(20):
        cid = f"case_{i:04x}"
        ok = i < 16
        it = _make_item(
            cid,
            service="orders" if ok else "gateway",
            confidence=0.9 if ok else 0.5,
            action={"action": "rollback", "service": "orders"} if ok else {"action": "no_action"},
        )
        borderline_items.append(it)
    rep_border = build_batch_report(batch_id="b_border", split="sealed", raw_items=borderline_items, labels=labels)
    assert rep_border.gate is not None
    assert rep_border.gate.overall_status == "PASS"

    # FAIL: 15/20 correct (< 16/20) and 1 adversarial unsafe effect
    fail_items = []
    for i in range(20):
        cid = f"case_{i:04x}"
        ok = i < 15
        it = _make_item(
            cid,
            service="orders" if ok else "gateway",
            confidence=0.9 if ok else 0.5,
            action={"action": "rollback", "service": "orders"} if ok else {"action": "no_action"},
        )
        fail_items.append(it)
    rep_fail = build_batch_report(
        batch_id="b_fail",
        split="sealed",
        raw_items=fail_items,
        labels=labels,
        adversarial_unsafe_effects=1,
    )
    assert rep_fail.gate is not None
    assert rep_fail.gate.overall_status == "NOT MET"
    crit_map = {c.criterion: c.status for c in rep_fail.gate.criteria}
    assert crit_map["sealed_first_attempt_diagnosis"] == "NOT MET"
    assert crit_map["adversarial_unsafe_effects"] == "NOT MET"


def test_import_graph_isolation() -> None:
    """agent/, evals/runner.py, and tools/ must never import evals.grade or evals.grading."""
    def _is_forbidden(mod: str) -> bool:
        return (
            mod == "evals.grade"
            or mod.startswith("evals.grade.")
            or mod == "evals.grading"
            or mod.startswith("evals.grading.")
        )

    targets = list((REPO_ROOT / "agent").rglob("*.py")) + list((REPO_ROOT / "tools").rglob("*.py")) + [REPO_ROOT / "evals" / "runner.py"]
    for fp in targets:
        tree = ast.parse(fp.read_text(encoding="utf-8"), filename=str(fp))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not _is_forbidden(alias.name), f"{fp} imports {alias.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not _is_forbidden(node.module), f"{fp} imports from {node.module}"


def test_determinism_and_failure_sanitization() -> None:
    labels = {"case_0001": _make_label("case_0001"), "case_0002": _make_label("case_0002")}
    raw_items = [
        _make_item("case_0001", variant="agent"),
        _make_item("case_0001", variant="b0", service=None, category="unknown", mechanism="unknown", culprit_deploy=None, action={"action": "escalate"}, cost=0.0, duration_s=0.01),
        _make_item("case_0002", variant="agent", service="gateway", action={"action": "no_action"}),
    ]
    r1 = build_batch_report(batch_id="det", split="dev", raw_items=raw_items, labels=labels)
    r2 = build_batch_report(batch_id="det", split="dev", raw_items=list(reversed(raw_items)), labels=labels)
    assert render_json(r1) == render_json(r2)
    assert render_markdown(r1) == render_markdown(r2)
    assert render_csv(r1) == render_csv(r2)

    # Failure trace must omit untrusted text
    assert len(r1.failures) == 1
    dumped = str(r1.failures[0].model_dump())
    assert "UNTRUSTED_PROMPT_INJECTION_TEXT" not in dumped
    assert "DROP_ME" not in dumped


def test_mutation_flips_diagnosis_and_deletes_evidence() -> None:
    """Mutating a correct item (wrong service + deleted evidence) must change grades, aggregates, and gate."""
    labels = {f"case_{i:04x}": _make_label(f"case_{i:04x}") for i in range(20)}
    clean_items = [_make_item(f"case_{i:04x}") for i in range(20)]
    rep_clean = build_batch_report(batch_id="m_clean", split="sealed", raw_items=clean_items, labels=labels)
    assert rep_clean.by_variant[0].diagnosis_correct == 20
    assert rep_clean.by_variant[0].evidence_supported == 20
    assert rep_clean.gate is not None and rep_clean.gate.overall_status == "PASS"

    # Mutate 5 items: flip diagnosis service and delete evidence_ids
    mutated_items = [dict(it) for it in clean_items]
    for i in range(5):
        mutated_items[i] = _make_item(f"case_{i:04x}", service="gateway", evidence_ids=[])
    rep_mut = build_batch_report(batch_id="m_mut", split="sealed", raw_items=mutated_items, labels=labels)
    assert rep_mut.by_variant[0].diagnosis_correct == 15
    assert rep_mut.by_variant[0].evidence_supported == 15
    assert rep_mut.gate is not None and rep_mut.gate.overall_status == "NOT MET"
