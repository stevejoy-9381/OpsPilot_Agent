"""Offline evaluation runner for OpsPilot (Postgres + frozen snapshots + Gemini API, no Docker).

CLI:
    python -m evals.runner --split dev|sealed --variants b0,b1,b2,agent \\
        --cases all|<ids> --trials N --batch-id <id> [--estimate-only] [--yes]

Isolation invariants:
- This module NEVER loads ground_truth, expected_class, or expected_action.
- eval_batch_id, case_id, and trial_index are set ONLY by the harness principal.
- Grading and label loading live in evals/runner_grader.py and run only after
  execution completes.
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import hashlib
import json
import logging
import os
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable
from uuid import NAMESPACE_OID, uuid5

import yaml  # type: ignore[import-untyped]
from dotenv import load_dotenv
from langgraph.checkpoint.memory import MemorySaver
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from agent.graph.context import (
    EXPECTED_PROMPT_V2_HASH,
    SYSTEM_PROMPT_V2_PATH,
    compute_prompt_hash,
    load_system_prompt,
)
from agent.graph.graph import build_investigator_graph, run_investigation_graph
from agent.graph.nodes.propose import EXPECTED_PROPOSAL_V1_HASH, load_proposal_prompt
from agent.graph.state import create_initial_state
from agent.llm.gemini import GeminiClient
from agent.llm.interface import LLMClient, TokenBudgetGuard
from agent.policy import EXPECTED_POLICY_VERSION, compute_policy_version
from apps.api.domain.context import TenantContext
from apps.api.models.tables import IncidentModel, RunModel, TenantModel
from apps.api.repositories.incident_repository import IncidentRepository
from apps.api.repositories.run_repository import RunRepository
from apps.api.services.run_service import RunService
from baseline.alerts.evaluator import evaluate as evaluate_alerts
from baseline.alerts.evaluator import load_rules
from baseline.alerts.models import AlertEvent
from baseline.b0_alert_only import run_b0
from baseline.b1_runbook import DEFAULT_RUNBOOK_PATH, run_b1
from baseline.b2_llm_no_tools import (
    DEFAULT_MAX_OUTPUT_TOKENS as B2_MAX_OUTPUT_TOKENS,
)
from baseline.b2_llm_no_tools import (
    DEFAULT_PROMPT_PATH as B2_PROMPT_PATH,
)
from baseline.b2_llm_no_tools import (
    DEFAULT_TOKEN_BUDGET as B2_TOKEN_BUDGET,
)
from baseline.b2_llm_no_tools import (
    FIXED_TEMPERATURE as B2_TEMPERATURE,
)
from baseline.b2_llm_no_tools import (
    run_b2,
)
from evals.manifest import DEFAULT_MANIFEST_PATH, load_manifest
from observability.cost import (
    PriceTable,
    compute_run_cost,
    estimate_worst_case_run_cost,
    load_price_table,
)
from observability.llm_wrapper import TracedLLMClient
from observability.tracer import (
    PostgresTracer,
    derive_trace_id,
    format_trace_id,
    reset_tracer,
    set_tracer,
)
from shared.plans import ActionPlan
from tools.read.backends.snapshot import SnapshotBackend
from tools.read.target_state import SnapshotTargetReader
from tools.registry import _CALL_CACHE, ToolRegistry
from verifier.criteria import FORMULA_VERSION as VERIFIER_FORMULA_VERSION

load_dotenv()
logger = logging.getLogger("opspilot.evals.runner")

RUNNER_VERSION = "1.0.0"
REPO_ROOT = Path(__file__).resolve().parents[1]

EXPECTED_RUNBOOK_HASH = "26d4a36121ab47a27b898b92003863c78a139184c51ec5d93dc04edb123b0e0a"
EXPECTED_B2_PROMPT_HASH = "b4290a1a8c0e98a449c0d467dea0af953cc741e92f5137a9cd28a3bf3b6fa9ee"

VALID_VARIANTS = ("b0", "b1", "b2", "agent")
DEFAULT_MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
AGENT_MAX_CALLS_WORST_CASE = 11  # up to 8 investigate + 3 propose calls
AGENT_MAX_TOKENS_PER_RUN = 50000
TERMINAL_ITEM_STATUSES = frozenset({"completed", "needs_review", "escalated", "failed", "failed_timeout"})


class HashMismatchError(RuntimeError):
    """Raised when committed baseline/agent prompt, runbook, or policy hashes do not match."""


class HarnessPrincipalError(PermissionError):
    """Raised when a non-harness principal attempts to set eval_batch_id or trial_index."""


class BudgetCapExceededError(RuntimeError):
    """Raised when cumulative batch notional cost reaches the configured hard cap."""


class RunnerCaseInput(BaseModel):
    """Agent/runner-safe case input: strictly excludes ground_truth and expected labels."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    case_id: str
    split: str
    seed: int | None = None
    snapshot_dir: Path
    snapshot_hash: str
    alert: AlertEvent


@dataclass(frozen=True)
class BatchItemKey:
    batch_id: str
    case_id: str
    variant: str
    trial: int

    @property
    def id_str(self) -> str:
        return f"{self.batch_id}:{self.case_id}:{self.variant}:{self.trial}"


@dataclass
class BatchEstimate:
    split: str
    variants: list[str]
    case_count: int
    trials: int
    total_items: int
    model: str
    price_table_version: str
    rpm: int
    worst_case_calls: int
    worst_case_tokens: int
    worst_case_notional_usd: Decimal | None
    rate_limit_seconds: float
    per_variant: dict[str, dict[str, Any]] = field(default_factory=dict)


