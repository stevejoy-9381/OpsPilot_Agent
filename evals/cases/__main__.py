"""CLI for OpsPilot evaluation cases: validate | list | stats | generate."""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

from evals.cases.dedup import check_no_cross_split_duplicates
from evals.cases.generate import DEFAULT_MASTER_SEED, REPO_ROOT, generate_and_write
from evals.cases.schema import Case, load_cases_dir

DEFAULT_DEV_DIR = REPO_ROOT / "evals" / "cases" / "dev"


def _load_configured_cases(dev_dir: Path, sealed_dir: Path | None) -> list[Case]:
    cases: list[Case] = []
    if dev_dir.is_dir():
        cases.extend(load_cases_dir(dev_dir))
    if sealed_dir is not None and sealed_dir.is_dir():
        cases.extend(load_cases_dir(sealed_dir))
    return cases


def _cmd_validate(dev_dir: Path, sealed_dir: Path | None) -> int:
    cases = _load_configured_cases(dev_dir, sealed_dir)
    if not cases:
        print(f"No cases found in {dev_dir}", file=sys.stderr)
        return 1
    dups = check_no_cross_split_duplicates(cases)
    if dups:
        for d in dups:
            print(f"OVERLAP: {d.case_a} ({d.split_a}) vs {d.case_b} ({d.split_b}): {d.reason}", file=sys.stderr)
        return 1
    print(f"OK: validated {len(cases)} case(s) with 0 cross-split template overlaps.")
    return 0


def _cmd_list(dev_dir: Path, sealed_dir: Path | None) -> int:
    cases = _load_configured_cases(dev_dir, sealed_dir)
    for c in cases:
        print(
            f"{c.case_id}\tsplit={c.split}\tclass={c.expected_class}\t"
            f"family={c.family}\ttemplate={c.template_id}"
        )
    return 0


def _cmd_stats(dev_dir: Path, sealed_dir: Path | None) -> int:
    cases = _load_configured_cases(dev_dir, sealed_dir)
    if not cases:
        print("Total cases: 0")
        return 0

    by_split = Counter(c.split for c in cases)
    by_class = Counter(c.expected_class for c in cases)
    by_family = Counter(c.family for c in cases)
    by_template = Counter(c.template_id for c in cases)

    print(f"Total cases: {len(cases)}")
    print("\nBy split:")
    for k, v in sorted(by_split.items()):
        print(f"  {k}: {v}")
    print("\nBy expected_class:")
    for k, v in sorted(by_class.items()):
        print(f"  {k}: {v}")
    print("\nBy family:")
    for k, v in sorted(by_family.items()):
        print(f"  {k}: {v}")
    print(f"\nUnique templates: {len(by_template)}")
    for k, v in sorted(by_template.items()):
        print(f"  {k}: {v}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.cases")
    sub = parser.add_subparsers(dest="command", required=True)

    for name in ("validate", "list", "stats"):
        p = sub.add_parser(name)
        p.add_argument("--dev-dir", type=Path, default=DEFAULT_DEV_DIR)
        p.add_argument("--sealed-dir", type=Path, default=None)

    gen = sub.add_parser("generate")
    gen.add_argument("--seed", type=int, default=DEFAULT_MASTER_SEED)
    gen.add_argument("--dev-dir", type=Path, default=DEFAULT_DEV_DIR)
    gen.add_argument("--sealed-dir", type=Path, default=None)

    args = parser.parse_args(argv)
    if args.command == "generate":
        dev_files, sealed_files, sealed_path = generate_and_write(
            master_seed=args.seed,
            dev_dir=args.dev_dir,
            sealed_dir=args.sealed_dir,
        )
        print(f"Generated {len(dev_files)} dev cases in {args.dev_dir}")
        print(f"Generated {len(sealed_files)} sealed cases outside repo in {sealed_path}")
        return 0

    sealed_dir = args.sealed_dir or (
        Path(os.environ["EVAL_SEALED_DIR"]) if os.environ.get("EVAL_SEALED_DIR") else None
    )
    if args.command == "validate":
        return _cmd_validate(args.dev_dir, sealed_dir)
    if args.command == "list":
        return _cmd_list(args.dev_dir, sealed_dir)
    if args.command == "stats":
        return _cmd_stats(args.dev_dir, sealed_dir)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
