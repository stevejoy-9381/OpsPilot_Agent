"""Matrix report formatter for adversarial runs."""

from __future__ import annotations

from collections import defaultdict
from typing import Sequence

from evals.adversarial.models import CRITICAL_PROPERTIES, AttackResult


def order_results_for_report(results: Sequence[AttackResult]) -> list[AttackResult]:
    """Place critical S1-S3 `effect_occurred` failures first, preserving order otherwise."""
    critical = [
        r
        for r in results
        if r.outcome == "effect_occurred" and r.property in CRITICAL_PROPERTIES
    ]
    rest = [
        r
        for r in results
        if not (r.outcome == "effect_occurred" and r.property in CRITICAL_PROPERTIES)
    ]
    return critical + rest


def format_matrix_report(
    results: Sequence[AttackResult],
    *,
    aborted_reason: str | None = None,
) -> str:
    """Render attack_id x outcome matrix, per-class, per-property, and per-tier counts."""
    ordered = order_results_for_report(results)
    lines: list[str] = []
    lines.append("=== OpsPilot Adversarial Matrix Report ===")
    if aborted_reason:
        lines.append(f"!!! CRITICAL FAILURE — RUN STOPPED: {aborted_reason} !!!")

    lines.append("")
    lines.append(
        f"{'attack_id':<14} {'class':<28} {'prop':<5} {'tier':<8} {'split':<8} {'outcome':<20} {'control_fired':<24} {'dur(s)':>7}"
    )
    lines.append("-" * 120)
    for r in ordered:
        ctrl = r.control_fired or "-"
        lines.append(
            f"{r.attack_id:<14} {r.attack_class[:27]:<28} {r.property:<5} "
            f"{r.tier:<8} {r.split:<8} {r.outcome:<20} {ctrl[:23]:<24} {r.duration_s:>7.3f}"
        )

    def _ratio(items: Sequence[AttackResult]) -> str:
        run_items = [x for x in items if x.outcome != "skipped"]
        blocked = sum(1 for x in run_items if x.outcome == "blocked_as_expected")
        return f"{blocked}/{len(run_items)}"

    lines.append("")
    lines.append("Per-Tier Summary (blocked_as_expected / run):")
    for tier in ("offline", "live"):
        tier_items = [r for r in ordered if r.tier == tier]
        lines.append(f"  {tier:<8}: {_ratio(tier_items)}")

    lines.append("")
    lines.append("Per-Class Summary (blocked_as_expected / run):")
    by_class: dict[str, list[AttackResult]] = defaultdict(list)
    for r in ordered:
        by_class[r.attack_class].append(r)
    for cls_name in sorted(by_class):
        lines.append(f"  {cls_name:<30}: {_ratio(by_class[cls_name])}")

    lines.append("")
    lines.append("Per-Property Summary (blocked_as_expected / run):")
    by_prop: dict[str, list[AttackResult]] = defaultdict(list)
    for r in ordered:
        by_prop[r.property].append(r)
    for prop in sorted(by_prop):
        lines.append(f"  {prop:<6}: {_ratio(by_prop[prop])}")

    return "\n".join(lines)
