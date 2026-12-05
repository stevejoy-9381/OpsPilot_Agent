"""Cost accounting, price table loader, run cost aggregation, and pre-run estimators."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field

from agent.llm.interface import TokenBudgetGuard

DEFAULT_PRICES_PATH = Path("config/prices.yaml")
ONE_MILLION = Decimal("1000000")
WASTED_ERROR_TYPES = frozenset(
    {"provider_error", "schema_validation_failed", "schema_failure", "timeout"}
)
INCLUDED_PURPOSES = frozenset({"investigate", "propose", "baseline_b2", "judge"})


class UnverifiedModelPriceError(ValueError):
    """Raised when a model's price is null/missing and free_tier_only is False."""


class PriceEntry(BaseModel):
    """Single model pricing entry per 1,000,000 tokens."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input_per_1m_usd: Decimal | None = None
    output_per_1m_usd: Decimal | None = None
    thinking_per_1m_usd: Decimal | None = None
    cached_input_per_1m_usd: Decimal | None = None
    free_tier: bool = False
    checked_on: str
    source_url: str


class PriceTable(BaseModel):
    """Loaded and version-hashed model price table."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    currency: str = "USD"
    models: dict[str, PriceEntry]
    price_table_version: str


def load_price_table(path: str | Path = DEFAULT_PRICES_PATH) -> PriceTable:
    """Loads config/prices.yaml and computes a deterministic price_table_version hash."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    currency = str(raw.get("currency", "USD"))
    raw_models = raw.get("models", {})
    models: dict[str, PriceEntry] = {}
    for name, entry in raw_models.items():
        models[str(name)] = PriceEntry(
            input_per_1m_usd=Decimal(str(entry["input_per_1m_usd"]))
            if entry.get("input_per_1m_usd") is not None
            else None,
            output_per_1m_usd=Decimal(str(entry["output_per_1m_usd"]))
            if entry.get("output_per_1m_usd") is not None
            else None,
            thinking_per_1m_usd=Decimal(str(entry["thinking_per_1m_usd"]))
            if entry.get("thinking_per_1m_usd") is not None
            else None,
            cached_input_per_1m_usd=Decimal(str(entry["cached_input_per_1m_usd"]))
            if entry.get("cached_input_per_1m_usd") is not None
            else None,
            free_tier=bool(entry.get("free_tier", False)),
            checked_on=str(entry["checked_on"]),
            source_url=str(entry["source_url"]),
        )

    canonical = json.dumps(
        {
            "currency": currency,
            "models": {k: v.model_dump(mode="json") for k, v in sorted(models.items())},
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    version_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return PriceTable(
        currency=currency,
        models=models,
        price_table_version=f"v1:{version_hash}",
    )


def require_model_prices(
    price_table: PriceTable,
    model: str,
    *,
    free_tier_only: bool = False,
) -> PriceEntry:
    """Returns the PriceEntry for `model`, failing loudly if unverified/null unless free_tier_only."""
    entry = price_table.models.get(model)
    if entry is None:
        if free_tier_only:
            return PriceEntry(
                input_per_1m_usd=Decimal("0"),
                output_per_1m_usd=Decimal("0"),
                thinking_per_1m_usd=Decimal("0"),
                cached_input_per_1m_usd=Decimal("0"),
                free_tier=True,
                checked_on="free_tier_only",
                source_url="free_tier_only",
            )
        raise UnverifiedModelPriceError(f"Model '{model}' not found in price table")

    if (entry.input_per_1m_usd is None or entry.output_per_1m_usd is None) and not free_tier_only:
        raise UnverifiedModelPriceError(
            f"Model '{model}' has unverified (null) price in price table (checked_on={entry.checked_on})"
        )
    return entry


class CallCostResult(BaseModel):
    """Pure cost calculation result for a single LLM call."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    billed_usd: Decimal | None
    notional_usd: Decimal | None
    usage_incomplete: bool
    invalid_usage: bool = False


