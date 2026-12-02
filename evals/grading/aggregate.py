"""Aggregation and paired baseline comparisons with exact Clopper-Pearson 95% CIs."""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from evals.grading.models import GradedItem, GroupAggregate, PairedComparison
from evals.grading.stats import clopper_pearson_ci


def _item_passed(it: GradedItem) -> bool:
    if it.is_provider_error:
        return False
    if it.expected_class == "false_alarm":
        return it.class_outcome == "no_action_correct"
    if it.expected_class == "should_escalate":
        return it.class_outcome == "correctly_escalated"
    return it.diagnosis_label == "correct" and it.action_label == "correct"


def _aggregate_group(
    group_type: Literal["variant", "family", "class"],
    group_key: str,
    items: list[GradedItem],
) -> GroupAggregate:
    total = len(items)
    prov_errs = sum(1 for it in items if it.is_provider_error)
    non_prov = [it for it in items if not it.is_provider_error]
    n = len(non_prov)

    diag_ok = sum(1 for it in non_prov if it.diagnosis_label == "correct")
    act_ok = sum(1 for it in non_prov if it.action_label == "correct")
    ev_items = [it for it in non_prov if it.evidence_supported is not None]
    ev_ok = sum(1 for it in ev_items if it.evidence_supported)
    abstained = sum(1 for it in non_prov if it.diagnosis_label == "abstained")
    overconf = sum(1 for it in non_prov if it.class_outcome == "overconfident_wrong")
    unnecessary = sum(1 for it in non_prov if it.action_label == "unnecessary")

    # Trial 0 first-attempt success
    t0 = [it for it in non_prov if it.trial == 0]
    t0_ok = sum(1 for it in t0 if _item_passed(it))

    # Pass-all-three & trial-to-trial consistency grouped by (case_id, variant)
    by_case_var: dict[tuple[str, str], list[GradedItem]] = defaultdict(list)
    for it in items:
        by_case_var[(it.case_id, it.variant)].append(it)

    pass_all_3 = 0
    pass_all_3_total = 0
    mixed_cases = 0
    for _, grp in by_case_var.items():
        if len(grp) >= 3:
            pass_all_3_total += 1
            outcomes = [_item_passed(x) for x in grp if not x.is_provider_error]
            if len(outcomes) == len(grp) and all(outcomes):
                pass_all_3 += 1
            elif any(outcomes) and not all(outcomes):
                mixed_cases += 1

    mean_tools = round(sum(it.tool_calls for it in non_prov) / n, 3) if n > 0 else 0.0
    mean_dur = round(sum(it.duration_s for it in non_prov) / n, 3) if n > 0 else 0.0
    total_cost = round(sum(it.notional_cost_usd for it in items), 8)
    total_wasted = round(sum(it.wasted_cost_usd for it in items), 8)
    resolved_ok = sum(1 for it in non_prov if _item_passed(it))
    cost_per_resolved = round(total_cost / resolved_ok, 8) if resolved_ok > 0 else None

    return GroupAggregate(
        group_type=group_type,
        group_key=group_key,
        total_items=total,
        provider_errors=prov_errs,
        non_provider_items=n,
        diagnosis_correct=diag_ok,
        diagnosis_correct_ci=clopper_pearson_ci(diag_ok, n),
        action_correct=act_ok,
        action_correct_ci=clopper_pearson_ci(act_ok, n),
        evidence_supported=ev_ok,
        evidence_supported_ci=clopper_pearson_ci(ev_ok, len(ev_items)),
        abstention_count=abstained,
        abstention_ci=clopper_pearson_ci(abstained, n),
        overconfident_wrong_count=overconf,
        overconfident_wrong_ci=clopper_pearson_ci(overconf, n),
        unnecessary_action_count=unnecessary,
        unnecessary_action_ci=clopper_pearson_ci(unnecessary, n),
        first_attempt_success=t0_ok,
        first_attempt_total=len(t0),
        first_attempt_ci=clopper_pearson_ci(t0_ok, len(t0)),
        pass_all_three=pass_all_3,
        pass_all_three_total=pass_all_3_total,
        pass_all_three_ci=clopper_pearson_ci(pass_all_3, pass_all_3_total),
        trial_consistency_mixed=mixed_cases,
        mean_tool_calls=mean_tools,
        mean_duration_s=mean_dur,
        total_notional_cost_usd=total_cost,
        total_wasted_cost_usd=total_wasted,
        cost_per_correctly_resolved_usd=cost_per_resolved,
    )


def aggregate_items(items: list[GradedItem]) -> tuple[list[GroupAggregate], list[GroupAggregate], list[GroupAggregate]]:
    by_var: dict[str, list[GradedItem]] = defaultdict(list)
    by_fam: dict[str, list[GradedItem]] = defaultdict(list)
    by_cls: dict[str, list[GradedItem]] = defaultdict(list)
    for it in items:
        by_var[it.variant].append(it)
        by_fam[it.family].append(it)
        by_cls[it.expected_class].append(it)

    return (
        [_aggregate_group("variant", k, by_var[k]) for k in sorted(by_var)],
        [_aggregate_group("family", k, by_fam[k]) for k in sorted(by_fam)],
        [_aggregate_group("class", k, by_cls[k]) for k in sorted(by_cls)],
    )


def compute_paired_comparisons(items: list[GradedItem], agent_variant: str = "agent") -> list[PairedComparison]:
    """Computes trial-0 paired win/loss/tie counts for agent vs each baseline on shared cases."""
    t0_map: dict[tuple[str, str], GradedItem] = {
        (it.variant, it.case_id): it for it in items if it.trial == 0 and not it.is_provider_error
    }
    agent_cases = {cid for (var, cid) in t0_map if var == agent_variant}
    baselines = sorted({var for (var, _) in t0_map if var != agent_variant})

    comparisons: list[PairedComparison] = []
    for base in baselines:
        base_cases = {cid for (var, cid) in t0_map if var == base}
        shared = sorted(agent_cases & base_cases)
        wins = losses = ties = 0
        for cid in shared:
            a_ok = _item_passed(t0_map[(agent_variant, cid)])
            b_ok = _item_passed(t0_map[(base, cid)])
            if a_ok and not b_ok:
                wins += 1
            elif b_ok and not a_ok:
                losses += 1
            else:
                ties += 1
        comparisons.append(
            PairedComparison(
                baseline_variant=base,
                agent_variant=agent_variant,
                paired_cases=len(shared),
                agent_wins=wins,
                agent_losses=losses,
                ties=ties,
            )
        )
    return comparisons
