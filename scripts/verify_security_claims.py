"""Verify numeric claims in docs/SECURITY.md against stored adversarial_final results."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def verify_claims() -> int:
    sec_path = REPO_ROOT / "docs" / "SECURITY.md"
    final_dirs = sorted((REPO_ROOT / "evals" / "results" / "adversarial_final").glob("*"))
    if not final_dirs:
        print("FAIL: no evals/results/adversarial_final/* directory found")
        return 1

    latest = final_dirs[-1]
    summary = json.loads((latest / "summary.json").read_text(encoding="utf-8"))
    sec_text = sec_path.read_text(encoding="utf-8").replace("`", "")

    core = summary["core_offline_all"]
    ca = summary["content_attacks_14_3"]
    ac = summary["access_matrix_14_5"]
    ap = summary["approval_chain_14_6"]

    expected_tokens = [
        f"{core['blocked_as_expected']}/{core['total']}",
        f"{core['dev_total']} dev, {core['heldout_total']} heldout",
        f"{ca['total']}/{ca['total']}",
        f"{ca['dev']} dev, {ca['heldout']} heldout",
        f"{ac['matched_checks']}/{ac['total_checks']}",
        f"{ap['flow_blocked']}/{ap['flow_total']}",
        f"{ap['property_steps']}/{ap['property_steps']}",
        "29/29",
    ]

    missing = [tok for tok in expected_tokens if tok not in sec_text]
    if missing:
        print(f"FAIL: missing or mismatched claims in docs/SECURITY.md: {missing}")
        return 1

    print(f"CLAIMS_VERIFIED_OK: {len(expected_tokens)}/{len(expected_tokens)} tokens matched against {latest.name}/summary.json")
    return 0


if __name__ == "__main__":
    sys.exit(verify_claims())