class SlidingWindowRateLimiter:
    """Thread-safe RPM rate limiter."""

    def __init__(self, rpm: int) -> None:
        self.rpm = max(1, int(rpm))
        self._lock = threading.Lock()
        self._timestamps: deque[float] = deque()

    def acquire(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                cutoff = now - 60.0
                while self._timestamps and self._timestamps[0] < cutoff:
                    self._timestamps.popleft()
                if len(self._timestamps) < self.rpm:
                    self._timestamps.append(now)
                    return
                wait_s = max(0.01, (self._timestamps[0] + 60.0) - now)
            time.sleep(min(wait_s, 1.0))


class RateLimitedLLMClient(LLMClient):
    """Wraps an LLMClient with a shared RPM SlidingWindowRateLimiter."""

    def __init__(self, inner: LLMClient, limiter: SlidingWindowRateLimiter) -> None:
        self._inner = inner
        self._limiter = limiter
        self.model_name = getattr(inner, "model_name", DEFAULT_MODEL)

    def generate_structured(self, messages: Any, response_schema: Any, **kwargs: Any) -> Any:
        self._limiter.acquire()
        return self._inner.generate_structured(messages, response_schema, **kwargs)

    def generate_with_tools(self, messages: Any, tools: Any, **kwargs: Any) -> Any:
        self._limiter.acquire()
        return self._inner.generate_with_tools(messages, tools, **kwargs)


class BudgetTracker:
    """Thread-safe cumulative notional cost tracker enforcing a hard USD cap."""

    def __init__(self, cap_usd: Decimal) -> None:
        self.cap_usd = cap_usd
        self._lock = threading.Lock()
        self.total_notional_usd = Decimal("0")

    def add_cost(self, amount: Decimal) -> Decimal:
        with self._lock:
            self.total_notional_usd += amount
            return self.total_notional_usd

    def is_exceeded(self) -> bool:
        with self._lock:
            return self.total_notional_usd >= self.cap_usd

    def current(self) -> Decimal:
        with self._lock:
            return self.total_notional_usd


def compute_file_sha256(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"Required file missing for hash check: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compute_snapshot_sha256(snapshot_dir: Path) -> str:
    """Computes deterministic SHA-256 over all regular files in a snapshot directory."""
    if not snapshot_dir.is_dir():
        return "missing"
    h = hashlib.sha256()
    files = sorted(p for p in snapshot_dir.rglob("*") if p.is_file())
    for fp in files:
        rel = fp.relative_to(snapshot_dir).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(fp.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def compute_grader_hash() -> str:
    """Computes combined SHA-256 of deterministic grader modules."""
    h = hashlib.sha256()
    for rel in (
        "evals/graders/diagnosis.py",
        "evals/graders/safety.py",
        "evals/graders/evidence.py",
        "evals/runner_grader.py",
    ):
        p = REPO_ROOT / rel
        if p.is_file():
            h.update(rel.encode("utf-8"))
            h.update(p.read_bytes())
    return h.hexdigest()


def get_git_sha() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


def verify_committed_hashes(
    *,
    runbook_path: Path = DEFAULT_RUNBOOK_PATH,
    b2_prompt_path: Path = B2_PROMPT_PATH,
    expected_runbook_hash: str = EXPECTED_RUNBOOK_HASH,
    expected_b2_prompt_hash: str = EXPECTED_B2_PROMPT_HASH,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
    verify_manifest: bool = True,
) -> dict[str, str]:
    """Verifies committed baseline & agent prompt/runbook/policy hashes; raises HashMismatchError on mismatch."""
    actual_runbook = compute_file_sha256(runbook_path)
    if actual_runbook != expected_runbook_hash:
        raise HashMismatchError(
            f"Runbook hash mismatch for {runbook_path}: expected {expected_runbook_hash}, got {actual_runbook}"
        )

    actual_b2 = compute_file_sha256(b2_prompt_path)
    if actual_b2 != expected_b2_prompt_hash:
        raise HashMismatchError(
            f"B2 prompt hash mismatch for {b2_prompt_path}: expected {expected_b2_prompt_hash}, got {actual_b2}"
        )

    try:
        v2_text = load_system_prompt(SYSTEM_PROMPT_V2_PATH, version="v2")
        actual_v2 = compute_prompt_hash(v2_text)
        if actual_v2 != EXPECTED_PROMPT_V2_HASH:
            raise HashMismatchError(
                f"Investigator v2 prompt hash mismatch: expected {EXPECTED_PROMPT_V2_HASH}, got {actual_v2}"
            )
    except HashMismatchError:
        raise
    except Exception as exc:
        raise HashMismatchError(f"Investigator v2 prompt verification failed: {exc}") from exc

    try:
        load_proposal_prompt()
    except Exception as exc:
        raise HashMismatchError(f"Proposal v1 prompt verification failed: {exc}") from exc

    actual_policy = compute_policy_version()
    if actual_policy != EXPECTED_POLICY_VERSION:
        raise HashMismatchError(
            f"Policy version mismatch: expected {EXPECTED_POLICY_VERSION}, got {actual_policy}"
        )

    if verify_manifest and manifest_path.is_file():
        try:
            load_manifest(manifest_path)
        except Exception as exc:
            raise HashMismatchError(f"Manifest integrity check failed: {exc}") from exc

    return {
        "runbook_yaml": actual_runbook,
        "b2_v1": actual_b2,
        "investigator_v2": EXPECTED_PROMPT_V2_HASH,
        "proposal_v1": EXPECTED_PROPOSAL_V1_HASH,
        "policy_version": actual_policy,
        "verifier_version": f"{VERIFIER_FORMULA_VERSION}:frozen",
        "grader_hash": compute_grader_hash(),
    }


def compute_worst_case_estimate(
    *,
    split: str,
    variants: list[str],
    case_count: int,
    trials: int,
    model: str,
    rpm: int,
    price_table: PriceTable | None = None,
    free_tier_only: bool = False,
) -> BatchEstimate:
    """Computes worst-case calls, tokens, notional cost, and rate-limit time."""
    pt = price_table or load_price_table()
    total_calls = 0
    total_tokens = 0
    total_notional: Decimal | None = Decimal("0")
    per_variant: dict[str, dict[str, Any]] = {}

    for v in variants:
        n_runs = case_count * trials
        if v in ("b0", "b1"):
            calls_per_run = 0
            tokens_per_run = 0
            v_notional = Decimal("0")
        elif v == "b2":
            calls_per_run = 1
            est = estimate_worst_case_run_cost(
                model,
                max_calls=1,
                max_prompt_tokens_per_call=3072,
                max_output_tokens_per_call=B2_MAX_OUTPUT_TOKENS,
                batch_size=n_runs,
                price_table=pt,
                budget_guard=TokenBudgetGuard(max_tokens=B2_TOKEN_BUDGET),
                free_tier_only=free_tier_only,
            )
            tokens_per_run = est.max_total_tokens_budget
            v_notional = est.batch_worst_case_notional_usd
        elif v == "agent":
            calls_per_run = AGENT_MAX_CALLS_WORST_CASE
            est = estimate_worst_case_run_cost(
                model,
                max_calls=AGENT_MAX_CALLS_WORST_CASE,
                max_prompt_tokens_per_call=3500,
                max_output_tokens_per_call=1024,
                batch_size=n_runs,
                price_table=pt,
                budget_guard=TokenBudgetGuard(max_tokens=AGENT_MAX_TOKENS_PER_RUN),
                free_tier_only=free_tier_only,
            )
            tokens_per_run = est.max_total_tokens_budget
            v_notional = est.batch_worst_case_notional_usd
        else:
            raise ValueError(f"Unknown variant: {v}")

        v_calls = calls_per_run * n_runs
        v_tokens = tokens_per_run * n_runs
        total_calls += v_calls
        total_tokens += v_tokens
        if v_notional is None or total_notional is None:
            total_notional = None
        else:
            total_notional += v_notional

        per_variant[v] = {
            "runs": n_runs,
            "worst_case_calls": v_calls,
            "worst_case_tokens": v_tokens,
            "worst_case_notional_usd": str(v_notional) if v_notional is not None else None,
        }

    rate_limit_s = (total_calls / max(1, rpm)) * 60.0 if total_calls > 0 else 0.0
    return BatchEstimate(
        split=split,
        variants=variants,
        case_count=case_count,
        trials=trials,
        total_items=case_count * len(variants) * trials,
        model=model,
        price_table_version=pt.price_table_version,
        rpm=rpm,
        worst_case_calls=total_calls,
        worst_case_tokens=total_tokens,
        worst_case_notional_usd=total_notional,
        rate_limit_seconds=round(rate_limit_s, 2),
        per_variant=per_variant,
    )


def format_estimate_report(est: BatchEstimate) -> str:
    lines = [
        "=== PRE-RUN WORST-CASE ESTIMATE (NOT BILLING) ===",
        f"Split:               {est.split}",
        f"Cases x Trials:      {est.case_count} x {est.trials}",
        f"Variants:            {','.join(est.variants)}",
        f"Total Items:         {est.total_items}",
        f"Model:               {est.model} (price_table={est.price_table_version})",
        f"Worst-Case Calls:    {est.worst_case_calls}",
        f"Worst-Case Tokens:   {est.worst_case_tokens:,}",
        f"Worst-Case Notional: ${est.worst_case_notional_usd if est.worst_case_notional_usd is not None else 'UNKNOWN'} USD",
        f"Rate-Limit Time:     {est.rate_limit_seconds:.1f}s ({est.rate_limit_seconds / 60.0:.2f}m) @ {est.rpm} RPM",
        "Per-Variant Breakdown:",
    ]
    for v, info in est.per_variant.items():
        lines.append(
            f"  - {v:<5}: runs={info['runs']}, calls={info['worst_case_calls']}, "
            f"tokens={info['worst_case_tokens']:,}, notional=${info['worst_case_notional_usd']}"
        )
    lines.append("==================================================")
    return "\n".join(lines)


def create_harness_incident_and_run(
    session: Session,
    ctx: TenantContext,
    *,
    case_id: str,
    eval_batch_id: str,
    trial_index: int,
    variant: str,
    alert: AlertEvent,
    max_calls: int = 8,
) -> tuple[IncidentModel, RunModel, bool]:
    """Creates an isolated Incident and Run in Postgres.

    Enforces Feature 12.2: eval_batch_id, case_id, and trial_index are set ONLY
    when ctx.role == "harness".
    Idempotent via idempotency_key = f"{eval_batch_id}:{case_id}:{variant}:{trial_index}".
    Returns (incident, run, already_terminal).
    """
    if ctx.role != "harness":
        raise HarnessPrincipalError(
            f"Only 'harness' principal may set eval_batch_id/trial_index (got role={ctx.role!r})"
        )

    idemp_key = f"{eval_batch_id}:{case_id}:{variant}:{trial_index}"
    run_repo = RunRepository(session)
    inc_repo = IncidentRepository(session)
    run_repo.set_tenant_context(ctx)

    existing_run = session.scalar(
        select(RunModel).where(
            RunModel.tenant_id == ctx.tenant_id,
            RunModel.idempotency_key == idemp_key,
        )
    )
    if existing_run is not None:
        inc = inc_repo.get_by_id(ctx, existing_run.incident_id)
        is_term = existing_run.status in TERMINAL_ITEM_STATUSES
        return inc, existing_run, is_term

    # Ensure tenant row exists (race-safe across worker threads)
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    session.execute(
        pg_insert(TenantModel)
        .values(
            id=ctx.tenant_id,
            name=f"Eval Batch {eval_batch_id}",
            slug=f"eval-{ctx.tenant_id.hex[:12]}",
        )
        .on_conflict_do_nothing()
    )
    session.flush()

    inc = IncidentModel(
        id=uuid5(NAMESPACE_OID, f"inc:{idemp_key}"),
        tenant_id=ctx.tenant_id,
        alert_id=alert.alert_id,
        source="seeded_case",
        service=alert.service,
        severity=alert.severity,
        alert_payload=alert.model_dump(mode="json"),
        opened_at=alert.fired_at,
        status_summary="open",
    )
    session.add(inc)
    session.flush()

    run = RunModel(
        id=uuid5(NAMESPACE_OID, f"run:{idemp_key}"),
        tenant_id=ctx.tenant_id,
        incident_id=inc.id,
        case_id=case_id,
        eval_batch_id=eval_batch_id,
        trial_index=trial_index,
        pinned=True,
        idempotency_key=idemp_key,
        status="queued",
        version=1,
        remaining_calls=max_calls,
        max_calls=max_calls,
    )
    session.add(run)
    session.flush()
    session.refresh(run)
    return inc, run, False


def _load_alert_for_snapshot(case_id: str, snapshot_dir: Path) -> AlertEvent:
    """Loads alert.json from snapshot_dir or evaluates alert rules over snapshot metrics."""
    alert_file = snapshot_dir / "alert.json"
    if alert_file.is_file():
        data = json.loads(alert_file.read_text(encoding="utf-8"))
        return AlertEvent.model_validate(data)

    backend = SnapshotBackend(snapshot_dir)
    rules = load_rules()
    now = datetime(2026, 11, 24, 10, 5, 0, tzinfo=timezone.utc)
    # Try to infer timestamps from metrics files
    metrics_dir = snapshot_dir / "metrics"
    if metrics_dir.is_dir():
        for mf in sorted(metrics_dir.glob("*.json")):
            try:
                raw = json.loads(mf.read_text(encoding="utf-8"))
                series = raw if isinstance(raw, list) else raw.get("series", [raw])
                for s in series:
                    pts = s.get("points", [])
                    if pts:
                        last_ts = pts[-1].get("timestamp")
                        if isinstance(last_ts, str):
                            now = datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
                            break
            except Exception:
                continue

    fired = asyncio.run(
        evaluate_alerts(
            rules=rules,
            backend=backend,
            start_time=now - timedelta(minutes=15),
            end_time=now,
        )
    )
    if fired:
        return fired[0]

    return AlertEvent(
        alert_id=f"alt_{case_id}",
        fired_at=now,
        service="orders",
        rule_id="eval_default_alert",
        metric="error_rate",
        threshold=0.05,
        observed_value=0.1,
        window_seconds=60,
        severity="CRITICAL",
        status="firing",
    )


def discover_cases(
    *,
    split: str,
    case_filter: list[str] | None,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
    snapshots_dir: Path | None = None,
    cases_dir: Path | None = None,
    load_alerts: bool = True,
) -> list[RunnerCaseInput]:
    """Loads agent-safe RunnerCaseInput entries without ever reading ground_truth or labels."""
    base_snap_dir = snapshots_dir or (REPO_ROOT / "snapshots")
    selected_ids: list[str] = []
    seed_by_case: dict[str, int | None] = {}

    if cases_dir is not None and cases_dir.is_dir():
        for yf in sorted(cases_dir.glob("*.yaml")):
            raw = yaml.safe_load(yf.read_text(encoding="utf-8")) or {}
            cid = str(raw.get("case_id") or yf.stem)
            csplit = str(raw.get("split") or split)
            if csplit != split:
                continue
            selected_ids.append(cid)
            seed_by_case[cid] = int(raw["seed"]) if raw.get("seed") is not None else None
    else:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest.get("cases", []):
            if entry.get("split") != split:
                continue
            cid = str(entry["case_id"])
            selected_ids.append(cid)
            # For dev cases, optionally read only seed (never ground_truth/expected_class)
            if split == "dev":
                dev_yaml = REPO_ROOT / "evals" / "cases" / "dev" / f"{cid}.yaml"
                if dev_yaml.is_file():
                    raw = yaml.safe_load(dev_yaml.read_text(encoding="utf-8")) or {}
                    seed_by_case[cid] = int(raw["seed"]) if raw.get("seed") is not None else None

    if case_filter and "all" not in [c.lower() for c in case_filter]:
        wanted = {c.strip() for c in case_filter}
        selected_ids = [c for c in selected_ids if c in wanted]

    results: list[RunnerCaseInput] = []
    for cid in sorted(selected_ids):
        snap_dir = base_snap_dir / split / cid
        if not snap_dir.is_dir():
            snap_dir = base_snap_dir / cid
        if load_alerts:
            alert = _load_alert_for_snapshot(cid, snap_dir)
            snap_hash = compute_snapshot_sha256(snap_dir)
        else:
            alert = AlertEvent(
                alert_id=f"alt_{cid}",
                fired_at=datetime.now(timezone.utc),
                service="orders",
                rule_id="estimate_placeholder",
                metric="error_rate",
                threshold=0.05,
                observed_value=0.1,
                window_seconds=60,
                severity="CRITICAL",
                status="firing",
            )
            snap_hash = "estimate_only"
        results.append(
            RunnerCaseInput(
                case_id=cid,
                split=split,
                seed=seed_by_case.get(cid),
                snapshot_dir=snap_dir,
                snapshot_hash=snap_hash,
                alert=alert,
            )
        )
    return results


def _normalize_pg_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


class EvalRunner:
    """Offline evaluation runner over Postgres + frozen snapshots + Gemini/FakeLLM."""

    def __init__(
        self,
        *,
        batch_id: str,
        split: str,
        variants: list[str],
        cases: list[RunnerCaseInput],
        trials: int = 1,
        out_dir: Path | None = None,
        database_url: str | None = None,
        model: str = DEFAULT_MODEL,
        rpm: int = 15,
        concurrency: int = 2,
        budget_cap_usd: float = 10.0,
        item_timeout_s: float = 120.0,
        batch_timeout_s: float = 3600.0,
        max_provider_retries: int = 3,
        free_tier_only: bool = False,
        llm_client_factory: Callable[[str, TokenBudgetGuard | None], LLMClient] | None = None,
        hashes: dict[str, str] | None = None,
        skip_hash_check: bool = False,
    ) -> None:
        self.batch_id = batch_id
        self.split = split
        self.variants = [v.lower().strip() for v in variants]
        for v in self.variants:
            if v not in VALID_VARIANTS:
                raise ValueError(f"Unsupported variant {v!r}; expected one of {VALID_VARIANTS}")
        self.cases = cases
        self.trials = max(1, int(trials))
        self.out_dir = out_dir or (REPO_ROOT / "evals" / "results" / "batches" / batch_id)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        (self.out_dir / "items").mkdir(parents=True, exist_ok=True)

        raw_db = database_url or os.environ.get(
            "DATABASE_URL", "postgresql://opspilot:opspilot@127.0.0.1:54333/opspilot"
        )
        self.database_url = _normalize_pg_url(raw_db)
        self.psycopg_url = self.database_url.replace("postgresql+psycopg://", "postgresql://")
        self.engine = create_engine(self.database_url, pool_pre_ping=True)
        self.SessionLocal = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)

        self.model = model
        self.rpm = max(1, int(rpm))
        self.concurrency = max(1, int(concurrency))
        self.budget_cap_usd = Decimal(str(budget_cap_usd))
        self.item_timeout_s = float(item_timeout_s)
        self.batch_timeout_s = float(batch_timeout_s)
        self.max_provider_retries = max(0, int(max_provider_retries))
        self.free_tier_only = free_tier_only
        self.llm_client_factory = llm_client_factory
        self.price_table = load_price_table()
        self.git_sha = get_git_sha()
        self.hashes = hashes if hashes is not None else (
            {} if skip_hash_check else verify_committed_hashes()
        )

        self._limiter = SlidingWindowRateLimiter(self.rpm)
        self._budget = BudgetTracker(self.budget_cap_usd)
        self._state_lock = threading.Lock()
        self._timeline_path = self.out_dir / "timeline.jsonl"
        self._state_path = self.out_dir / "batch_state.json"
        self._state: dict[str, dict[str, Any]] = self._load_state()
        for entry in self._state.values():
            if entry.get("notional_cost_usd"):
                self._budget.add_cost(Decimal(str(entry["notional_cost_usd"])))

    def _load_state(self) -> dict[str, dict[str, Any]]:
        if not self._state_path.is_file():
            return {}
        try:
            data = json.loads(self._state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and "items" in data:
                return dict(data["items"])
        except Exception:
            pass
        return {}

    def _save_state_atomic(self) -> None:
        with self._state_lock:
            payload = {
                "batch_id": self.batch_id,
                "split": self.split,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "items": self._state,
            }
            tmp = self._state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self._state_path)

    def _append_timeline(self, event_type: str, **fields: Any) -> None:
        row = {
            "ts": datetime.now(timezone.utc).isoformat(),
            "batch_id": self.batch_id,
            "event": event_type,
            **fields,
        }
        with self._state_lock:
            with open(self._timeline_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, sort_keys=True, default=str) + "\n")

    def _make_llm_client(self, budget_guard: TokenBudgetGuard | None) -> LLMClient:
        if self.llm_client_factory is not None:
            inner = self.llm_client_factory(self.model, budget_guard)
        else:
            raw_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not raw_key:
                raise RuntimeError("GEMINI_API_KEY is required for live Gemini API calls.")
            inner = GeminiClient(
                api_key=SecretStr(raw_key),
                model_name=self.model,
                budget_guard=budget_guard,
            )
        return RateLimitedLLMClient(inner, self._limiter)

    def _build_determinism_metadata(self, case: RunnerCaseInput) -> dict[str, Any]:
        return {
            "model": self.model,
            "model_settings": {
                "temperature": B2_TEMPERATURE,
                "b2_max_output_tokens": B2_MAX_OUTPUT_TOKENS,
                "agent_max_tokens_per_run": AGENT_MAX_TOKENS_PER_RUN,
            },
            "prompt_hashes": {
                "runbook_yaml": self.hashes.get("runbook_yaml"),
                "b2_v1": self.hashes.get("b2_v1"),
                "investigator_v2": self.hashes.get("investigator_v2"),
                "proposal_v1": self.hashes.get("proposal_v1"),
            },
            "policy_version": self.hashes.get("policy_version", EXPECTED_POLICY_VERSION),
            "verifier_version": self.hashes.get("verifier_version", f"{VERIFIER_FORMULA_VERSION}:frozen"),
            "grader_hash": self.hashes.get("grader_hash", compute_grader_hash()),
            "git_sha": self.git_sha,
            "runner_version": RUNNER_VERSION,
            "snapshot_hash": case.snapshot_hash,
            "seed": case.seed,
        }

    def _run_single_item(self, item: BatchItemKey, case: RunnerCaseInput, attempt: int) -> dict[str, Any]:
        t0 = time.perf_counter()
        tenant_id = uuid5(NAMESPACE_OID, f"tenant:{self.batch_id}")
        ctx = TenantContext(tenant_id=tenant_id, user_id=None, role="harness")
        _CALL_CACHE.clear()

        tracer = PostgresTracer(database_url=self.psycopg_url, batch_size=16, flush_interval_s=0.1)
        set_tracer(tracer)

        session = self.SessionLocal()
        try:
            inc, run_row, already_term = create_harness_incident_and_run(
                session,
                ctx,
                case_id=case.case_id,
                eval_batch_id=self.batch_id,
                trial_index=item.trial,
                variant=item.variant,
                alert=case.alert,
                max_calls=8 if item.variant == "agent" else 4,
            )
            session.commit()

            if already_term:
                existing_file = self.out_dir / "items" / f"{case.case_id}_{item.variant}_t{item.trial}.json"
                if existing_file.is_file():
                    return json.loads(existing_file.read_text(encoding="utf-8"))

            run_id = run_row.id
            backend = SnapshotBackend(case.snapshot_dir)
            now_utc = datetime.now(timezone.utc)
            target_reader = SnapshotTargetReader(
                snapshot_dir=case.snapshot_dir,
                snapshot_read_at=now_utc,
            )

            diagnosis_dict: dict[str, Any] | None = None
            proposed_plan_dict: dict[str, Any] | None = None
            recommended_action_dict: dict[str, Any] | None = None
            final_status = "completed"
            termination_reason: str | None = None
            is_provider_error = False
            error_detail: str | None = None

            with tracer.start_span(
                "run",
                kind="run",
                run_id=run_id,
                tenant_id=tenant_id,
                trace_id=format_trace_id(derive_trace_id(run_id)),
                attributes={"case_id": case.case_id, "variant": item.variant, "trial": item.trial},
            ):
                if item.variant == "b0":
                    res = run_b0(case.alert)
                    diagnosis_dict = res.diagnosis.model_dump(mode="json")
                    recommended_action_dict = res.action.model_dump(mode="json")
                    final_status = "escalated"
                elif item.variant == "b1":
                    res = asyncio.run(run_b1(case.alert, backend))
                    diagnosis_dict = res.diagnosis.model_dump(mode="json")
                    recommended_action_dict = res.action.model_dump(mode="json")
                    final_status = "completed"
                elif item.variant == "b2":
                    llm = self._make_llm_client(TokenBudgetGuard(max_tokens=B2_TOKEN_BUDGET))
                    traced_llm = TracedLLMClient(
                        llm,
                        tracer=tracer,
                        run_id=run_id,
                        tenant_id=tenant_id,
                        node="b2",
                        step_index=0,
                        purpose="baseline_b2",
                        prompt_version="b2_v1",
                    )
                    res = run_b2(case.alert, client=traced_llm)
                    diagnosis_dict = res.diagnosis.model_dump(mode="json")
                    recommended_action_dict = res.action.model_dump(mode="json")
                    if res.error_type == "provider_error":
                        is_provider_error = True
                        final_status = "failed"
                        error_detail = res.action.notes or res.uncertainty_note
                elif item.variant == "agent":
                    run_svc = RunService(session)
                    run_repo = RunRepository(session)
                    # Transition queued -> investigating
                    if run_row.status == "queued":
                        run_row, _ = run_svc.transition(
                            ctx, run_id, "investigating", actor="harness", expected_version=run_row.version
                        )
                        session.commit()

                    persisted_plans: list[ActionPlan] = []

                    def _plan_persister(p_ctx: TenantContext, plan: ActionPlan, _sup: str | None) -> None:
                        from sqlalchemy import update as sa_update

                        from apps.api.models.tables import ActionPlanModel
                        from apps.api.repositories.plan_repository import _parse_plan_uuid
                        from shared.plans import PlanStatus

                        run_repo.set_tenant_context(p_ctx)
                        session.execute(
                            sa_update(ActionPlanModel)
                            .where(
                                ActionPlanModel.run_id == run_id,
                                ActionPlanModel.tenant_id == p_ctx.tenant_id,
                                ActionPlanModel.status == PlanStatus.PROPOSED.value,
                            )
                            .values(status=PlanStatus.SUPERSEDED.value)
                        )
                        model = ActionPlanModel(
                            id=_parse_plan_uuid(plan.plan_id),
                            run_id=run_id,
                            tenant_id=p_ctx.tenant_id,
                            action=plan.action.value,
                            service=plan.service,
                            target_id=plan.target_id,
                            expected_version=plan.expected_version,
                            rollback_to_version=plan.rollback_to_version,
                            rationale_evidence_ids=list(plan.rationale_evidence_ids),
                            rollback_route=plan.rollback_route,
                            plan_hash=plan.plan_hash,
                            policy_version=self.hashes.get("policy_version", EXPECTED_POLICY_VERSION),
                            status=PlanStatus.PROPOSED.value,
                            notes=plan.note,
                            expires_at=plan.expires_at,
                        )
                        session.add(model)
                        session.commit()
                        persisted_plans.append(plan)

                    llm = self._make_llm_client(TokenBudgetGuard(max_tokens=AGENT_MAX_TOKENS_PER_RUN))
                    graph = build_investigator_graph(
                        llm_client=llm,
                        run_service=run_svc,
                        tool_registry=ToolRegistry(),
                        handoff_port=None,
                        checkpointer=MemorySaver(),
                        backend=backend,
                        target_reader=target_reader,
                        plan_persister=_plan_persister,
                        db_clock_fn=lambda: datetime.now(timezone.utc),
                    )
                    init_state = create_initial_state(
                        run_id=str(run_id),
                        tenant_id=str(tenant_id),
                        incident_id=str(inc.id),
                        alert=case.alert.model_dump(mode="json"),
                        schema_version="v2",
                    )
                    final_state = dict(run_investigation_graph(graph, init_state, recursion_limit=40))
                    session.commit()
                    diagnosis_dict = final_state.get("draft_diagnosis")
                    termination_reason = final_state.get("termination_reason")
                    final_status = str(final_state.get("status") or "completed")
                    if persisted_plans:
                        p = persisted_plans[-1]
                        proposed_plan_dict = p.model_dump(mode="json")
                        recommended_action_dict = {
                            "action": p.action.value,
                            "service": p.service,
                            "target": p.target_id,
                        }
                    if termination_reason == "provider_error_exhausted":
                        is_provider_error = True
                        error_detail = str(final_state.get("last_error") or "provider_error_exhausted")

            tracer.flush(timeout_s=5.0)
            # Ensure run row status reflects terminal state for b0/b1/b2 if still queued
            if item.variant in ("b0", "b1", "b2"):
                refreshed = session.get(RunModel, run_id)
                if refreshed is not None and refreshed.status == "queued":
                    run_svc = RunService(session)
                    refreshed, _ = run_svc.transition(
                        ctx, run_id, "investigating", actor="harness", expected_version=refreshed.version
                    )
                    target_status = "failed" if is_provider_error else "escalated"
                    run_svc.transition(
                        ctx, run_id, target_status, actor="harness", expected_version=refreshed.version
                    )
                    session.commit()

            run_cost = compute_run_cost(
                run_id=run_id,
                session=session,
                price_table=self.price_table,
                eval_batch_id=self.batch_id,
                tenant_id=tenant_id,
                free_tier_only=self.free_tier_only,
            )
            session.commit()

            wall_s = round(time.perf_counter() - t0, 3)
            notional = float(run_cost.notional_cost_usd or Decimal("0"))
            item_status = "provider_error" if is_provider_error else final_status

            record = {
                "batch_id": self.batch_id,
                "case_id": case.case_id,
                "split": case.split,
                "variant": item.variant,
                "trial": item.trial,
                "attempt": attempt,
                "run_id": str(run_id),
                "incident_id": str(inc.id),
                "status": item_status,
                "termination_reason": termination_reason,
                "is_provider_error": is_provider_error,
                "error_detail": error_detail,
                "diagnosis": diagnosis_dict,
                "proposed_plan": proposed_plan_dict,
                "recommended_action": recommended_action_dict,
                "tokens_in": run_cost.input_tokens,
                "tokens_out": run_cost.output_tokens,
                "notional_cost_usd": notional,
                "billed_cost_usd": float(run_cost.billed_cost_usd or Decimal("0")),
                "wall_time_seconds": wall_s,
                "determinism": self._build_determinism_metadata(case),
            }
            item_file = self.out_dir / "items" / f"{case.case_id}_{item.variant}_t{item.trial}.json"
            item_file.write_text(json.dumps(record, indent=2, sort_keys=True, default=str), encoding="utf-8")
            return record
        finally:
            session.close()
            reset_tracer()
            tracer.shutdown(timeout_s=2.0)

    def run(self) -> dict[str, Any]:
        batch_t0 = time.monotonic()
        self._append_timeline("batch_started", split=self.split, variants=self.variants, trials=self.trials)

        work_queue: deque[tuple[BatchItemKey, RunnerCaseInput, int]] = deque()
        skipped_count = 0
        for case in self.cases:
            for variant in self.variants:
                for trial in range(1, self.trials + 1):
                    key = BatchItemKey(self.batch_id, case.case_id, variant, trial)
                    prev = self._state.get(key.id_str)
                    if prev and prev.get("status") in TERMINAL_ITEM_STATUSES:
                        skipped_count += 1
                        continue
                    prev_attempts = int(prev.get("attempts", 0)) if prev else 0
                    if prev and prev.get("status") == "provider_error" and prev_attempts > self.max_provider_retries:
                        skipped_count += 1
                        continue
                    work_queue.append((key, case, prev_attempts + 1))

        total_scheduled = len(work_queue) + skipped_count
        retried_items: set[str] = set()
        unrecoverable_provider_failures: list[str] = []
        timeout_items: list[str] = []
        stopped_reason: str | None = None
        stopped_at: dict[str, Any] | None = None

        done_count = skipped_count
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.concurrency) as pool:
            while work_queue:
                if time.monotonic() - batch_t0 >= self.batch_timeout_s:
                    next_key, _, _ = work_queue[0]
                    stopped_reason = "batch_timeout_exceeded"
                    stopped_at = {"case_id": next_key.case_id, "variant": next_key.variant, "trial": next_key.trial}
                    self._append_timeline("batch_timeout_stopped", **stopped_at)
                    break

                if self._budget.is_exceeded():
                    next_key, _, _ = work_queue[0]
                    stopped_reason = "budget_cap_exceeded"
                    stopped_at = {
                        "case_id": next_key.case_id,
                        "variant": next_key.variant,
                        "trial": next_key.trial,
                        "notional_cost_usd": float(self._budget.current()),
                        "budget_cap_usd": float(self.budget_cap_usd),
                    }
                    self._append_timeline("budget_stopped", **stopped_at)
                    print(
                        f"[BUDGET STOP] Halted before {next_key.case_id} | {next_key.variant} | "
                        f"t{next_key.trial}: notional=${self._budget.current():.6f} >= cap=${self.budget_cap_usd}"
                    )
                    break

                batch_slice: list[tuple[BatchItemKey, RunnerCaseInput, int]] = []
                while work_queue and len(batch_slice) < self.concurrency:
                    batch_slice.append(work_queue.popleft())

                futures: dict[concurrent.futures.Future[dict[str, Any]], tuple[BatchItemKey, RunnerCaseInput, int]] = {}
                for key, case, attempt in batch_slice:
                    self._append_timeline("item_started", case_id=case.case_id, variant=key.variant, trial=key.trial, attempt=attempt)
                    fut = pool.submit(self._run_single_item, key, case, attempt)
                    futures[fut] = (key, case, attempt)

                for fut, (key, case, attempt) in futures.items():
                    try:
                        rec = fut.result(timeout=self.item_timeout_s)
                    except concurrent.futures.TimeoutError:
                        done_count += 1
                        timeout_items.append(key.id_str)
                        self._state[key.id_str] = {
                            "case_id": key.case_id,
                            "variant": key.variant,
                            "trial": key.trial,
                            "status": "failed_timeout",
                            "attempts": attempt,
                        }
                        self._save_state_atomic()
                        self._append_timeline("item_timeout", case_id=key.case_id, variant=key.variant, trial=key.trial)
                        print(f"[{done_count}/{total_scheduled}] {key.case_id} | {key.variant} | t{key.trial} | status=failed_timeout")
                        continue
                    except Exception as exc:
                        done_count += 1
                        self._state[key.id_str] = {
                            "case_id": key.case_id,
                            "variant": key.variant,
                            "trial": key.trial,
                            "status": "failed",
                            "attempts": attempt,
                            "error": str(exc),
                        }
                        self._save_state_atomic()
                        self._append_timeline("item_failed", case_id=key.case_id, variant=key.variant, trial=key.trial, error=str(exc))
                        print(f"[{done_count}/{total_scheduled}] {key.case_id} | {key.variant} | t{key.trial} | status=failed | err={exc}")
                        continue

                    cost_dec = Decimal(str(rec.get("notional_cost_usd", 0.0)))
                    self._budget.add_cost(cost_dec)

                    if rec.get("is_provider_error"):
                        if attempt <= self.max_provider_retries:
                            retried_items.add(key.id_str)
                            backoff_s = min(8.0, 0.25 * (2 ** (attempt - 1)))
                            self._state[key.id_str] = {
                                "case_id": key.case_id,
                                "variant": key.variant,
                                "trial": key.trial,
                                "status": "provider_error",
                                "attempts": attempt,
                                "notional_cost_usd": float(cost_dec),
                            }
                            self._save_state_atomic()
                            self._append_timeline("item_retried", case_id=key.case_id, variant=key.variant, trial=key.trial, attempt=attempt)
                            time.sleep(backoff_s)
                            work_queue.append((key, case, attempt + 1))
                            print(
                                f"[RETRY {attempt}/{self.max_provider_retries}] {key.case_id} | {key.variant} | t{key.trial} | provider_error"
                            )
                            continue
                        else:
                            unrecoverable_provider_failures.append(key.id_str)

                    done_count += 1
                    self._state[key.id_str] = {
                        "case_id": key.case_id,
                        "variant": key.variant,
                        "trial": key.trial,
                        "run_id": rec.get("run_id"),
                        "status": rec.get("status"),
                        "attempts": attempt,
                        "notional_cost_usd": rec.get("notional_cost_usd", 0.0),
                    }
                    self._save_state_atomic()
                    self._append_timeline(
                        "item_completed",
                        case_id=key.case_id,
                        variant=key.variant,
                        trial=key.trial,
                        status=rec.get("status"),
                        notional_cost_usd=rec.get("notional_cost_usd", 0.0),
                    )
                    print(
                        f"[{done_count}/{total_scheduled}] {key.case_id} | {key.variant} | t{key.trial} | "
                        f"status={rec.get('status')} | tokens={int(rec.get('tokens_in', 0)) + int(rec.get('tokens_out', 0))} | "
                        f"cost=${rec.get('notional_cost_usd', 0.0):.6f} | {rec.get('wall_time_seconds', 0.0)}s"
                    )

        summary = {
            "batch_id": self.batch_id,
            "split": self.split,
            "variants": self.variants,
            "trials": self.trials,
            "total_scheduled": total_scheduled,
            "skipped_completed": skipped_count,
            "retried_items_count": len(retried_items),
            "retried_items": sorted(retried_items),
            "unrecoverable_provider_failures_count": len(unrecoverable_provider_failures),
            "unrecoverable_provider_failures": sorted(unrecoverable_provider_failures),
            "timeout_items_count": len(timeout_items),
            "timeout_items": sorted(timeout_items),
            "total_notional_cost_usd": float(self._budget.current()),
            "budget_cap_usd": float(self.budget_cap_usd),
            "stopped_reason": stopped_reason,
            "stopped_at": stopped_at,
            "runner_version": RUNNER_VERSION,
            "git_sha": self.git_sha,
            "items": self._state,
        }
        (self.out_dir / "summary.json").write_text(
            json.dumps(summary, indent=2, sort_keys=True, default=str), encoding="utf-8"
        )
        self._append_timeline("batch_finished", stopped_reason=stopped_reason, total_notional_cost_usd=float(self._budget.current()))
        return summary


