"""Container and Docker Compose security hygiene checker (no external scanner)."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]

REPO_ROOT = Path(__file__).resolve().parent.parent

_SECRET_ENV_PAT = re.compile(
    r"(PASSWORD|TOKEN|SECRET|API_KEY)\s*[:=]\s*([^\$\s\"']+)",
    re.IGNORECASE,
)


def audit_compose_files() -> dict[str, Any]:
    """Audit every service across infra/docker-compose*.yml and return structured results."""
    compose_files = sorted((REPO_ROOT / "infra").glob("docker-compose*.yml"))
    rows: list[dict[str, Any]] = []
    total_violations = 0

    for cf in compose_files:
        data = yaml.safe_load(cf.read_text(encoding="utf-8")) or {}
        services = data.get("services") or {}
        for svc_name, svc in sorted(services.items()):
            if not isinstance(svc, dict):
                continue
            vols = [str(v) for v in (svc.get("volumes") or [])]
            has_docker_sock = any("/var/run/docker.sock" in v for v in vols)
            is_privileged = bool(svc.get("privileged", False))
            is_host_net = svc.get("network_mode") == "host"
            user_val = svc.get("user")
            non_root = bool(user_val) and str(user_val) not in ("0", "0:0", "root")
            read_only = bool(svc.get("read_only", False))
            cap_drop = [str(c).upper() for c in (svc.get("cap_drop") or [])]
            has_cap_drop_all = "ALL" in cap_drop
            sec_opt = [str(s) for s in (svc.get("security_opt") or [])]
            has_no_new_priv = any("no-new-privileges:true" in s for s in sec_opt)
            deploy_mem = (
                ((svc.get("deploy") or {}).get("resources") or {})
                .get("limits", {})
                .get("memory")
            )
            has_mem_limit = bool(svc.get("mem_limit") or deploy_mem)

            env_raw = svc.get("environment") or {}
            env_lines: list[str] = []
            if isinstance(env_raw, dict):
                env_lines = [f"{k}={v}" for k, v in env_raw.items()]
            elif isinstance(env_raw, list):
                env_lines = [str(x) for x in env_raw]
            hardcoded_secrets = [
                line.split("=", 1)[0]
                for line in env_lines
                if _SECRET_ENV_PAT.search(line) and "${" not in line
            ]

            violations: list[str] = []
            if has_docker_sock:
                violations.append("docker_sock_mounted")
            if is_privileged:
                violations.append("privileged_true")
            if is_host_net:
                violations.append("host_network")
            if not non_root:
                violations.append("missing_non_root_user")
            if not read_only:
                violations.append("missing_read_only")
            if not has_cap_drop_all:
                violations.append("missing_cap_drop_all")
            if not has_no_new_priv:
                violations.append("missing_no_new_privileges")
            if not has_mem_limit:
                violations.append("missing_mem_limit")
            if hardcoded_secrets:
                violations.append(f"hardcoded_secret_env:{','.join(hardcoded_secrets)}")

            total_violations += len(violations)
            rows.append(
                {
                    "file": cf.name,
                    "service": svc_name,
                    "non_root": non_root,
                    "read_only": read_only,
                    "cap_drop_all": has_cap_drop_all,
                    "no_new_privileges": has_no_new_priv,
                    "no_docker_sock": not has_docker_sock,
                    "not_privileged": not is_privileged,
                    "no_host_net": not is_host_net,
                    "mem_limit": has_mem_limit,
                    "no_hardcoded_secrets": len(hardcoded_secrets) == 0,
                    "violations": violations,
                }
            )

    return {
        "compose_files_checked": len(compose_files),
        "services_checked": len(rows),
        "total_violations": total_violations,
        "rows": rows,
    }


def main() -> int:
    report = audit_compose_files()
    print(json.dumps(report, indent=2))
    return 1 if report["total_violations"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
