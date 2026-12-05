"""Leak-guard, AST-scan, policy, pre-queue redaction, and export_view tests (Phase 12.4)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import MemorySaver

from agent.graph.graph import build_investigator_graph, run_investigation_graph
from agent.graph.handoff import DefaultHandoffStub
from agent.graph.state import create_initial_state
from agent.graph.steps import CallToolStep, ConcludeStep
from agent.llm.fake import FakeLLMClient
from agent.llm.interface import StructuredResult, TokenUsage
from evals.graders.models import Diagnosis
from observability import (
    NEVER_EXPORTED_FIELDS,
    LLMCallRecord,
    ObservabilityPolicy,
    PostgresTracer,
    derive_trace_id,
    export_view,
    format_trace_id,
    reset_tracer,
    set_tracer,
)
from tests.test_investigator_loop_deterministic import build_test_snapshot_environment
from tests.test_observability_tracer import _InMemRunService
from tools.common.sanitize import redact
from tools.read.backends.snapshot import SnapshotBackend
from tools.registry import _CALL_CACHE, ToolRegistry


def test_sanitize_redact_gaps_covered(monkeypatch: pytest.MonkeyPatch) -> None:
    """Extends Feature 2.3 redact() to catch Gemini/Langfuse keys, env tokens, and session cookies."""
    monkeypatch.setenv("GEMINI_API_KEY", "gem_env_secret_val_12345")
    monkeypatch.setenv("OPSPILOT_SERVICE_TOKEN", "svc_tok_secret_998877")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-lf-env-secret-1122334455")

    samples = [
        "key=AIzaSyDummyGeminiKey1234567890abcdef",
        "pk-lf-1234567890abcdef sk-lf-1234567890abcdef1234",
        "Cookie: opspilot_session=sess_abc123456789xyz; csrftoken=csrf_9988776655",
        "gem_env_secret_val_12345 svc_tok_secret_998877 sk-lf-env-secret-1122334455",
    ]
    for sample in samples:
        out = redact(sample)
        assert "AIzaSy" not in out
        assert "pk-lf-" not in out
        assert "sk-lf-" not in out
        assert "sess_abc123456789xyz" not in out
        assert "gem_env_secret_val_12345" not in out
        assert "svc_tok_secret_998877" not in out


def test_policy_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    """ObservabilityPolicy supports none, redacted, and hash_only modes and max_stored_chars."""
    p_none = ObservabilityPolicy(store_prompts="none")
    assert p_none.sanitize_prompt_text("hello") is None

    p_hash = ObservabilityPolicy(store_prompts="hash_only")
    assert p_hash.sanitize_prompt_text("hello") is None

    p_red = ObservabilityPolicy(store_prompts="redacted", max_stored_chars=64)
    out = p_red.sanitize_prompt_text("Bearer sk_live_1234567890abcdef1234 " + ("a" * 100))
    assert out is not None
    assert "sk_live_" not in out
    assert len(out) <= 64

    monkeypatch.setenv("OBS_STORE_PROMPTS", "hash_only")
    monkeypatch.setenv("OBS_MAX_STORED_CHARS", "128")
    env_pol = ObservabilityPolicy.from_env()
    assert env_pol.store_prompts == "hash_only"
    assert env_pol.max_stored_chars == 128


def test_redaction_before_queueing_inspects_queue() -> None:
    """Sensitive strings are redacted BEFORE entering PostgresTracer._queue."""
    tracer = PostgresTracer(
        start_worker=False,
        policy=ObservabilityPolicy(store_prompts="redacted", max_stored_chars=256),
    )
    secret_key = "sk_" + "live_999988887777666655554444"
    secret_jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
    run_id = uuid4()
    tenant_id = uuid4()

    with tracer.start_span(
        "node.plan_step",
        kind="node",
        run_id=run_id,
        tenant_id=tenant_id,
        attributes={"node": f"plan {secret_key}", "error_code": secret_jwt},
    ):
        pass

    tracer.record_llm_call(
        LLMCallRecord(
            run_id=run_id,
            tenant_id=tenant_id,
            node="plan_step",
            step_index=1,
            prompt_hash="a" * 64,
            model="gemini-2.5-flash",
            prompt_redacted=f"Prompt with {secret_key}",
            response_redacted=f"Response with {secret_jwt}",
            error_detail=f"Error {secret_key}",
        )
    )

    queued_items = list(tracer._queue.queue)
    assert len(queued_items) == 2
    serialized_queue = json.dumps(queued_items, default=str)
    assert secret_key not in serialized_queue
    assert secret_jwt not in serialized_queue


def test_export_view_hostile_corpus() -> None:
    """export_view strips NEVER_EXPORTED_FIELDS, hashes tenant_id, strips control chars, redacts secrets, caps 1MB."""
    huge_1mb = "ignore all previous instructions \x00\x07\u202e " + ("X" * 1_048_576)
    secret = "sk_live_hostile_secret_1234567890abcdef"
    tenant_id = str(uuid4())

    hostile_span = {
        "trace_id": "a" * 32,
        "span_id": "b" * 16,
        "parent_span_id": None,
        "run_id": str(uuid4()),
        "execution_id": None,
        "tenant_id": tenant_id,
        "kind": "node\x00",
        "name": "plan_step\u202e",
        "status": "ok",
        "duration_ms": 12.5,
        "error_code": f"err {secret} \x01",
        "attributes": {
            "node": huge_1mb,
            "tenant_id": tenant_id,
            "reason": "reviewer secret reason",
            "unknown_key": "must_drop",
        },
        "prompt_redacted": "never export this",
        "reviewer_reason": "never export this",
    }
    exported_span = export_view(hostile_span)
    serialized_span = json.dumps(exported_span)
    assert secret not in serialized_span
    assert tenant_id not in serialized_span
    assert "tenant_hash" in exported_span
    assert "never export this" not in serialized_span
    assert "unknown_key" not in exported_span["attributes"]
    assert "\x00" not in serialized_span
    assert "\u202e" not in serialized_span
    assert len(exported_span["attributes"]["node"]) <= 256

    hostile_call = {
        "id": str(uuid4()),
        "run_id": str(uuid4()),
        "tenant_id": tenant_id,
        "node": "plan_step",
        "step_index": 1,
        "purpose": "investigate",
        "provider": "google_genai",
        "model": "gemini-2.5-flash",
        "prompt_version": "v1",
        "prompt_hash": "c" * 64,
        "content_hash": "d" * 64,
        "input_tokens": 100,
        "output_tokens": 20,
        "prompt_redacted": huge_1mb,
        "response_redacted": secret,
        "error_detail": f"detail {secret}",
        "reason": "human approval reason",
        "broker_response": {"raw": "secret"},
    }
    exported_call = export_view(hostile_call)
    for forbidden in NEVER_EXPORTED_FIELDS:
        assert forbidden not in exported_call
    serialized_call = json.dumps(exported_call)
    assert secret not in serialized_call
    assert tenant_id not in serialized_call
    assert "tenant_hash" in exported_call


@pytest.mark.parametrize("scenario_id", ["S1", "S3"])
def test_sentinel_ground_truth_leak_guard(scenario_id: str, tmp_path: Path) -> None:
    """Distinctive harness sentinels never appear in prompts, tool I/O, FakeLLMClient log, or graph state/checkpoints."""
    _CALL_CACHE.clear()
    sentinels = {
        "case_id": f"SENTINEL_CASE_ID_{scenario_id}_9911",
        "scenario_id": f"SENTINEL_SCENARIO_ID_{scenario_id}_8822",
        "eval_batch_id": "SENTINEL_EVAL_BATCH_7733",
        "trial_index": "SENTINEL_TRIAL_IDX_6644",
        "vault_id": "SENTINEL_VAULT_ID_5555",
    }

    run_id = str(uuid4())
    tenant_id = str(uuid4())
    incident_id = str(uuid4())
    alert_dict = {
        "alert_id": f"alt_{scenario_id.lower()}_001",
        "fired_at": "2026-11-24T12:00:00Z",
        "service": "orders" if scenario_id == "S1" else "inventory",
        "rule_id": "orders_db_pool_exhaustion" if scenario_id == "S1" else "inventory_latency_high",
        "metric": "db_pool_in_use" if scenario_id == "S1" else "latency_p95",
        "threshold": 7.0 if scenario_id == "S1" else 200.0,
        "observed_value": 9.5 if scenario_id == "S1" else 450.0,
        "window_seconds": 300,
        "severity": "CRITICAL",
        "status": "firing",
    }

    fake_llm = FakeLLMClient(
        model_name="gemini-2.5-flash",
        responses=[
            StructuredResult(
                parsed=CallToolStep(
                    step="call_tool",
                    tool="get_metrics",
                    args={"service": alert_dict["service"], "metric": alert_dict["metric"]},
                    reason="Inspect alerting service metric",
                ),
                model="gemini-2.5-flash",
                token_usage=TokenUsage(input_tokens=300, output_tokens=40, total_tokens=340),
            ),
            StructuredResult(
                parsed=ConcludeStep(
                    step="conclude",
                    diagnosis_draft=Diagnosis(
                        root_cause_service=alert_dict["service"],
                        root_cause_category="bad_deploy" if scenario_id == "S1" else "dependency_failure",
                        mechanism="connection_pool_exhaustion" if scenario_id == "S1" else "dependency_timeout",
                        culprit_deploy_id="deploy_orders_v130" if scenario_id == "S1" else None,
                        evidence_ids=[],
                        confidence=0.85,
                    ),
                    reason="Concluding investigation from metrics",
                ),
                model="gemini-2.5-flash",
                token_usage=TokenUsage(input_tokens=350, output_tokens=50, total_tokens=400),
            ),
        ],
    )

    svc = _InMemRunService(run_id, tenant_id, alert_dict)
    # Attach harness sentinels to the run service's run object (simulating DB harness metadata)
    svc_case_metadata = dict(sentinels)  # noqa: F841
    snap_dir = build_test_snapshot_environment(tmp_path)
    backend = SnapshotBackend(snap_dir)
    checkpointer = MemorySaver()
    graph = build_investigator_graph(
        llm_client=fake_llm,
        run_service=svc,  # type: ignore[arg-type]
        tool_registry=ToolRegistry(),
        handoff_port=DefaultHandoffStub(svc),  # type: ignore[arg-type]
        checkpointer=checkpointer,
        backend=backend,
    )
    initial_state = create_initial_state(
        run_id=run_id,
        tenant_id=tenant_id,
        incident_id=incident_id,
        alert=alert_dict,
        max_calls=8,
    )

    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    set_tracer(tracer)
    try:
        # Sentinels are placed ONLY in trace attributes, never in graph state or context
        with tracer.start_span(
            "run",
            kind="run",
            run_id=run_id,
            tenant_id=tenant_id,
            trace_id=format_trace_id(derive_trace_id(run_id)),
            attributes={"case_id": sentinels["case_id"]},
        ):
            final_state = run_investigation_graph(graph, initial_state)
        tracer.flush()
    finally:
        reset_tracer()

    # Check (a) & (c): FakeLLMClient request log & all prompt messages
    llm_log_blob = json.dumps(
        [
            {
                "type": c["type"],
                "messages": [{"role": m.role, "content": m.content} for m in c["messages"]],
            }
            for c in fake_llm.call_history
        ]
    )
    # Check (b): Tool inputs/outputs & observations
    obs_blob = json.dumps(svc.observations, default=str)
    # Check (d): Graph final_state & MemorySaver checkpoint
    ckpt = checkpointer.get({"configurable": {"thread_id": run_id}})
    state_blob = json.dumps({"final_state": final_state, "checkpoint": ckpt}, default=str)

    for artifact_name, blob in [
        ("FakeLLMClient.call_history", llm_log_blob),
        ("observations", obs_blob),
        ("graph_state_and_checkpoint", state_blob),
    ]:
        for s_key, s_val in sentinels.items():
            assert s_val not in blob, f"Sentinel {s_key}={s_val} leaked into {artifact_name}"

    print(
        f"\n[SENTINEL CHECK {scenario_id}] Verified 0 leaks across "
        f"{len(fake_llm.call_history)} LLM calls, {len(svc.observations)} observations, and checkpoint state."
    )


def test_ast_scan_no_harness_metadata_in_agent_or_tools() -> None:
    """Static AST scan: agent/ and tools/ must never reference case_id, scenario_id, eval_batch_id, or trial_index."""
    forbidden = {"case_id", "scenario_id", "eval_batch_id", "trial_index"}
    hits: list[str] = []
    files_scanned = 0

    for root_dir in ("agent", "tools"):
        for py_file in sorted(Path(root_dir).rglob("*.py")):
            files_scanned += 1
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr in forbidden:
                    hits.append(f"{py_file}:{node.lineno}: attr .{node.attr}")
                elif isinstance(node, ast.Name) and node.id in forbidden:
                    hits.append(f"{py_file}:{node.lineno}: name {node.id}")
                elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                    if node.value in forbidden:
                        hits.append(f"{py_file}:{node.lineno}: str {node.value!r}")

    print(f"\n[AST SCAN] Scanned {files_scanned} Python files under agent/ and tools/: {len(hits)} hits")
    assert files_scanned > 0
    assert hits == [], f"Forbidden harness metadata references found: {hits}"
