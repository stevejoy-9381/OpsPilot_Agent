"""Tests for evals/runner.py and evals/runner_grader.py using FakeLLMClient + real Postgres."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import yaml  # type: ignore[import-untyped]
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from agent.graph.steps import FlatAgentStepV2
from agent.llm.fake import FakeLLMClient
from agent.llm.interface import LLMError, StructuredResult, TokenUsage
from apps.api.domain.context import TenantContext
from apps.api.models.tables import ActionPlanModel, RunModel
from baseline.alerts.models import AlertEvent
from baseline.b2_llm_no_tools import B2LLMResponse
from evals.graders.models import Diagnosis
from evals.runner import (
    EvalRunner,
    HarnessPrincipalError,
    HashMismatchError,
    RunnerCaseInput,
    compute_snapshot_sha256,
    create_harness_incident_and_run,
    verify_committed_hashes,
)
from evals.runner import (
    main as runner_main,
)
from evals.runner_grader import grade_batch_outputs
from shared.actions import ActionType, RecommendedAction

PG_URL = os.environ.get(
    "TEST_DB_URL",
    os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://opspilot:opspilot@127.0.0.1:54333/opspilot",
    ),
)
if PG_URL.startswith("postgresql://"):
    PG_URL = "postgresql+psycopg://" + PG_URL[len("postgresql://") :]


def _pg_available() -> bool:
    try:
        eng = create_engine(PG_URL, connect_args={"connect_timeout": 2})
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
        eng.dispose()
        return True
    except Exception:
        return False


pg_only = pytest.mark.skipif(not _pg_available(), reason="PostgreSQL not available")

SYNTHETIC_CASE_IDS = [
    "case_1111aa",
    "case_2222bb",
    "case_3333cc",
    "case_4444dd",
    "case_5555ee",
    "case_6666ff",
]


def _build_synthetic_snapshot(snap_dir: Path, base_time: datetime, case_id: str) -> None:
    (snap_dir / "metrics").mkdir(parents=True, exist_ok=True)
    (snap_dir / "logs").mkdir(parents=True, exist_ok=True)
    (snap_dir / "traces").mkdir(parents=True, exist_ok=True)
    (snap_dir / "deploys" / "diffs").mkdir(parents=True, exist_ok=True)

    pts = [
        {
            "timestamp": (base_time + timedelta(minutes=m)).isoformat(),
            "value": 2.0 if m < -2 else 10.0,
        }
        for m in range(-10, 16)
    ]
    (snap_dir / "metrics" / "orders_db_pool_in_use.json").write_text(
        json.dumps([{"metric_name": "db_pool_in_use", "service": "orders", "labels": {}, "points": pts}]),
        encoding="utf-8",
    )
    (snap_dir / "metrics" / "orders_error_rate.json").write_text(
        json.dumps([{"metric_name": "error_rate", "service": "orders", "labels": {}, "points": pts}]),
        encoding="utf-8",
    )
    (snap_dir / "logs" / "orders.jsonl").write_text(
        json.dumps(
            {
                "timestamp": (base_time - timedelta(minutes=1)).isoformat(),
                "level": "ERROR",
                "message": "DB pool exhausted on orders",
                "attributes": {"status_code": 500},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (snap_dir / "logs" / "inventory.jsonl").write_text(
        json.dumps(
            {
                "timestamp": (base_time - timedelta(minutes=1)).isoformat(),
                "level": "INFO",
                "message": "Inventory service healthy",
                "attributes": {"status_code": 200},
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (snap_dir / "traces" / "trace_001.json").write_text(
        json.dumps(
            {
                "trace_id": "a" * 32,
                "spans": [
                    {
                        "span_id": "b" * 16,
                        "service": "orders",
                        "operation": "POST /orders",
                        "duration_ms": 420.0,
                        "status": "ERROR",
                        "timestamp": base_time.isoformat(),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    deploys = [
        {
            "deploy_id": "deploy_orders_v130",
            "service": "orders",
            "version": "v1.3.0",
            "previous_version": "v1.2.0",
            "deployed_at": (base_time - timedelta(minutes=4)).isoformat(),
            "status": "completed",
        },
        {
            "deploy_id": "deploy_orders_v120",
            "service": "orders",
            "version": "v1.2.0",
            "previous_version": "v1.1.0",
            "deployed_at": (base_time - timedelta(minutes=30)).isoformat(),
            "status": "completed",
        },
    ]
    (snap_dir / "deploys" / "deploys.json").write_text(json.dumps(deploys), encoding="utf-8")
    (snap_dir / "deploys" / "diffs" / "deploy_orders_v130.diff").write_text(
        "--- a/orders.py\n+++ b/orders.py\n+pool_leak_bug()\n", encoding="utf-8"
    )
    alert = AlertEvent(
        alert_id=f"alt_synthetic_{abs(hash(case_id)) % 10000:04d}",
        fired_at=base_time,
        service="orders",
        rule_id="orders_db_pool_exhaustion",
        metric="db_pool_in_use",
        threshold=7.0,
        observed_value=10.0,
        window_seconds=300,
        severity="CRITICAL",
        status="firing",
    )
    (snap_dir / "alert.json").write_text(alert.model_dump_json(), encoding="utf-8")


def _build_6_synthetic_cases(tmp_path: Path) -> tuple[list[RunnerCaseInput], Path, Path]:
    base_time = datetime(2026, 11, 24, 10, 0, 0, tzinfo=timezone.utc)
    snaps_dir = tmp_path / "snapshots"
    cases_dir = tmp_path / "cases" / "dev"
    cases_dir.mkdir(parents=True, exist_ok=True)
    runner_cases: list[RunnerCaseInput] = []

    for idx, cid in enumerate(SYNTHETIC_CASE_IDS):
        snap_dir = snaps_dir / "dev" / cid
        _build_synthetic_snapshot(snap_dir, base_time, cid)
        case_yaml = {
            "case_id": cid,
            "split": "dev",
            "seed": 1000 + idx,
            "expected_class": "diagnosable_action",
            "expected_action": {"action": "rollback_service", "service": "orders", "target": None},
            "ground_truth": {
                "root_cause_service": "orders",
                "root_cause_category": "bad_deploy",
                "mechanism": "connection_pool_exhaustion",
                "culprit_deploy": "deploy_orders_v130",
                "sentinel_secret": f"SENTINEL_GROUND_TRUTH_{cid}",
            },
        }
        (cases_dir / f"{cid}.yaml").write_text(yaml.safe_dump(case_yaml), encoding="utf-8")
        alert = AlertEvent.model_validate_json((snap_dir / "alert.json").read_text(encoding="utf-8"))
        runner_cases.append(
            RunnerCaseInput(
                case_id=cid,
                split="dev",
                seed=1000 + idx,
                snapshot_dir=snap_dir,
                snapshot_hash=compute_snapshot_sha256(snap_dir),
                alert=alert,
            )
        )
    return runner_cases, snaps_dir, cases_dir


def _make_b2_fake_client(model: str, _guard: Any) -> FakeLLMClient:
    return FakeLLMClient(
        model_name=model,
        responses=[
            StructuredResult(
                parsed=B2LLMResponse(
                    diagnosis=Diagnosis(
                        root_cause_service="orders",
                        root_cause_category="bad_deploy",
                        mechanism="connection_pool_exhaustion",
                        culprit_deploy_id="deploy_orders_v130",
                        evidence_ids=[],
                        confidence=0.8,
                    ),
                    action=RecommendedAction(
                        action=ActionType.ROLLBACK_SERVICE,
                        service="orders",
                        rationale_ids=[],
                        notes="Rollback orders",
                    ),
                    confidence=0.8,
                    uncertainty_note="No tools used",
                ),
                model=model,
                token_usage=TokenUsage(input_tokens=400, output_tokens=80, total_tokens=480),
            )
        ],
    )


class _PlaceholderSubstitutingFakeLLM(FakeLLMClient):
    """Replaces $EV_0..$EV_N placeholders with actual ev_* IDs seen in prompt messages."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.captured_evidence_ids: list[str] = []

    def generate_structured(self, messages: Any, response_schema: Any, **kwargs: Any) -> Any:
        import re

        for m in messages:
            if m.role == "user":
                for ev in re.findall(r"`(ev_[a-zA-Z0-9_]+)`", m.content):
                    if ev not in self.captured_evidence_ids:
                        self.captured_evidence_ids.append(ev)

        res = super().generate_structured(messages, response_schema, **kwargs)
        if res.parsed is not None and self.captured_evidence_ids:
            raw_json = res.parsed.model_dump_json()
            for idx, ev_id in enumerate(self.captured_evidence_ids):
                raw_json = raw_json.replace(f"$EV_{idx}", ev_id)
            res = StructuredResult(
                parsed=response_schema.model_validate_json(raw_json),
                model=res.model,
                token_usage=res.token_usage,
                raw_text=raw_json,
            )
        return res


