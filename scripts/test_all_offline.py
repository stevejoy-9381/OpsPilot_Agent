"""Run the complete offline test suite with progress lines and total timing (`make test-all-offline`)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _step(idx: int, total: int, label: str, cmd: list[str], cwd: Path = REPO_ROOT) -> tuple[bool, float]:
    print(f"\n[{idx}/{total}] {label} ...", flush=True)
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd))
    dt = time.perf_counter() - t0
    status = "PASS" if proc.returncode == 0 else f"FAIL (rc={proc.returncode})"
    print(f"[{idx}/{total}] {status} in {dt:.2f}s", flush=True)
    return proc.returncode == 0, dt


def main() -> int:
    uv = shutil.which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    npm = shutil.which("npm") or "npm"
    steps: list[tuple[str, list[str], Path]] = [
        ("Ruff lint", [uv, "run", "ruff", "check", "."], REPO_ROOT),
        ("Sealed-leak gate", [uv, "run", "python", "scripts/check_no_sealed_leak.py"], REPO_ROOT),
        (
            "Mypy typecheck",
            [uv, "run", "mypy", "apps", "agent", "lab", "tools", "baseline", "shared", "evals", "verifier", "tests"],
            REPO_ROOT,
        ),
        (
            "Pytest offline suite",
            [uv, "run", "pytest", "-m", "not lab and not live and not durability", "-q"],
            REPO_ROOT,
        ),
        ("Web lint", [npm, "--prefix", "apps/web", "run", "lint"], REPO_ROOT),
        ("Web typecheck", [npm, "--prefix", "apps/web", "run", "typecheck"], REPO_ROOT),
        ("Web build", [npm, "--prefix", "apps/web", "run", "build"], REPO_ROOT),
        ("Web Vitest unit/security/axe", [npm, "--prefix", "apps/web", "test"], REPO_ROOT),
    ]
    if os.name != "nt":
        steps.insert(2, ("Docker socket guard", ["bash", "scripts/check_no_docker_socket.sh"], REPO_ROOT))

    t_all = time.perf_counter()
    results: list[tuple[str, bool, float]] = []
    for i, (label, cmd, cwd) in enumerate(steps, 1):
        ok, dt = _step(i, len(steps), label, cmd, cwd)
        results.append((label, ok, dt))

    total_dt = time.perf_counter() - t_all
    print("\n" + "=" * 72)
    print("OFFLINE TEST SUITE SUMMARY")
    print("=" * 72)
    for label, ok, dt in results:
        print(f"  [{'PASS' if ok else 'FAIL'}] {label:<32} {dt:>7.2f}s")
    print("-" * 72)
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"Total: {len(results) - failed}/{len(results)} passed in {total_dt:.2f}s")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
