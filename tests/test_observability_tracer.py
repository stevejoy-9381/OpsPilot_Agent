"""Comprehensive unit and integration tests for Feature 12 observability/ package."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from agent.graph.graph import build_investigator_graph, run_investigation_graph
from agent.graph.handoff import DefaultHandoffStub
from agent.graph.state import create_initial_state
from agent.graph.steps import CallToolStep, ConcludeStep
from agent.llm.fake import FakeLLMClient
from agent.llm.interface import LLMError, Message, StructuredResult, TokenUsage
from apps.api.main import app
from evals.graders.models import Diagnosis
from observability import (
    ALLOWED_SPAN_ATTRIBUTES,
    LLMCallRecord,
    NoopTracer,
    PostgresTracer,
    TracedLLMClient,
    create_tracer_from_env,
    derive_trace_id,
    format_trace_id,
    reset_tracer,
    set_tracer,
)
from tests.test_investigator_loop_deterministic import build_test_snapshot_environment
from tools.common.sanitize import redact
from tools.read.backends.snapshot import SnapshotBackend
from tools.registry import _CALL_CACHE, ToolRegistry


class _InMemRunService:
    """Minimal offline RunService stub for scripted graph execution."""

    def __init__(self, run_id: str, tenant_id: str, alert_payload: dict[str, Any]) -> None:
        self.run_id = run_id
        self.tenant_id = tenant_id
        self.alert_payload = alert_payload
        self.events: list[dict[str, Any]] = []
        self.observations: list[dict[str, Any]] = []
        self.diagnoses: list[dict[str, Any]] = []
        self.status = "queued"
        self.version = 1

    class _RunObj:
        def __init__(self, svc: _InMemRunService) -> None:
            self.id = UUID(svc.run_id)
            self.tenant_id = UUID(svc.tenant_id)
            self.status = svc.status
            self.version = svc.version
            self.max_calls = 8
            self.remaining_calls = 8

    @property
    def run_repo(self) -> Any:
        svc = self

        class _Repo:
            def get_by_id(self, ctx: Any, run_id: Any) -> Any:
                return svc._RunObj(svc)

            def get_incident(self, ctx: Any, inc_id: Any) -> Any:
                class _Inc:
                    alert_payload = svc.alert_payload

                return _Inc()

            def get_evidence_list(self, ctx: Any, run_id: Any) -> list[Any]:
                return list(svc.observations)

        return _Repo()

    def transition(self, **kwargs: Any) -> tuple[Any, Any]:
        self.status = kwargs.get("to_status", self.status)
        self.version += 1
        self.events.append(kwargs)
        seq_val = len(self.events)

        class _Evt:
            seq = seq_val

        return self._RunObj(self), _Evt()

    def append_event(self, **kwargs: Any) -> None:
        self.events.append(kwargs)

    def record_observation(self, **kwargs: Any) -> None:
        self.observations.append(kwargs)

    def save_diagnosis(self, **kwargs: Any) -> None:
        self.diagnoses.append(kwargs)

    def record_error(self, **kwargs: Any) -> None:
        pass


def _render_span_tree(spans: list[dict[str, Any]]) -> str:
    """Renders an indented span tree with durations (ms)."""
    by_id = {s["span_id"]: s for s in spans}
    children: dict[str | None, list[dict[str, Any]]] = {}
    for s in spans:
        pid = s["parent_span_id"] if s["parent_span_id"] in by_id else None
        children.setdefault(pid, []).append(s)

    lines: list[str] = []

    def _walk(parent_id: str | None, depth: int) -> None:
        for s in sorted(children.get(parent_id, []), key=lambda x: x["started_at"]):
            indent = "  " * depth
            extra = []
            if s["attributes"].get("tool"):
                extra.append(f"tool={s['attributes']['tool']}")
            if s["attributes"].get("model"):
                extra.append(f"model={s['attributes']['model']}")
            if s["attributes"].get("resumed"):
                extra.append("resumed=true")
            extra_str = f" ({', '.join(extra)})" if extra else ""
            lines.append(
                f"{indent}- {s['name']} [{s['kind']}] status={s['status']} duration_ms={s['duration_ms']:.2f}{extra_str}"
            )
            _walk(s["span_id"], depth + 1)

    _walk(None, 0)
    return "\n".join(lines)


def _run_scripted_s1(tracer: PostgresTracer, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    _CALL_CACHE.clear()
    run_id = str(uuid4())
    tenant_id = str(uuid4())
    incident_id = str(uuid4())
    alert_dict = {
        "alert_id": "alt_s1_001",
        "fired_at": "2026-11-24T12:00:00Z",
        "service": "orders",
        "rule_id": "orders_db_pool_exhaustion",
        "metric": "db_pool_in_use",
        "threshold": 7.0,
        "observed_value": 9.5,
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
                    args={"service": "orders", "metric": "db_pool_in_use"},
                    reason="Check orders DB pool utilization",
                ),
                model="gemini-2.5-flash",
                token_usage=TokenUsage(input_tokens=400, output_tokens=45, total_tokens=445),
                latency_ms=12.3,
            ),
            StructuredResult(
                parsed=CallToolStep(
                    step="call_tool",
                    tool="search_logs",
                    args={"service": "orders", "level": "error"},
                    reason="Check orders error logs for pool exhaustion",
                ),
                model="gemini-2.5-flash",
                token_usage=TokenUsage(input_tokens=450, output_tokens=40, total_tokens=490),
                latency_ms=11.1,
            ),
            StructuredResult(
                parsed=ConcludeStep(
                    step="conclude",
                    diagnosis_draft=Diagnosis(
                        root_cause_service="orders",
                        root_cause_category="bad_deploy",
                        mechanism="connection_pool_exhaustion",
                        culprit_deploy_id="deploy_orders_v130",
                        evidence_ids=[],
                        confidence=0.9,
                    ),
                    reason="Orders connection pool exhausted after deploy",
                ),
                model="gemini-2.5-flash",
                token_usage=TokenUsage(input_tokens=500, output_tokens=60, total_tokens=560),
                latency_ms=14.8,
            ),
        ],
    )

    svc = _InMemRunService(run_id, tenant_id, alert_dict)
    snap_dir = build_test_snapshot_environment(tmp_path)
    backend = SnapshotBackend(snap_dir)
    reg = ToolRegistry()
    graph = build_investigator_graph(
        llm_client=fake_llm,
        run_service=svc,  # type: ignore[arg-type]
        tool_registry=reg,
        handoff_port=DefaultHandoffStub(svc),  # type: ignore[arg-type]
        checkpointer=MemorySaver(),
        backend=backend,
    )
    initial_state = create_initial_state(
        run_id=run_id,
        tenant_id=tenant_id,
        incident_id=incident_id,
        alert=alert_dict,
        max_calls=8,
    )

    set_tracer(tracer)
    try:
        with tracer.start_span(
            "run",
            kind="run",
            run_id=run_id,
            tenant_id=tenant_id,
            trace_id=format_trace_id(derive_trace_id(run_id)),
        ):
            final_state = run_investigation_graph(graph, initial_state)
        tracer.flush(timeout_s=2.0)
    finally:
        reset_tracer()

    return run_id, final_state


def test_scripted_s1_span_tree_shape(tmp_path: Path) -> None:
    """Scripted S1 run produces run -> node -> (llm.call, tool.*) span tree."""
    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    run_id, _ = _run_scripted_s1(tracer, tmp_path)

    spans = tracer.captured_spans
    expected_trace_id = format_trace_id(derive_trace_id(run_id))
    assert len(spans) >= 10
    assert all(s["trace_id"] == expected_trace_id for s in spans)

    names = [s["name"] for s in spans]
    assert "run" in names
    assert "node.load_context" in names
    assert "node.plan_step" in names
    assert "node.call_tool" in names
    assert "node.record" in names
    assert "node.conclude" in names
    assert "node.finalize" in names
    assert "llm.call" in names
    assert "tool.get_metrics" in names
    assert "tool.search_logs" in names

    # Verify parent-child hierarchy: llm.call is child of node.plan_step; tool.* is child of node.call_tool
    by_id = {s["span_id"]: s for s in spans}
    for s in spans:
        if s["name"] == "llm.call":
            assert by_id[s["parent_span_id"]]["name"] == "node.plan_step"
        elif s["name"].startswith("tool."):
            assert by_id[s["parent_span_id"]]["name"] == "node.call_tool"

    assert len(tracer.captured_llm_calls) == 3
    tree_str = _render_span_tree(spans)
    print("\n--- Scripted S1 Span Tree ---\n" + tree_str)


def test_retry_attempts_recorded() -> None:
    """TracedLLMClient records attempt counts and error_type on retries."""
    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    run_id = str(uuid4())
    tenant_id = str(uuid4())

    fake = FakeLLMClient(
        model_name="gemini-2.5-flash",
        responses=[
            StructuredResult(
                model="gemini-2.5-flash",
                attempts=3,
                latency_ms=42.0,
                error=LLMError(error_type="provider_error", message="429 rate limit"),
            )
        ],
    )
    wrapped = TracedLLMClient(
        fake,
        tracer=tracer,
        run_id=run_id,
        tenant_id=tenant_id,
        node="plan_step",
        step_index=1,
    )
    res = wrapped.generate_structured([Message(role="user", content="diagnose")], CallToolStep)
    tracer.flush(timeout_s=2.0)
    tracer.shutdown()

    assert res.error is not None
    assert len(tracer.captured_llm_calls) == 1
    lc = tracer.captured_llm_calls[0]
    assert lc["attempt"] == 3
    assert lc["error_type"] == "provider_error"
    llm_span = next(s for s in tracer.captured_spans if s["name"] == "llm.call")
    assert llm_span["attributes"]["attempt"] == 3
    assert llm_span["status"] == "error"


def test_failing_db_does_not_break_run(tmp_path: Path) -> None:
    """A failing DB writer never raises into callers; the investigation run still completes."""

    def failing_writer(spans: list[dict[str, Any]], llm_calls: list[dict[str, Any]]) -> None:
        raise RuntimeError("Simulated PostgreSQL outage")

    tracer = PostgresTracer(capture_in_memory=True, writer_fn=failing_writer)
    run_id, final_state = _run_scripted_s1(tracer, tmp_path)

    assert final_state["run_id"] == run_id
    assert tracer.metrics()["export_errors"] >= 1


def test_queue_overflow_counter_and_healthz_metrics() -> None:
    """Overflow drops newest spans/calls and exposes dropped counters via metrics() and /healthz/observability."""
    tracer = PostgresTracer(queue_maxsize=2, start_worker=False, capture_in_memory=True, writer_fn=None)
    run_id = uuid4()
    tenant_id = uuid4()

    for i in range(5):
        with tracer.start_span(f"s{i}", kind="node", run_id=run_id, tenant_id=tenant_id):
            pass

    tracer.record_llm_call(
        LLMCallRecord(
            run_id=run_id,
            tenant_id=tenant_id,
            node="plan_step",
            step_index=1,
            prompt_hash="a" * 64,
            model="gemini-2.5-flash",
        )
    )

    m = tracer.metrics()
    assert m["dropped_spans"] == 3
    assert m["dropped_llm_calls"] == 1
    assert m["queue_depth"] == 2

    set_tracer(tracer)
    try:
        client = TestClient(app)
        resp = client.get("/healthz/observability")
        assert resp.status_code == 200
        assert resp.json()["dropped_spans"] == 3
        assert resp.json()["dropped_llm_calls"] == 1
    finally:
        reset_tracer()


def test_resume_trace_continuity() -> None:
    """After worker restart/resume, new spans attach to the same deterministic run trace_id with resumed=true."""
    run_id = uuid4()
    tenant_id = uuid4()
    expected_tid = format_trace_id(derive_trace_id(run_id))

    # Simulate initial worker process
    tracer1 = PostgresTracer(capture_in_memory=True, writer_fn=None)
    with tracer1.start_span("run", kind="run", run_id=run_id, tenant_id=tenant_id, trace_id=expected_tid):
        with tracer1.start_span("node.await_review", kind="node", run_id=run_id, tenant_id=tenant_id):
            pass
    tracer1.flush()
    tracer1.shutdown()

    # Simulate restarted worker process
    tracer2 = PostgresTracer(capture_in_memory=True, writer_fn=None)
    with tracer2.start_span(
        "run",
        kind="run",
        run_id=run_id,
        tenant_id=tenant_id,
        trace_id=format_trace_id(derive_trace_id(run_id)),
        attributes={"resumed": True},
    ):
        with tracer2.start_span(
            "node.resume",
            kind="node",
            run_id=run_id,
            tenant_id=tenant_id,
            attributes={"node": "resume", "resumed": True},
        ):
            pass
    tracer2.flush()
    tracer2.shutdown()

    assert all(s["trace_id"] == expected_tid for s in tracer1.captured_spans)
    assert all(s["trace_id"] == expected_tid for s in tracer2.captured_spans)
    assert all(s["attributes"].get("resumed") is True for s in tracer2.captured_spans)


def test_secret_scan_over_captured_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    """No raw admin tokens, session cookies, API keys, or literal secrets appear in captured spans/calls."""
    known_secrets = [
        "super_secret_lab_admin_tok_999",
        "AIzaSyDummyGeminiApiKeyValue123456",
        "sk_" + "live_1234567890abcdef1234567890",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
    ]
    monkeypatch.setenv("LAB_ADMIN_TOKEN", known_secrets[0])
    monkeypatch.setenv("GEMINI_API_KEY", known_secrets[1])

    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None, store_prompts=True)
    run_id = uuid4()
    tenant_id = uuid4()

    with tracer.start_span(
        "node.plan_step",
        kind="node",
        run_id=run_id,
        tenant_id=tenant_id,
        attributes={
            "node": f"plan_step {known_secrets[0]} {known_secrets[2]}",
            "error_code": f"Bearer {known_secrets[3]}",
        },
    ):
        tracer.record_llm_call(
            LLMCallRecord(
                run_id=run_id,
                tenant_id=tenant_id,
                node="plan_step",
                step_index=1,
                prompt_hash="b" * 64,
                model="gemini-2.5-flash",
                prompt_redacted=f"api_key={known_secrets[1]} cookie opspilot_session={known_secrets[3]}",
                response_redacted=f"Authorization: Bearer {known_secrets[2]}",
                error_detail=f"token={known_secrets[0]}",
            )
        )
    tracer.flush()
    tracer.shutdown()

    serialized = json.dumps(
        {"spans": tracer.captured_spans, "llm_calls": tracer.captured_llm_calls},
        default=str,
    )
    for secret in known_secrets:
        assert secret not in serialized, f"Secret leaked into observability capture: {secret}"
    # Feature 2.3 redact() should be idempotent on all redacted text fields
    for lc in tracer.captured_llm_calls:
        for field in ("prompt_redacted", "response_redacted", "error_detail"):
            if lc[field] is not None:
                assert redact(lc[field]) == lc[field]


def test_attribute_allowlist_drops_unknown_and_nested() -> None:
    """Unknown keys and nested values are dropped and counted."""
    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    run_id = uuid4()
    tenant_id = uuid4()

    with tracer.start_span(
        "node.plan_step",
        kind="node",
        run_id=run_id,
        tenant_id=tenant_id,
        attributes={
            "node": "plan_step",
            "unknown_secret_field": "drop_me",
            "raw_logs": "drop_me_too",
            "tool": {"nested": "not_allowed"},
        },
    ):
        pass
    tracer.flush()
    tracer.shutdown()

    sp = tracer.captured_spans[0]
    assert set(sp["attributes"].keys()).issubset(ALLOWED_SPAN_ATTRIBUTES)
    assert sp["attributes"] == {"node": "plan_step"}
    assert tracer.metrics()["dropped_attributes"] == 3


def test_observability_import_graph() -> None:
    """observability/ must never import from agent.graph, agent.prompts, agent.worker, broker, verifier, or apps.api."""
    forbidden_prefixes = (
        "agent.graph",
        "agent.prompts",
        "agent.worker",
        "broker",
        "verifier",
        "apps.api",
    )
    obs_dir = Path("observability")
    for py_file in obs_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(forbidden_prefixes), (
                        f"{py_file} imports forbidden module {alias.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(forbidden_prefixes), (
                    f"{py_file} imports from forbidden module {node.module}"
                )


def test_factory_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    """Factory picks NoopTracer or PostgresTracer based on OBS_BACKEND and kill switch."""
    monkeypatch.setenv("OBS_BACKEND", "noop")
    assert isinstance(create_tracer_from_env(), NoopTracer)

    monkeypatch.setenv("OBS_BACKEND", "postgres")
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "false")
    assert isinstance(create_tracer_from_env(), NoopTracer)

    monkeypatch.setenv("OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("OBS_BACKEND", "postgres")
    t = create_tracer_from_env()
    assert isinstance(t, PostgresTracer)
    t.shutdown()
