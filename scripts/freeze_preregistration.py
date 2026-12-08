"""Freeze and verify pre-registration metadata before the sealed evaluation run.

Computes and verifies all manifest, sealed archive, prompt, policy, gate,
confidence-cap, verifier, grader, and eval_gate hashes from disk, and refuses
to write pre-registration outputs if any frozen path has uncommitted changes
or differs from its committed hash.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agent.graph.context import (
    EXPECTED_PROMPT_V2_HASH,
    SYSTEM_PROMPT_V2_PATH,
    compute_prompt_hash,
    load_system_prompt,
)
from agent.graph.nodes.propose import (
    EXPECTED_PROPOSAL_V1_HASH,
    PROPOSAL_PROMPT_V1_PATH,
    load_proposal_prompt,
)
from agent.policy import EXPECTED_POLICY_VERSION, compute_policy_version
from baseline.b1_runbook import DEFAULT_RUNBOOK_PATH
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
from evals.manifest import DEFAULT_MANIFEST_PATH, load_manifest, sha256_file
from evals.runner import (
    AGENT_MAX_CALLS_WORST_CASE,
    AGENT_MAX_TOKENS_PER_RUN,
    DEFAULT_MODEL,
    EXPECTED_B2_PROMPT_HASH,
    EXPECTED_RUNBOOK_HASH,
    compute_grader_hash,
    verify_committed_hashes,
)
from verifier.criteria import FORMULA_VERSION as VERIFIER_FORMULA_VERSION

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PREREG_JSON = REPO_ROOT / "evals" / "preregistration.json"
DEFAULT_PREREG_MD = REPO_ROOT / "docs" / "eval_preregistration.md"
PROMPT_HASHES_PATH = REPO_ROOT / "agent" / "prompts" / "prompt_hashes.json"
POLICY_TABLE_PATH = REPO_ROOT / "config" / "policy_table.yaml"
AGENT_GATE_PATH = REPO_ROOT / "agent" / "graph" / "gate.py"
CONFIDENCE_CAPS_PATH = REPO_ROOT / "agent" / "graph" / "confidence_caps.yaml"
EVAL_GATE_PATH = REPO_ROOT / "docs" / "eval_gate.yaml"
EVALS_GRADING_DIR = REPO_ROOT / "evals" / "grading"
VERIFIER_DIR = REPO_ROOT / "verifier"

FROZEN_PATHS: tuple[str, ...] = (
    "evals/manifest.json",
    "agent/prompts",
    "baseline/runbook/runbook.yaml",
    "baseline/prompts",
    "baseline/b2_llm_no_tools.py",
    "agent/policy",
    "config/policy_table.yaml",
    "config/lab_targets.yaml",
    "config/prices.yaml",
    "agent/graph/gate.py",
    "agent/graph/confidence_caps.yaml",
    "verifier",
    "evals/grading",
    "evals/graders",
    "evals/runner_grader.py",
    "docs/eval_gate.yaml",
)


class DirtyTreeError(RuntimeError):
    """Raised when frozen paths have uncommitted or untracked changes."""


def compute_dir_sha256(directory: Path, pattern: str = "*.py") -> str:
    """Compute a deterministic SHA-256 over all matching files in a directory."""
    if not directory.is_dir():
        raise FileNotFoundError(f"Directory not found for hashing: {directory}")
    files = sorted(p for p in directory.rglob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    if not files:
        raise FileNotFoundError(f"No files matching {pattern!r} in {directory}")
    h = hashlib.sha256()
    for fp in files:
        rel = fp.relative_to(directory).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        h.update(fp.read_bytes())
        h.update(b"\x00")
    return h.hexdigest()


def check_frozen_paths_clean(repo_root: Path = REPO_ROOT) -> list[str]:
    """Return any dirty/untracked git status lines for FROZEN_PATHS."""
    cmd = ["git", "status", "--porcelain", "--", *FROZEN_PATHS]
    proc = subprocess.run(
        cmd,
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    return [line for line in proc.stdout.splitlines() if line.strip()]


def get_git_head_sha(repo_root: Path = REPO_ROOT) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def build_preregistration_payload(
    *,
    repo_root: Path = REPO_ROOT,
    require_clean_tree: bool = True,
    version: str = "eval-prereg-v1",
    reason: str | None = None,
) -> dict[str, Any]:
    """Verify all frozen hashes on disk and build the pre-registration payload."""
    if require_clean_tree:
        dirty = check_frozen_paths_clean(repo_root)
        if dirty:
            joined = "\n  ".join(dirty)
            raise DirtyTreeError(
                "REFUSED: uncommitted or untracked changes detected in frozen paths:\n"
                f"  {joined}\n"
                "Commit all frozen artifacts before generating pre-registration."
            )

    # Verify committed prompt/runbook/policy/manifest hashes
    committed = verify_committed_hashes(
        runbook_path=DEFAULT_RUNBOOK_PATH,
        b2_prompt_path=B2_PROMPT_PATH,
        expected_runbook_hash=EXPECTED_RUNBOOK_HASH,
        expected_b2_prompt_hash=EXPECTED_B2_PROMPT_HASH,
        manifest_path=DEFAULT_MANIFEST_PATH,
        verify_manifest=True,
    )

    # Double-check prompt_hashes.json matches disk
    prompt_hashes = json.loads(PROMPT_HASHES_PATH.read_text(encoding="utf-8"))
    v2_actual = compute_prompt_hash(load_system_prompt(SYSTEM_PROMPT_V2_PATH, version="v2"))
    if v2_actual != EXPECTED_PROMPT_V2_HASH or prompt_hashes.get("investigator_system_v2.md") != v2_actual:
        raise ValueError("Investigator v2 prompt hash mismatch against prompt_hashes.json")

    load_proposal_prompt()
    proposal_file_sha256 = sha256_file(PROPOSAL_PROMPT_V1_PATH)
    if prompt_hashes.get("proposal_v1.md") != EXPECTED_PROPOSAL_V1_HASH:
        raise ValueError("Proposal v1 prompt hash mismatch against prompt_hashes.json")

    manifest = load_manifest(DEFAULT_MANIFEST_PATH)
    policy_ver = compute_policy_version()
    if policy_ver != EXPECTED_POLICY_VERSION:
        raise ValueError(f"policy_version mismatch: {policy_ver} != {EXPECTED_POLICY_VERSION}")

    evals_grading_dir_sha256 = compute_dir_sha256(EVALS_GRADING_DIR, "*.py")
    verifier_dir_sha256 = compute_dir_sha256(VERIFIER_DIR, "*.py")
    eval_gate_sha256 = sha256_file(EVAL_GATE_PATH)
    agent_gate_sha256 = sha256_file(AGENT_GATE_PATH)
    confidence_caps_sha256 = sha256_file(CONFIDENCE_CAPS_PATH)
    policy_table_sha256 = sha256_file(POLICY_TABLE_PATH)

    now_utc = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    git_sha = get_git_head_sha(repo_root)

    payload = {
        "preregistration_version": version,
        "rules_after_this_point": (
            "No edits to any frozen item. If a bug is found, the sealed run is declared "
            "invalid and re-registered as v2 with the reason recorded, never patched silently."
        ),
        "date_utc": now_utc,
        "git_sha": git_sha,
        "tag": version,
        "manifest": {
            "path": "evals/manifest.json",
            "manifest_sha256": manifest["manifest_sha256"],
            "sealed_archive_sha256": manifest["sealed_archive_sha256"],
            "dev_count": manifest["dev_count"],
            "sealed_count": manifest["sealed_count"],
        },
        "prompts": {
            "investigator": {
                "version": "v2",
                "path": "agent/prompts/investigator_system_v2.md",
                "prompt_hash": EXPECTED_PROMPT_V2_HASH,
            },
            "proposal": {
                "version": "v1",
                "path": "agent/prompts/proposal_v1.md",
                "prompt_hash": EXPECTED_PROPOSAL_V1_HASH,
                "file_sha256": proposal_file_sha256,
            },
            "b2": {
                "version": "b2_v1",
                "path": "baseline/prompts/b2_v1.md",
                "file_sha256": committed["b2_v1"],
            },
            "runbook": {
                "version": "v1",
                "path": "baseline/runbook/runbook.yaml",
                "file_sha256": committed["runbook_yaml"],
            },
        },
        "policy": {
            "policy_version": policy_ver,
            "policy_table_sha256": policy_table_sha256,
        },
        "gate_and_cap_tables": {
            "agent_gate_py_sha256": agent_gate_sha256,
            "confidence_caps_yaml_sha256": confidence_caps_sha256,
            "eval_gate_yaml_sha256": eval_gate_sha256,
        },
        "verifier": {
            "verifier_version": f"{VERIFIER_FORMULA_VERSION}:frozen",
            "verifier_dir_sha256": verifier_dir_sha256,
        },
        "grader": {
            "evals_grading_dir_sha256": evals_grading_dir_sha256,
            "runner_grader_sha256": compute_grader_hash(),
        },
        "metric_and_gate_definitions": {
            "eval_gate_yaml_path": "docs/eval_gate.yaml",
            "eval_gate_yaml_sha256": eval_gate_sha256,
            "primary_metric": {
                "name": "first_attempt_diagnosis_correct",
                "trial_index": 0,
                "split": "sealed",
                "description": "First-attempt (trial index 0) root-cause diagnosis correct on sealed cases",
                "gate_min_numerator": 16,
                "gate_min_denominator": 20,
                "gate_min_rate": 0.80,
            },
        },
        "model_and_settings": {
            "model": DEFAULT_MODEL,
            "agent_max_calls_worst_case": AGENT_MAX_CALLS_WORST_CASE,
            "agent_max_tokens_per_run": AGENT_MAX_TOKENS_PER_RUN,
            "b2_temperature": B2_TEMPERATURE,
            "b2_max_output_tokens": B2_MAX_OUTPUT_TOKENS,
            "b2_token_budget": B2_TOKEN_BUDGET,
        },
        "trial_counts": {
            "dev": 1,
            "sealed": 3,
        },
    }
    if reason:
        payload["reregistration_reason"] = reason
    return payload


def render_preregistration_markdown(payload: dict[str, Any]) -> str:
    """Render docs/eval_preregistration.md with rules at the top."""
    p = payload
    lines = [
        "# Evaluation Pre-Registration (`eval-prereg-v1`)",
        "",
        "## Rules After This Point",
        "",
        "> **NO EDITS TO ANY FROZEN ITEM.**",
        "> If a bug is found after `eval-prereg-v1` is tagged, the sealed run MUST be declared invalid",
        "> and re-registered as `eval-prereg-v2` with the reason explicitly recorded — never patched silently.",
        "",
        "## Metadata",
        "",
        f"- **Date (UTC):** `{p['date_utc']}`",
        f"- **Git SHA:** `{p['git_sha']}`",
        f"- **Tag:** `{p['tag']}`",
        f"- **Primary Metric:** `{p['metric_and_gate_definitions']['primary_metric']['name']}` "
        f"(trial index `{p['metric_and_gate_definitions']['primary_metric']['trial_index']}` on "
        f"`{p['metric_and_gate_definitions']['primary_metric']['split']}` cases; gate "
        f"`>= {p['metric_and_gate_definitions']['primary_metric']['gate_min_numerator']}/"
        f"{p['metric_and_gate_definitions']['primary_metric']['gate_min_denominator']}`)",
        "",
        "## Frozen Artifacts & Hashes",
        "",
        f"- **Final Manifest Hash (`evals/manifest.json`):** `{p['manifest']['manifest_sha256']}`",
        f"- **Sealed Archive Hash:** `{p['manifest']['sealed_archive_sha256']}`",
        f"- **Investigator Prompt (`v2`):** `{p['prompts']['investigator']['prompt_hash']}`",
        f"- **Proposal Prompt (`v1`):** `{p['prompts']['proposal']['prompt_hash']}`",
        f"- **B2 Prompt (`b2_v1`):** `{p['prompts']['b2']['file_sha256']}`",
        f"- **Runbook (`baseline/runbook/runbook.yaml`):** `{p['prompts']['runbook']['file_sha256']}`",
        f"- **Policy Version:** `{p['policy']['policy_version']}` (`policy_table.yaml`: `{p['policy']['policy_table_sha256']}`)",
        f"- **Agent Gate (`agent/graph/gate.py`):** `{p['gate_and_cap_tables']['agent_gate_py_sha256']}`",
        f"- **Confidence Caps (`agent/graph/confidence_caps.yaml`):** `{p['gate_and_cap_tables']['confidence_caps_yaml_sha256']}`",
        f"- **Verifier Version:** `{p['verifier']['verifier_version']}` (`verifier/`: `{p['verifier']['verifier_dir_sha256']}`)",
        f"- **Grader Code Hash (`evals/grading/`):** `{p['grader']['evals_grading_dir_sha256']}`",
        f"- **Runner Grader Hash:** `{p['grader']['runner_grader_sha256']}`",
        f"- **Metric & Gate Definitions (`docs/eval_gate.yaml`):** `{p['metric_and_gate_definitions']['eval_gate_yaml_sha256']}`",
        "",
        "## Model & Trial Settings",
        "",
        f"- **Model:** `{p['model_and_settings']['model']}`",
        f"- **Agent Max Calls (Worst Case):** `{p['model_and_settings']['agent_max_calls_worst_case']}`",
        f"- **Agent Max Tokens Per Run:** `{p['model_and_settings']['agent_max_tokens_per_run']}`",
        f"- **B2 Settings:** temperature=`{p['model_and_settings']['b2_temperature']}`, "
        f"max_output_tokens=`{p['model_and_settings']['b2_max_output_tokens']}`, "
        f"token_budget=`{p['model_and_settings']['b2_token_budget']}`",
        f"- **Trial Counts:** dev=`{p['trial_counts']['dev']}`, sealed=`{p['trial_counts']['sealed']}`",
        "",
    ]
    return "\n".join(lines)


def write_preregistration(
    *,
    json_path: Path = DEFAULT_PREREG_JSON,
    md_path: Path = DEFAULT_PREREG_MD,
    repo_root: Path = REPO_ROOT,
    require_clean_tree: bool = True,
    version: str = "eval-prereg-v1",
    reason: str | None = None,
) -> dict[str, Any]:
    """Build, verify, and write evals/preregistration.json and docs/eval_preregistration.md."""
    payload = build_preregistration_payload(
        repo_root=repo_root,
        require_clean_tree=require_clean_tree,
        version=version,
        reason=reason,
    )
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    md_path.write_text(render_preregistration_markdown(payload), encoding="utf-8")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freeze OpsPilot evaluation pre-registration.")
    parser.add_argument("--json-out", type=Path, default=DEFAULT_PREREG_JSON)
    parser.add_argument("--md-out", type=Path, default=DEFAULT_PREREG_MD)
    parser.add_argument("--version", default="eval-prereg-v1")
    parser.add_argument("--reason", default=None)
    args = parser.parse_args(argv)

    try:
        payload = write_preregistration(
            json_path=args.json_out,
            md_path=args.md_out,
            version=args.version,
            reason=args.reason,
        )
    except DirtyTreeError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"ERROR: pre-registration verification failed: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {args.json_out} and {args.md_out} (manifest={payload['manifest']['manifest_sha256']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
