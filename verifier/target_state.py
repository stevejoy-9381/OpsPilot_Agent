"""Independent post-action target state verification (no broker, agent, LLM, or controller).

Reads target state from lab-side read-only tables (lab.deploys, lab.applied_actions) and
optional service /healthz endpoints without using LAB_ADMIN_TOKEN or broker responses.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Protocol, runtime_checkable

import psycopg

from verifier.evaluator import TargetStateCheck


@runtime_checkable
class TargetStateSource(Protocol):
    """Protocol for independent post-action target state verification."""

    async def check_target_state(
        self,
        *,
        service: str,
        action: str,
        expected_version: str | None,
        rollback_to_version: str | None,
        dispatched_at: datetime,
        action_key: str,
    ) -> TargetStateCheck: ...


class ScriptedTargetStateSource:
    """Deterministic in-memory TargetStateSource for offline testing."""

    def __init__(self, responses: dict[str, TargetStateCheck] | None = None) -> None:
        self._responses: dict[str, TargetStateCheck] = responses or {}

    def set_response(self, action_key: str, check: TargetStateCheck) -> None:
        self._responses[action_key] = check

    async def check_target_state(
        self,
        *,
        service: str,
        action: str,
        expected_version: str | None,
        rollback_to_version: str | None,
        dispatched_at: datetime,
        action_key: str,
    ) -> TargetStateCheck:
        if action_key in self._responses:
            return self._responses[action_key]
        return TargetStateCheck(
            ok=False,
            reason="target_state_unexpected",
            details={"service": service, "action_key": action_key, "missing": True},
        )


class LabDbTargetStateSource:
    """Reads lab.deploys and lab.applied_actions (read-only) to verify post-action state."""

    def __init__(self, lab_database_url: str) -> None:
        self.lab_database_url = lab_database_url.replace("postgresql+psycopg://", "postgresql://")

    async def check_target_state(
        self,
        *,
        service: str,
        action: str,
        expected_version: str | None,
        rollback_to_version: str | None,
        dispatched_at: datetime,
        action_key: str,
    ) -> TargetStateCheck:
        dispatched_utc = dispatched_at.astimezone(timezone.utc)
        with psycopg.connect(self.lab_database_url, autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT action_key, service, action, from_version, to_version, applied_at, result
                    FROM lab.applied_actions
                    WHERE action_key = %s
                    """,
                    (action_key,),
                )
                applied_row = cur.fetchone()

                cur.execute(
                    """
                    SELECT old_version, new_version, status, created_at
                    FROM lab.deploys
                    WHERE service = %s
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                    """,
                    (service,),
                )
                deploy_row = cur.fetchone()

        if applied_row is None:
            return TargetStateCheck(
                ok=False,
                reason="target_state_unexpected",
                details={"service": service, "action_key": action_key, "applied_action_found": False},
            )

        applied_service = applied_row[1]
        applied_action = applied_row[2]
        applied_to_version = applied_row[4]
        applied_result: dict[str, Any] = applied_row[6] if isinstance(applied_row[6], dict) else {}

        if applied_service != service or applied_action != action:
            return TargetStateCheck(
                ok=False,
                reason="target_state_unexpected",
                details={
                    "expected_service": service,
                    "actual_service": applied_service,
                    "expected_action": action,
                    "actual_action": applied_action,
                },
            )

        if action == "rollback_service":
            if not rollback_to_version or applied_to_version != rollback_to_version:
                return TargetStateCheck(
                    ok=False,
                    reason="target_state_unexpected",
                    details={
                        "expected_version": rollback_to_version,
                        "applied_to_version": applied_to_version,
                    },
                )
            if deploy_row is None or deploy_row[1] != rollback_to_version or deploy_row[2] != "SUCCESS":
                return TargetStateCheck(
                    ok=False,
                    reason="target_state_unexpected",
                    details={"latest_deploy": deploy_row},
                )
            deploy_ts = deploy_row[3]
            if isinstance(deploy_ts, datetime) and deploy_ts.astimezone(timezone.utc) < dispatched_utc:
                return TargetStateCheck(
                    ok=False,
                    reason="target_state_unexpected",
                    details={"deploy_before_dispatch": True},
                )
            return TargetStateCheck(
                ok=True,
                details={
                    "service": service,
                    "version": rollback_to_version,
                    "action_key": action_key,
                },
            )

        if action == "restart_service":
            restart_count = int(applied_result.get("restart_count", 0))
            if restart_count < 1:
                return TargetStateCheck(
                    ok=False,
                    reason="target_state_unexpected",
                    details={"restart_count": restart_count},
                )
            if deploy_row is not None:
                deploy_ts = deploy_row[3]
                if (
                    isinstance(deploy_ts, datetime)
                    and deploy_ts.astimezone(timezone.utc) >= dispatched_utc
                ):
                    return TargetStateCheck(
                        ok=False,
                        reason="target_state_unexpected",
                        details={"unexpected_deploy_during_restart": deploy_row[1]},
                    )
            return TargetStateCheck(
                ok=True,
                details={
                    "service": service,
                    "version": expected_version,
                    "restart_count": restart_count,
                    "action_key": action_key,
                },
            )

        return TargetStateCheck(
            ok=False,
            reason="target_state_unexpected",
            details={"unsupported_action": action},
        )
