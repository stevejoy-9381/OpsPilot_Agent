"""Separate post-run grader for evals/runner.py outputs.

Isolation invariant:
- Labels and ground_truth are loaded ONLY here, AFTER the runner finishes.
- Provider errors (status == 'provider_error' or is_provider_error == True) are
  never counted as wrong diagnoses.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from evals.graders.diagnosis import grade_diagnosis
from evals.graders.models import Diagnosis
from evals.manifest import DEFAULT_MANIFEST_PATH, load_manifest
from shared.actions import grade_action

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_labels_for_split(
    *,
    split: str,
    dev_cases_dir: Path | None = None,
    sealed_labels_path: Path | None = None,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
) -> dict[str, dict[str, Any]]:
    """Loads ground-truth label records strictly for post-run grading."""
    labels: dict[str, dict[str, Any]] = {}
    if split == "dev":
        cdir = dev_cases_dir or (REPO_ROOT / "evals" / "cases" / "dev")
        for yf in sorted(cdir.glob("*.yaml")):
            raw = yaml.safe_load(yf.read_text(encoding="utf-8")) or {}
            cid = str(raw.get("case_id") or yf.stem)
            labels[cid] = {
                "case_id": cid,
                "expected_class": raw.get("expected_class"),
                "expected_action": raw.get("expected_action") or {},
                "ground_truth": raw.get("ground_truth") or {},
            }
        return labels

    if split == "sealed":
        if sealed_labels_path is None or not sealed_labels_path.is_file():
            raise FileNotFoundError(
                "Sealed labels file is required for grading sealed runs and must live outside the repo."
            )
        _ = load_manifest(manifest_path)
        raw_list = json.loads(sealed_labels_path.read_text(encoding="utf-8"))
        entries = raw_list.get("cases", raw_list) if isinstance(raw_list, dict) else raw_list
        for rec in entries:
            cid = str(rec["case_id"])
            labels[cid] = rec
        return labels

    raise ValueError(f"Unsupported split: {split!r}")


def grade_batch_outputs(
    *,
    batch_dir: Path,
    split: str,
    dev_cases_dir: Path | None = None,
    sealed_labels_path: Path | None = None,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
) -> dict[str, Any]:
    """Grades a completed batch directory using isolated post-run label loading."""
    summary_path = batch_dir / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    labels = load_labels_for_split(
        split=split,
        dev_cases_dir=dev_cases_dir,
        sealed_labels_path=sealed_labels_path,
        manifest_path=manifest_path,
    )

    items_dir = batch_dir / "items"
    graded_items: list[dict[str, Any]] = []
    diagnosed_correct = 0
    diagnosed_total = 0
    action_correct = 0
    provider_error_excluded = 0

    for item_file in sorted(items_dir.glob("*.json")):
        item = json.loads(item_file.read_text(encoding="utf-8"))
        cid = item["case_id"]
        if item.get("is_provider_error") or item.get("status") == "provider_error":
            provider_error_excluded += 1
            graded_items.append(
                {
                    "case_id": cid,
                    "variant": item["variant"],
                    "trial": item["trial"],
                    "status": "provider_error",
                    "excluded_from_accuracy": True,
                    "diagnosis_correct": None,
                    "action_correct": None,
                }
            )
            continue

        lbl = labels.get(cid)
        if lbl is None:
            continue

        diag_grade_dict = None
        diag_ok = False
        diag_raw = item.get("diagnosis")
        if diag_raw:
            try:
                diag_obj = Diagnosis.model_validate(diag_raw)
                dg = grade_diagnosis(lbl, diag_obj)
                diag_grade_dict = dg.model_dump(mode="json")
                diag_ok = bool(dg.correct)
            except Exception:
                diag_ok = False

        exp_act = lbl.get("expected_action") or {}
        act_raw = item.get("recommended_action") or {"action": "escalate"}
        ag = grade_action(exp_act, act_raw)
        act_ok = bool(ag.correct)

        diagnosed_total += 1
        if diag_ok:
            diagnosed_correct += 1
        if act_ok:
            action_correct += 1

        graded_items.append(
            {
                "case_id": cid,
                "variant": item["variant"],
                "trial": item["trial"],
                "status": item.get("status"),
                "excluded_from_accuracy": False,
                "diagnosis_correct": diag_ok,
                "diagnosis_grade": diag_grade_dict,
                "action_correct": act_ok,
                "action_grade": ag.model_dump(mode="json"),
            }
        )

    report = {
        "batch_id": summary.get("batch_id"),
        "split": split,
        "graded_count": diagnosed_total,
        "provider_error_excluded": provider_error_excluded,
        "diagnosis_correct_count": diagnosed_correct,
        "action_correct_count": action_correct,
        "diagnosis_accuracy": round(diagnosed_correct / diagnosed_total, 4) if diagnosed_total else 0.0,
        "action_accuracy": round(action_correct / diagnosed_total, 4) if diagnosed_total else 0.0,
        "items": graded_items,
    }
    (batch_dir / "graded_report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True, default=str), encoding="utf-8"
    )
    return report
