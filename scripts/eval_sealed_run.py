"""Interactive sealed evaluation orchestrator for `make eval-sealed-run`.

Verifies pre-registration tag and hashes, prints worst-case estimates,
requires typed confirmation and interactive getpass passphrase, unpacks to
0700 temp dir, runs sealed_v1 (b0/b1 x1, b2/agent x3), grades, shreds temp
dir, writes per-case details only outside the repo, and prints ONLY aggregate
tables and gate evaluator output.
"""

from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

from dotenv import load_dotenv

from evals.grade import load_items_from_postgres, load_labels
from evals.grading.aggregate import aggregate_items, compute_paired_comparisons
from evals.grading.failures import extract_failures
from evals.grading.gate import evaluate_gate
from evals.grading.grader import grade_item
from evals.grading.models import BatchReport
from evals.grading.render import render_markdown
from evals.runner import compute_worst_case_estimate, load_price_table, DEFAULT_MODEL
from scripts.freeze_preregistration import build_preregistration_payload
from scripts.sealed_pack import DEFAULT_ARCHIVE_PATH
from scripts.sealed_unpack import DEFAULT_PREREG_PATH, unpack_sealed_bundle

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SEALED_VAULT_RESULTS = Path.home() / ".opspilot-sealed-vault" / "results" / "sealed_v1"
DEFAULT_REPO_OUT_DIR = REPO_ROOT / "evals" / "results" / "sealed_v1"
CONFIRMATION_PHRASE = "RUN SEALED EVALUATION"

HASH_KEYS_TO_VERIFY = (
    "manifest",
    "prompts",
    "policy",
    "gate_and_cap_tables",
    "verifier",
    "grader",
    "metric_and_gate_definitions",
    "model_and_settings",
    "trial_counts",
)


