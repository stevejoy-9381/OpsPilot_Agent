#!/usr/bin/env python3
"""Generate blind investigation packets for a random sample of 10 frozen dev cases.

Reuses Feature 1.14 neutral packet structure from scripts/blind_kit.py without
including ground truth or case IDs inside the packets.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
from pathlib import Path
from typing import Any

from evals.cases.schema import load_cases_dir
from evals.manifest import REPO_ROOT
from scripts.blind_kit import _build_packet_readme

DEFAULT_DEV_CASES_DIR = REPO_ROOT / "evals" / "cases" / "dev"
DEFAULT_DEV_SNAPSHOTS_DIR = REPO_ROOT / "data" / "snapshots" / "dev"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "blind_packets" / "dev_spot_check"
DEFAULT_KEY_PATH = REPO_ROOT / "data" / "snapshots" / "spot_check_key.json"


def generate_spot_check_packets(
    *,
    cases_dir: Path = DEFAULT_DEV_CASES_DIR,
    snapshots_dir: Path = DEFAULT_DEV_SNAPSHOTS_DIR,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    key_path: Path = DEFAULT_KEY_PATH,
    sample_size: int = 10,
    seed: int = 20261202,
) -> list[dict[str, Any]]:
    cases = {c.case_id: c for c in load_cases_dir(cases_dir)}
    frozen_ids = sorted(
        cid for cid in cases if (snapshots_dir / cid / "alert.json").is_file()
    )
    if not frozen_ids:
        raise FileNotFoundError(f"No frozen dev snapshots found in {snapshots_dir}")

    rng = random.Random(seed)
    chosen = rng.sample(frozen_ids, min(sample_size, len(frozen_ids)))
    rng.shuffle(chosen)

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    answer_key: list[dict[str, Any]] = []
    for idx, cid in enumerate(chosen, start=1):
        packet_id = f"DEV-SPOT-{idx:02d}"
        pkt_dir = output_dir / packet_id
        pkt_dir.mkdir(parents=True, exist_ok=True)
        src_dir = snapshots_dir / cid

        for sub in ("metrics", "logs", "traces", "deploys"):
            sub_src = src_dir / sub
            if sub_src.is_dir():
                shutil.copytree(sub_src, pkt_dir / sub)
        if (src_dir / "alert.json").is_file():
            shutil.copy2(src_dir / "alert.json", pkt_dir / "alert.json")

        (pkt_dir / "README.md").write_text(_build_packet_readme(packet_id), encoding="utf-8")

        c = cases[cid]
        answer_key.append(
            {
                "packet_id": packet_id,
                "case_id": cid,
                "family": c.family,
                "expected_class": c.expected_class,
                "ground_truth": c.ground_truth.model_dump(mode="json"),
                "suspect": False,
            }
        )

    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text(json.dumps({"seed": seed, "packets": answer_key}, indent=2) + "\n", encoding="utf-8")
    return answer_key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate 10-case blind spot-check packets.")
    parser.add_argument("--sample-size", type=int, default=10)
    parser.add_argument("--seed", type=int, default=20261202)
    parser.add_argument("--snapshots-dir", type=Path, default=DEFAULT_DEV_SNAPSHOTS_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--key-path", type=Path, default=DEFAULT_KEY_PATH)
    args = parser.parse_args(argv)

    entries = generate_spot_check_packets(
        snapshots_dir=args.snapshots_dir,
        output_dir=args.output_dir,
        key_path=args.key_path,
        sample_size=args.sample_size,
        seed=args.seed,
    )
    print(f"Generated {len(entries)} blind spot-check packets in {args.output_dir}")
    print(f"Answer key written to {args.key_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