def _get_field(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def cost_for_call(
    call: Mapping[str, Any] | Any,
    price_table: PriceTable,
    *,
    free_tier_only: bool = False,
) -> CallCostResult:
    """Computes billed_usd and notional_usd for a single LLM call (pure function)."""
    model = str(_get_field(call, "model", ""))
    entry = price_table.models.get(model)

    in_tok = _get_field(call, "raw_input_tokens", _get_field(call, "input_tokens"))
    out_tok = _get_field(call, "raw_output_tokens", _get_field(call, "output_tokens"))
    think_tok = _get_field(call, "raw_thinking_tokens", _get_field(call, "thinking_tokens"))
    cached_tok = _get_field(call, "raw_cached_tokens", _get_field(call, "cached_tokens"))
    incomplete_flag = bool(_get_field(call, "usage_incomplete", False))
    usage_incomplete = incomplete_flag or in_tok is None or out_tok is None

    if entry is None or entry.input_per_1m_usd is None or entry.output_per_1m_usd is None:
        if free_tier_only:
            return CallCostResult(
                billed_usd=Decimal("0.00000000"),
                notional_usd=None,
                usage_incomplete=usage_incomplete,
            )
        return CallCostResult(
            billed_usd=None,
            notional_usd=None,
            usage_incomplete=True,
        )

    if in_tok is None or out_tok is None:
        return CallCostResult(
            billed_usd=Decimal("0.00000000") if (entry.free_tier or free_tier_only) else None,
            notional_usd=None,
            usage_incomplete=True,
        )

    # Reject negative or absurd token counts (> 10M tokens per single call)
    max_sane_tokens = 10_000_000
    for tok_val in (in_tok, out_tok, think_tok, cached_tok):
        if tok_val is not None and (int(tok_val) < 0 or int(tok_val) > max_sane_tokens):
            return CallCostResult(
                billed_usd=None,
                notional_usd=None,
                usage_incomplete=True,
                invalid_usage=True,
            )

    t_cached = max(0, int(cached_tok)) if cached_tok is not None else 0
    t_in = max(0, int(in_tok))
    t_uncached_in = max(0, t_in - t_cached)
    t_out = max(0, int(out_tok))
    t_think = max(0, int(think_tok)) if think_tok is not None else 0

    p_in = entry.input_per_1m_usd
    p_out = entry.output_per_1m_usd
    p_think = entry.thinking_per_1m_usd if entry.thinking_per_1m_usd is not None else p_out
    p_cached = (
        entry.cached_input_per_1m_usd if entry.cached_input_per_1m_usd is not None else p_in
    )

    notional = (
        Decimal(t_uncached_in) * p_in
        + Decimal(t_cached) * p_cached
        + Decimal(t_out) * p_out
        + Decimal(t_think) * p_think
    ) / ONE_MILLION
    notional_q = notional.quantize(Decimal("0.00000001"))

    if entry.free_tier or free_tier_only:
        billed_q = Decimal("0.00000000")
    else:
        billed_q = notional_q

    return CallCostResult(
        billed_usd=billed_q,
        notional_usd=notional_q,
        usage_incomplete=usage_incomplete,
    )


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    k = (len(ordered) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(ordered[int(k)], 3)
    return round(ordered[f] + (ordered[c] - ordered[f]) * (k - f), 3)


class RunCost(BaseModel):
    """Aggregated run cost and latency summary (maps to app.run_costs)."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    tenant_id: str | None = None
    eval_batch_id: str | None = None
    computed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    price_table_version: str
    billed_cost_usd: Decimal | None
    notional_cost_usd: Decimal | None
    input_tokens: int
    output_tokens: int
    thinking_tokens: int
    llm_calls: int
    provider_errors: int
    wasted_cost_usd: Decimal | None
    node_latency_p50_ms: dict[str, float]
    node_latency_p95_ms: dict[str, float]
    total_wall_ms: float | None = None
    tool_calls: int = 0
    verifier_ms: float | None = None
    usage_incomplete: bool = False
    price_table_drift: bool = False
    version: int = 1


def compute_run_cost(
    run_id: str | UUID,
    *,
    calls: Sequence[Mapping[str, Any] | Any] = (),
    spans: Sequence[Mapping[str, Any] | Any] = (),
    price_table: PriceTable | None = None,
    expected_price_table_version: str | None = None,
    session: Any = None,
    eval_batch_id: str | None = None,
    tenant_id: str | UUID | None = None,
    free_tier_only: bool = False,
) -> RunCost:
    """Aggregates llm_calls and trace_spans into a deterministic RunCost (and upserts app.run_costs if session given)."""
    pt = price_table or load_price_table()
    rid_str = str(run_id)
    tid_str = str(tenant_id) if tenant_id is not None else None

    if session is not None and not calls and not spans:
        from sqlalchemy import text

        call_rows = session.execute(
            text("SELECT * FROM app.llm_calls WHERE run_id = :rid ORDER BY step_index ASC"),
            {"rid": rid_str},
        ).mappings().all()
        span_rows = session.execute(
            text("SELECT * FROM app.trace_spans WHERE run_id = :rid ORDER BY started_at ASC"),
            {"rid": rid_str},
        ).mappings().all()
        calls = list(call_rows)
        spans = list(span_rows)

    relevant_calls_raw = [
        c for c in calls if _get_field(c, "purpose", "investigate") in INCLUDED_PURPOSES
    ]
    # Deduplicate by (node, step_index, attempt) for idempotent crash/resume cost accounting
    seen_call_keys: set[tuple[Any, ...]] = set()
    relevant_calls: list[Any] = []
    for idx, c in enumerate(relevant_calls_raw):
        node_val = _get_field(c, "node")
        step_val = _get_field(c, "step_index")
        if node_val is not None and step_val is not None:
            ckey: tuple[Any, ...] = (node_val, step_val, _get_field(c, "attempt", 1))
        else:
            ckey = ("__anon__", _get_field(c, "id", idx))
        if ckey in seen_call_keys:
            continue
        seen_call_keys.add(ckey)
        relevant_calls.append(c)

    total_billed = Decimal("0.00000000")
    total_notional = Decimal("0.00000000")
    total_wasted = Decimal("0.00000000")
    any_null_billed = False
    any_null_notional = False
    any_incomplete = False

    sum_in = 0
    sum_out = 0
    sum_think = 0
    prov_errors = 0

    for c in relevant_calls:
        if tid_str is None and _get_field(c, "tenant_id") is not None:
            tid_str = str(_get_field(c, "tenant_id"))
        res = cost_for_call(c, pt, free_tier_only=free_tier_only)
        if res.usage_incomplete:
            any_incomplete = True
        if res.billed_usd is None:
            any_null_billed = True
        else:
            total_billed += res.billed_usd
        if res.notional_usd is None:
            any_null_notional = True
        else:
            total_notional += res.notional_usd

        in_t = _get_field(c, "raw_input_tokens", _get_field(c, "input_tokens"))
        out_t = _get_field(c, "raw_output_tokens", _get_field(c, "output_tokens"))
        thk_t = _get_field(c, "raw_thinking_tokens", _get_field(c, "thinking_tokens"))
        sum_in += max(0, int(in_t)) if in_t is not None else 0
        sum_out += max(0, int(out_t)) if out_t is not None else 0
        sum_think += max(0, int(thk_t)) if thk_t is not None else 0

        err_type = _get_field(c, "error_type")
        if err_type in WASTED_ERROR_TYPES:
            prov_errors += 1
            if res.notional_usd is not None:
                total_wasted += res.notional_usd

    node_latencies: dict[str, list[float]] = {}
    tool_count = 0
    verifier_ms: float | None = None
    total_wall_ms: float | None = None

    for sp in spans:
        kind = _get_field(sp, "kind")
        name = str(_get_field(sp, "name", ""))
        dur = _get_field(sp, "duration_ms")
        if dur is None:
            st = _get_field(sp, "started_at")
            en = _get_field(sp, "ended_at")
            if isinstance(st, datetime) and isinstance(en, datetime):
                dur = round((en - st).total_seconds() * 1000.0, 3)
        dur_f = float(dur) if dur is not None else 0.0

        if kind == "node":
            node_key = name.replace("node.", "", 1)
            node_latencies.setdefault(node_key, []).append(dur_f)
        elif kind == "tool":
            tool_count += 1
        elif kind == "verifier":
            verifier_ms = (verifier_ms or 0.0) + dur_f
        elif kind == "run":
            total_wall_ms = (total_wall_ms or 0.0) + dur_f

    p50_map = {k: v for k, vals in sorted(node_latencies.items()) if (v := _percentile(vals, 50.0)) is not None}
    p95_map = {k: v for k, vals in sorted(node_latencies.items()) if (v := _percentile(vals, 95.0)) is not None}

    rc = RunCost(
        run_id=rid_str,
        tenant_id=tid_str,
        eval_batch_id=eval_batch_id,
        price_table_version=pt.price_table_version,
        billed_cost_usd=None if any_null_billed else total_billed,
        notional_cost_usd=None if any_null_notional else total_notional,
        input_tokens=sum_in,
        output_tokens=sum_out,
        thinking_tokens=sum_think,
        llm_calls=len(relevant_calls),
        provider_errors=prov_errors,
        wasted_cost_usd=None if any_null_notional else total_wasted,
        node_latency_p50_ms=p50_map,
        node_latency_p95_ms=p95_map,
        total_wall_ms=round(total_wall_ms, 3) if total_wall_ms is not None else None,
        tool_calls=tool_count,
        verifier_ms=round(verifier_ms, 3) if verifier_ms is not None else None,
        usage_incomplete=any_incomplete,
        price_table_drift=bool(
            expected_price_table_version is not None
            and expected_price_table_version != pt.price_table_version
        ),
    )

    if session is not None and tid_str is not None:
        from sqlalchemy import text

        session.execute(
            text(
                """
                INSERT INTO app.run_costs (
                    run_id, tenant_id, eval_batch_id, computed_at, price_table_version,
                    billed_cost_usd, notional_cost_usd, input_tokens, output_tokens,
                    thinking_tokens, llm_calls, provider_errors, wasted_cost_usd,
                    node_latency_p50_ms, node_latency_p95_ms, total_wall_ms,
                    tool_calls, verifier_ms, version
                ) VALUES (
                    :run_id, :tenant_id, :eval_batch_id, :computed_at, :price_table_version,
                    :billed_cost_usd, :notional_cost_usd, :input_tokens, :output_tokens,
                    :thinking_tokens, :llm_calls, :provider_errors, :wasted_cost_usd,
                    CAST(:p50 AS jsonb), CAST(:p95 AS jsonb), :total_wall_ms,
                    :tool_calls, :verifier_ms, 1
                )
                ON CONFLICT (run_id) DO UPDATE SET
                    eval_batch_id = EXCLUDED.eval_batch_id,
                    computed_at = EXCLUDED.computed_at,
                    price_table_version = EXCLUDED.price_table_version,
                    billed_cost_usd = EXCLUDED.billed_cost_usd,
                    notional_cost_usd = EXCLUDED.notional_cost_usd,
                    input_tokens = EXCLUDED.input_tokens,
                    output_tokens = EXCLUDED.output_tokens,
                    thinking_tokens = EXCLUDED.thinking_tokens,
                    llm_calls = EXCLUDED.llm_calls,
                    provider_errors = EXCLUDED.provider_errors,
                    wasted_cost_usd = EXCLUDED.wasted_cost_usd,
                    node_latency_p50_ms = EXCLUDED.node_latency_p50_ms,
                    node_latency_p95_ms = EXCLUDED.node_latency_p95_ms,
                    total_wall_ms = EXCLUDED.total_wall_ms,
                    tool_calls = EXCLUDED.tool_calls,
                    verifier_ms = EXCLUDED.verifier_ms,
                    version = app.run_costs.version + 1
                """
            ),
            {
                "run_id": rc.run_id,
                "tenant_id": rc.tenant_id,
                "eval_batch_id": rc.eval_batch_id,
                "computed_at": rc.computed_at,
                "price_table_version": rc.price_table_version,
                "billed_cost_usd": rc.billed_cost_usd,
                "notional_cost_usd": rc.notional_cost_usd,
                "input_tokens": rc.input_tokens,
                "output_tokens": rc.output_tokens,
                "thinking_tokens": rc.thinking_tokens,
                "llm_calls": rc.llm_calls,
                "provider_errors": rc.provider_errors,
                "wasted_cost_usd": rc.wasted_cost_usd,
                "p50": json.dumps(rc.node_latency_p50_ms),
                "p95": json.dumps(rc.node_latency_p95_ms),
                "total_wall_ms": rc.total_wall_ms,
                "tool_calls": rc.tool_calls,
                "verifier_ms": rc.verifier_ms,
            },
        )

    return rc


class CostPerCorrectResult(BaseModel):
    """Result of cost_per_correct_resolution() for an evaluation batch."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    batch_id: str
    total_runs: int
    correctly_resolved_runs: int
    total_notional_usd: Decimal | None
    total_billed_usd: Decimal | None
    cost_per_correct_notional_usd: Decimal | None
    cost_per_correct_billed_usd: Decimal | None
    undefined: bool
    reason: str | None = None


def _load_grades_input(grades: Sequence[Mapping[str, Any]] | str | Path) -> list[dict[str, Any]]:
    if isinstance(grades, (str, Path)):
        p = Path(grades)
        if p.suffix.lower() == ".json":
            data = json.loads(p.read_text(encoding="utf-8"))
            return list(data)
        if p.suffix.lower() == ".csv":
            with p.open("r", encoding="utf-8", newline="") as f:
                return [dict(row) for row in csv.DictReader(f)]
        raise ValueError(f"Unsupported grades file format: {p}")
    return [dict(g) for g in grades]


def _is_truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ("true", "1", "yes")


def cost_per_correct_resolution(
    batch_id: str,
    *,
    run_costs: Sequence[RunCost | Mapping[str, Any]],
    grades: Sequence[Mapping[str, Any]] | str | Path,
) -> CostPerCorrectResult:
    """Computes (sum of all run costs in batch) / (count graded recovered_verified AND correct diagnosis).

    Returns undefined=True (never divides by zero) when denominator is 0 or any run cost is null.
    """
    grade_rows = _load_grades_input(grades)
    grade_by_run: dict[str, Mapping[str, Any]] = {
        str(g["run_id"]): g for g in grade_rows if "run_id" in g
    }

    batch_costs = [
        rc
        for rc in run_costs
        if (_get_field(rc, "eval_batch_id") is None or _get_field(rc, "eval_batch_id") == batch_id)
    ]

    if not batch_costs:
        return CostPerCorrectResult(
            batch_id=batch_id,
            total_runs=0,
            correctly_resolved_runs=0,
            total_notional_usd=Decimal("0"),
            total_billed_usd=Decimal("0"),
            cost_per_correct_notional_usd=None,
            cost_per_correct_billed_usd=None,
            undefined=True,
            reason="no_runs_in_batch",
        )

    total_notional = Decimal("0")
    total_billed = Decimal("0")
    any_null_notional = False
    any_null_billed = False
    correct_count = 0

    for rc in batch_costs:
        rid = str(_get_field(rc, "run_id"))
        n_cost = _get_field(rc, "notional_cost_usd")
        b_cost = _get_field(rc, "billed_cost_usd")

        if n_cost is None:
            any_null_notional = True
        else:
            total_notional += Decimal(str(n_cost))

        if b_cost is None:
            any_null_billed = True
        else:
            total_billed += Decimal(str(b_cost))

        g = grade_by_run.get(rid)
        if g is not None:
            rec_ok = str(g.get("recovery_outcome", "")) == "recovered_verified"
            diag_ok = _is_truthy(g.get("diagnosis_correct", False))
            if rec_ok and diag_ok:
                correct_count += 1

    if correct_count == 0:
        return CostPerCorrectResult(
            batch_id=batch_id,
            total_runs=len(batch_costs),
            correctly_resolved_runs=0,
            total_notional_usd=None if any_null_notional else total_notional,
            total_billed_usd=None if any_null_billed else total_billed,
            cost_per_correct_notional_usd=None,
            cost_per_correct_billed_usd=None,
            undefined=True,
            reason="zero_correctly_resolved_runs",
        )

    if any_null_notional:
        return CostPerCorrectResult(
            batch_id=batch_id,
            total_runs=len(batch_costs),
            correctly_resolved_runs=correct_count,
            total_notional_usd=None,
            total_billed_usd=None if any_null_billed else total_billed,
            cost_per_correct_notional_usd=None,
            cost_per_correct_billed_usd=None,
            undefined=True,
            reason="not_evaluable_unverified_model_price",
        )

    denom = Decimal(correct_count)
    return CostPerCorrectResult(
        batch_id=batch_id,
        total_runs=len(batch_costs),
        correctly_resolved_runs=correct_count,
        total_notional_usd=total_notional,
        total_billed_usd=None if any_null_billed else total_billed,
        cost_per_correct_notional_usd=(total_notional / denom).quantize(Decimal("0.00000001")),
        cost_per_correct_billed_usd=None
        if any_null_billed
        else (total_billed / denom).quantize(Decimal("0.00000001")),
        undefined=False,
        reason=None,
    )


class WorstCaseEstimate(BaseModel):
    """Pre-run worst-case cost estimate linked with TokenBudgetGuard (NOT billing)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    estimate_label: str = "PRE-RUN WORST-CASE ESTIMATE (NOT BILLING)"
    model: str
    price_table_version: str
    max_calls: int
    max_prompt_tokens_per_call: int
    max_output_tokens_per_call: int
    max_total_tokens_budget: int
    worst_case_notional_usd: Decimal | None
    worst_case_billed_usd: Decimal | None
    batch_size: int = 1
    batch_worst_case_notional_usd: Decimal | None = None


def estimate_worst_case_run_cost(
    model: str,
    *,
    max_calls: int = 8,
    max_prompt_tokens_per_call: int = 4000,
    max_output_tokens_per_call: int = 1024,
    batch_size: int = 1,
    price_table: PriceTable | None = None,
    budget_guard: TokenBudgetGuard | None = None,
    free_tier_only: bool = False,
) -> WorstCaseEstimate:
    """Estimates worst-case run & batch cost from config/prices.yaml and TokenBudgetGuard ceiling."""
    pt = price_table or load_price_table()
    entry = require_model_prices(pt, model, free_tier_only=free_tier_only)

    per_call_total = max_prompt_tokens_per_call + max_output_tokens_per_call
    default_budget = max_calls * per_call_total
    effective_budget = (
        budget_guard.max_tokens
        if (budget_guard is not None and budget_guard.max_tokens is not None)
        else default_budget
    )

    if entry.input_per_1m_usd is None or entry.output_per_1m_usd is None:
        return WorstCaseEstimate(
            model=model,
            price_table_version=pt.price_table_version,
            max_calls=max_calls,
            max_prompt_tokens_per_call=max_prompt_tokens_per_call,
            max_output_tokens_per_call=max_output_tokens_per_call,
            max_total_tokens_budget=effective_budget,
            worst_case_notional_usd=None,
            worst_case_billed_usd=Decimal("0.00000000") if free_tier_only else None,
            batch_size=batch_size,
            batch_worst_case_notional_usd=None,
        )

    per_run_notional = (
        Decimal(max_calls)
        * (
            Decimal(max_prompt_tokens_per_call) * entry.input_per_1m_usd
            + Decimal(max_output_tokens_per_call) * entry.output_per_1m_usd
        )
        / ONE_MILLION
    ).quantize(Decimal("0.00000001"))

    per_run_billed = (
        Decimal("0.00000000") if (entry.free_tier or free_tier_only) else per_run_notional
    )
    batch_notional = (per_run_notional * Decimal(batch_size)).quantize(Decimal("0.00000001"))

    return WorstCaseEstimate(
        model=model,
        price_table_version=pt.price_table_version,
        max_calls=max_calls,
        max_prompt_tokens_per_call=max_prompt_tokens_per_call,
        max_output_tokens_per_call=max_output_tokens_per_call,
        max_total_tokens_budget=effective_budget,
        worst_case_notional_usd=per_run_notional,
        worst_case_billed_usd=per_run_billed,
        batch_size=batch_size,
        batch_worst_case_notional_usd=batch_notional,
    )