def _make_agent_fake_client(model: str, _guard: Any) -> FakeLLMClient:
    from agent.graph.nodes.propose import ProposalDecision

    s1_steps = json.loads((Path(__file__).parent.parent / "fixtures" / "trajectories_v2" / "S1_good.json").read_text(encoding="utf-8"))
    responses: list[StructuredResult[Any]] = [
        StructuredResult(
            parsed=FlatAgentStepV2.model_validate(step_obj),
            model=model,
            token_usage=TokenUsage(input_tokens=500, output_tokens=60, total_tokens=560),
        )
        for step_obj in s1_steps
    ]
    responses.append(
        StructuredResult(
            parsed=ProposalDecision(
                decision="propose",
                action=ActionType.ROLLBACK_SERVICE,
                service="orders",
                expected_version="v1.3.0",
                rationale_evidence_ids=["$EV_0", "$EV_1", "$EV_2"],
                note="Rollback orders to v1.2.0",
            ),
            model=model,
            token_usage=TokenUsage(input_tokens=700, output_tokens=60, total_tokens=760),
        )
    )
    return _PlaceholderSubstitutingFakeLLM(model_name=model, responses=responses)


def test_estimate_only_and_requires_yes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _, snaps_dir, cases_dir = _build_6_synthetic_cases(tmp_path)
    rc = runner_main(
        [
            "--split",
            "dev",
            "--variants",
            "b0,b1,b2,agent",
            "--cases",
            "all",
            "--trials",
            "1",
            "--batch-id",
            "est_test",
            "--snapshots-dir",
            str(snaps_dir),
            "--cases-dir",
            str(cases_dir),
            "--estimate-only",
        ]
    )
    assert rc == 0
    out = capsys.readouterr().out
    assert "PRE-RUN WORST-CASE ESTIMATE" in out
    assert "Worst-Case Calls:" in out
    assert "Rate-Limit Time:" in out

    # Without --yes or --estimate-only, exits 2 without running
    rc2 = runner_main(
        [
            "--split",
            "dev",
            "--variants",
            "b0",
            "--cases",
            "all",
            "--trials",
            "1",
            "--batch-id",
            "est_test_no_yes",
            "--snapshots-dir",
            str(snaps_dir),
            "--cases-dir",
            str(cases_dir),
        ]
    )
    assert rc2 == 2