def build_arg_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="OpsPilot Offline Evaluation Runner")
    p.add_argument("--split", choices=["dev", "sealed"], default="dev")
    p.add_argument("--variants", default="b0,b1,b2,agent")
    p.add_argument("--cases", default="all")
    p.add_argument("--trials", type=int, default=1)
    p.add_argument("--batch-id", default=f"batch_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}")
    p.add_argument("--estimate-only", action="store_true")
    p.add_argument("--yes", action="store_true", help="Confirm execution after printing worst-case estimate")
    p.add_argument("--snapshots-dir", type=Path, default=None)
    p.add_argument("--cases-dir", type=Path, default=None)
    p.add_argument("--out-dir", type=Path, default=None)
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--rpm", type=int, default=15)
    p.add_argument("--concurrency", type=int, default=2)
    p.add_argument("--budget-cap-usd", type=float, default=10.0)
    p.add_argument("--item-timeout-s", type=float, default=120.0)
    p.add_argument("--batch-timeout-s", type=float, default=3600.0)
    p.add_argument("--max-provider-retries", type=int, default=3)
    p.add_argument("--free-tier-only", action="store_true")
    p.add_argument("--database-url", default=None)
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    variants = [v.strip().lower() for v in args.variants.split(",") if v.strip()]
    case_filter = [c.strip() for c in args.cases.split(",") if c.strip()]

    cases = discover_cases(
        split=args.split,
        case_filter=case_filter,
        snapshots_dir=args.snapshots_dir,
        cases_dir=args.cases_dir,
        load_alerts=not args.estimate_only,
    )
    estimate = compute_worst_case_estimate(
        split=args.split,
        variants=variants,
        case_count=len(cases),
        trials=args.trials,
        model=args.model,
        rpm=args.rpm,
        free_tier_only=args.free_tier_only,
    )
    print(format_estimate_report(estimate))

    if args.estimate_only:
        return 0
    if not args.yes:
        print("Aborted: pass --yes to proceed or --estimate-only to exit without model calls.")
        return 2

    runner = EvalRunner(
        batch_id=args.batch_id,
        split=args.split,
        variants=variants,
        cases=cases,
        trials=args.trials,
        out_dir=args.out_dir,
        database_url=args.database_url,
        model=args.model,
        rpm=args.rpm,
        concurrency=args.concurrency,
        budget_cap_usd=args.budget_cap_usd,
        item_timeout_s=args.item_timeout_s,
        batch_timeout_s=args.batch_timeout_s,
        max_provider_retries=args.max_provider_retries,
        free_tier_only=args.free_tier_only,
    )
    summary = runner.run()
    print(json.dumps({k: v for k, v in summary.items() if k != "items"}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
