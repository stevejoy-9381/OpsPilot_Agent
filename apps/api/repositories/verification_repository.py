"""Repository for app.verification_results and append-only app.verification_samples.

Enforces:
1. Single-run atomic claim of `verifying` runs via FOR UPDATE SKIP LOCKED.
2. Mandatory lease_token fencing on every write (raises LeaseLostError on mismatch).
3. Idempotent write_sample (UNIQUE(execution_id, seq)) and write_result (UNIQUE(execution_id)).
4. Deterministic run status transitions:
   - verdict == 'recovered' -> status = 'completed', resolution = 'verified_recovery'
   - reason == 'verifier_error' -> status = 'failed', resolution = 'failed'
   - otherwise -> status = 'escalated', resolution = 'escalated'
5. Appends verification_completed audit events to app.run_events.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, load_only

from apps.api.domain.errors import LeaseLostError, NotFoundError
from apps.api.models.enums import VerificationReason, VerificationVerdict
from apps.api.models.tables import (
    ActionExecutionModel,
    ActionPlanModel,
    RunEventModel,
    RunModel,
    VerificationResultModel,
    VerificationSampleModel,
)


class VerificationRepository:
    """Repository handling verifier claims, fenced sample/result writes, and run transitions."""

    def __init__(self, session: Session) -> None:
        self.session = session

    def _assert_run_lease(self, run_id: UUID, lease_token: UUID) -> RunModel:
        """Verifies the caller still holds the active verification lease on app.runs."""
        row = self.session.execute(
            text(
                """
                SELECT id
                FROM app.runs
                WHERE id = :run_id
                  AND status = 'verifying'
                  AND lease_token = :lease_token
                FOR UPDATE
                """
            ),
            {"run_id": run_id, "lease_token": lease_token},
        ).fetchone()
        if row is None:
            exists = self.session.scalar(select(RunModel.id).where(RunModel.id == run_id))
            if exists is None:
                raise NotFoundError(f"Run {run_id} not found")
            raise LeaseLostError(
                f"Verifier lease lost for run {run_id}",
                details={"run_id": str(run_id), "lease_token": str(lease_token)},
            )
        model = self.session.scalar(
            select(RunModel)
            .options(
                load_only(
                    RunModel.id,
                    RunModel.tenant_id,
                    RunModel.status,
                    RunModel.version,
                    RunModel.lease_token,
                )
            )
            .where(RunModel.id == run_id)
        )
        assert model is not None
        return model

    def _append_run_event(
        self,
        run_id: UUID,
        tenant_id: UUID,
        event_type: str,
        payload: dict[str, Any],
    ) -> RunEventModel:
        next_seq = self.session.scalar(
            select(func.coalesce(func.max(RunEventModel.seq), 0) + 1).where(
                RunEventModel.run_id == run_id
            )
        )
        event = RunEventModel(
            run_id=run_id,
            tenant_id=tenant_id,
            seq=int(next_seq or 1),
            type=event_type,
            actor="system",
            payload=payload,
        )
        self.session.add(event)
        self.session.flush()
        return event

    def claim_verifying_run(
        self,
        lease_owner: str,
        lease_seconds: int = 30,
    ) -> tuple[RunModel, ActionExecutionModel, ActionPlanModel] | None:
        """Atomically claims an unleased or lease-expired `verifying` run."""
        row = self.session.execute(
            text(
                """
                SELECT r.id, r.tenant_id
                FROM app.runs r
                WHERE r.status = 'verifying'
                  AND (
                      r.lease_token IS NULL
                      OR r.lease_expires_at < clock_timestamp()
                  )
                ORDER BY r.updated_at ASC, r.id ASC
                LIMIT 1
                FOR UPDATE SKIP LOCKED
                """
            )
        ).fetchone()
        if row is None:
            return None

        run_id: UUID = row[0]
        new_token = uuid4()
        self.session.execute(
            text(
                """
                UPDATE app.runs
                SET lease_owner = :lease_owner,
                    lease_token = :lease_token,
                    lease_expires_at = clock_timestamp() + make_interval(secs => :lease_seconds),
                    heartbeat_at = clock_timestamp()
                WHERE id = :run_id
                """
            ),
            {
                "lease_owner": lease_owner,
                "lease_token": new_token,
                "lease_seconds": lease_seconds,
                "run_id": run_id,
            },
        )

        latest = self.session.execute(
            text(
                """
                SELECT ae.id, ap.id
                FROM app.action_executions ae
                JOIN app.action_plans ap ON ap.id = ae.plan_id
                WHERE ap.run_id = :run_id
                ORDER BY ae.created_at DESC, ae.id DESC
                LIMIT 1
                """
            ),
            {"run_id": run_id},
        ).fetchone()
        if latest is None:
            raise NotFoundError(f"No action_execution found for verifying run {run_id}")

        run_model = self.session.scalar(
            select(RunModel)
            .options(
                load_only(
                    RunModel.id,
                    RunModel.tenant_id,
                    RunModel.status,
                    RunModel.version,
                    RunModel.lease_owner,
                    RunModel.lease_token,
                    RunModel.lease_expires_at,
                    RunModel.heartbeat_at,
                )
            )
            .where(RunModel.id == run_id)
        )
        exec_model = self.session.scalar(
            select(ActionExecutionModel)
            .options(
                load_only(
                    ActionExecutionModel.id,
                    ActionExecutionModel.plan_id,
                    ActionExecutionModel.tenant_id,
                    ActionExecutionModel.action_key,
                    ActionExecutionModel.target_id,
                    ActionExecutionModel.status,
                    ActionExecutionModel.dispatched_at,
                    ActionExecutionModel.completed_at,
                    ActionExecutionModel.created_at,
                )
            )
            .where(ActionExecutionModel.id == latest[0])
        )
        plan_row = (
            self.session.execute(
                select(
                    ActionPlanModel.id,
                    ActionPlanModel.run_id,
                    ActionPlanModel.tenant_id,
                    ActionPlanModel.action,
                    ActionPlanModel.service,
                    ActionPlanModel.target_id,
                    ActionPlanModel.expected_version,
                    ActionPlanModel.rollback_to_version,
                    ActionPlanModel.plan_hash,
                    ActionPlanModel.status,
                ).where(ActionPlanModel.id == latest[1])
            )
            .mappings()
            .one_or_none()
        )
        assert run_model is not None and exec_model is not None and plan_row is not None
        plan_model = ActionPlanModel(**dict(plan_row))
        return run_model, exec_model, plan_model

    def heartbeat(
        self,
        run_id: UUID,
        lease_token: UUID,
        lease_seconds: int = 30,
    ) -> None:
        """Refreshes verification lease heartbeat on app.runs if lease_token matches."""
        row = self.session.execute(
            text(
                """
                UPDATE app.runs
                SET heartbeat_at = clock_timestamp(),
                    lease_expires_at = clock_timestamp() + make_interval(secs => :lease_seconds)
                WHERE id = :run_id
                  AND status = 'verifying'
                  AND lease_token = :lease_token
                RETURNING id
                """
            ),
            {"run_id": run_id, "lease_token": lease_token, "lease_seconds": lease_seconds},
        ).fetchone()
        if row is None:
            raise LeaseLostError(
                f"Verifier lease lost during heartbeat for run {run_id}",
                details={"run_id": str(run_id), "lease_token": str(lease_token)},
            )

    def list_samples(self, execution_id: UUID) -> list[VerificationSampleModel]:
        """Returns all recorded samples for an execution ordered by seq."""
        stmt = (
            select(VerificationSampleModel)
            .where(VerificationSampleModel.execution_id == execution_id)
            .order_by(VerificationSampleModel.seq.asc())
        )
        return list(self.session.scalars(stmt).all())

    def write_sample(
        self,
        *,
        execution_id: UUID,
        run_id: UUID,
        tenant_id: UUID,
        lease_token: UUID,
        seq: int,
        interval_start: datetime,
        interval_end: datetime,
        metrics: dict[str, Any],
        healthy: bool,
        request_count: int,
        probe: dict[str, Any],
    ) -> VerificationSampleModel:
        """Fenced, idempotent insert of one rolling verification interval sample."""
        self._assert_run_lease(run_id, lease_token)

        stmt = (
            pg_insert(VerificationSampleModel)
            .values(
                execution_id=execution_id,
                run_id=run_id,
                tenant_id=tenant_id,
                seq=seq,
                interval_start=interval_start,
                interval_end=interval_end,
                metrics=metrics,
                healthy=healthy,
                request_count=request_count,
                probe=probe,
            )
            .on_conflict_do_nothing(index_elements=["execution_id", "seq"])
            .returning(VerificationSampleModel.id)
        )
        inserted_id = self.session.scalar(stmt)
        if inserted_id is not None:
            model = self.session.get(VerificationSampleModel, inserted_id)
            assert model is not None
            return model

        existing = self.session.scalar(
            select(VerificationSampleModel).where(
                VerificationSampleModel.execution_id == execution_id,
                VerificationSampleModel.seq == seq,
            )
        )
        assert existing is not None
        return existing

    def write_result(
        self,
        *,
        execution_id: UUID,
        run_id: UUID,
        tenant_id: UUID,
        lease_token: UUID,
        verdict: VerificationVerdict | str,
        reason: VerificationReason | str,
        verifier_version: str,
        pre_window_start: datetime,
        pre_window_end: datetime,
        post_window_start: datetime,
        post_window_end: datetime,
        pre_metrics: dict[str, Any],
        post_metrics: dict[str, Any],
        target_state_check: dict[str, Any],
        probe_result: dict[str, Any],
        intervals_healthy: int,
        intervals_required: int,
        load_comparability: dict[str, Any],
        baseline_limits: dict[str, Any] | None = None,
        window_seconds: int = 30,
        last_error: dict[str, Any] | None = None,
        transition_run: bool = True,
    ) -> VerificationResultModel:
        """Fenced, idempotent write of final verification result and run transition."""
        self._assert_run_lease(run_id, lease_token)

        verdict_val = verdict.value if isinstance(verdict, VerificationVerdict) else verdict
        reason_val = reason.value if isinstance(reason, VerificationReason) else reason

        stmt = (
            pg_insert(VerificationResultModel)
            .values(
                run_id=run_id,
                execution_id=execution_id,
                tenant_id=tenant_id,
                verdict=verdict_val,
                reason=reason_val,
                verifier_version=verifier_version,
                pre_window_start=pre_window_start,
                pre_window_end=pre_window_end,
                post_window_start=post_window_start,
                post_window_end=post_window_end,
                pre_metrics=pre_metrics,
                post_metrics=post_metrics,
                target_state_check=target_state_check,
                probe_result=probe_result,
                intervals_healthy=intervals_healthy,
                intervals_required=intervals_required,
                load_comparability=load_comparability,
                baseline_limits=baseline_limits or {},
                window_seconds=window_seconds,
            )
            .on_conflict_do_nothing(index_elements=["execution_id"])
            .returning(VerificationResultModel.id)
        )
        inserted_id = self.session.scalar(stmt)
        if inserted_id is None:
            existing = self.session.scalar(
                select(VerificationResultModel).where(
                    VerificationResultModel.execution_id == execution_id
                )
            )
            assert existing is not None
            return existing

        if not transition_run:
            model = self.session.get(VerificationResultModel, inserted_id)
            assert model is not None
            self.session.refresh(model)
            return model

        if verdict_val == VerificationVerdict.RECOVERED.value:
            next_status = "completed"
            next_resolution = "verified_recovery"
            err_payload = None
        elif reason_val == VerificationReason.VERIFIER_ERROR.value:
            next_status = "failed"
            next_resolution = "failed"
            err_payload = last_error or {"code": reason_val, "verdict": verdict_val}
        else:
            next_status = "escalated"
            next_resolution = "escalated"
            err_payload = last_error or {"code": reason_val, "verdict": verdict_val}

        self.session.execute(
            text(
                """
                UPDATE app.runs
                SET status = :next_status,
                    resolution = :next_resolution,
                    last_error = COALESCE(CAST(:err_json AS jsonb), last_error),
                    lease_owner = NULL,
                    lease_token = NULL,
                    lease_expires_at = NULL
                WHERE id = :run_id
                  AND lease_token = :lease_token
                """
            ),
            {
                "next_status": next_status,
                "next_resolution": next_resolution,
                "err_json": json.dumps(err_payload) if err_payload is not None else None,
                "run_id": run_id,
                "lease_token": lease_token,
            },
        )

        self._append_run_event(
            run_id=run_id,
            tenant_id=tenant_id,
            event_type="verification_completed",
            payload={
                "execution_id": str(execution_id),
                "verdict": verdict_val,
                "reason": reason_val,
                "intervals_healthy": intervals_healthy,
                "intervals_required": intervals_required,
                "run_status": next_status,
                "resolution": next_resolution,
            },
        )

        model = self.session.get(VerificationResultModel, inserted_id)
        assert model is not None
        self.session.refresh(model)
        return model
