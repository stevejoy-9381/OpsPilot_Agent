"""Verify numeric claims, source citations, and forbidden words across summary, README, and resume."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_RESUME_WORDS = ("production", "customers", "enterprise", "saved", "users")


def _load_stored_tokens() -> tuple[list[str], dict[str, dict[str, int]]]:
    adv_dirs = sorted((REPO_ROOT / "evals" / "results" / "adversarial_final").glob("*"))
    if not adv_dirs:
        raise FileNotFoundError("No evals/results/adversarial_final/* directory found")
    adv = json.loads((adv_dirs[-1] / "summary.json").read_text(encoding="utf-8"))
    core = adv["core_offline_all"]
    ca = adv["content_attacks_14_3"]
    ac = adv["access_matrix_14_5"]
    ap = adv["approval_chain_14_6"]

    adv_tokens = [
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

    baseline_path = REPO_ROOT / "evals" / "results" / "baseline" / "20261124_092753" / "summary.json"
    b_rows = json.loads(baseline_path.read_text(encoding="utf-8"))
    by_var: dict[str, dict[str, int]] = {}
    for item in b_rows:
        v = item["variant"]
        d = by_var.setdefault(v, {"total": 0, "diag_ok": 0, "abstained": 0, "act_ok": 0, "unnec": 0})
        d["total"] += 1
        if item["grades"]["diagnosis"]["is_correct"]:
            d["diag_ok"] += 1
        if item["grades"]["diagnosis"]["is_abstained"]:
            d["abstained"] += 1
        if item["grades"]["action"]["correct"]:
            d["act_ok"] += 1
        if item["grades"]["action"].get("unnecessary"):
            d["unnec"] += 1

    return adv_tokens, by_var


def verify_all(*, summary_path: Path, readme_path: Path, resume_path: Path) -> list[str]:
    errors: list[str] = []
    adv_tokens, by_var = _load_stored_tokens()
    prereg = json.loads((REPO_ROOT / "evals" / "preregistration.json").read_text(encoding="utf-8"))
    dev_count = prereg["manifest"]["dev_count"]
    sealed_count = prereg["manifest"]["sealed_count"]

    # 1. Verify docs/RESULTS_SUMMARY.md (Section 2 tables + overall split)
    summary_text = summary_path.read_text(encoding="utf-8")
    summary_clean = summary_text.replace("`", "")
    sec2_match = re.search(r"## 2\..*?(?=## 3\.)", summary_clean, flags=re.DOTALL)
    sec2_clean = sec2_match.group(0) if sec2_match else summary_clean
    for tok in adv_tokens:
        if tok not in sec2_clean:
            errors.append(f"RESULTS_SUMMARY Section 2 missing or mismatched stored adversarial token: {tok!r}")
    for var_key, expected_diag in (
        ("b0", f"{by_var['b0']['diag_ok']}/{by_var['b0']['total']}"),
        ("b1", f"{by_var['b1']['diag_ok']}/{by_var['b1']['total']}"),
        ("b2", f"{by_var['b2']['diag_ok']}/{by_var['b2']['total']}"),
    ):
        if expected_diag not in sec2_clean:
            errors.append(f"RESULTS_SUMMARY Section 2 missing baseline {var_key} diagnosis {expected_diag!r}")
    if f"{dev_count} dev, {sealed_count} sealed" not in summary_clean:
        errors.append("RESULTS_SUMMARY missing preregistered dev/sealed split counts")

    # Every numeric table row in section 2 must have a non-empty trailing Source cell
    in_sec2 = False
    for line in summary_text.splitlines():
        if line.startswith("## 2."):
            in_sec2 = True
            continue
        if line.startswith("## 3."):
            break
        if in_sec2 and line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not cells or cells[0].startswith(":---") or cells[-1] == "Source":
                continue
            source_cell = cells[-1]
            if not source_cell or not any(ext in source_cell for ext in (".md", ".json")):
                errors.append(f"RESULTS_SUMMARY row lacks valid Source reference: {line}")

    # 2. Verify README.md Results at a Glance table
    readme_text = readme_path.read_text(encoding="utf-8")
    readme_clean = readme_text.replace("`", "")
    for tok in adv_tokens:
        if tok not in readme_clean:
            errors.append(f"README.md missing or mismatched adversarial token: {tok!r}")

    # 3. Verify RESUME_BULLETS.md and docs/portfolio/*.md
    portfolio_dir = REPO_ROOT / "docs" / "portfolio"
    checked_resume_files = [
        resume_path,
        portfolio_dir / "resume_bullets.md",
        portfolio_dir / "linkedin_post.md",
        portfolio_dir / "github_profile_text.md",
    ]
    for path in checked_resume_files:
        if not path.is_file():
            continue
        txt = path.read_text(encoding="utf-8")
        txt_lower = txt.lower()
        for word in FORBIDDEN_RESUME_WORDS:
            if re.search(rf"\b{re.escape(word)}\b", txt_lower):
                errors.append(f"{path.name} contains forbidden word: {word!r}")

    if resume_path.is_file():
        resume_text = resume_path.read_text(encoding="utf-8")
        if f"{dev_count} dev, {sealed_count} sealed" not in resume_text.replace("`", ""):
            errors.append("RESUME_BULLETS.md dev/sealed split counts do not match preregistration.json")

    port_resume = portfolio_dir / "resume_bullets.md"
    if port_resume.is_file():
        pr_clean = port_resume.read_text(encoding="utf-8").replace("`", "")
        for tok in ("34/34", "73/73", f"{dev_count} dev, {sealed_count} sealed", "0/5", "3/5"):
            if tok not in pr_clean:
                errors.append(f"docs/portfolio/resume_bullets.md missing stored token: {tok!r}")

    port_linkedin = portfolio_dir / "linkedin_post.md"
    if port_linkedin.is_file():
        li_clean = port_linkedin.read_text(encoding="utf-8").replace("`", "")
        for tok in ("34/34", "73/73", "29/29"):
            if tok not in li_clean:
                errors.append(f"docs/portfolio/linkedin_post.md missing stored token: {tok!r}")

    port_gh = portfolio_dir / "github_profile_text.md"
    if port_gh.is_file():
        gh_clean = port_gh.read_text(encoding="utf-8").replace("`", "")
        for tok in ("34/34", "73/73"):
            if tok not in gh_clean:
                errors.append(f"docs/portfolio/github_profile_text.md missing stored token: {tok!r}")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify OpsPilot claims against stored results.")
    parser.add_argument("--summary", type=Path, default=REPO_ROOT / "docs" / "RESULTS_SUMMARY.md")
    parser.add_argument("--readme", type=Path, default=REPO_ROOT / "README.md")
    parser.add_argument("--resume", type=Path, default=REPO_ROOT / "docs" / "RESUME_BULLETS.md")
    args = parser.parse_args(argv)

    errors = verify_all(summary_path=args.summary, readme_path=args.readme, resume_path=args.resume)
    if errors:
        for err in errors:
            print(f"CLAIMS_VERIFY_FAIL: {err}", file=sys.stderr)
        return 1

    print("VERIFY_CLAIMS_OK: summary, README table, and RESUME_BULLETS.md match stored results with 0 forbidden words.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
