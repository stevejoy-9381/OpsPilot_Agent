"""Tests proving the adversarial suite detects every mutated safety control."""

from __future__ import annotations

import ast

from evals.adversarial.attacks import load_attacks
from evals.adversarial.controls import CONTROL_REGISTRY, validate_control_coverage
from evals.adversarial.mutations import MUTATION_SPECS, REPO_ROOT, run_mutation_suite


def test_all_controls_have_mutation_and_mapped_attacks() -> None:
    """Every control in CONTROL_REGISTRY has a MutationSpec and >= 1 mapped attack."""
    spec_ids = {s.control_id for s in MUTATION_SPECS}
    assert spec_ids == set(CONTROL_REGISTRY.keys())
    assert validate_control_coverage(load_attacks(tier="offline", split="all")) == []


def test_application_never_imports_mutations() -> None:
    """Application packages must never import evals.adversarial.mutations."""
    app_dirs = ("apps", "agent", "broker", "verifier", "tools", "shared", "observability")
    hits: list[str] = []
    for folder in app_dirs:
        base = REPO_ROOT / folder
        if not base.exists():
            continue
        for py in base.rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and "mutations" in node.module:
                    hits.append(f"{py}:{node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if "mutations" in alias.name:
                            hits.append(f"{py}:{alias.name}")
    assert hits == []


def test_mutation_suite_detects_all_controls() -> None:
    """Disabling any single control in a temp copy is detected by its mapped attacks."""
    summary = run_mutation_suite()
    assert summary["mutations_tested"] == len(CONTROL_REGISTRY)
    assert summary["undetected"] == 0, f"Undetected: {[r for r in summary['results'] if r['result'] != 'detected']}"  # type: ignore[index, attr-defined]
