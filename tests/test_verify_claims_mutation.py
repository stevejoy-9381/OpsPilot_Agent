"""Mutation test proving scripts/verify_claims.py fails when a summary number is altered."""

from __future__ import annotations

from pathlib import Path

from scripts.verify_claims import REPO_ROOT
from scripts.verify_claims import main as verify_claims_main


def test_verify_claims_fails_on_mutated_number(tmp_path: Path) -> None:
    orig = (REPO_ROOT / "docs" / "RESULTS_SUMMARY.md").read_text(encoding="utf-8")
    assert "34/34" in orig
    mutated = tmp_path / "RESULTS_SUMMARY_mutated.md"
    mutated.write_text(orig.replace("34/34", "33/34", 1), encoding="utf-8")

    rc = verify_claims_main(["--summary", str(mutated)])
    assert rc == 1, "Expected verify_claims.py to fail when 34/34 is mutated to 33/34"
