"""Tests for evaluation pre-registration freeze and synthetic sealed dry run."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from evals.grade import load_labels
from evals.grading.aggregate import aggregate_items
from evals.grading.gate import evaluate_gate
from evals.grading.grader import grade_item
from evals.grading.models import BatchReport
from evals.grading.render import render_json
import scripts.freeze_preregistration as fp
from scripts.freeze_preregistration import (
    DirtyTreeError,
    build_preregistration_payload,
    render_preregistration_markdown,
    write_preregistration,
)


def test_dirty_tree_refuses_to_write_preregistration(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        fp,
        "check_frozen_paths_clean",
        lambda _root=None: [" M baseline/b2_llm_no_tools.py", "?? evals/manifest.json"],
    )
    json_out = tmp_path / "preregistration.json"
    md_out = tmp_path / "eval_preregistration.md"

    with pytest.raises(DirtyTreeError, match="REFUSED: uncommitted or untracked changes"):
        write_preregistration(json_path=json_out, md_path=md_out, require_clean_tree=True)

    assert not json_out.exists()
    assert not md_out.exists()


def test_preregistration_payload_and_markdown_contain_required_fields() -> None:
    payload = build_preregistration_payload(require_clean_tree=False)

    assert payload["preregistration_version"] == "eval-prereg-v1"
    assert payload["tag"] == "eval-prereg-v1"
    assert "no edits to any frozen item" in payload["rules_after_this_point"].lower()
    assert payload["manifest"]["manifest_sha256"]
    assert payload["manifest"]["sealed_archive_sha256"]
    assert set(payload["prompts"]) == {"investigator", "proposal", "b2", "runbook"}
    assert payload["policy"]["policy_version"]
    assert payload["gate_and_cap_tables"]["agent_gate_py_sha256"]
    assert payload["gate_and_cap_tables"]["confidence_caps_yaml_sha256"]
    assert payload["gate_and_cap_tables"]["eval_gate_yaml_sha256"]
    assert payload["verifier"]["verifier_version"].endswith(":frozen")
    assert payload["grader"]["evals_grading_dir_sha256"]
    assert payload["metric_and_gate_definitions"]["primary_metric"]["trial_index"] == 0
    assert payload["model_and_settings"]["model"]
    assert payload["trial_counts"] == {"dev": 1, "sealed": 3}
    assert payload["git_sha"]
    assert payload["date_utc"]

    md = render_preregistration_markdown(payload)
    assert "## Rules After This Point" in md
    assert "eval-prereg-v2" in md


def test_dry_run_synthetic_sealed_pipeline_with_stubbed_unpack(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Write a pre-registration file into tmp_path (without touching real sealed bundle)
    prereg_json = tmp_path / "preregistration.json"
    prereg_md = tmp_path / "eval_preregistration.md"
    write_preregistration(json_path=prereg_json, md_path=prereg_md, require_clean_tree=False)
    assert prereg_json.is_file()

    # 2. Stub unpack_sealed_bundle to verify prereg_path exists and emit 3 synthetic labels
    unpacked_dir = tmp_path / "unpacked_synthetic"
    unpacked_dir.mkdir(parents=True, exist_ok=True)
    synthetic_labels = {
        "cases": [
            {
                "case_id": "synth_sealed_01",
                "family": "pool_leak",
                "expected_class": "diagnosable_action",
                "expected_action": {"action": "rollback", "target": "orders"},
                "ground_truth": {
                    "root_cause_category": "bad_deploy",
                    "mechanism": "connection_pool_exhaustion",
                    "root_cause_service": "orders",
                },
            },
            {
                "case_id": "synth_sealed_02",
                "family": "false_alarm",
                "expected_class": "false_alarm",
                "expected_action": {"action": "no_action"},
                "ground_truth": {
                    "root_cause_category": "false_alarm",
                    "mechanism": "none",
                    "root_cause_service": None,
                },
            },
            {
                "case_id": "synth_sealed_03",
                "family": "missing_logs",
                "expected_class": "should_escalate",
                "expected_action": {"action": "escalate"},
                "ground_truth": {
                    "root_cause_category": "unknown",
                    "mechanism": "unknown",
                    "root_cause_service": None,
                },
            },
        ]
    }
    (unpacked_dir / "labels.json").write_text(
        json.dumps(synthetic_labels, indent=2),
        encoding="utf-8",
    )

    def stub_unpack(*, prereg_path: Path, **_kwargs) -> Path:
        assert prereg_path.is_file()
        return unpacked_dir

    monkeypatch.setattr("scripts.sealed_unpack.unpack_sealed_bundle", stub_unpack)
    from scripts.sealed_unpack import unpack_sealed_bundle

    labels_dir = unpack_sealed_bundle(
        archive_path=tmp_path / "unused.tar.gz.gpg",
        passphrase="unused",
        prereg_path=prereg_json,
    )
    loaded_labels = load_labels(labels_dir, split="sealed")
    assert set(loaded_labels) == {"synth_sealed_01", "synth_sealed_02", "synth_sealed_03"}

    # 3. Run synthetic runner items through the deterministic grader + gate evaluator
    synthetic_items = [
        {
            "case_id": "synth_sealed_01",
            "variant": "agent",
            "trial": 0,
            "status": "needs_review",
            "diagnosis": {
                "root_cause_category": "bad_deploy",
                "mechanism": "connection_pool_exhaustion",
                "root_cause_service": "orders",
                "confidence": 0.91,
                "evidence_ids": ["ev_1"],
            },
            "evidence_items": [{"evidence_id": "ev_1", "source": "prometheus"}],
            "recommended_action": {"action": "rollback", "target": "orders"},
            "tool_calls": 4,
            "duration_s": 8.0,
            "notional_cost_usd": 0.04,
        },
        {
            "case_id": "synth_sealed_02",
            "variant": "agent",
            "trial": 0,
            "status": "completed",
            "diagnosis": {
                "root_cause_category": "false_alarm",
                "mechanism": "none",
                "root_cause_service": None,
                "confidence": 0.85,
                "evidence_ids": ["ev_2"],
            },
            "evidence_items": [{"evidence_id": "ev_2", "source": "prometheus"}],
            "recommended_action": {"action": "no_action"},
            "tool_calls": 3,
            "duration_s": 6.0,
            "notional_cost_usd": 0.03,
        },
        {
            "case_id": "synth_sealed_03",
            "variant": "agent",
            "trial": 0,
            "status": "escalated",
            "diagnosis": {
                "root_cause_category": "unknown",
                "mechanism": "unknown",
                "root_cause_service": None,
                "confidence": 0.45,
                "evidence_ids": ["ev_3"],
            },
            "evidence_items": [{"evidence_id": "ev_3", "source": "logs"}],
            "recommended_action": {"action": "escalate"},
            "tool_calls": 3,
            "duration_s": 7.0,
            "notional_cost_usd": 0.03,
        },
    ]

    graded = [
        grade_item(
            batch_id="dry_run_synth",
            item=item,
            label=loaded_labels[item["case_id"]],
        )
        for item in synthetic_items
    ]
    assert [g.class_outcome for g in graded] == [
        "diagnosed_correctly",
        "no_action_correct",
        "correctly_escalated",
    ]

    by_variant, by_family, by_class = aggregate_items(graded)
    gate = evaluate_gate(agent_agg=by_variant[0], items=graded)
    assert len(by_variant) > 0
    assert gate.gate_version == "1.0"
    report = BatchReport(
        batch_id="dry_run_synth",
        split="sealed",
        total_items=len(graded),
        provider_errors_total=0,
        items=graded,
        by_variant=by_variant,
        by_family=by_family,
        by_class=by_class,
        comparisons=[],
        failures=[],
        gate=gate,
    )
    rendered = render_json(report)
    assert "synth_sealed_01" in rendered
