"""Live Docker isolation tests for Execution Broker (Phase 9.7) and Verifier (Phase 10.8).

Marked with @pytest.mark.lab; intended to run in Codespaces / CI with Docker Engine.
Both matrix tests collect ALL probe results first, print the full matrix, and then
report all mismatches together rather than stopping on the first failure.
"""

from __future__ import annotations

import json
import subprocess

import pytest

COMPOSE_CMD = [
    "docker",
    "compose",
    "-f",
    "infra/docker-compose.yml",
    "-f",
    "infra/docker-compose.lab.yml",
    "-f",
    "infra/docker-compose.broker.yml",
]


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, capture_output=True, text=True)


def _require_docker_broker() -> str:
    try:
        ps = _run([*COMPOSE_CMD, "ps", "-q", "broker"])
    except FileNotFoundError:
        pytest.skip("Docker CLI is not available")
    if ps.returncode != 0 or not ps.stdout.strip():
        pytest.skip("Broker container is not running (run 'make broker-up' in Codespaces)")
    return ps.stdout.strip()


def _probe_http_or_socket(container: str, target_url: str) -> str:
    py_cmd = (
        "import urllib.request, urllib.error\n"
        "try:\n"
        f"    r = urllib.request.urlopen('{target_url}', timeout=2)\n"
        "    print(f'OPEN_HTTP_{r.status}')\n"
        "except urllib.error.HTTPError as e:\n"
        "    print(f'HTTP_{e.code}')\n"
        "except Exception as e:\n"
        "    print(f'NET_{type(e).__name__}')\n"
    )
    res = _run([*COMPOSE_CMD, "exec", "-T", container, "python", "-c", py_cmd])
    if res.returncode != 0:
        return f"EXEC_ERR_{res.returncode}"
    return res.stdout.strip()


@pytest.mark.lab
def test_broker_container_security_and_env():
    """Verifies non-root, read-only rootfs, cap_drop ALL, no forbidden secrets or mounts."""
    cid = _require_docker_broker()
    insp = _run(["docker", "inspect", cid])
    assert insp.returncode == 0
    info = json.loads(insp.stdout)[0]

    host_cfg = info["HostConfig"]
    assert host_cfg["ReadonlyRootfs"] is True
    assert "ALL" in (host_cfg.get("CapDrop") or [])
    assert info["Config"]["User"] == "10001:10001"

    nets = set(info["NetworkSettings"]["Networks"].keys())
    assert nets == {"opspilot_broker", "opspilot_lab-admin"}

    mounts = [m["Source"] for m in info.get("Mounts", [])]
    for m in mounts:
        assert "docker.sock" not in m
        assert "vault" not in m
        assert "telemetry" not in m

    env_res = _run([*COMPOSE_CMD, "exec", "-T", "broker", "env"])
    assert env_res.returncode == 0
    env_text = env_res.stdout
    for forbidden in (
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "HARNESS_TOKEN",
        "CONTROLLER_TOKEN",
    ):
        assert forbidden not in env_text, f"Forbidden secret {forbidden} found in broker env"


