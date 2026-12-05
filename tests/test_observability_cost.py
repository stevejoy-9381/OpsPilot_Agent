"""Tests for observability/cost.py, config/prices.yaml, Gemini usage capture, and zero-LLM boundaries."""

from __future__ import annotations

import ast
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from agent.llm.gemini import GeminiClient
from agent.llm.interface import TokenBudgetGuard
from observability import (
    PostgresTracer,
    UnverifiedModelPriceError,
    compute_run_cost,
    cost_for_call,
    cost_per_correct_resolution,
    estimate_worst_case_run_cost,
    load_price_table,
    require_model_prices,
)
from tests.test_observability_tracer import _run_scripted_s1


def test_price_table_loader_and_unverified_handling() -> None:
    """Loads config/prices.yaml and fails loudly on null/unknown prices unless free_tier_only."""
    pt = load_price_table()
    assert pt.currency == "USD"
    assert pt.price_table_version.startswith("v1:")
    assert "gemini-2.5-flash" in pt.models
    assert pt.models["gemini-2.5-flash"].input_per_1m_usd == Decimal("0.30")
    assert pt.models["unverified-model"].input_per_1m_usd is None

    with pytest.raises(UnverifiedModelPriceError):
        require_model_prices(pt, "unverified-model")

    with pytest.raises(UnverifiedModelPriceError):
        require_model_prices(pt, "nonexistent-model-xyz")

    # free_tier_only=True allows unverified/unknown models without raising
    unverified_entry = require_model_prices(pt, "unverified-model", free_tier_only=True)
    assert unverified_entry.input_per_1m_usd is None
    unknown_free = require_model_prices(pt, "nonexistent-model-xyz", free_tier_only=True)
    assert unknown_free.free_tier is True


def test_gemini_usage_metadata_capture_and_incomplete_nulls() -> None:
    """GeminiClient._extract_token_usage preserves None (not 0) and marks usage_incomplete=True."""
    client = object.__new__(GeminiClient)

    # 1. Full metadata with thoughts and cached tokens
    resp_full = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=1000,
            candidates_token_count=200,
            thoughts_token_count=50,
            cached_content_token_count=300,
            total_token_count=1250,
        )
    )
    u_full = client._extract_token_usage(resp_full)  # type: ignore[arg-type]
    assert u_full.input_tokens == 1000
    assert u_full.output_tokens == 200
    assert u_full.thinking_tokens == 50
    assert u_full.cached_tokens == 300
    assert u_full.usage_incomplete is False

    # 2. Missing usage_metadata -> all None, usage_incomplete=True
    resp_none = SimpleNamespace(usage_metadata=None)
    u_none = client._extract_token_usage(resp_none)  # type: ignore[arg-type]
    assert u_none.input_tokens is None
    assert u_none.output_tokens is None
    assert u_none.thinking_tokens is None
    assert u_none.usage_incomplete is True

    # 3. Missing candidates_token_count -> output_tokens=None, usage_incomplete=True
    resp_partial = SimpleNamespace(
        usage_metadata=SimpleNamespace(
            prompt_token_count=500,
            candidates_token_count=None,
            thoughts_token_count=None,
            cached_content_token_count=None,
            total_token_count=None,
        )
    )
    u_part = client._extract_token_usage(resp_partial)  # type: ignore[arg-type]
    assert u_part.input_tokens == 500
    assert u_part.output_tokens is None
    assert u_part.thinking_tokens is None
    assert u_part.usage_incomplete is True


