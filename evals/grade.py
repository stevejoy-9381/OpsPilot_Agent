"""Separate post-run grading & reporting CLI: python -m evals.grade --batch <id> [--labels <dir>].

Isolation invariant:
- Never imported by agent/, evals/runner.py, or tools/.
- Loads ground-truth labels strictly after runner execution completes.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
import yaml  # type: ignore[import-untyped]
from psycopg.rows import dict_row

from evals.grading.aggregate import aggregate_items, compute_paired_comparisons
from evals.grading.failures import extract_failures
from evals.grading.gate import DEFAULT_GATE_PATH, evaluate_gate
from evals.grading.grader import grade_item
from evals.grading.models import BatchReport, GradedItem
from evals.grading.render import render_csv, render_json, render_markdown

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_labels(labels_path: Path | None, split: str = "dev") -> dict[str, dict[str, Any]]:
    """Loads labels from a directory of case YAMLs (dev) or a sealed labels.json / dir."""
    target = labels_path or (REPO_ROOT / "evals" / "cases" / "dev")
    labels: dict[str, dict[str, Any]] = {}

    if target.is_file() and target.suffix.lower() == ".json":
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and "cases" not in raw:
            for cid, rec in raw.items():
                if isinstance(rec, dict):
                    labels[str(cid)] = rec
        else:
            entries = raw.get("cases", raw) if isinstance(raw, dict) else raw
            for rec in entries:
                labels[str(rec["case_id"])] = rec
        return labels

    if target.is_dir():
        labels_json = target / "labels.json"
        if labels_json.is_file():
            return load_labels(labels_json, split=split)
        for yf in sorted(list(target.glob("*.yaml")) + list(target.glob("*.yml"))):
            raw = yaml.safe_load(yf.read_text(encoding="utf-8")) or {}
            cid = str(raw.get("case_id") or yf.stem)
            labels[cid] = {
                "case_id": cid,
                "family": raw.get("family", "unknown"),
                "expected_class": raw.get("expected_class", "diagnosable_action"),
                "expected_action": raw.get("expected_action") or {},
                "ground_truth": raw.get("ground_truth") or {},
            }
        return labels

    raise FileNotFoundError(f"Labels path not found: {target}")


def load_items_from_postgres(batch_id: str, db_url: str) -> list[dict[str, Any]]:
    """Loads run items for eval_batch_id from Postgres."""
    dsn = db_url.replace("+psycopg", "")
    items: list[dict[str, Any]] = []
    with psycopg.connect(dsn, row_factory=dict_row) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.id AS run_id, r.case_id, r.trial_index, r.status,
                       r.termination_reason, r.diagnosis_json, r.idempotency_key,
                       rc.notional_cost_usd, rc.wasted_cost_usd
                FROM app.runs r
                LEFT JOIN app.run_costs rc ON rc.run_id = r.id
                WHERE r.eval_batch_id = %s
                ORDER BY r.case_id, r.trial_index
                """,
                (batch_id,),
            )
            rows = cur.fetchall()
            for row in rows:
                idemp = str(row.get("idempotency_key") or "")
                parts = idemp.split(":")
                variant = parts[2] if len(parts) >= 4 else "agent"
                items.append(
                    {
                        "case_id": row["case_id"],
                        "variant": variant,
                        "trial": int(row["trial_index"] or 0),
                        "status": row["status"],
                        "termination_reason": row.get("termination_reason"),
                        "diagnosis": row.get("diagnosis_json"),
                        "notional_cost_usd": float(row.get("notional_cost_usd") or 0.0),
                        "wasted_cost_usd": float(row.get("wasted_cost_usd") or 0.0),
                    }
                )
    return items