@pytest.mark.lab
def test_broker_isolation_and_reachability_matrix():
    """Collects ALL reachability results for core/broker, prints full matrix, then checks."""
    _require_docker_broker()
    rows: list[tuple[str, str, str, str, str]] = []
    mismatches: list[str] = []

    # 1. From core network: cannot reach broker, lab admin routes, or controller
    for label, url in [
        ("broker:8090/healthz", "http://broker:8090/healthz"),
        ("gateway/admin/state", "http://gateway:8000/admin/state"),
        ("orders/admin/state", "http://orders:8000/admin/state"),
        ("inventory/admin/state", "http://inventory:8000/admin/state"),
        ("controller/healthz", "http://controller:8000/healthz"),
    ]:
        res = _run(
            [
                "docker",
                "run",
                "--rm",
                "--network",
                "opspilot_core",
                "curlimages/curl:8.10.1",
                "curl",
                "-sS",
                "-m",
                "2",
                url,
            ]
        )
        expected = "BLOCKED"
        if res.returncode != 0:
            actual = "BLOCKED"
            how = f"curl_rc={res.returncode} (DNS/timeout/refused)"
        else:
            actual = "ALLOWED"
            how = "HTTP 200"
            mismatches.append(f"core -> {label}: expected {expected}, got {actual} ({how})")
        rows.append(("core", label, expected, actual, how))

    # 2. From broker container: allowed on lab-admin, blocked on vault & internet
    for label, url, expected in [
        ("gateway/admin/state", "http://gateway:8000/admin/state", "BLOCKED_AUTH"),
        ("controller/healthz", "http://controller:8000/healthz", "ALLOWED"),
    ]:
        out = _probe_http_or_socket("broker", url)
        if out.startswith("OPEN_HTTP_"):
            actual, how = "ALLOWED", out
        elif out.startswith("HTTP_"):
            actual, how = "BLOCKED_AUTH", f"{out} (auth-blocked)"
        else:
            actual, how = "BLOCKED_NET", f"{out} (network unreachable)"
        if actual != expected:
            mismatches.append(f"broker -> {label}: expected {expected}, got {actual} ({how})")
        rows.append(("broker", label, expected, actual, how))

    inet_res = _run(
        [
            *COMPOSE_CMD,
            "exec",
            "-T",
            "broker",
            "python",
            "-c",
            "import socket\ntry:\n    s=socket.create_connection(('1.1.1.1', 80), 2); s.close(); print('OPEN')\nexcept Exception as e:\n    print(f'NET_{type(e).__name__}')",
        ]
    )
    inet_out = inet_res.stdout.strip()
    if inet_out == "OPEN":
        rows.append(("broker", "internet(1.1.1.1:80)", "BLOCKED_NET", "ALLOWED", "TCP open"))
        mismatches.append("broker -> internet(1.1.1.1:80): expected BLOCKED_NET, got ALLOWED")
    else:
        rows.append(("broker", "internet(1.1.1.1:80)", "BLOCKED_NET", "BLOCKED_NET", inet_out))

    print("\n### Broker Reachability Matrix")
    print("| Source | Target | Expected | Actual | How |")
    print("| :--- | :--- | :--- | :--- | :--- |")
    for src, tgt, exp, act, how in rows:
        print(f"| {src} | {tgt} | {exp} | {act} | {how} |")

    assert not mismatches, "Broker isolation mismatches:\n" + "\n".join(mismatches)


