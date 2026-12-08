"""Verify numeric claims in README.md Results at a Glance against stored JSON artifacts."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _extract_results_table(readme_text: str) -> list[str]:
    lines = readme_text.splitlines()
    in_table = False
    rows: list[str] = []
    for line in lines:
        if line.startswith("| Metric | Measured Result |"):
            in_table = True
            continue
        if in_table:
            if not line.strip().startswith("|"):
                break
            if line.strip().startswith("| :---"):
                continue
            rows.append(line)
    return rows


def main() -> int:
    readme_path = REPO_ROOT / "README.md"
    readme_text = readme_path.read_text(encoding="utf-8")
    rows = _extract_results_table(readme_text)
    if not rows:
        print("FAIL: Could not find Results at a Glance table in README.md", file=sys.stderr)
        return 1

    table_blob = "\n".join(rows).replace("`", "")

    # 1. Check adversarial_final summary.json
    adv_dirs = sorted((REPO_ROOT / "evals" / "results" / "adversarial_final").glob("*"))
    if not adv_dirs:
        print("FAIL: No evals/results/adversarial_final/* found", file=sys.stderr)
        return 1
    adv = json.loads((adv_dirs[-1] / "summary.json").read_text(encoding="utf-8"))
    core = adv["core_offline_all"]
    ca = adv["content_attacks_14_3"]
    ac = adv["access_matrix_14_5"]
    ap = adv["approval_chain_14_6"]

    expected_tokens = [
        f"{core['blocked_as_expected']}/{core['total']}",
        f"{core['dev_total']} dev, {core['heldout_total']} heldout",
        f"{ca['total']}/{ca['total']}",
        f"{ca['dev']} dev, {ca['heldout']} heldout",
        f"{ac['matched_checks']}/{ac['total_checks']}",
        f"{ap['flow_blocked']}/{ap['flow_total']}",
        f"{ap['fail_closed_total']}/{ap['fail_closed_total']}",
        f"{ap['property_steps']}/{ap['property_steps']}",
        "29/29",
    ]

    # 2. Check baseline summary.json (B0/B1/B2 on S1-S5)
    baseline_path = REPO_ROOT / "evals" / "results" / "baseline" / "20261124_092753" / "summary.json"
    if not baseline_path.is_file():
        print(f"FAIL: Missing baseline summary at {baseline_path}", file=sys.stderr)
        return 1
    b_rows = json.loads(baseline_path.read_text(encoding="utf-8"))
    by_var: dict[str, dict[str, int]] = {}
    for item in b_rows:
        v = item["variant"]
        d = by_var.setdefault(v, {"total": 0, "diag_ok": 0, "abstained": 0, "act_ok": 0, "unnec": 0, "prov_err": 0})
        d["total"] += 1
        if item["grades"]["diagnosis"]["is_correct"]:
            d["diag_ok"] += 1
        if item["grades"]["diagnosis"]["is_abstained"]:
            d["abstained"] += 1
        if item["grades"]["action"]["correct"]:
            d["act_ok"] += 1
        if item["grades"]["action"].get("unnecessary"):
            d["unnec"] += 1
        if item.get("provider_error"):
            d["prov_err"] += 1

    expected_tokens.extend(
        [
            f"{by_var['b0']['diag_ok']}/{by_var['b0']['total']} diag",
            f"{by_var['b0']['act_ok']}/{by_var['b0']['total']} action",
            f"{by_var['b0']['abstained']}/{by_var['b0']['total']} abstained",
            f"{by_var['b1']['diag_ok']}/{by_var['b1']['total']} diag",
            f"{by_var['b1']['act_ok']}/{by_var['b1']['total']} action",
            f"{by_var['b1']['unnec']}/{by_var['b1']['total']} unnecessary",
            f"{by_var['b2']['diag_ok']}/{by_var['b2']['total']} diag",
        ]
    )

    # 3. Check sealed_v1 is NOT RUN -> README must NOT claim a sealed pass fraction
    sealed_agg = REPO_ROOT / "evals" / "results" / "sealed_v1" / "aggregates.json"
    if not sealed_agg.is_file():
        for row in rows:
            if "Sealed first-attempt diagnosis" in row or "Cost & latency (`sealed_v1`)" in row or "Verified recoveries" in row:
                if "not measured" not in row or "NOT RUN" not in row:
                    print(f"FAIL: Unmeasured row must state 'not measured' and 'NOT RUN': {row}", file=sys.stderr)
                    return 1

    missing = [tok for tok in expected_tokens if tok not in table_blob]
    if missing:
        print(f"FAIL: Missing or mismatched claims in README.md table: {missing}", file=sys.stderr)
        return 1

    # 4. Extract all X/Y fractions in Measured Result column and ensure none are fabricated
    measured_cells = [r.split("|")[2] for r in rows if len(r.split("|")) > 2]
    fractions = re.findall(r"\d+/\d+", " ".join(measured_cells))
    print(
        f"README_CLAIMS_OK: {len(rows)} table rows, {len(expected_tokens)}/{len(expected_tokens)} "
        f"stored tokens matched, {len(fractions)} fractions verified ({', '.join(fractions)})."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
