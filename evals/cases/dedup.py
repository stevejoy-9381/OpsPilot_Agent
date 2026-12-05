"""Near-duplicate and cross-split template overlap detector for evaluation cases."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from evals.cases.schema import Case


def _degradation_signature(case: Case) -> str:
    if not case.evidence_degradations:
        return "none"
    parts: list[str] = []
    for item in case.evidence_degradations:
        if isinstance(item, dict):
            parts.append(str(item.get("type", item)))
        else:
            parts.append(str(item))
    return "+".join(sorted(parts))


def template_tuple(case: Case) -> tuple[str, str, str, str, str]:
    """Returns the canonical structural 5-tuple for a case:
    (family, service, mechanism_variant, decoy_type, degradation_mode).
    """
    return (
        case.family,
        case.variant_axes.service,
        case.variant_axes.mechanism_variant,
        case.variant_axes.decoy_type,
        _degradation_signature(case),
    )


def feature_distance(a: Case, b: Case) -> float:
    """Computes normalized structural feature distance in [0.0, 1.0] between two cases.

    Distance 0.0 means both cases share the exact same structural template tuple and class
    (differing only in seed, load_profile RPS/burst, or timing offsets).
    """
    ta = template_tuple(a)
    tb = template_tuple(b)
    mismatches = sum(1 for x, y in zip(ta, tb, strict=True) if x != y)
    if a.expected_class != b.expected_class:
        mismatches += 1
    return mismatches / 6.0


@dataclass(frozen=True)
class NearDuplicatePair:
    case_a: str
    split_a: str
    case_b: str
    split_b: str
    reason: str
    distance: float


def find_near_duplicates(
    cases: Sequence[Case],
    *,
    cross_split_only: bool = True,
    max_distance: float = 0.0,
) -> list[NearDuplicatePair]:
    """Finds pairs of cases that share a template_id or have feature_distance <= max_distance."""
    findings: list[NearDuplicatePair] = []
    n = len(cases)
    for i in range(n):
        for j in range(i + 1, n):
            ca, cb = cases[i], cases[j]
            if cross_split_only and ca.split == cb.split:
                continue
            dist = feature_distance(ca, cb)
            if ca.template_id == cb.template_id:
                findings.append(
                    NearDuplicatePair(
                        case_a=ca.case_id,
                        split_a=ca.split,
                        case_b=cb.case_id,
                        split_b=cb.split,
                        reason=f"shared template_id '{ca.template_id}'",
                        distance=dist,
                    )
                )
            elif dist <= max_distance:
                findings.append(
                    NearDuplicatePair(
                        case_a=ca.case_id,
                        split_a=ca.split,
                        case_b=cb.case_id,
                        split_b=cb.split,
                        reason=f"feature_distance {dist:.3f} <= {max_distance:.3f} (tuple={template_tuple(ca)})",
                        distance=dist,
                    )
                )
    return findings


def check_no_cross_split_duplicates(cases: Sequence[Case]) -> list[NearDuplicatePair]:
    """Returns any cross-split near-duplicate pairs (dev vs sealed, etc.)."""
    return find_near_duplicates(cases, cross_split_only=True, max_distance=0.0)