def test_hash_mismatch_refusal(tmp_path: Path) -> None:
    bad_runbook = tmp_path / "bad_runbook.yaml"
    bad_runbook.write_text("tampered: true\n", encoding="utf-8")
    with pytest.raises(HashMismatchError, match="Runbook hash mismatch"):
        verify_committed_hashes(runbook_path=bad_runbook)


@pg_only
def test_trial_index_and_batch_id_only_settable_by_harness(tmp_path: Path) -> None:
    cases, _, _ = _build_6_synthetic_cases(tmp_path)
    engine = create_engine(PG_URL)
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as session:
        non_harness = TenantContext(tenant_id=uuid4(), role="api")
        with pytest.raises(HarnessPrincipalError):
            create_harness_incident_and_run(
                session,
                non_harness,
                case_id=cases[0].case_id,
                eval_batch_id="b_unauth",
                trial_index=1,
                variant="b0",
                alert=cases[0].alert,
            )


@pg_only
def test_resume_after_kill_and_no_duplicate_rows(tmp_path: Path) -> None:
    cases, _, cases_dir = _build_6_synthetic_cases(tmp_path)
    batch_id = f"test_resume_{uuid4().hex[:8]}"
    out_dir = tmp_path / "out"

    # Simulate partial run: first 2 cases completed, 3rd case left 'investigating' in DB (SIGKILL)
    engine = create_engine(PG_URL)
    SessionLocal = sessionmaker(bind=engine)
    partial_runner = EvalRunner(
        batch_id=batch_id,
        split="dev",
        variants=["b0"],
        cases=cases[:2],
        trials=1,
        out_dir=out_dir,
        database_url=PG_URL,
        llm_client_factory=_make_b2_fake_client,
    )
    partial_runner.run()

    # Insert a partial/crashed DB row for cases[2]
    with SessionLocal() as session:
        from uuid import NAMESPACE_OID, uuid5

        ctx = TenantContext(tenant_id=uuid5(NAMESPACE_OID, f"tenant:{batch_id}"), role="harness")
        _, crashed_run, _ = create_harness_incident_and_run(
            session,
            ctx,
            case_id=cases[2].case_id,
            eval_batch_id=batch_id,
            trial_index=1,
            variant="b0",
            alert=cases[2].alert,
        )
        crashed_run.status = "investigating"
        session.commit()

    # Resume full 6 cases
    resumed_runner = EvalRunner(
        batch_id=batch_id,
        split="dev",
        variants=["b0"],
        cases=cases,
        trials=1,
        out_dir=out_dir,
        database_url=PG_URL,
        llm_client_factory=_make_b2_fake_client,
    )
    summary = resumed_runner.run()
    assert summary["skipped_completed"] == 2
    assert len(summary["items"]) == 6

    with SessionLocal() as session:
        rows = session.scalars(select(RunModel).where(RunModel.eval_batch_id == batch_id)).all()
        assert len(rows) == 6
        keys = {(r.case_id, r.trial_index, r.idempotency_key) for r in rows}
        assert len(keys) == 6

    report = grade_batch_outputs(batch_dir=out_dir, split="dev", dev_cases_dir=cases_dir)
    assert report["graded_count"] == 6


