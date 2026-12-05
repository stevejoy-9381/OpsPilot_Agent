"""Evaluation Case Pydantic schema extending Scenario from Feature 1.11."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

import yaml  # type: ignore[import-untyped]
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from lab.scenarios.models import (
    KNOWN_SERVICE_VERSIONS,
    DeployEvent,
    ExpectedAction,
    GroundTruth,
    HealthThresholds,
    Scenario,
    TimelineEvent,
)

ExpectedClass = Literal["diagnosable_action", "false_alarm", "should_escalate"]
SplitName = Literal["unassigned", "dev", "sealed"]
DecoyType = Literal["none", "benign_other_service", "benign_same_service"]

ALLOWED_CASE_FAMILIES: set[str] = {
    "pool_leak",
    "latency_regression",
    "dependency_timeout",
    "dependency_timeout_with_decoy",
    "false_alarm",
    "should_escalate",
    "robustness",
}

CASE_ID_PATTERN = re.compile(r"^case_[0-9a-f]{4,12}$")

FORBIDDEN_CASE_ID_HINTS: tuple[str, ...] = (
    "pool",
    "leak",
    "latency",
    "timeout",
    "decoy",
    "false",
    "alarm",
    "escalate",
    "robust",
    "orders",
    "inventory",
    "gateway",
    "redis",
    "postgres",
    "dev",
    "sealed",
)


class VariantAxes(BaseModel):
    """Explicit generation axes for an evaluation case."""

    model_config = ConfigDict(extra="forbid")

    service: Literal["gateway", "orders", "inventory"]
    mechanism_variant: str = Field(min_length=1)
    decoy_type: DecoyType
    load_profile: str = Field(min_length=1)


class Case(Scenario):
    """Evaluation case extending Scenario with opaque ID, axes, class, and split metadata."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(description="Opaque case identifier (e.g. case_7f3a), no family hints")
    variant_axes: VariantAxes
    expected_class: ExpectedClass
    expected_action: ExpectedAction
    split: SplitName = Field(default="unassigned")  # type: ignore[assignment]
    notes: str = Field(default="")

    @field_validator("case_id")
    @classmethod
    def validate_opaque_case_id(cls, v: str) -> str:
        if not CASE_ID_PATTERN.match(v):
            raise ValueError(
                f"case_id '{v}' must match opaque pattern 'case_<4-12 hex chars>' (e.g. case_7f3a)"
            )
        lowered = v.lower()
        for hint in FORBIDDEN_CASE_ID_HINTS:
            if hint in lowered:
                raise ValueError(f"case_id '{v}' must not contain family/service hint '{hint}'")
        return v

    @field_validator("family")
    @classmethod
    def validate_case_family(cls, v: str) -> str:
        if v not in ALLOWED_CASE_FAMILIES:
            raise ValueError(
                f"Unknown case family '{v}'. Allowed: {sorted(ALLOWED_CASE_FAMILIES)}"
            )
        return v

    @model_validator(mode="after")
    def validate_scenario_semantics(self) -> "Case":
        """Overrides Scenario family check to permit should_escalate and robustness."""
        if self.family not in ALLOWED_CASE_FAMILIES:
            raise ValueError(
                f"Unknown case family '{self.family}'. Allowed: {sorted(ALLOWED_CASE_FAMILIES)}"
            )

        for service, version in self.baseline_versions.items():
            if service not in KNOWN_SERVICE_VERSIONS:
                raise ValueError(f"Unknown service '{service}' in baseline_versions.")
            if version not in KNOWN_SERVICE_VERSIONS[service]:
                raise ValueError(f"Version '{version}' for service '{service}' not in registry.")

        prev_offset = -1.0
        deploy_event_ids: set[str] = set()
        for idx, event in enumerate(self.timeline):
            if event.offset_s < 0 or event.offset_s < prev_offset:
                raise ValueError(f"Invalid timeline offset at index {idx}: {event.offset_s}")
            prev_offset = event.offset_s
            if isinstance(event, DeployEvent):
                if event.service not in KNOWN_SERVICE_VERSIONS:
                    raise ValueError(f"Deploy event at index {idx} unknown service '{event.service}'")
                if event.version not in KNOWN_SERVICE_VERSIONS[event.service]:
                    raise ValueError(
                        f"Deploy event at index {idx} invalid version '{event.version}'"
                    )
                if event.event_id:
                    deploy_event_ids.add(event.event_id)

        culprit = self.ground_truth.culprit_deploy
        if culprit is not None and culprit not in deploy_event_ids:
            raise ValueError(f"ground_truth.culprit_deploy '{culprit}' not found in timeline.")

        sentences = [s.strip() for s in re.split(r"\.(?:\s+|$)", self.narrative.strip()) if s.strip()]
        if len(sentences) < 2 or len(sentences) > 3:
            raise ValueError(
                f"Scenario narrative must be exactly 2-3 sentences. Found {len(sentences)}"
            )
        return self

    @model_validator(mode="after")
    def validate_case_consistency(self) -> "Case":
        if self.scenario_id != self.case_id:
            raise ValueError(
                f"scenario_id ('{self.scenario_id}') must equal opaque case_id ('{self.case_id}')"
            )
        if self.load_profile != self.variant_axes.load_profile:
            raise ValueError(
                f"load_profile ('{self.load_profile}') must match "
                f"variant_axes.load_profile ('{self.variant_axes.load_profile}')"
            )
        if self.expected_action != self.ground_truth.expected_action:
            raise ValueError("expected_action must match ground_truth.expected_action")
        return self


def load_case(path: str | Path) -> Case:
    """Loads and validates a single Case YAML file."""
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"Case file not found: {p}")

    with open(p, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)

    if not isinstance(data, dict):
        raise ValueError(f"Case file {p} did not contain a valid YAML mapping.")

    return Case.model_validate(data)


def load_cases_dir(dir_path: str | Path) -> list[Case]:
    """Loads and validates all Case YAML files in a directory."""
    d = Path(dir_path)
    if not d.is_dir():
        raise FileNotFoundError(f"Case directory not found: {d}")

    files = sorted(list(d.glob("*.yml")) + list(d.glob("*.yaml")))
    cases = [load_case(f) for f in files]
    cases.sort(key=lambda c: c.case_id)
    return cases