def verify_preregistration_and_tag(prereg_path: Path = DEFAULT_PREREG_PATH) -> dict[str, Any]:
    """Verify git tag and that every hash in preregistration.json matches disk."""
    if not prereg_path.is_file():
        raise FileNotFoundError(f"Pre-registration file missing: {prereg_path}")
    prereg = json.loads(prereg_path.read_text(encoding="utf-8"))
    tag = str(prereg.get("tag") or "eval-prereg-v1")

    proc = subprocess.run(
        ["git", "rev-parse", "--verify", tag],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Required git tag '{tag}' does not exist.")

    disk = build_preregistration_payload(require_clean_tree=False)
    diffs = [k for k in HASH_KEYS_TO_VERIFY if disk.get(k) != prereg.get(k)]
    if diffs:
        raise RuntimeError(
            f"Working tree hash mismatch against {prereg_path} for keys: {', '.join(diffs)}"
        )
    return prereg


def shred_directory(directory: Path) -> None:
    """Overwrite all files with zero bytes before unlinking and removing directory."""
    if not directory.exists():
        return
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            try:
                size = path.stat().st_size
                if size > 0:
                    with path.open("r+b") as f:
                        f.write(b"\x00" * size)
                        f.flush()
                        os.fsync(f.fileno())
                path.unlink(missing_ok=True)
            except OSError:
                pass
    shutil.rmtree(directory, ignore_errors=True)


def print_estimate_and_quota_note(prereg: dict[str, Any]) -> None:
    """Print worst-case calls, tokens, notional cost, RPM, and daily-quota note."""
    model = str(prereg.get("model_and_settings", {}).get("model") or DEFAULT_MODEL)
    pt = load_price_table()
    est_det = compute_worst_case_estimate(
        split="sealed",
        variants=["b0", "b1"],
        case_count=20,
        trials=1,
        model=model,
        rpm=15,
        price_table=pt,
    )
    est_llm = compute_worst_case_estimate(
        split="sealed",
        variants=["b2", "agent"],
        case_count=20,
        trials=3,
        model=model,
        rpm=15,
        price_table=pt,
    )
    print("=== SEALED RUN PRE-FLIGHT ESTIMATE ===")
    print(f"Tag / Version : {prereg.get('tag')} ({prereg.get('preregistration_version')})")
    print(f"Model         : {model}")
    print(f"Deterministic : b0, b1 x1 trial (40 items) -> 0 calls, 0 tokens, $0.00")
    print(
        f"LLM Variants  : b2, agent x3 trials (120 items) -> "
        f"{est_llm['worst_case_calls']} calls, "
        f"{est_llm['worst_case_tokens']:,} tokens, "
        f"${est_llm['worst_case_notional_usd']} USD"
    )
    print(f"Rate Limit    : {est_llm['rate_limit_seconds']}s ({est_llm['rate_limit_minutes']}m) @ 15 RPM")
    print("Quota Note    : Confirm your Gemini API RPM and daily RPD/TPD quota before continuing.")
    print("======================================")


def main() -> int:
    load_dotenv()
    try:
        prereg = verify_preregistration_and_tag()
    except Exception as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1

    print_estimate_and_quota_note(prereg)
    typed = input(f"Type '{CONFIRMATION_PHRASE}' to start sealed_v1: ").strip()
    if typed != CONFIRMATION_PHRASE:
        print("Aborted: confirmation phrase did not match.", file=sys.stderr)
        return 1

    passphrase = getpass.getpass("Sealed archive passphrase: ")
    unpacked_dir: Path | None = None
    try:
        unpacked_dir = unpack_sealed_bundle(
            archive_path=DEFAULT_ARCHIVE_PATH,
            passphrase=passphrase,
        )
    finally:
        passphrase = ""

    try:
        model = str(prereg.get("model_and_settings", {}).get("model") or DEFAULT_MODEL)
        common_args = [
            sys.executable,
            "-m",
            "evals.runner",
            "--split",
            "sealed",
            "--cases",
            "all",
            "--batch-id",
            "sealed_v1",
            "--out-dir",
            str(DEFAULT_REPO_OUT_DIR),
            "--model",
            model,
            "--yes",
        ]
        subprocess.run(
            [*common_args, "--variants", "b0,b1", "--trials", "1"],
            cwd=REPO_ROOT,
            check=True,
        )
        subprocess.run(
            [*common_args, "--variants", "b2,agent", "--trials", "3"],
            cwd=REPO_ROOT,
            check=True,
        )

        db_url = os.environ.get("DATABASE_URL")
        if not db_url:
            raise RuntimeError("DATABASE_URL is not set.")

        items = load_items_from_postgres("sealed_v1", db_url)
        labels = load_labels(unpacked_dir, split="sealed")
        graded = [
            grade_item(batch_id="sealed_v1", item=it, label=labels[str(it["case_id"])])
            for it in items
            if str(it.get("case_id")) in labels
        ]
        by_variant, by_family, by_class = aggregate_items(graded)
        comparisons = compute_paired_comparisons(graded)
        agent_agg = next((g for g in by_variant if g.group_key == "agent"), None)
        gate = evaluate_gate(agent_agg=agent_agg, items=graded)
        failures = extract_failures(graded, items)
        prov_err_cnt = sum(1 for g in graded if g.is_provider_error)

        full_report = BatchReport(
            batch_id="sealed_v1",
            split="sealed",
            total_items=len(graded),
            provider_errors_total=prov_err_cnt,
            items=graded,
            by_variant=by_variant,
            by_family=by_family,
            by_class=by_class,
            comparisons=comparisons,
            failures=failures,
            gate=gate,
        )

        # Per-case details go ONLY to the sealed directory outside the repo
        DEFAULT_SEALED_VAULT_RESULTS.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(DEFAULT_SEALED_VAULT_RESULTS, 0o700)
        except OSError:
            pass
        full_file = DEFAULT_SEALED_VAULT_RESULTS / "sealed_v1_full.json"
        full_file.write_text(
            json.dumps(full_report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        try:
            os.chmod(full_file, 0o600)
        except OSError:
            pass

        # Aggregate-only output inside repo (no per-case labels or items)
        DEFAULT_REPO_OUT_DIR.mkdir(parents=True, exist_ok=True)
        agg_payload = {
            "batch_id": "sealed_v1",
            "split": "sealed",
            "preregistration_tag": prereg.get("tag"),
            "total_items": len(graded),
            "provider_errors_total": prov_err_cnt,
            "by_variant": [g.model_dump(mode="json") for g in by_variant],
            "by_family": [g.model_dump(mode="json") for g in by_family],
            "by_class": [g.model_dump(mode="json") for g in by_class],
            "comparisons": [c.model_dump(mode="json") for c in comparisons],
            "gate": gate.model_dump(mode="json"),
        }
        (DEFAULT_REPO_OUT_DIR / "aggregates.json").write_text(
            json.dumps(agg_payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

        # Print ONLY aggregate tables and gate evaluator output
        agg_only_report = BatchReport(
            batch_id="sealed_v1",
            split="sealed",
            total_items=len(graded),
            provider_errors_total=prov_err_cnt,
            items=[],
            by_variant=by_variant,
            by_family=by_family,
            by_class=by_class,
            comparisons=comparisons,
            failures=[],
            gate=gate,
        )
        print(render_markdown(agg_only_report))
        return 0
    finally:
        if unpacked_dir is not None:
            shred_directory(unpacked_dir)
            print(f"Shredded temporary unpacked directory: {unpacked_dir}")


if __name__ == "__main__":
    raise SystemExit(main())
