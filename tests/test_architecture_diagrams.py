"""Tests verifying docs/architecture.md stays in sync with Compose files and infra/README.md."""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _extract_compose_services(compose_path: Path) -> set[str]:
    services: set[str] = set()
    in_services = False
    for line in compose_path.read_text(encoding="utf-8").splitlines():
        if re.match(r"^services:\s*$", line):
            in_services = True
            continue
        if in_services and re.match(r"^[a-zA-Z0-9_-]+:\s*$", line):
            in_services = False
            continue
        if in_services:
            m = re.match(r"^  ([a-zA-Z0-9_-]+):\s*$", line)
            if m:
                services.add(m.group(1))
    return services


def _extract_mermaid_sections(arch_text: str) -> list[str]:
    return re.findall(r"```mermaid\n(.*?)```", arch_text, flags=re.DOTALL)


def test_diagram_a_contains_every_compose_service() -> None:
    arch_text = (REPO_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    diagrams = _extract_mermaid_sections(arch_text)
    assert len(diagrams) == 5, f"Expected 5 Mermaid diagrams, found {len(diagrams)}"
    diagram_a = diagrams[0]

    expected_services: set[str] = set()
    for fname in ("docker-compose.yml", "docker-compose.lab.yml", "docker-compose.broker.yml"):
        expected_services |= _extract_compose_services(REPO_ROOT / "infra" / fname)

    missing = sorted(svc for svc in expected_services if svc not in diagram_a)
    assert not missing, f"Diagram (a) is missing compose services: {missing}"


def test_diagram_c_matches_infra_readme_networks_and_boundaries() -> None:
    arch_text = (REPO_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    infra_readme = (REPO_ROOT / "infra" / "README.md").read_text(encoding="utf-8")
    diagrams = _extract_mermaid_sections(arch_text)
    diagram_c = diagrams[2]

    # All 7 networks required by specification and compose files
    for net in ("core", "db", "evidence", "lab", "lab-admin", "broker", "gateway_ingress"):
        assert net in diagram_c, f"Diagram (c) missing network '{net}'"

    # Model has no write path line
    assert "model has no write path" in diagram_c.lower()

    # Key targets from infra/README.md Network Reachability Matrix must appear in Diagram (c)
    assert "Network Reachability Matrix" in infra_readme
    for token in ("postgres", "otel-collector", "prometheus", "controller", "/admin/actions/*"):
        assert token in diagram_c, f"Diagram (c) missing reachability target '{token}'"


def test_each_diagram_has_caption_and_last_verified_commit() -> None:
    arch_text = (REPO_ROOT / "docs" / "architecture.md").read_text(encoding="utf-8")
    captions = re.findall(r"\*\*Caption:\*\*", arch_text)
    verified = re.findall(r"\*\*Last verified against commit:\*\*\s*`[0-9a-f]+`", arch_text)
    assert len(captions) == 5, f"Expected 5 captions, found {len(captions)}"
    assert len(verified) == 5, f"Expected 5 commit verification lines, found {len(verified)}"
