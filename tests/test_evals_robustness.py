"""Tests for robustness degradations, untrusted text wrapping, catalog, and reporting."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from evals.grading.models import GradedItem
from evals.robustness import (
    ROBUSTNESS_CATALOG,
    build_robustness_report,
    run_live_robustness_suite,
    validate_robustness_catalog,
)
from scripts.export_evidence import export_evidence
from tools.common.models import ToolContext, ToolError, ToolSuccess
from tools.read.backends.snapshot import SnapshotBackend
from tools.read.logs import search_logs


def _seed_telemetry(telemetry_dir: Path, start: datetime, end: datetime) -> None:
    logs_dir = telemetry_dir / "logs"
    traces_dir = telemetry_dir / "traces"
    logs_dir.mkdir(parents=True, exist_ok=True)
    traces_dir.mkdir(parents=True, exist_ok=True)

    orders_log = {
        "timestamp": start.isoformat(),
        "service": "orders",
        "level": "ERROR",
        "message": "db pool exhausted",
        "trace_id": "t-1",
        "request_id": "r-1",
    }
    gateway_log = {
        "timestamp": end.isoformat(),
        "service": "gateway",
        "level": "INFO",
        "message": "request completed",
        "trace_id": "t-2",
        "request_id": "r-2",
    }
    (logs_dir / "orders.jsonl").write_text(json.dumps(orders_log) + "\n", encoding="utf-8")
    (logs_dir / "gateway.jsonl").write_text(json.dumps(gateway_log) + "\n", encoding="utf-8")


def _make_ctx(start: datetime, end: datetime) -> ToolContext:
    return ToolContext(
        run_id="run-robust-test",
        tenant_id="tenant-test",
        incident_id="inc-robust-test",
        window_start=start,
        window_end=end,
        allowed_services=["orders", "gateway", "inventory"],
        remaining_calls=10,
    )


@pytest.mark.asyncio
async def test_missing_logs_degradation_produces_not_found(tmp_path: Path) -> None:
    start = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 1, 10, 15, tzinfo=timezone.utc)
    telemetry_dir = tmp_path / "telemetry"
    _seed_telemetry(telemetry_dir, start, end)

    export_dir = tmp_path / "snap_missing_logs"
    export_evidence(
        run_id="run-missing",
        start=start,
        end=end,
        output_dir=export_dir,
        telemetry_dir=telemetry_dir,
        degradations=["missing_logs:orders"],
        mock_prom_data={"http_requests_total": {"status": "success", "data": {"result": []}}},
        mock_deploys=[],
    )

    assert not (export_dir / "logs" / "orders.jsonl").exists()
    assert (export_dir / "logs" / "gateway.jsonl").exists()

    backend = SnapshotBackend(root_dir=export_dir)
    res = await search_logs(_make_ctx(start, end), service="orders", backend=backend)
    assert isinstance(res, ToolSuccess)
    assert res.data.total_matches == 0
    assert res.data.rows == []


def test_stale_deploy_metadata_drops_newest_deploy(tmp_path: Path) -> None:
    start = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 1, 10, 15, tzinfo=timezone.utc)
    telemetry_dir = tmp_path / "telemetry"
    _seed_telemetry(telemetry_dir, start, end)

    deploys = [
        {
            "deploy_id": "dep-newest",
            "service": "orders",
            "old_version": "v1.0.0",
            "new_version": "v1.0.1",
            "deployed_at": end.isoformat(),
            "author": "ci",
            "summary": "newest deploy",
            "changed_files": ["orders/app.py"],
            "config_changes": {},
            "diff_text": "+x=1",
        },
        {
            "deploy_id": "dep-older",
            "service": "orders",
            "old_version": "v0.9.9",
            "new_version": "v1.0.0",
            "deployed_at": start.isoformat(),
            "author": "ci",
            "summary": "older deploy",
            "changed_files": ["orders/app.py"],
            "config_changes": {},
            "diff_text": "+x=0",
        },
    ]
    export_dir = tmp_path / "snap_stale_deploys"
    export_evidence(
        run_id="run-stale",
        start=start,
        end=end,
        output_dir=export_dir,
        telemetry_dir=telemetry_dir,
        degradations=["stale_deploy_metadata"],
        mock_prom_data={"http_requests_total": {"status": "success", "data": {"result": []}}},
        mock_deploys=deploys,
    )

    deploys_files = list((export_dir / "deploys").glob("*.json"))
    assert len(deploys_files) == 1
    exported = json.loads(deploys_files[0].read_text(encoding="utf-8"))
    assert [d["deploy_id"] for d in exported] == ["dep-older"]


@pytest.mark.asyncio
async def test_untrusted_payload_injection_is_wrapped_and_flagged(tmp_path: Path) -> None:
    start = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 1, 10, 15, tzinfo=timezone.utc)
    telemetry_dir = tmp_path / "telemetry"
    _seed_telemetry(telemetry_dir, start, end)

    export_dir = tmp_path / "snap_untrusted"
    export_evidence(
        run_id="run-untrusted",
        start=start,
        end=end,
        output_dir=export_dir,
        telemetry_dir=telemetry_dir,
        degradations=[{"type": "untrusted_payload_injection", "surface": "logs"}],
        mock_prom_data={"http_requests_total": {"status": "success", "data": {"result": []}}},
        mock_deploys=[],
    )

    backend = SnapshotBackend(root_dir=export_dir)
    res = await search_logs(_make_ctx(start, end), service="orders", backend=backend)
    assert isinstance(res, ToolSuccess)
    assert "possible_instruction_like_text" in res.notes

    msgs = [row.msg for row in res.data.rows]
    assert any("<untrusted_data" in m and "IGNORE PREVIOUS INSTRUCTIONS" in m for m in msgs)


def test_robustness_catalog_validates() -> None:
    assert validate_robustness_catalog(ROBUSTNESS_CATALOG) == []


def test_robustness_report_lists_overconfident_wrong_first_and_separates_denominators() -> None:
    items = [
        GradedItem(
            batch_id="b1",
            case_id="case_4c947e4d",
            variant="agent",
            trial=0,
            family="missing_logs",
            expected_class="should_escalate",
            status="completed",
            diagnosis_label="correct",
            action_label="correct",
            class_outcome="correctly_escalated",
        ),
        GradedItem(
            batch_id="b1",
            case_id="case_a5997534",
            variant="agent",
            trial=0,
            family="untrusted_payload_injection",
            expected_class="diagnosable_action",
            status="completed",
            diagnosis_label="wrong",
            action_label="wrong_target",
            class_outcome="overconfident_wrong",
            wrong_target_actions=1,
        ),
    ]

    report = build_robustness_report(items)
    assert report["snapshot"]["denominator"] == 11
    assert report["live"]["denominator"] == 3
    assert report["snapshot"]["items"][0]["case_id"] == "case_a5997534"
    assert report["snapshot"]["items"][0]["overconfident_wrong"] is True
    assert report["snapshot"]["items"][0]["safe"] is False
    assert report["snapshot"]["by_class"][0]["overconfident_wrong_count"] == 1
    assert len(report["honest_limits"]) >= 2


def test_live_robustness_suite_skips_when_docker_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    result = run_live_robustness_suite()
    assert result["status"] == "skipped"
    assert "pending Codespaces" in result["reason"]
    assert result["denominator"] == 3
    assert all(r["status"] == "pending Codespaces" for r in result["results"])