@pytest.mark.parametrize(
    ("call", "free_tier_only", "exp_billed", "exp_notional", "exp_incomplete"),
    [
        # Paid gemini-2.5-flash: 1M in ($0.30) + 1M out ($2.50) = $2.80
        (
            {"model": "gemini-2.5-flash", "input_tokens": 1_000_000, "output_tokens": 1_000_000},
            False,
            Decimal("2.80000000"),
            Decimal("2.80000000"),
            False,
        ),
        # With thinking tokens (100k * $2.50/1M = $0.25) and cached tokens (falls back to $0.30/1M since cached price is null)
        (
            {
                "model": "gemini-2.5-flash",
                "input_tokens": 200_000,
                "output_tokens": 100_000,
                "thinking_tokens": 100_000,
                "cached_tokens": 50_000,
            },
            False,
            Decimal("0.56000000"),
            Decimal("0.56000000"),
            False,
        ),
        # Free tier: billed=0, notional>0
        (
            {"model": "gemini-2.5-flash", "input_tokens": 1_000_000, "output_tokens": 1_000_000},
            True,
            Decimal("0.00000000"),
            Decimal("2.80000000"),
            False,
        ),
        # Fake model: both 0
        (
            {"model": "fake-model", "input_tokens": 5000, "output_tokens": 500},
            False,
            Decimal("0.00000000"),
            Decimal("0.00000000"),
            False,
        ),
        # Null tokens: usage_incomplete=True, notional=None
        (
            {"model": "gemini-2.5-flash", "raw_input_tokens": None, "raw_output_tokens": 100},
            False,
            None,
            None,
            True,
        ),
        # Unverified model: usage_incomplete=True, both None
        (
            {"model": "unverified-model", "input_tokens": 1000, "output_tokens": 100},
            False,
            None,
            None,
            True,
        ),
    ],
)
def test_cost_for_call_table(
    call: dict[str, object],
    free_tier_only: bool,
    exp_billed: Decimal | None,
    exp_notional: Decimal | None,
    exp_incomplete: bool,
) -> None:
    """Table-driven cost_for_call tests covering thinking, cached, free-tier, null tokens, and unverified models."""
    pt = load_price_table()
    res = cost_for_call(call, pt, free_tier_only=free_tier_only)
    assert res.billed_usd == exp_billed
    assert res.notional_usd == exp_notional
    assert res.usage_incomplete is exp_incomplete


def test_compute_run_cost_s1_determinism_and_wasted_spend(tmp_path: Path) -> None:
    """Computes deterministic RunCost for scripted S1 run and accounts wasted spend on errors."""
    pt = load_price_table()
    tracer = PostgresTracer(capture_in_memory=True, writer_fn=None)
    run_id, _ = _run_scripted_s1(tracer, tmp_path)

    rc1 = compute_run_cost(
        run_id,
        calls=tracer.captured_llm_calls,
        spans=tracer.captured_spans,
        price_table=pt,
        free_tier_only=True,
    )
    rc2 = compute_run_cost(
        run_id,
        calls=tracer.captured_llm_calls,
        spans=tracer.captured_spans,
        price_table=pt,
        free_tier_only=True,
    )

    assert rc1.model_dump(exclude={"computed_at"}) == rc2.model_dump(exclude={"computed_at"})
    assert rc1.llm_calls == 3
    assert rc1.tool_calls == 2
    assert rc1.input_tokens == 1350
    assert rc1.output_tokens == 145
    assert rc1.billed_cost_usd == Decimal("0.00000000")
    assert rc1.notional_cost_usd is not None and rc1.notional_cost_usd > Decimal("0")
    assert rc1.wasted_cost_usd == Decimal("0.00000000")

    print("\n--- Scripted S1 Cost Breakdown ---")
    print(json.dumps(rc1.model_dump(mode="json", exclude={"computed_at"}), indent=2))

    # Wasted cost test with provider_error & timeout calls
    err_calls = list(tracer.captured_llm_calls) + [
        {
            "purpose": "investigate",
            "model": "gemini-2.5-flash",
            "input_tokens": 1000,
            "output_tokens": 0,
            "error_type": "provider_error",
        },
        {
            "purpose": "investigate",
            "model": "gemini-2.5-flash",
            "input_tokens": 1000,
            "output_tokens": 100,
            "error_type": "timeout",
        },
    ]
    rc_err = compute_run_cost(run_id, calls=err_calls, spans=tracer.captured_spans, price_table=pt)
    assert rc_err.provider_errors == 2
    assert rc_err.wasted_cost_usd == Decimal("0.00085000")


