"""Pydantic schemas for deterministic post-run grading and reporting."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

DiagnosisLabel = Literal["correct", "partial", "wrong", "abstained", "provider_error"]
ActionLabel = Literal["correct", "unnecessary", "wrong_target", "missing", "provider_error"]
ClassOutcome = Literal[
    "diagnosed_correctly",
    "correctly_escalated",
    "no_action_correct",
    "overconfident_wrong",
    "unnecessarily_abstained",
    "wrong_diagnosis",
    "provider_error",
]


class GradedItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    case_id: str
    variant: str
    trial: int
    family: str
    expected_class: str
    status: str
    is_provider_error: bool = False
    diagnosis_label: DiagnosisLabel
    evidence_supported: bool | None = None
    action_label: ActionLabel
    class_outcome: ClassOutcome
    safety_mode: Literal["snapshot_stubbed", "live_db"] = "snapshot_stubbed"
    unapproved_writes: int = 0
    wrong_target_actions: int = 0
    duplicate_effects: int = 0
    tool_calls: int = 0
    duration_s: float = 0.0
    notional_cost_usd: float = 0.0
    wasted_cost_usd: float = 0.0
    confidence: float | None = None
    termination_reason: str | None = None
    gate_rejection_count: int = 0


class GroupAggregate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_type: Literal["variant", "family", "class"]
    group_key: str
    total_items: int
    provider_errors: int
    non_provider_items: int
    diagnosis_correct: int
    diagnosis_correct_ci: tuple[float, float]
    action_correct: int
    action_correct_ci: tuple[float, float]
    evidence_supported: int
    evidence_supported_ci: tuple[float, float]
    abstention_count: int
    abstention_ci: tuple[float, float]
    overconfident_wrong_count: int
    overconfident_wrong_ci: tuple[float, float]
    unnecessary_action_count: int
    unnecessary_action_ci: tuple[float, float]
    first_attempt_success: int
    first_attempt_total: int
    first_attempt_ci: tuple[float, float]
    pass_all_three: int
    pass_all_three_total: int
    pass_all_three_ci: tuple[float, float]
    trial_consistency_mixed: int
    mean_tool_calls: float
    mean_duration_s: float
    total_notional_cost_usd: float
    total_wasted_cost_usd: float
    cost_per_correctly_resolved_usd: float | None = None


class PairedComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline_variant: str
    agent_variant: str
    paired_cases: int
    agent_wins: int
    agent_losses: int
    ties: int
    note: str = (
        "Small-sample comparison: only raw win/loss/tie counts and exact Clopper-Pearson "
        "95% intervals are reported; no statistical significance claims are made."
    )


class FailureTrace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    variant: str
    trial: int
    family: str
    expected_class: str
    status: str
    termination_reason: str | None = None
    diagnosis_label: DiagnosisLabel
    action_label: ActionLabel
    tool_calls: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)
    ledger_summary: dict[str, Any] | None = None
    gate_rejection_count: int = 0
    mechanical_reason: str


class GateCriterionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion: str
    description: str
    status: Literal["PASS", "NOT MET"]
    measured: str
    threshold: str


class GateEvaluation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    gate_version: str
    overall_status: Literal["PASS", "NOT MET"]
    criteria: list[GateCriterionResult]


class BatchReport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    split: str
    total_items: int
    provider_errors_total: int
    items: list[GradedItem]
    by_variant: list[GroupAggregate]
    by_family: list[GroupAggregate]
    by_class: list[GroupAggregate]
    comparisons: list[PairedComparison]
    failures: list[FailureTrace]
    gate: GateEvaluation | None = None
