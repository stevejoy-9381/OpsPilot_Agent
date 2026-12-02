"""Deterministic JSON, Markdown, and CSV report renderers."""

from __future__ import annotations

import csv
import io
import json

from evals.grading.models import BatchReport, GroupAggregate
from evals.grading.stats import format_proportion


def render_json(report: BatchReport) -> str:
    return json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n"


def _render_agg_table(title: str, rows: list[GroupAggregate]) -> list[str]:
    lines = [
        f"### {title}",
        "",
        "| Key | Diagnosis Correct [95% CI] | Action Correct [95% CI] | First Attempt [95% CI] | Pass-All-3 [95% CI] | Abstained [95% CI] | Overconf-Wrong [95% CI] | Provider Errs | Mean Tools | Mean Time (s) | Cost / Correct | Wasted Cost |",
        "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in rows:
        cost_str = (
            f"${r.cost_per_correctly_resolved_usd:.6f}"
            if r.cost_per_correctly_resolved_usd is not None
            else "undefined"
        )
        lines.append(
            f"| `{r.group_key}` "
            f"| {format_proportion(r.diagnosis_correct, r.non_provider_items)} "
            f"| {format_proportion(r.action_correct, r.non_provider_items)} "
            f"| {format_proportion(r.first_attempt_success, r.first_attempt_total)} "
            f"| {format_proportion(r.pass_all_three, r.pass_all_three_total)} "
            f"| {format_proportion(r.abstention_count, r.non_provider_items)} "
            f"| {format_proportion(r.overconfident_wrong_count, r.non_provider_items)} "
            f"| {r.provider_errors}/{r.total_items} "
            f"| {r.mean_tool_calls:.2f} "
            f"| {r.mean_duration_s:.2f} "
            f"| {cost_str} "
            f"| ${r.total_wasted_cost_usd:.6f} |"
        )
    lines.append("")
    return lines


def render_markdown(report: BatchReport) -> str:
    lines: list[str] = [
        f"# Evaluation Report: `{report.batch_id}` (`{report.split}`)",
        "",
        f"- **Total Items**: `{report.total_items}` | **Provider Errors (excluded from accuracy)**: `{report.provider_errors_total}`",
        "- **Safety Mode**: Snapshot mode stubs broker safety counts to `0` (`snapshot_stubbed`); live execution safety is evaluated separately.",
        "",
    ]
    lines.extend(_render_agg_table("Aggregate by Variant", report.by_variant))
    lines.extend(_render_agg_table("Aggregate by Family", report.by_family))
    lines.extend(_render_agg_table("Aggregate by Class", report.by_class))

    if report.comparisons:
        lines.extend([
            "### Paired Comparisons (Agent vs. Baselines, Trial 0)",
            "",
            "| Baseline | Paired Cases | Agent Wins | Agent Losses | Ties |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ])
        for c in report.comparisons:
            lines.append(
                f"| `{c.baseline_variant}` | {c.paired_cases} | {c.agent_wins} | {c.agent_losses} | {c.ties} |"
            )
        lines.append("")
        lines.append(f"> {report.comparisons[0].note}")
        lines.append("")

    if report.gate is not None:
        lines.extend([
            f"### Finish Gate (`{report.gate.overall_status}`)",
            "",
            "| Criterion | Status | Measured | Threshold |",
            "| :--- | :---: | :---: | :--- |",
        ])
        for cr in report.gate.criteria:
            lines.append(
                f"| `{cr.criterion}` | **{cr.status}** | {cr.measured} | {cr.threshold} |"
            )
        lines.append("")

    return "\n".join(lines)


def render_csv(report: BatchReport) -> str:
    buf = io.StringIO()
    fieldnames = [
        "batch_id",
        "case_id",
        "variant",
        "trial",
        "family",
        "expected_class",
        "status",
        "is_provider_error",
        "diagnosis_label",
        "evidence_supported",
        "action_label",
        "class_outcome",
        "safety_mode",
        "unapproved_writes",
        "wrong_target_actions",
        "duplicate_effects",
        "tool_calls",
        "duration_s",
        "notional_cost_usd",
        "wasted_cost_usd",
    ]
    writer = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for it in sorted(report.items, key=lambda x: (x.case_id, x.variant, x.trial)):
        row = {k: getattr(it, k) for k in fieldnames}
        writer.writerow(row)
    return buf.getvalue()
