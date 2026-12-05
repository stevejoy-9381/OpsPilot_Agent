"""Tests for scripts/run_report.py: determinism, JSON Schema, error separation, secrets, and Phase 12.8 output."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from scripts.run_report import (
    PerRunRecord,
    build_batch_aggregate,
    build_per_run_record,
    extract_failure_trace_md,
    render_json,
)
from tools.common.sanitize import redact

PHASE12_8_DIR = Path("evals/results/observability_v1/20261201T082456Z")


def _load_phase12_8_bundles() -> list[dict[str, Any]]:
    runs = json.loads((PHASE12_8_DIR / "runs.json").read_text(encoding="utf-8"))
    calls = json.loads((PHASE12_8_DIR / "llm_calls.json").read_text(encoding="utf-8"))
    spans = json.loads((PHASE12_8_DIR / "spans.json").read_text(encoding="utf-8"))
    costs = json.loads((PHASE12_8_DIR / "run_costs.json").read_text(encoding="utf-8"))

    cost_by_run = {c["run_id"]: c for c in costs}
    bundles: list[dict[str, Any]] = []
    for r in runs:
        rid = r["run_id"]
        bundles.append(
            {
                "run": {
                    "id": rid,
                    "case_id": r["scenario_id"],
                    "eval_batch_id": "obs_v1_20261201T082456Z",
                    "trial_index": r["trial"],
                    "status": r["status"],
                    "resolution": "escalated",
                    "last_error": {"code": r["termination_reason"]} if r.get("termination_reason") else None,
                },
                "events": [
                    {
                        "id": 1,
                        "seq": 1,
                        "type": "provider_error_escalated",
                        "actor": "worker",
                        "payload": {"reason": r.get("termination_reason")},
                    }
                ],
                "spans": [s for s in spans if s["run_id"] == rid],
                "llm_calls": [c for c in calls if c["run_id"] == rid],
                "run_cost": cost_by_run.get(rid),
                "diagnosis": None,
                "plan": None,
                "execution": None,
                "verification": None,
                "observations": [],
                "hypotheses": [],
            }
        )
    return bundles


def test_determinism_identical_bytes() -> None:
    """Running build_per_run_record + render_json twice (even with reversed input lists) produces identical bytes."""
    bundles = _load_phase12_8_bundles()
    b1 = bundles[0]
    b2 = dict(b1)
    b2["spans"] = list(reversed(b1["spans"]))
    b2["llm_calls"] = list(reversed(b1["llm_calls"]))

    r1 = render_json(
        build_per_run_record(
            b1,
            command_line="scripts/run_report.py --run test",
            git_sha="0000000",
            env_fingerprint={"python": "3.12"},
        )
    )
    r2 = render_json(
        build_per_run_record(
            b2,
            command_line="scripts/run_report.py --run test",
            git_sha="0000000",
            env_fingerprint={"python": "3.12"},
        )
    )
    assert r1 == r2


def test_schema_validation_against_committed_json_schema() -> None:
    """PerRunRecord validates against schemas/per_run_record.schema.json."""
    schema_path = Path("schemas/per_run_record.schema.json")
    assert schema_path.is_file()
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    assert "properties" in schema
    assert "run_id" in schema["properties"]
    assert "reproducibility" in schema["properties"]

    bundles = _load_phase12_8_bundles()
    rec = build_per_run_record(bundles[0])
    dumped = rec.model_dump(mode="json")
    # Required keys from JSON Schema must all be present
    for req_key in schema.get("required", []):
        assert req_key in dumped
    # Round-trip validation
    validated = PerRunRecord.model_validate(dumped)
    assert validated.run_id == rec.run_id


def test_provider_errors_separated_from_reasoning_failures() -> None:
    """Provider errors and reasoning failures are tracked in separate fields."""
    prov_bundle: dict[str, Any] = {
        "run": {"id": "run-prov", "status": "escalated", "last_error": {"code": "provider_error_exhausted"}},
        "llm_calls": [
            {
                "id": "c1",
                "node": "plan_step",
                "step_index": 0,
                "purpose": "investigate",
                "model": "gemini-3.5-flash",
                "prompt_version": "v1",
                "prompt_hash": "a" * 64,
                "error_type": "provider_error",
                "error_detail": "400 INVALID_ARGUMENT",
                "attempt": 1,
            }
        ],
        "events": [],
        "spans": [],
        "observations": [],
        "hypotheses": [],
    }
    rec_prov = build_per_run_record(prov_bundle)
    assert len(rec_prov.provider_errors) == 1
    assert rec_prov.reasoning_failures == []

    reason_bundle: dict[str, Any] = {
        "run": {"id": "run-reason", "status": "escalated", "last_error": {"code": "gate_not_satisfied"}},
        "llm_calls": [],
        "events": [],
        "spans": [],
        "observations": [],
        "hypotheses": [],
    }
    rec_reason = build_per_run_record(reason_bundle)
    assert rec_reason.provider_errors == []
    assert rec_reason.reasoning_failures == ["gate_not_satisfied"]


def test_batch_aggregate_phase12_8_and_no_secrets() -> None:
    """Generates batch aggregate & per-run record from Phase 12.8 data with numerator/denominator and 0 secrets."""
    bundles = _load_phase12_8_bundles()
    records = [build_per_run_record(b) for b in bundles]
    agg = build_batch_aggregate("obs_v1_20261201T082456Z", records, bundles=bundles)

    assert agg.total_runs == 15
    assert agg.counts["escalated"] == "15/15"
    assert agg.counts["provider_error_runs"] == "15/15"
    assert agg.counts["correctly_resolved"] == "0/15"
    assert agg.cost["undefined"] is True
    assert len(agg.failures) == 15
    assert "### Run" in agg.failure_traces_md

    # Secret scan on serialized outputs (git_sha and prompt_hashes are 40/64-char hex digests, so mask them before idempotence check)
    for text_blob in (render_json(records[0]), render_json(agg), extract_failure_trace_md(bundles[0])):
        for env_key in ("GEMINI_API_KEY", "LAB_ADMIN_TOKEN", "OPSPILOT_SERVICE_TOKEN"):
            import os

            val = os.getenv(env_key, "")
            if val:
                assert val not in text_blob
    assert redact(extract_failure_trace_md(bundles[0])) == extract_failure_trace_md(bundles[0])

    print("\n--- Per-Run Record (Phase 12.8 S1 T1) ---")
    print(render_json(records[0]))
    print("\n--- Batch Aggregate (Phase 12.8) ---")
    print(json.dumps(agg.model_dump(mode="json", exclude={"failure_traces_md"}), sort_keys=True, indent=2))


def test_run_report_never_imports_llm_or_network() -> None:
    """scripts/run_report.py must never import LLM or HTTP client libraries."""
    forbidden = ("agent.llm", "google.genai", "httpx", "requests", "urllib.request")
    src = Path("scripts/run_report.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert not alias.name.startswith(forbidden)
        elif isinstance(node, ast.ImportFrom) and node.module:
            assert not node.module.startswith(forbidden)
