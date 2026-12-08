"""Offline evaluation case schema, deterministic generator, near-duplicate detector, and CLI."""

from evals.cases.dedup import (
    check_no_cross_split_duplicates,
    feature_distance,
    find_near_duplicates,
    template_tuple,
)
from evals.cases.schema import (
    ALLOWED_CASE_FAMILIES,
    Case,
    ExpectedClass,
    SplitName,
    VariantAxes,
    load_case,
    load_cases_dir,
)

__all__ = [
    "ALLOWED_CASE_FAMILIES",
    "Case",
    "ExpectedClass",
    "SplitName",
    "VariantAxes",
    "check_no_cross_split_duplicates",
    "feature_distance",
    "find_near_duplicates",
    "load_case",
    "load_cases_dir",
    "template_tuple",
]
