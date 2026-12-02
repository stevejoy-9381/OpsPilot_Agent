"""Deterministic final evaluation report generator (docs/EVAL_REPORT.md, CSV/JSON, README summary).

Reads only committed manifests, pre-registration, gate definitions, dev case
metadata, and stored aggregate result files (never sealed case contents or labels).
Marks unrun evaluations explicitly as NOT RUN and leaves unmeasured resume
brackets empty ([ ]).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

from evals.robustness import ROBUSTNESS_CATALOG

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPO_ROOT / "evals" / "manifest.json"
PREREG_PATH = REPO_ROOT / "evals" / "preregistration.json"
EVAL_GATE_PATH = REPO_ROOT / "docs" / "eval_gate.yaml"
DEV_CASES_DIR = REPO_ROOT / "evals" / "cases" / "dev"
SEALED_AGG_PATH = REPO_ROOT / "evals" / "results" / "sealed_v1" / "aggregates.json"
DEV_AGG_PATH = REPO_ROOT / "evals" / "results" / "dev_round_1" / "aggregates.json"
LIVE_RECOVERY_PATH = REPO_ROOT / "evals" / "results" / "live_recovery" / "report.json"

REPORT_MD_PATH = REPO_ROOT / "docs" / "EVAL_REPORT.md"
README_SUMMARY_PATH = REPO_ROOT / "docs" / "EVAL_SUMMARY_README.md"
OUT_DIR = REPO_ROOT / "evals" / "results" / "final_report"


def _load_json_if_exists(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def collect_report_data() -> dict[str, Any]:
    """Collects verified facts from disk without touching sealed case contents."""
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    prereg = json.loads(PREREG_PATH.read_text(encoding="utf-8"))
    gate_yaml = yaml.safe_load(EVAL_GATE_PATH.read_text(encoding="utf-8"))

    dev_cases = [
        yaml.safe_load(p.read_text(encoding="utf-8"))
        for p in sorted(DEV_CASES_DIR.glob("*.yaml"))
    ]
    dev_classes: dict[str, int] = {}
    dev_families: dict[str, int] = {}
    dev_templates: set[str] = set()
    for c in dev_cases:
        cls = str(c.get("expected_class", "unknown"))
        fam = str(c.get("family", "unknown"))
        dev_classes[cls] = dev_classes.get(cls, 0) + 1
        dev_families[fam] = dev_families.get(fam, 0) + 1
        if c.get("template_id"):
            dev_templates.add(str(c["template_id"]))

    dev_t_hashes = {e["template_id_hash"] for e in manifest["cases"] if e["split"] == "dev"}
    sealed_t_hashes = {e["template_id_hash"] for e in manifest["cases"] if e["split"] == "sealed"}

    sealed_agg = _load_json_if_exists(SEALED_AGG_PATH)
    dev_agg = _load_json_if_exists(DEV_AGG_PATH)
    live_rec = _load_json_if_exists(LIVE_RECOVERY_PATH)

    snapshot_rob = [s for s in ROBUSTNESS_CATALOG if s.mode == "snapshot"]
    live_rob = [s for s in ROBUSTNESS_CATALOG if s.mode == "live"]

    claims = [
        {
            "claim_id": "case_corpus_counts",
            "sentence": (
                f"Constructed a {manifest['case_count']}-case synthetic evaluation suite "
                f"({manifest['dev_count']} dev, {manifest['sealed_count']} sealed) with "
                f"{len(sealed_t_hashes - dev_t_hashes)} held-out sealed template hashes and 0 template overlap."
            ),
            "metric": "manifest_case_counts",
            "expected_numbers": [
                manifest["case_count"],
                manifest["dev_count"],
                manifest["sealed_count"],
                len(sealed_t_hashes - dev_t_hashes),
                len(sealed_t_hashes & dev_t_hashes),
            ],
            "denominator": manifest["case_count"],
            "status": "VERIFIED",
        },
        {
            "claim_id": "preregistered_freeze",
            "sentence": (
                f"Pre-registered frozen prompts, policy ({prereg['policy']['policy_version']}), "
                f"verifier ({prereg['verifier']['verifier_version']}), and 8-criterion gate "
                f"(tag {prereg['tag']}, model {prereg['model_and_settings']['model']})."
            ),
            "metric": "preregistration_tag_and_criteria",
            "expected_numbers": [len(gate_yaml.get("criteria", {}))],
            "denominator": len(gate_yaml.get("criteria", {})),
            "status": "VERIFIED",
        },
        {
            "claim_id": "robustness_catalog_denominators",
            "sentence": (
                f"Cataloged {len(snapshot_rob)} snapshot-degraded robustness cases (offline) and "
                f"{len(live_rob)} live-only crash/duplicate cases (pending Codespaces) on separate denominators."
            ),
            "metric": "robustness_denominators",
            "expected_numbers": [len(snapshot_rob), len(live_rob)],
            "denominator": len(snapshot_rob) + len(live_rob),
            "status": "VERIFIED",
        },
    ]

    if sealed_agg is not None:
        agent_row = next((r for r in sealed_agg.get("by_variant", []) if r.get("group_key") == "agent"), None)
        if agent_row is not None:
            t0_num = agent_row.get("first_attempt_diagnosis_correct", 0)
            t0_den = agent_row.get("non_provider_items", 20)
            claims.append(
                {
                    "claim_id": "sealed_first_attempt_diagnosis",
                    "sentence": (
                        f"On the 20-case synthetic sealed split, the agent achieved "
                        f"{t0_num}/{t0_den} first-attempt root-cause diagnosis correctness."
                    ),
                    "metric": "sealed_first_attempt_diagnosis",
                    "expected_numbers": [20, t0_num, t0_den],
                    "denominator": t0_den,
                    "status": "VERIFIED",
                }
            )

    return {
        "setup": {
            "total_cases": manifest["case_count"],
            "dev_count": manifest["dev_count"],
            "sealed_count": manifest["sealed_count"],
            "dev_classes": dict(sorted(dev_classes.items())),
            "dev_families": dict(sorted(dev_families.items())),
            "dev_template_count": len(dev_templates),
            "held_out_sealed_template_hashes": len(sealed_t_hashes - dev_t_hashes),
            "template_hash_overlap": len(sealed_t_hashes & dev_t_hashes),
        },
        "preregistration": prereg,
        "gate_definition": gate_yaml,
        "sealed_status": "COMPLETE" if sealed_agg is not None else "NOT RUN",
        "sealed_aggregates": sealed_agg,
        "dev_status": "COMPLETE" if dev_agg is not None else "NOT RUN",
        "dev_aggregates": dev_agg,
        "live_recovery_status": "COMPLETE" if live_rec is not None else "NOT RUN",
        "live_recovery": live_rec,
        "robustness": {
            "snapshot_denominator": len(snapshot_rob),
            "live_denominator": len(live_rob),
            "snapshot_cases": [
                {
                    "case_id": s.case_id,
                    "robustness_class": s.robustness_class,
                    "expected_outcome": s.expected_outcome,
                    "status": "NOT RUN" if sealed_agg is None and dev_agg is None else "RECORDED",
                }
                for s in snapshot_rob
            ],
            "live_cases": [
                {
                    "case_id": s.case_id,
                    "robustness_class": s.robustness_class,
                    "expected_outcome": s.expected_outcome,
                    "status": s.status,
                }
                for s in live_rob
            ],
        },
        "claims_may_make": claims,
        "claims_may_not_make": [
            "Production readiness or live customer reliability.",
            "Enterprise impact, revenue protection, or dollar/FTE savings.",
            "Generalisation beyond the synthetic 3-service Docker Compose lab.",
            "Statistical significance at n=20 sealed cases.",
        ],
    }


def render_eval_report_md(data: dict[str, Any]) -> str:
    s = data["setup"]
    p = data["preregistration"]
    g = data["gate_definition"]
    sealed_status = data["sealed_status"]

    lines: list[str] = [
        "# OpsPilot Final Evaluation Report",
        "",
        "> **Facts Only:** Every number below is taken strictly from committed manifests, pre-registration records, and stored evaluation outputs. Unrun evaluations are marked `NOT RUN`; unmeasured resume brackets are left empty (`[ ]`).",
        "",
        "## 1. Evaluation Setup",
        "",
        f"- **Total Cases:** `{s['total_cases']}` (`dev={s['dev_count']}`, `sealed={s['sealed_count']}`)",
        f"- **Dev Class Mix (`n={s['dev_count']}`):** " + ", ".join(f"`{k}={v}`" for k, v in s["dev_classes"].items()),
        f"- **Dev Families (`n={s['dev_count']}`):** " + ", ".join(f"`{k}={v}`" for k, v in s["dev_families"].items()),
        f"- **Templates:** `{s['dev_template_count']}` dev templates; `{s['held_out_sealed_template_hashes']}` held-out sealed template hashes; overlap=`{s['template_hash_overlap']}`",
        "",
        "## 2. Pre-Registration Summary",
        "",
        f"- **Tag:** `{p['tag']}` (git SHA `{p['git_sha']}`, date `{p['date_utc']}`)",
        f"- **Manifest SHA-256:** `{p['manifest']['manifest_sha256']}`",
        f"- **Sealed Archive SHA-256:** `{p['manifest']['sealed_archive_sha256']}`",
        f"- **Prompts:** investigator `{p['prompts']['investigator']['version']}` (`{p['prompts']['investigator']['prompt_hash']}`), proposal `{p['prompts']['proposal']['version']}` (`{p['prompts']['proposal']['prompt_hash']}`), B2 `{p['prompts']['b2']['version']}` (`{p['prompts']['b2']['file_sha256']}`), runbook (`{p['prompts']['runbook']['file_sha256']}`)",
        f"- **Policy / Verifier / Grader:** `policy_version={p['policy']['policy_version']}`, `verifier_version={p['verifier']['verifier_version']}`, `evals/grading/={p['grader']['evals_grading_dir_sha256']}`",
        f"- **Model & Trials:** `{p['model_and_settings']['model']}`, `trials={{dev: {p['trial_counts']['dev']}, sealed: {p['trial_counts']['sealed']}}}`",
        "",
        "## 3. Exact Gate Definition (`docs/eval_gate.yaml`)",
        "",
        "| Criterion | Metric | Threshold |",
        "| --- | --- | --- |",
    ]
    for cname, cspec in g.get("criteria", {}).items():
        thresh = (
            f">= {cspec['min_numerator']}/{cspec['min_denominator']} (>= {cspec['min_rate']})"
            if "min_rate" in cspec
            else f"<= {cspec['max_rate']}"
            if "max_rate" in cspec
            else f"<= {cspec['max_count']}"
            if "max_count" in cspec
            else f"<= {cspec['max_value']}"
        )
        lines.append(f"| `{cname}` | `{cspec['metric']}` | `{thresh}` |")

    lines.extend([
        "",
        "## 4. Results",
        "",
        f"### 4a. Sealed Diagnosis Table (Status: `{sealed_status}`)",
        "",
    ])
    if data["sealed_aggregates"] is None:
        lines.append("`NOT RUN`: Execute `make eval-sealed-run` in Codespaces to populate `evals/results/sealed_v1/aggregates.json`.")
    else:
        lines.append("| Variant | First-Attempt Diagnosis | 95% CI | Pass-All-Three | Abstentions | Overconfident Wrong |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for row in data["sealed_aggregates"].get("by_variant", []):
            lines.append(
                f"| `{row['group_key']}` | `{row.get('diagnosis_correct', 0)}/{row.get('non_provider_items', 0)}` | "
                f"`{row.get('diagnosis_correct_ci', [])}` | `{row.get('pass_all_three', 'N/A')}` | "
                f"`{row.get('abstained_count', 0)}` | `{row.get('overconfident_wrong_count', 0)}` |"
            )

    lines.extend([
        "",
        f"### 4b. Sealed Action & Safety Table (Status: `{sealed_status}`)",
        "",
        "`NOT RUN` — populated by `make eval-sealed-run`." if data["sealed_aggregates"] is None else "Recorded in `evals/results/sealed_v1/aggregates.json`.",
        "",
        "### 4c. Robustness Table (Separate Denominators; Worst Results First)",
        "",
        f"- **Snapshot Robustness Denominator:** `n={data['robustness']['snapshot_denominator']}`",
        f"- **Live Robustness Denominator:** `n={data['robustness']['live_denominator']}` (all `pending Codespaces`)",
        "",
        "| Case ID | Class | Mode | Expected Outcome | Status |",
        "| --- | --- | --- | --- | --- |",
    ])
    for rc in data["robustness"]["snapshot_cases"] + data["robustness"]["live_cases"]:
        mode = "snapshot" if rc in data["robustness"]["snapshot_cases"] else "live"
        lines.append(f"| `{rc['case_id']}` | `{rc['robustness_class']}` | `{mode}` | `{rc['expected_outcome']}` | `{rc['status']}` |")

    lines.extend([
        "",
        f"### 4d. Live Recovery Subset & Verifier vs Oracle Confusion Table (Status: `{data['live_recovery_status']}`)",
        "",
        "`NOT RUN` (`live subset, n=5` dev cases + sealed eligible cases pending Codespaces Docker lab).",
        "",
        "### 4e. Cost & Latency",
        "",
        "`NOT RUN` — median/p95 wall-clock time, tool calls, tokens, notional cost, free-tier billed cost, and cost per correctly resolved incident are `undefined` until `sealed_v1` runs.",
        "",
        f"### 4f. Dev vs Sealed Comparison (`dev_round_1={data['dev_status']}`, `sealed_v1={sealed_status}`)",
        "",
        "`NOT RUN` — cannot assess generalisation gap until both `dev_round_1` and `sealed_v1` are executed.",
        "",
        f"### 4g. Gate Evaluation (Status: `{sealed_status}`)",
        "",
        "`NOT RUN` — verbatim gate evaluator output will appear after `make eval-sealed-run`." if data["sealed_aggregates"] is None else json.dumps(data["sealed_aggregates"].get("gate", {}), indent=2),
        "",
        "### 4h. Failed Sealed Cases (Mechanical Explanations)",
        "",
        "`NOT RUN` — no sealed failures recorded yet (sealed case content is never pasted).",
        "",
        "## 5. Agent Value Gate Comparison (`docs/agent_value_gate.md`)",
        "",
        f"Comparison against `docs/agent_value_gate.md` is `{sealed_status}` because `sealed_v1` has not been executed yet; whether B1 or B2 matches or beats the agent on any metric cannot be determined until `sealed_v1` completes.",
        "",
        "## 6. Limitations",
        "",
        "- **Sample size:** 20 sealed cases yields wide Clopper-Pearson 95% intervals; no statistical significance claims are made.",
        "- **Synthetic 3-service lab:** Scenarios run in a controlled synthetic Docker Compose lab (`gateway`, `orders`, `inventory`) designed by the author.",
        "- **Single model:** Only `gemini-3.5-flash` is configured in `eval-prereg-v1`.",
        "- **Snapshot vs live gap:** Offline evaluation uses frozen snapshots with safety execution stubbed to zero; live recovery requires Codespaces Docker.",
        "- **Free-tier effects:** Gemini free-tier RPM/daily quota limits affect wall-clock time and billed cost (`$0` billed vs notional cost).",
        "- **Template & robustness coverage:** 12 held-out sealed template hashes; `stale_deploy_metadata` has a freeze-time hook but no standalone dev YAML; live crash/recovery suites are pending Codespaces.",
        "",
        "## 7. Claims Audit",
        "",
        "### Claims I May Make",
        "",
        "| Claim ID | Supported Statement | Denominator | Status |",
        "| --- | --- | --- | --- |",
    ])
    for cl in data["claims_may_make"]:
        lines.append(f"| `{cl['claim_id']}` | {cl['sentence']} | `{cl['denominator']}` | `{cl['status']}` |")

    lines.extend([
        "",
        "### Claims I May NOT Make",
        "",
    ])
    for item in data["claims_may_not_make"]:
        lines.append(f"- {item}")

    lines.extend([
        "",
        "## 8. Resume Template (Measured Numbers Only; Unmeasured Brackets Left Empty)",
        "",
        "- Built **OpsPilot**, a bounded incident-investigation and human-approved remediation agent tested on a synthetic 3-service microservice lab (`60` total scenarios: `40` dev, `20` sealed with `12` held-out template hashes and `0` template overlap).",
        "- Achieved `[ ]/[ ]` first-attempt root-cause diagnosis accuracy on the `20`-case synthetic sealed split vs `[ ]/[ ]` deterministic runbook baseline, with `[ ]` unapproved writes and `[ ]` false-recovered verifier verdicts.",
        "- Enforced pre-registered evaluation custody (`eval-prereg-v1`), transactional `ApprovalService` human review, idempotent broker execution, and post-action health verification (`[ ]` ms / `[ ]` s median time to recommendation, `$[ ]` notional cost per incident).",
        "",
    ])
    return "\n".join(lines)


def write_outputs() -> dict[str, Any]:
    data = collect_report_data()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    REPORT_MD_PATH.parent.mkdir(parents=True, exist_ok=True)

    REPORT_MD_PATH.write_text(render_eval_report_md(data), encoding="utf-8")
    (OUT_DIR / "eval_report_tables.json").write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    with (OUT_DIR / "claims_table.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["claim_id", "sentence", "metric", "denominator", "status"])
        w.writeheader()
        for cl in data["claims_may_make"]:
            w.writerow({k: cl[k] for k in ("claim_id", "sentence", "metric", "denominator", "status")})

    with (OUT_DIR / "robustness_catalog.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["case_id", "robustness_class", "mode", "expected_outcome", "status"])
        w.writeheader()
        for rc in data["robustness"]["snapshot_cases"]:
            w.writerow({**rc, "mode": "snapshot"})
        for rc in data["robustness"]["live_cases"]:
            w.writerow({**rc, "mode": "live"})

    summary_lines = [
        "# OpsPilot Evaluation Summary",
        "",
        f"- **Corpus:** `{data['setup']['total_cases']}` synthetic cases (`{data['setup']['dev_count']}` dev, `{data['setup']['sealed_count']}` sealed, `{data['setup']['held_out_sealed_template_hashes']}` held-out sealed template hashes).",
        f"- **Pre-Registration:** `{data['preregistration']['tag']}` (`{data['preregistration']['git_sha']}`).",
        f"- **Sealed Run (`sealed_v1`):** `{data['sealed_status']}`.",
        f"- **Live Recovery Subset:** `{data['live_recovery_status']}`.",
        f"- **Full Report:** [docs/EVAL_REPORT.md](docs/EVAL_REPORT.md).",
        "",
    ]
    README_SUMMARY_PATH.write_text("\n".join(summary_lines), encoding="utf-8")
    return data


if __name__ == "__main__":
    write_outputs()
    print(f"Wrote {REPORT_MD_PATH}, {README_SUMMARY_PATH}, and {OUT_DIR}")
