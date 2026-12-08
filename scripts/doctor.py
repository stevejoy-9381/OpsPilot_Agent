"""Environment diagnostic tool (`make doctor`) for OpsPilot.

Checks pinned tool versions (Python, uv, Node, Docker, Compose), free ports,
disk space, system memory, and .env presence, printing actionable errors.
"""

from __future__ import annotations

import ctypes
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_PORTS = [
    (5432, "PostgreSQL"),
    (6379, "Redis"),
    (8000, "FastAPI (apps/api)"),
    (8080, "Lab Gateway"),
    (5173, "Review UI (Vite)"),
]


def _run_ver(cmd: list[str]) -> str | None:
    try:
        out = subprocess.check_output(cmd, stderr=subprocess.STDOUT, text=True, timeout=5)
        return out.strip().splitlines()[0]
    except Exception:
        return None


def _parse_semver(text: str | None) -> tuple[int, int, int] | None:
    if not text:
        return None
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", text)
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def _total_ram_gb() -> float | None:
    if platform.system() == "Windows":
        class _MemStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        stat = _MemStatus()
        stat.dwLength = ctypes.sizeof(_MemStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
            return stat.ullTotalPhys / (1024**3)
        return None
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                kb = int(line.split()[1])
                return kb / (1024**2)
    return None


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    print("=" * 72)
    print("OpsPilot Doctor — Environment & Prerequisite Check")
    print("=" * 72)
    failures = 0
    warnings = 0

    def report(status: str, name: str, detail: str, fix: str = "") -> None:
        nonlocal failures, warnings
        if status == "FAIL":
            failures += 1
        elif status == "WARN":
            warnings += 1
        print(f"[{status:<4}] {name:<22} {detail}")
        if fix:
            print(f"       -> Fix: {fix}")

    # 1. Python >= 3.12
    py_ver = sys.version_info
    if (py_ver.major, py_ver.minor) >= (3, 12):
        report("PASS", "Python", f"{py_ver.major}.{py_ver.minor}.{py_ver.micro} (requires >= 3.12)")
    else:
        report(
            "FAIL",
            "Python",
            f"{py_ver.major}.{py_ver.minor}.{py_ver.micro} (requires >= 3.12)",
            "Install Python 3.12+ (e.g. `uv python install 3.12`).",
        )

    # 2. uv
    uv_bin = shutil.which("uv") or (
        str(Path.home() / ".local" / "bin" / "uv")
        if (Path.home() / ".local" / "bin" / "uv").is_file()
        else None
    )
    uv_ver = _run_ver([uv_bin, "--version"]) if uv_bin else None
    if uv_ver:
        if shutil.which("uv") is None:
            report(
                "WARN",
                "uv",
                f"{uv_ver} (found at {uv_bin}, not on PATH)",
                'Add ~/.local/bin to PATH: `export PATH="$HOME/.local/bin:$PATH"`',
            )
        else:
            report("PASS", "uv", uv_ver)
    else:
        report(
            "FAIL",
            "uv",
            "not found",
            "Install uv: https://docs.astral.sh/uv/getting-started/installation/",
        )

    # 3. Node >= 22 & npm
    node_raw = _run_ver(["node", "--version"])
    node_ver = _parse_semver(node_raw)
    if node_ver and node_ver[0] >= 22:
        npm_bin = shutil.which("npm") or "npm"
        npm_raw = _run_ver([npm_bin, "--version"]) or "unknown"
        report("PASS", "Node.js / npm", f"{node_raw} / npm {npm_raw} (requires Node >= 22)")
    else:
        report(
            "FAIL",
            "Node.js",
            f"{node_raw or 'not found'} (requires >= 22)",
            "Install Node.js 22+ LTS (https://nodejs.org/).",
        )

    # 4. Docker & Compose
    docker_raw = _run_ver(["docker", "--version"])
    compose_raw = _run_ver(["docker", "compose", "version"])
    compose_ver = _parse_semver(compose_raw)
    if docker_raw and compose_ver and compose_ver >= (2, 20, 0):
        daemon_ok = _run_ver(["docker", "info", "--format", "{{.ServerVersion}}"])
        if daemon_ok:
            report("PASS", "Docker / Compose", f"{docker_raw}; {compose_raw}")
        else:
            report(
                "WARN",
                "Docker Daemon",
                f"{docker_raw} installed, daemon not reachable (ok for demo-offline)",
                "Start Docker Desktop / dockerd before running `make demo-lab`.",
            )
    else:
        report(
            "WARN",
            "Docker / Compose",
            f"{docker_raw or 'missing'} / {compose_raw or 'missing'} (optional for demo-offline; required for demo-lab)",
            "Install Docker Engine + Compose v2.20+ before running `make demo-lab`.",
        )

    # 5. Disk space
    usage = shutil.disk_usage(REPO_ROOT)
    free_gb = usage.free / (1024**3)
    if free_gb >= 15.0:
        report("PASS", "Free Disk", f"{free_gb:.1f} GB free (>= 15 GB recommended for lab)")
    elif free_gb >= 5.0:
        report(
            "WARN",
            "Free Disk",
            f"{free_gb:.1f} GB free (ok for offline; >= 15 GB recommended for Docker lab)",
            "Free at least 15 GB before building all lab Docker images.",
        )
    else:
        report(
            "FAIL",
            "Free Disk",
            f"{free_gb:.1f} GB free (< 5 GB minimum)",
            "Free disk space (`docker system prune`) before continuing.",
        )

    # 6. RAM
    ram_gb = _total_ram_gb()
    if ram_gb is not None:
        if ram_gb >= 7.5:
            report("PASS", "System RAM", f"{ram_gb:.1f} GB total (>= 8 GB recommended for lab)")
        elif ram_gb >= 3.8:
            report(
                "WARN",
                "System RAM",
                f"{ram_gb:.1f} GB total (ok for offline; 8 GB recommended for full lab)",
                "Full Compose lab mem_limit sum is ~4.6 GiB; close heavy apps before `make demo-lab`.",
            )
        else:
            report(
                "FAIL",
                "System RAM",
                f"{ram_gb:.1f} GB total (< 4 GB minimum)",
                "Provision at least 4 GB RAM (8 GB for full Docker lab).",
            )
    else:
        report("WARN", "System RAM", "could not detect total RAM")

    # 7. Ports
    busy = [f"{p} ({label})" for p, label in REQUIRED_PORTS if _port_in_use(p)]
    if busy:
        report(
            "WARN",
            "Ports",
            f"in use: {', '.join(busy)}",
            "Stop conflicting local services or run `make down && make lab-down`.",
        )
    else:
        report("PASS", "Ports", "5432, 6379, 8000, 8080, 5173 are free")

    # 8. .env file
    env_path = REPO_ROOT / ".env"
    if env_path.is_file():
        report("PASS", ".env", "present")
    else:
        report(
            "WARN",
            ".env",
            "missing (will use defaults or fail compose --env-file .env)",
            "Run `cp .env.example .env`.",
        )

    print("-" * 72)
    print(f"Summary: {failures} failure(s), {warnings} warning(s)")
    if os.environ.get("CI") == "true" and failures == 0:
        return 0
    return 1 if failures > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
