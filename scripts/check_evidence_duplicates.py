#!/usr/bin/env python3
"""Cross-split near-duplicate evidence check over frozen snapshots.

Extracts metric curve and log count feature vectors for each frozen snapshot
and checks that no dev vs. sealed pair produces near-identical evidence
(especially for the same family/template).
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from evals.cases.schema import Case, load_cases_dir
from evals.manifest import REPO_ROOT

DEFAULT_DEV_CASES = REPO_ROOT / "evals" / "cases" / "dev"
DEFAULT_DEV_SNAPS = REPO_ROOT / "data" / "snapshots" / "dev"
DEFAULT_SEALED_CASES = Path.home() / ".opspilot-sealed-vault" / "cases"
DEFAULT_SEALED_SNAPS = Path.home() / ".opspilot-sealed-vault" / "snapshots"


def extract_evidence_vector(snapshot_dir: Path) -> list[float]:
    """Extracts a compact numeric feature vector from metric curves and log counts."""
    vec: list[float] = []
    metrics_dir = snapshot_dir / "metrics"
    for svc in ("gateway", "orders", "inventory"):
        for metric in ("error_rate", "latency_p95", "request_rate", "db_pool_in_use", "dependency_latency_p95"):
            mf = metrics_dir / f"{svc}_{metric}.json"
            vals: list[float] = []
            if mf.is_file():
                try:
                    data = json.loads(mf.read_text(encoding="utf-8"))
                    for s in data.get("series", []):
                        for pt in s.get("points", []):
                            vals.append(float(pt.get("value", 0.0)))
                except Exception:
                    pass
            if vals:
                vec.append(sum(vals) / len(vals))
                vec.append(max(vals))
            else:
                vec.extend([0.0, 0.0])

    logs_dir = snapshot_dir / "logs"
    for svc in ("gateway", "orders", "inventory"):
        lf = logs_dir / f"{svc}.jsonl"
        err_cnt = 0
        warn_cnt = 0
        total_cnt = 0
        if lf.is_file():
            for line in lf.read_text(encoding="utf-8", errors="replace").splitlines():
                if not line.strip():
                    continue
                total_cnt += 1
                try:
                    lvl = str(json.loads(line).get("level", "")).upper()
                    if lvl == "ERROR":
                        err_cnt += 1
                    elif lvl in ("WARN", "WARNING"):
                        warn_cnt += 1
                except Exception:
                    pass
        vec.extend([float(total_cnt), float(warn_cnt), float(err_cnt)])
    return vec


def cosine_similarity(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / (na * nb)


def relative_l2_distance(a: list[float], b: list[float]) -> float:
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    denom = max(na, nb, 1e-9)
    diff = math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=True)))
    return diff / denom


def find_cross_split_evidence_duplicates(
    dev_cases_dir: Path,
    dev_snaps_dir: Path,
    sealed_cases_dir: Path,
    sealed_snaps_dir: Path,
    *,
    sim_threshold: float = 0.9995,
    l2_threshold: float = 0.02,
) -> list[dict[str, Any]]:
    dev_cases = {c.case_id: c for c in load_cases_dir(dev_cases_dir)} if dev_cases_dir.is_dir() else {}
    sealed_cases = {c.case_id: c for c in load_cases_dir(sealed_cases_dir)} if sealed_cases_dir.is_dir() else {}

    dev_vecs = {
        cid: extract_evidence_vector(dev_snaps_dir / cid)
        for cid in dev_cases
        if (dev_snaps_dir / cid).is_dir()
    }
    sealed_vecs = {
        cid: extract_evidence_vector(sealed_snaps_dir / cid)
        for cid in sealed_cases
        if (sealed_snaps_dir / cid).is_dir()
    }

    flagged: list[dict[str, Any]] = []
    for d_id, d_vec in sorted(dev_vecs.items()):
        dc = dev_cases[d_id]
        for s_id, s_vec in sorted(sealed_vecs.items()):
            sc = sealed_cases[s_id]
            sim = cosine_similarity(d_vec, s_vec)
            l2 = relative_l2_distance(d_vec, s_vec)
            same_template = dc.template_id == sc.template_id
            if (same_template or (sim >= sim_threshold and l2 <= l2_threshold)):
                flagged.append(
                    {
                        "dev_case": d_id,
                        "sealed_case": s_id,
                        "same_template": same_template,
                        "cosine_sim": round(sim, 6),
                        "relative_l2": round(l2, 6),
                    }
                )
    return flagged


def find_cross_template_evidence_duplicates(
    cases_dir: Path,
    snaps_dir: Path,
    *,
    sim_threshold: float = 0.9995,
    l2_threshold: float = 0.02,
) -> list[dict[str, Any]]:
    """Finds pairs of cases in the same split with DIFFERENT templates that produce near-identical evidence."""
    cases = {c.case_id: c for c in load_cases_dir(cases_dir)} if cases_dir.is_dir() else {}
    vecs = {
        cid: extract_evidence_vector(snaps_dir / cid)
        for cid in sorted(cases)
        if (snaps_dir / cid).is_dir()
    }
    ids = sorted(vecs.keys())
    flagged: list[dict[str, Any]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            a_id, b_id = ids[i], ids[j]
            if cases[a_id].template_id == cases[b_id].template_id:
                continue
            sim = cosine_similarity(vecs[a_id], vecs[b_id])
            l2 = relative_l2_distance(vecs[a_id], vecs[b_id])
            if sim >= sim_threshold and l2 <= l2_threshold:
                flagged.append(
                    {
                        "case_a": a_id,
                        "template_a": cases[a_id].template_id,
                        "case_b": b_id,
                        "template_b": cases[b_id].template_id,
                        "cosine_sim": round(sim, 6),
                        "relative_l2": round(l2, 6),
                    }
                )
    return flagged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check cross-split and cross-template near-duplicate evidence.")
    parser.add_argument("--dev-cases-dir", type=Path, default=DEFAULT_DEV_CASES)
    parser.add_argument("--dev-snaps-dir", type=Path, default=DEFAULT_DEV_SNAPS)
    parser.add_argument("--sealed-cases-dir", type=Path, default=DEFAULT_SEALED_CASES)
    parser.add_argument("--sealed-snaps-dir", type=Path, default=DEFAULT_SEALED_SNAPS)
    args = parser.parse_args(argv)

    cross_template = find_cross_template_evidence_duplicates(args.dev_cases_dir, args.dev_snaps_dir)
    print(f"Cross-template dev near-duplicate evidence pairs found: {len(cross_template)}")
    for item in cross_template:
        print(f"  {item}")

    flagged = find_cross_split_evidence_duplicates(
        args.dev_cases_dir,
        args.dev_snaps_dir,
        args.sealed_cases_dir,
        args.sealed_snaps_dir,
    )
    print(f"Cross-split near-duplicate evidence pairs found: {len(flagged)}")
    for item in flagged:
        print(f"  {item}")
    return 1 if any(f["same_template"] for f in flagged) else 0


if __name__ == "__main__":
    raise SystemExit(main())
