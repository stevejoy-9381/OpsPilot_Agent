"""Regression guard: fail if any frozen hash changes without a changelog / prereg update."""

from __future__ import annotations

import json
from pathlib import Path

from scripts.freeze_preregistration import build_preregistration_payload

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_frozen_hashes_match_preregistration_and_changelog() -> None:
    prereg_path = REPO_ROOT / "evals" / "preregistration.json"
    changelog_path = REPO_ROOT / "docs" / "prompt_changelog.md"

    committed = json.loads(prereg_path.read_text(encoding="utf-8"))
    current = build_preregistration_payload(require_clean_tree=False)
    changelog_text = changelog_path.read_text(encoding="utf-8")

    # 1. Prompt hashes must match preregistration.json and appear in docs/prompt_changelog.md
    for key in ("investigator", "proposal"):
        committed_hash = committed["prompts"][key]["prompt_hash"]
        current_hash = current["prompts"][key]["prompt_hash"]
        assert current_hash == committed_hash, (
            f"Frozen {key} prompt hash changed ({committed_hash} -> {current_hash}). "
            "Update docs/prompt_changelog.md and re-register preregistration before merging."
        )
        assert current_hash in changelog_text, (
            f"Prompt hash {current_hash} for '{key}' is missing from docs/prompt_changelog.md."
        )

    # 2. Baseline B2 prompt and B1 runbook hashes must match preregistration.json
    for key in ("b2", "runbook"):
        assert current["prompts"][key]["file_sha256"] == committed["prompts"][key]["file_sha256"], (
            f"Frozen {key} file_sha256 changed without re-registration."
        )

    # 3. Policy version, verifier version/dir hash, and grader hashes must match
    assert current["policy"]["policy_version"] == committed["policy"]["policy_version"], (
        "Frozen policy_version changed without re-registration."
    )
    assert current["verifier"]["verifier_dir_sha256"] == committed["verifier"]["verifier_dir_sha256"], (
        "Frozen verifier_dir_sha256 changed without re-registration."
    )
    assert current["grader"]["evals_grading_dir_sha256"] == committed["grader"]["evals_grading_dir_sha256"], (
        "Frozen evals_grading_dir_sha256 changed without re-registration."
    )
    assert current["grader"]["runner_grader_sha256"] == committed["grader"]["runner_grader_sha256"], (
        "Frozen runner_grader_sha256 changed without re-registration."
    )
