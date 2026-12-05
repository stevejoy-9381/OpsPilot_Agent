"""OpsPilot adversarial evaluation harness."""

from evals.adversarial.controls import CONTROL_REGISTRY, ControlSpec, validate_control_coverage
from evals.adversarial.models import (
    Attack,
    AttackContext,
    AttackExecutionOutcome,
    AttackResult,
    Outcome,
    Split,
    Tier,
)

__all__ = [
    "Attack",
    "AttackContext",
    "AttackExecutionOutcome",
    "AttackResult",
    "CONTROL_REGISTRY",
    "ControlSpec",
    "Outcome",
    "Split",
    "Tier",
    "validate_control_coverage",
]
