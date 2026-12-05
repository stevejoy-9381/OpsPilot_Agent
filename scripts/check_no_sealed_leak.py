"""CI / grep gate ensuring no sealed case IDs, label preimages, or archives leak into repo."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from evals.manifest import (
    DEFAULT_MANIFEST_PATH,
    REPO_ROOT,
    canonical_json_bytes,
    load_manifest,
    sha256_bytes,
)

SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "node_modules",
    ".pg_test_cluster",
    ".pg_clean_test",
}

FORBIDDEN_PATH_PATTERNS = (
    "evals/cases/sealed",
    ".opspilot-sealed-vault",
    "sealed_bundle",
    "sealed_labels",
)

FORBIDDEN_SUFFIXES = (".gpg", ".age")


def scan_repo_for_sealed_leaks(
    *,
    root: Path = REPO_ROOT,
    manifest_path: Path = DEFAULT_MANIFEST_PATH,
) -> list[str]:
    """Scans root for any leaked sealed case ID, label hash preimage, or sealed archive."""
    violations: list[str] = []
    root_resolved = root.resolve()
    manifest_resolved = manifest_path.resolve()

    sealed_ids: set[str] = set()
    sealed_label_hashes: set[str] = set()
    if manifest_resolved.is_file():
        manifest = load_manifest(manifest_resolved)
        for entry in manifest.get("cases", []):
            if entry.get("split") == "sealed":
                sealed_ids.add(str(entry["case_id"]))
                sealed_label_hashes.add(str(entry["label_sha256"]))

    for path in sorted(root_resolved.rglob("*")):
        rel = path.relative_to(root_resolved)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if path.resolve() == manifest_resolved:
            continue

        rel_posix = rel.as_posix()
        for pat in FORBIDDEN_PATH_PATTERNS:
            if pat in rel_posix:
                # Allow the unit test that explicitly checks refusal of evals/cases/sealed
                if rel_posix != "tests/test_evals_cases.py" and rel_posix != "scripts/check_no_sealed_leak.py" and rel_posix != ".gitignore":
                    violations.append(f"Forbidden sealed path pattern '{pat}' in {rel_posix}")

        if path.is_file() and path.suffix.lower() in FORBIDDEN_SUFFIXES:
            violations.append(f"Forbidden encrypted archive file in repo: {rel_posix}")
            continue

        if not path.is_file():
            continue

        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue

        for cid in sealed_ids:
            if cid in text:
                violations.append(f"Sealed case_id '{cid}' leaked in {rel_posix}")

        if path.suffix.lower() == ".json" and sealed_label_hashes:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                parsed = None
            if isinstance(parsed, dict):
                candidates = [parsed] + [v for v in parsed.values() if isinstance(v, dict)]
                for cand in candidates:
                    if sha256_bytes(canonical_json_bytes(cand)) in sealed_label_hashes:
                        violations.append(
                            f"Sealed label hash preimage leaked in {rel_posix}"
                        )
                        break

    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python scripts/check_no_sealed_leak.py")
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    args = parser.parse_args(argv)

    violations = scan_repo_for_sealed_leaks(root=args.root, manifest_path=args.manifest)
    if violations:
        for v in violations:
            print(f"SEALED LEAK DETECTED: {v}", file=sys.stderr)
        return 1

    print("OK: zero sealed case IDs, label preimages, or sealed archives found in repository.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