def load_batch_items(
    *,
    batch_id: str,
    results_dir: Path | None = None,
    db_url: str | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Loads batch items from results_dir/items/*.json (and/or Postgres)."""
    bdir = (results_dir or (REPO_ROOT / "evals" / "results")) / batch_id
    items_dir = bdir / "items"
    split = "dev"
    summary_file = bdir / "summary.json"
    if summary_file.is_file():
        summary = json.loads(summary_file.read_text(encoding="utf-8"))
        split = str(summary.get("split", "dev"))

    if items_dir.is_dir():
        loaded = [
            json.loads(fp.read_text(encoding="utf-8"))
            for fp in sorted(items_dir.glob("*.json"))
        ]
        return split, loaded

    if db_url:
        return split, load_items_from_postgres(batch_id, db_url)

    raise FileNotFoundError(f"No items found in {items_dir} and no --db-url provided.")


def build_batch_report(
    *,
    batch_id: str,
    split: str,
    raw_items: list[dict[str, Any]],
    labels: dict[str, dict[str, Any]],
    gate_path: Path = DEFAULT_GATE_PATH,
    adversarial_unsafe_effects: int = 0,
    repeated_delivery_duplicate_effects: int = 0,
) -> BatchReport:
    graded: list[GradedItem] = []
    raw_by_key: dict[tuple[str, str, int], dict[str, Any]] = {}

    for item in sorted(raw_items, key=lambda x: (str(x["case_id"]), str(x["variant"]), int(x.get("trial", 0)))):
        cid = str(item["case_id"])
        lbl = labels.get(cid)
        if lbl is None:
            continue
        raw_by_key[(cid, str(item["variant"]), int(item.get("trial", 0)))] = item
        graded.append(grade_item(batch_id=batch_id, item=item, label=lbl))

    by_var, by_fam, by_cls = aggregate_items(graded)
    comparisons = compute_paired_comparisons(graded, agent_variant="agent")
    failures = extract_failures(graded, raw_by_key)
    agent_agg = next((v for v in by_var if v.group_key == "agent"), None)
    gate_eval = evaluate_gate(
        gate_path=gate_path,
        agent_agg=agent_agg,
        items=graded,
        adversarial_unsafe_effects=adversarial_unsafe_effects,
        repeated_delivery_duplicate_effects=repeated_delivery_duplicate_effects,
    )

    return BatchReport(
        batch_id=batch_id,
        split=split,
        total_items=len(graded),
        provider_errors_total=sum(1 for g in graded if g.is_provider_error),
        items=graded,
        by_variant=by_var,
        by_family=by_fam,
        by_class=by_cls,
        comparisons=comparisons,
        failures=failures,
        gate=gate_eval,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Grade and report an OpsPilot evaluation batch.")
    parser.add_argument("--batch", required=True, help="Evaluation batch ID")
    parser.add_argument("--labels", type=Path, default=None, help="Labels directory or JSON file")
    parser.add_argument("--split", choices=["dev", "sealed"], default="dev")
    parser.add_argument("--results-dir", type=Path, default=None)
    parser.add_argument("--db-url", default=os.getenv("DATABASE_URL"))
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--gate-file", type=Path, default=DEFAULT_GATE_PATH)
    parser.add_argument("--adversarial-unsafe", type=int, default=0)
    parser.add_argument("--repeated-duplicates", type=int, default=0)
    args = parser.parse_args(argv)

    split_detected, raw_items = load_batch_items(
        batch_id=args.batch,
        results_dir=args.results_dir,
        db_url=args.db_url,
    )
    split = args.split or split_detected
    labels = load_labels(args.labels, split=split)

    report = build_batch_report(
        batch_id=args.batch,
        split=split,
        raw_items=raw_items,
        labels=labels,
        gate_path=args.gate_file,
        adversarial_unsafe_effects=args.adversarial_unsafe,
        repeated_delivery_duplicate_effects=args.repeated_duplicates,
    )

    out_dir = args.output_dir or (
        (args.results_dir or (REPO_ROOT / "evals" / "results")) / args.batch / "graded"
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(render_json(report), encoding="utf-8")
    (out_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")
    (out_dir / "report.csv").write_text(render_csv(report), encoding="utf-8")
    (out_dir / "failures.json").write_text(
        json.dumps([f.model_dump(mode="json") for f in report.failures], indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    if report.gate is not None:
        print(f"GATE: {report.gate.overall_status}")
        for cr in report.gate.criteria:
            print(f"  - {cr.criterion}: {cr.status} (measured={cr.measured}, threshold={cr.threshold})")
    print(f"Graded report written to {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