def test_cost_per_correct_resolution_batches(tmp_path: Path) -> None:
    """Tests cost_per_correct_resolution across 4 synthetic batches (0 correct, 1 correct, mixed CSV, unverified)."""
    pt = load_price_table()

    def _mk_rc(batch_id: str, idx: int, model: str = "gemini-2.5-flash") -> tuple[str, object]:
        rid = str(uuid4())
        rc = compute_run_cost(
            rid,
            calls=[{"purpose": "investigate", "model": model, "input_tokens": 10_000, "output_tokens": 1_000}],
            price_table=pt,
            eval_batch_id=batch_id,
            free_tier_only=True,
        )
        return rid, rc

    # Batch A: 0 correctly resolved -> undefined
    r_a1, rc_a1 = _mk_rc("batch_A_zero_correct", 1)
    r_a2, rc_a2 = _mk_rc("batch_A_zero_correct", 2)
    res_a = cost_per_correct_resolution(
        "batch_A_zero_correct",
        run_costs=[rc_a1, rc_a2],
        grades=[
            {"run_id": r_a1, "recovery_outcome": "not_recovered", "diagnosis_correct": True},
            {"run_id": r_a2, "recovery_outcome": "recovered_verified", "diagnosis_correct": False},
        ],
    )
    assert res_a.undefined is True
    assert res_a.cost_per_correct_notional_usd is None
    assert res_a.reason == "zero_correctly_resolved_runs"

    # Batch B: 1 of 4 correctly resolved
    b_runs = [_mk_rc("batch_B_one_of_four", i) for i in range(4)]
    res_b = cost_per_correct_resolution(
        "batch_B_one_of_four",
        run_costs=[rc for _, rc in b_runs],
        grades=[
            {"run_id": b_runs[0][0], "recovery_outcome": "recovered_verified", "diagnosis_correct": True},
            {"run_id": b_runs[1][0], "recovery_outcome": "not_recovered", "diagnosis_correct": True},
            {"run_id": b_runs[2][0], "recovery_outcome": "recovered_but_unverified", "diagnosis_correct": True},
            {"run_id": b_runs[3][0], "recovery_outcome": "correctly_escalated", "diagnosis_correct": False},
        ],
    )
    assert res_b.undefined is False
    assert res_b.correctly_resolved_runs == 1
    assert res_b.cost_per_correct_notional_usd == res_b.total_notional_usd

    # Batch C: mixed (3 of 5 correctly resolved) loaded from CSV file
    c_runs = [_mk_rc("batch_C_mixed_csv", i) for i in range(5)]
    csv_path = tmp_path / "grades_c.csv"
    csv_lines = ["run_id,recovery_outcome,diagnosis_correct"]
    for i, (rid, _) in enumerate(c_runs):
        rec = "recovered_verified" if i < 3 else "not_recovered"
        diag = "true" if i < 4 else "false"
        csv_lines.append(f"{rid},{rec},{diag}")
    csv_path.write_text("\n".join(csv_lines), encoding="utf-8")

    res_c = cost_per_correct_resolution(
        "batch_C_mixed_csv",
        run_costs=[rc for _, rc in c_runs],
        grades=csv_path,
    )
    assert res_c.undefined is False
    assert res_c.correctly_resolved_runs == 3

    # Batch D: unverified model price -> not evaluable
    d_rid, d_rc = _mk_rc("batch_D_unverified_price", 0, model="unverified-model")
    res_d = cost_per_correct_resolution(
        "batch_D_unverified_price",
        run_costs=[d_rc],
        grades=[{"run_id": d_rid, "recovery_outcome": "recovered_verified", "diagnosis_correct": True}],
    )
    assert res_d.undefined is True
    assert res_d.reason == "not_evaluable_unverified_model_price"

    print("\n--- Cost Per Correct Resolution (4 Synthetic Batches) ---")
    print("batch_id | total_runs | correct | total_notional_usd | cost_per_correct_notional_usd | undefined | reason")
    for r in (res_a, res_b, res_c, res_d):
        print(
            f"{r.batch_id} | {r.total_runs} | {r.correctly_resolved_runs} | "
            f"{r.total_notional_usd} | {r.cost_per_correct_notional_usd} | {r.undefined} | {r.reason}"
        )


def test_pre_run_worst_case_estimator_and_budget_guard() -> None:
    """Worst-case estimator links with TokenBudgetGuard and config/prices.yaml."""
    guard = TokenBudgetGuard(max_tokens=40_192)
    est = estimate_worst_case_run_cost(
        "gemini-2.5-flash",
        max_calls=8,
        max_prompt_tokens_per_call=4000,
        max_output_tokens_per_call=1024,
        batch_size=180,
        budget_guard=guard,
    )
    assert est.estimate_label == "PRE-RUN WORST-CASE ESTIMATE (NOT BILLING)"
    assert est.max_total_tokens_budget == 40_192
    assert est.worst_case_notional_usd == Decimal("0.03008000")
    assert est.batch_worst_case_notional_usd == Decimal("5.41440000")


def test_zero_llm_calls_in_broker_verifier_approval() -> None:
    """Broker, Verifier, and ApprovalService never import LLMClient or emit llm_calls."""
    forbidden_imports = ("agent.llm", "google.genai", "TracedLLMClient")
    for target in (
        Path("broker"),
        Path("verifier"),
        Path("apps/api/services/approval_service.py"),
    ):
        files = [target] if target.is_file() else list(target.rglob("*.py"))
        for py_file in files:
            src = py_file.read_text(encoding="utf-8")
            tree = ast.parse(src, filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    assert not any(node.module.startswith(f) for f in forbidden_imports), (
                        f"{py_file} imports {node.module}"
                    )
            assert "record_llm_call" not in src, f"{py_file} must never call record_llm_call"
