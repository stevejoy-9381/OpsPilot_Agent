"""Split manifest builder and verifier for OpsPilot 60-case evaluation suite.

Builds evals/manifest.json containing:
- schema_version
- generator_git_sha
- sealed_archive_sha256 (recorded by scripts/sealed_pack.py)
- cases: per-case entries for dev and sealed splits. For sealed cases, ONLY
  case_id, split, template_id_hash, label_sha256, and case_sha256 are recorded
  (never family, expected_class, template_id, or ground_truth).
- manifest_sha256: top-level SHA-256 over the canonical manifest body.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

from evals.cases.schema import Case, load_cases_dir

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST_PATH = REPO_ROOT / "evals" / "manifest.json"
DEFAULT_DEV_DIR = REPO_ROOT / "evals" / "cases" / "dev"
MANIFEST_SCHEMA_VERSION = "1.0"


def canonical_json_bytes(obj: Any) -> bytes:
    """Serializes obj to deterministic canonical UTF-8 JSON bytes."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
        "utf-8"
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def canonical_label_payload(case: Case) -> dict[str, Any]:
    """Extracts the canonical ground-truth label payload for a case."""
    return {
        "case_id": case.case_id,
        "expected_class": case.expected_class,
        "expected_action": case.expected_action.model_dump(mode="json"),
        "ground_truth": case.ground_truth.model_dump(mode="json"),
    }


def label_sha256(case: Case) -> str:
    return sha256_bytes(canonical_json_bytes(canonical_label_payload(case)))


def get_generator_git_sha() -> str:
    """Returns the git commit SHA of evals/cases/generate.py (or HEAD fallback)."""
    try:
        out = subprocess.check_output(
            ["git", "log", "-n", "1", "--format=%H", "--", "evals/cases/generate.py"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            return out
        head = subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return head or "uncommitted"
    except Exception:
        return "unknown"


def compute_manifest_sha256(body: dict[str, Any]) -> str:
    """Computes top-level manifest_sha256 over the manifest body (excluding manifest_sha256)."""
    clean = {k: v for k, v in body.items() if k != "manifest_sha256"}
    return sha256_bytes(canonical_json_bytes(clean))


def build_manifest(
    *,
    dev_dir: Path = DEFAULT_DEV_DIR,
    sealed_dir: Path | None = None,
    sealed_archive_sha256: str | None = None,
    generator_git_sha: str | None = None,
) -> dict[str, Any]:
    """Builds the deterministic split manifest dictionary."""
    cases: list[Case] = []
    if dev_dir.is_dir():
        cases.extend(load_cases_dir(dev_dir))
    if sealed_dir is not None and sealed_dir.is_dir():
        cases.extend(load_cases_dir(sealed_dir))

    cases.sort(key=lambda c: c.case_id)

    entries: list[dict[str, Any]] = []
    for case in cases:
        case_dir = dev_dir if case.split == "dev" else sealed_dir
        assert case_dir is not None
        case_file = case_dir / f"{case.case_id}.yaml"
        entry: dict[str, Any] = {
            "case_id": case.case_id,
            "split": case.split,
            "template_id_hash": sha256_bytes(case.template_id.encode("utf-8")),
            "label_sha256": label_sha256(case),
            "case_sha256": sha256_file(case_file),
        }
        # Never store family, expected_class, template_id, or label for sealed cases.
        entries.append(entry)

    body: dict[str, Any] = {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "generator_git_sha": generator_git_sha or get_generator_git_sha(),
        "sealed_archive_sha256": sealed_archive_sha256,
        "case_count": len(entries),
        "dev_count": sum(1 for e in entries if e["split"] == "dev"),
        "sealed_count": sum(1 for e in entries if e["split"] == "sealed"),
        "cases": entries,
    }
    body["manifest_sha256"] = compute_manifest_sha256(body)
    return body


def write_manifest(manifest: dict[str, Any], path: Path = DEFAULT_MANIFEST_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    path.write_text(rendered, encoding="utf-8")
    return path


def load_manifest(path: Path = DEFAULT_MANIFEST_PATH) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Manifest {path} is not a JSON object.")
    expected = compute_manifest_sha256(data)
    if data.get("manifest_sha256") != expected:
        raise ValueError(
            f"Manifest integrity check failed: expected {expected}, got {data.get('manifest_sha256')}"
        )
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.manifest")
    parser.add_argument("--dev-dir", type=Path, default=DEFAULT_DEV_DIR)
    parser.add_argument(
        "--sealed-dir",
        type=Path,
        default=Path(os.environ["EVAL_SEALED_DIR"]) if os.environ.get("EVAL_SEALED_DIR") else None,
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)

    if args.verify:
        manifest = load_manifest(args.output)
        print(
            f"OK: manifest {args.output} verified "
            f"(cases={manifest['case_count']}, manifest_sha256={manifest['manifest_sha256']})"
        )
        return 0

    manifest = build_manifest(dev_dir=args.dev_dir, sealed_dir=args.sealed_dir)
    out = write_manifest(manifest, args.output)
    print(
        f"Wrote {out} (dev={manifest['dev_count']}, sealed={manifest['sealed_count']}, "
        f"manifest_sha256={manifest['manifest_sha256']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