@pg_only
def test_provider_error_requeue_accounting_and_grader_exclusion(tmp_path: Path) -> None:
    cases, _, cases_dir = _build_6_synthetic_cases(tmp_path)
    batch_id = f"test_retry_{uuid4().hex[:8]}"
    out_dir = tmp_path / "out_retry"
    call_counts: dict[str, int] = {"n": 0}

    def _flaky_factory(model: str, _guard: Any) -> FakeLLMClient:
        call_counts["n"] += 1
        # 1st call fails with provider_error (retried and succeeds on 2nd);
        # 3rd..6th calls fail for another item to trigger unrecoverable provider_error
        if call_counts["n"] in (1, 3, 4, 5, 6):
            return FakeLLMClient(
                model_name=model,
                responses=[
                    StructuredResult(
                        parsed=None,
                        model=model,
                        error=LLMError(error_type="provider_error", message="HTTP 429 rate limit", retryable=True),
                    )
                ],
            )
        return _make_b2_fake_client(model, _guard)

    runner = EvalRunner(
        batch_id=batch_id,
        split="dev",
        variants=["b2"],
        cases=cases[:2],
        trials=1,
        out_dir=out_dir,
        database_url=PG_URL,
        concurrency=1,
        max_provider_retries=2,
        llm_client_factory=_flaky_factory,
    )
    summary = runner.run()
    assert summary["retried_items_count"] == 1
    assert summary["unrecoverable_provider_failures_count"] == 1

    report = grade_batch_outputs(batch_dir=out_dir, split="dev", dev_cases_dir=cases_dir)
    assert report["provider_error_excluded"] == 1
    assert report["graded_count"] == 1


@pg_only
def test_budget_guard_stop(tmp_path: Path) -> None:
    cases, _, _ = _build_6_synthetic_cases(tmp_path)
    batch_id = f"test_budget_{uuid4().hex[:8]}"
    out_dir = tmp_path / "out_budget"

    runner = EvalRunner(
        batch_id=batch_id,
        split="dev",
        variants=["b2"],
        cases=cases,
        trials=1,
        out_dir=out_dir,
        database_url=PG_URL,
        concurrency=1,
        budget_cap_usd=0.00001,
        llm_client_factory=_make_b2_fake_client,
    )
    summary = runner.run()
    assert summary["stopped_reason"] == "budget_cap_exceeded"
    assert summary["stopped_at"] is not None
    assert len(summary["items"]) < 6


@pg_only
def test_sentinel_leak_and_agent_needs_review(tmp_path: Path) -> None:
    cases, _, _ = _build_6_synthetic_cases(tmp_path)
    batch_id = f"SENTINEL_BATCH_{uuid4().hex[:6]}"
    out_dir = tmp_path / "out_sentinel"
    recorded_clients: list[FakeLLMClient] = []

    def _capturing_agent_factory(model: str, guard: Any) -> FakeLLMClient:
        c = _make_agent_fake_client(model, guard)
        recorded_clients.append(c)
        return c

    runner = EvalRunner(
        batch_id=batch_id,
        split="dev",
        variants=["agent"],
        cases=cases[:2],
        trials=1,
        out_dir=out_dir,
        database_url=PG_URL,
        concurrency=1,
        llm_client_factory=_capturing_agent_factory,
    )
    summary = runner.run()
    assert len(summary["items"]) == 2
    for item_info in summary["items"].values():
        assert item_info["status"] == "needs_review"

    # Verify ActionPlans persisted in Postgres without approval/execution
    engine = create_engine(PG_URL)
    with sessionmaker(bind=engine)() as session:
        runs = session.scalars(select(RunModel).where(RunModel.eval_batch_id == batch_id)).all()
        assert len(runs) == 2
        for r in runs:
            assert r.status == "needs_review"
            plans = session.scalars(select(ActionPlanModel).where(ActionPlanModel.run_id == r.id)).all()
            assert len(plans) == 1
            assert plans[0].status == "proposed"

    # Verify zero sentinel leaks into LLM prompts
    prompt_blob = json.dumps(
        [
            {"messages": [{"role": m.role, "content": m.content} for m in call["messages"]]}
            for cl in recorded_clients
            for call in cl.call_history
        ]
    )
    assert batch_id not in prompt_blob
    for c in cases[:2]:
        assert c.case_id not in prompt_blob
        assert f"SENTINEL_GROUND_TRUTH_{c.case_id}" not in prompt_blob
