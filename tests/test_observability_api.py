"""Tests for read-only observability API endpoints, RBAC, tenant isolation, and S1 responses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from apps.api.auth.dependencies import Principal, get_current_principal, get_db_session
from apps.api.main import app
from observability import PostgresTracer
from tests.test_observability_tracer import _run_scripted_s1


class _FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _FakeResult:
        return self

    def all(self) -> list[dict[str, Any]]:
        return self._rows

    def first(self) -> dict[str, Any] | None:
        return self._rows[0] if self._rows else None


class _MockObsSession:
    """In-memory SQL session responder for /runs/{id}/trace, /llm-calls, /cost, /payload, /cost-summary."""

    def __init__(
        self,
        *,
        tenant_id: UUID,
        run_id: UUID,
        spans: list[dict[str, Any]],
        llm_calls: list[dict[str, Any]],
        eval_batch_id: str = "batch-s1-demo",
    ) -> None:
        self.tenant_id = str(tenant_id)
        self.run_id = str(run_id)
        self.spans = spans
        self.llm_calls = llm_calls
        self.eval_batch_id = eval_batch_id
        self.current_tenant: str | None = None

    def get_bind(self) -> Any:
        return None

    def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> _FakeResult:
        sql = str(stmt)
        p = params or {}
        if "FROM app.runs" in sql and "eval_batch_id" in sql and "app.run_costs" not in sql:
            if p.get("rid") == self.run_id and p.get("tid") == self.tenant_id:
                return _FakeResult([{"id": self.run_id, "tenant_id": self.tenant_id, "eval_batch_id": self.eval_batch_id}])
            return _FakeResult([])
        if "FROM app.trace_spans" in sql:
            return _FakeResult(self.spans)
        if "FROM app.llm_calls" in sql and "WHERE id = :cid" in sql:
            for c in self.llm_calls:
                if str(c["id"]) == str(p.get("cid")) and str(c["tenant_id"]) == str(p.get("tid")):
                    return _FakeResult([c])
            return _FakeResult([])
        if "FROM app.llm_calls" in sql:
            rows = []
            for c in self.llm_calls:
                row = dict(c)
                row["has_payload"] = bool(c.get("prompt_redacted") or c.get("response_redacted"))
                row["purged_at"] = None
                rows.append(row)
            return _FakeResult(rows)
        if "FROM app.run_costs" in sql and "app.runs" in sql:
            if p.get("tid") == self.tenant_id and p.get("bid") == self.eval_batch_id:
                return _FakeResult(
                    [
                        {
                            "run_id": self.run_id,
                            "eval_batch_id": self.eval_batch_id,
                            "billed_cost_usd": "0.00000000",
                            "notional_cost_usd": "0.00076750",
                            "wasted_cost_usd": "0.00000000",
                            "input_tokens": 1350,
                            "output_tokens": 145,
                            "thinking_tokens": 0,
                            "llm_calls": 3,
                            "provider_errors": 0,
                            "price_table_version": "v1:test",
                        }
                    ]
                )
            return _FakeResult([])
        if "FROM app.run_costs" in sql:
            return _FakeResult([])
        return _FakeResult([])


def test_observability_api_s1_responses_rbac_and_tenant_isolation(tmp_path: Path) -> None:
    """Tests /trace, /llm-calls, /llm-calls/{id}/payload, /cost, and /eval-batches/{id}/cost-summary."""
    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    run_id_str, final_state = _run_scripted_s1(tracer, tmp_path)
    run_id = UUID(run_id_str)
    tenant_id = UUID(final_state["tenant_id"])
    other_tenant_id = uuid4()

    db = _MockObsSession(
        tenant_id=tenant_id,
        run_id=run_id,
        spans=tracer.captured_spans,
        llm_calls=tracer.captured_llm_calls,
    )

    viewer = Principal(tenant_id=tenant_id, user_id=uuid4(), role="viewer", is_service=False)
    admin = Principal(tenant_id=tenant_id, user_id=uuid4(), role="admin", is_service=False)
    other_viewer = Principal(tenant_id=other_tenant_id, user_id=uuid4(), role="viewer", is_service=False)

    app.dependency_overrides[get_db_session] = lambda: db
    try:
        client = TestClient(app)

        # 1. Viewer can read /trace, /llm-calls (no payload), /cost
        app.dependency_overrides[get_current_principal] = lambda: viewer
        r_trace = client.get(f"/runs/{run_id}/trace")
        assert r_trace.status_code == 200
        trace_data = r_trace.json()
        assert len(trace_data["spans"]) >= 10

        r_calls = client.get(f"/runs/{run_id}/llm-calls")
        assert r_calls.status_code == 200
        calls_data = r_calls.json()
        assert len(calls_data) == 3
        assert "prompt_redacted" not in calls_data[0]
        assert "response_redacted" not in calls_data[0]

        r_cost = client.get(f"/runs/{run_id}/cost")
        assert r_cost.status_code == 200
        cost_data = r_cost.json()
        assert cost_data["cost_basis_note"] == "estimate from token usage x price table; not a provider invoice"

        # 2. Viewer is forbidden (403) from /llm-calls/{id}/payload and /eval-batches/{id}/cost-summary
        call_id = calls_data[0]["id"]
        assert client.get(f"/llm-calls/{call_id}/payload").status_code == 403
        assert client.get("/eval-batches/batch-s1-demo/cost-summary").status_code == 403

        # 3. Admin can read /llm-calls/{id}/payload (labelled untrusted) and /eval-batches/{id}/cost-summary
        app.dependency_overrides[get_current_principal] = lambda: admin
        r_payload = client.get(f"/llm-calls/{call_id}/payload")
        assert r_payload.status_code == 200
        payload_data = r_payload.json()
        assert payload_data["untrusted"] is True

        r_batch = client.get("/eval-batches/batch-s1-demo/cost-summary")
        assert r_batch.status_code == 200
        assert r_batch.json()["total_runs"] == 1

        # 4. Cross-tenant gets 404
        app.dependency_overrides[get_current_principal] = lambda: other_viewer
        assert client.get(f"/runs/{run_id}/trace").status_code == 404
        assert client.get(f"/runs/{run_id}/llm-calls").status_code == 404
        assert client.get(f"/runs/{run_id}/cost").status_code == 404

        print("\n--- GET /runs/{id}/cost (S1) ---")
        print(json.dumps(cost_data, indent=2))
        print("\n--- GET /runs/{id}/llm-calls[0] (S1) ---")
        print(json.dumps(calls_data[0], indent=2))
        print("\n--- GET /runs/{id}/trace (S1 summary) ---")
        print(json.dumps({"run_id": trace_data["run_id"], "trace_id": trace_data["trace_id"], "span_count": len(trace_data["spans"]), "first_span": trace_data["spans"][0]}, indent=2))
    finally:
        app.dependency_overrides.clear()