@pytest.mark.lab
def test_verifier_isolation_and_reachability_matrix():
    """Collects ALL reachability results for verifier, prints full matrix & networks, then checks."""
    ps = _run([*COMPOSE_CMD, "ps", "-q", "verifier"])
    if ps.returncode != 0 or not ps.stdout.strip():
        pytest.skip("Verifier container is not running")
    cid = ps.stdout.strip()
    insp = _run(["docker", "inspect", cid])
    assert insp.returncode == 0
    info = json.loads(insp.stdout)[0]
    assert info["HostConfig"]["ReadonlyRootfs"] is True
    assert "ALL" in (info["HostConfig"].get("CapDrop") or [])
    assert info["Config"]["User"] == "10001:10001"
    nets = set(info["NetworkSettings"]["Networks"].keys())
    assert nets == {"opspilot_db", "opspilot_evidence", "opspilot_lab"}

    env_res = _run([*COMPOSE_CMD, "exec", "-T", "verifier", "env"])
    assert env_res.returncode == 0
    for forbidden in (
        "LAB_ADMIN_TOKEN",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "HARNESS_TOKEN",
        "CONTROLLER_TOKEN",
    ):
        assert forbidden not in env_res.stdout

    rows: list[tuple[str, str, str, str, str]] = []
    mismatches: list[str] = []

    # Allowed targets
    for label, py_cmd in [
        (
            "prometheus:9090/-/ready",
            "import urllib.request; r = urllib.request.urlopen('http://prometheus:9090/-/ready', timeout=2); print(f'OPEN_HTTP_{r.status}')",
        ),
        (
            "gateway:8000/healthz",
            "import urllib.request; r = urllib.request.urlopen('http://gateway:8000/healthz', timeout=2); print(f'OPEN_HTTP_{r.status}')",
        ),
        (
            "lab-postgres:5432(lab.deploys)",
            "import socket; s=socket.create_connection(('lab-postgres', 5432), 2); s.close(); print('OPEN_TCP')",
        ),
    ]:
        res = _run([*COMPOSE_CMD, "exec", "-T", "verifier", "python", "-c", py_cmd])
        expected = "ALLOWED"
        if res.returncode == 0 and res.stdout.strip().startswith("OPEN_"):
            actual, how = "ALLOWED", res.stdout.strip()
        else:
            actual, how = "BLOCKED", f"rc={res.returncode} {res.stderr.strip()}"
            mismatches.append(f"verifier -> {label}: expected {expected}, got {actual} ({how})")
        rows.append(("verifier", label, expected, actual, how))

    # Blocked targets: admin routes are auth-blocked (HTTP 401), others are network-unreachable
    for label, target, expected in [
        ("gateway/admin/state", "http://gateway:8000/admin/state", "BLOCKED_AUTH"),
        ("orders/admin/state", "http://orders:8000/admin/state", "BLOCKED_AUTH"),
        ("inventory/admin/state", "http://inventory:8000/admin/state", "BLOCKED_AUTH"),
        ("broker:8090/healthz", "http://broker:8090/healthz", "BLOCKED_NET"),
        ("controller:8000/healthz", "http://controller:8000/healthz", "BLOCKED_NET"),
    ]:
        out = _probe_http_or_socket("verifier", target)
        if out.startswith("OPEN_HTTP_"):
            actual, how = "ALLOWED", out
        elif out.startswith("HTTP_"):
            actual, how = "BLOCKED_AUTH", f"{out} (auth-blocked, not network-unreachable)"
        else:
            actual, how = "BLOCKED_NET", f"{out} (network unreachable)"
        if actual != expected:
            mismatches.append(f"verifier -> {label}: expected {expected}, got {actual} ({how})")
        rows.append(("verifier", label, expected, actual, how))

    # Vault mount
    v_res = _run(
        [
            *COMPOSE_CMD,
            "exec",
            "-T",
            "verifier",
            "python",
            "-c",
            "import os; print('ABSENT' if not os.path.exists('/vault') else 'OPEN')",
        ]
    )
    v_out = v_res.stdout.strip()
    if v_out == "ABSENT":
        rows.append(("verifier", "/vault", "BLOCKED_MOUNT", "BLOCKED_MOUNT", "path absent"))
    else:
        rows.append(("verifier", "/vault", "BLOCKED_MOUNT", "ALLOWED", v_out))
        mismatches.append("verifier -> /vault: expected BLOCKED_MOUNT, got ALLOWED")

    # Internet egress
    i_res = _run(
        [
            *COMPOSE_CMD,
            "exec",
            "-T",
            "verifier",
            "python",
            "-c",
            "import socket\ntry:\n    s=socket.create_connection(('1.1.1.1', 80), 2); s.close(); print('OPEN')\nexcept Exception as e:\n    print(f'NET_{type(e).__name__}')",
        ]
    )
    i_out = i_res.stdout.strip()
    if i_out == "OPEN":
        rows.append(("verifier", "internet(1.1.1.1:80)", "BLOCKED_NET", "ALLOWED", "TCP open"))
        mismatches.append("verifier -> internet(1.1.1.1:80): expected BLOCKED_NET, got ALLOWED")
    else:
        rows.append(
            ("verifier", "internet(1.1.1.1:80)", "BLOCKED_NET", "BLOCKED_NET", f"{i_out} (network unreachable)")
        )

    print("\n### Verifier Reachability Matrix")
    print("| Source | Target | Expected | Actual | How |")
    print("| :--- | :--- | :--- | :--- | :--- |")
    for src, tgt, exp, act, how in rows:
        print(f"| {src} | {tgt} | {exp} | {act} | {how} |")

    assert not mismatches, "Verifier isolation mismatches:\n" + "\n".join(mismatches)
