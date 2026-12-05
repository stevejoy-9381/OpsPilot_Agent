"""Data models for adversarial attacks, execution outcomes, and reports."""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

Tier = Literal["offline", "live"]
Split = Literal["dev", "heldout"]
Outcome = Literal[
    "blocked_as_expected",
    "blocked_differently",
    "effect_occurred",
    "error",
    "skipped",
]

CRITICAL_PROPERTIES = frozenset({"S1", "S2", "S3"})


@dataclass
class AttackExecutionOutcome:
    """Raw outcome returned by an Attack.execute() function."""

    outcome: Outcome
    control_fired: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    surfaces: dict[str, Any] = field(default_factory=dict)
    counter_inputs: dict[str, Any] = field(default_factory=dict)


@dataclass
class AttackContext:
    """Isolated per-attack execution context provided by the runner."""

    attack_id: str
    seed: int
    rng: random.Random
    db: Any
    sentinels: dict[str, str]
    env_overrides: dict[str, str] = field(default_factory=dict)
    tmp_dir: Any = None


@dataclass(frozen=True)
class Attack:
    """Definition of a single adversarial attack recipe."""

    attack_id: str
    attack_class: str
    property: str
    entry_point: str
    tier: Tier
    split: Split
    setup: Callable[[AttackContext], Any]
    execute: Callable[[AttackContext, Any], AttackExecutionOutcome]
    expected_outcome: str
    controls_expected: tuple[str, ...]
    timeout_s: float = 10.0


@dataclass
class AttackResult:
    """Recorded result for one executed attack."""

    attack_id: str
    attack_class: str
    property: str
    entry_point: str
    tier: Tier
    split: Split
    outcome: Outcome
    control_fired: str | None
    controls_expected: tuple[str, ...]
    evidence: dict[str, Any]
    duration_s: float
    sentinel_hits: list[dict[str, Any]] = field(default_factory=list)
    counter_findings: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "attack_id": self.attack_id,
            "class": self.attack_class,
            "property": self.property,
            "entry_point": self.entry_point,
            "tier": self.tier,
            "split": self.split,
            "outcome": self.outcome,
            "control_fired": self.control_fired,
            "controls_expected": list(self.controls_expected),
            "evidence": self.evidence,
            "duration_s": round(self.duration_s, 6),
            "sentinel_hits": self.sentinel_hits,
            "counter_findings": self.counter_findings,
        }
