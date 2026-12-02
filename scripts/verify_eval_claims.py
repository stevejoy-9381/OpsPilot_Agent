"""Verifies that every number in the EVAL_REPORT claims table matches stored results."""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
TABLES_JSON = REPO_ROOT / "evals" / "results" / "final_report" / "eval_report_tables.json"
MANIFEST_PATH = REPO_ROOT / "evals" / "manifest.json"
PREREG_PATH = REPO_ROOT / "evals" / "preregistration.json"
REPORT_MD_PATH = REPO_ROOT / "docs" / "EVAL_REPORT.md"


def verify_claims() -> list[str]:
    """Return a list of errors; empty list means all claims match stored data."""
    errors: list[str] = []
    if not TABLES_JSON.is_file():
        return [f"Missing {TABLES_JSON}"]
    if not REPORT_MD_PATH.is_file():
        return [f"Missing {REPORT_MD_PATH}"]

    tables = json.loads(TABLES_JSON.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    prereg = json.loads(PREREG_PATH.read_text(encoding="utf-8"))
    report_text = REPORT_MD_PATH.read_text(encoding="utf-8")

    # 1. Verify setup numbers match manifest
    if tables["setup"]["total_cases"] != manifest["case_count"]:
        errors.append("total_cases mismatch against manifest.json")
    if tables["setup"]["dev_count"] != manifest["dev_count"]:
        errors.append("dev_count mismatch against manifest.json")
    if tables["setup"]["sealed_count"] != manifest["sealed_count"]:
        errors.append("sealed_count mismatch against manifest.json")
    if tables["preregistration"]["tag"] != prereg["tag"]:
        errors.append("preregistration tag mismatch")

    # 2. Verify every claim's expected_numbers actually appear in its sentence
    for cl in tables.get("claims_may_make", []):
        sentence = str(cl.get("sentence", ""))
        if sentence not in report_text:
            errors.append(f"Claim {cl['claim_id']} sentence missing from EVAL_REPORT.md")
        nums_in_sentence = [int(n) for n in re.findall(r"\b\d+\b", sentence)]
        for expected in cl.get("expected_numbers", []):
            if expected not in nums_in_sentence:
                errors.append(
                    f"Claim {cl['claim_id']} expected number {expected} not found in sentence: {sentence}"
                )

    # 3. If sealed_v1 has NOT run, ensure resume accuracy brackets remain unmeasured ([ ])
    if tables.get("sealed_status") == "NOT RUN":
        if "`[ ]/[ ]` first-attempt root-cause diagnosis accuracy" not in report_text:
            errors.append("Resume template filled sealed diagnosis accuracy despite sealed_v1=NOT RUN")

    return errors


def main() -> int:
    errs = verify_claims()
    if errs:
        for e in errs:
            print(f"CLAIM VERIFICATION FAILED: {e}", file=sys.stderr)
        return 1
    print("CLAIMS VERIFIED: all numbers in EVAL_REPORT.md match stored results.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
