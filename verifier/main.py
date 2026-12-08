"""Independent Recovery Verifier worker loop (Feature 10).

Reuses Feature 8/9 patterns:
- Lease & fencing via VerificationRepository (FOR UPDATE SKIP LOCKED + lease_token fencing)
- Guarded run transitions via RunService.transition (apps/api/services/run_service.py)
- Structured logging via apps.api.logging

Never imports agent/, broker/, LLM adapters, or lab.controller.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, load_only, sessionmaker

from apps.api.domain.context import TenantContext
from apps.api.domain.errors import LeaseLostError
from apps.api.logging import get_logger
from apps.api.models.tables import RunEventModel, RunModel
from apps.api.repositories.verification_repository import VerificationRepository
from apps.api.services.run_service import RunService
from observability.tracer import derive_trace_id, format_trace_id, get_tracer
from verifier.criteria import HealthLimits
from verifier.evaluator import (
    IntervalAssessment,
    TargetStateCheck,
    VerificationVerdictResult,
    WindowMetrics,
    evaluate_interval,
    evaluate_window,
)
from verifier.metrics import (
    MetricsSource,
    PrometheusMetricsSource,
    compute_clock_skew_seconds,
    compute_post_interval,
    compute_pre_window,
)
from verifier.probe import HttpGatewayProbe, ProbeRunner
from verifier.settings import VerifierSettings
from verifier.target_state import LabDbTargetStateSource, TargetStateSource

logger = get_logger("opspilot.verifier")


class VerifierService:
    """Claims `verifying` runs, evaluates pre/post windows, and transitions runs deterministically."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        *,
        settings: VerifierSettings | None = None,
        metrics_source: MetricsSource | None = None,
        target_state_source: TargetStateSource | None = None,
        probe_runner: ProbeRunner | None = None,
        lease_owner: str = "verifier-1",
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings or VerifierSettings()
        self.limits: HealthLimits = self.settings.to_health_limits()
        self.metrics_source: MetricsSource = metrics_source or PrometheusMetricsSource(
            self.settings.prometheus_url
        )
        self.target_state_source: TargetStateSource | None = target_state_source or (
            LabDbTargetStateSource(self.settings.lab_database_url.get_secret_value())
            if self.settings.lab_database_url is not None
            else None
        )
        self.probe_runner: ProbeRunner = probe_runner or HttpGatewayProbe(
            gateway_base_url=self.settings.gateway_base_url,
            count=self.settings.probe_requests_per_interval,
            interval_seconds=0.0,
            product_id=self.settings.probe_product_id,
            qty=self.settings.probe_qty,
        )
        self.lease_owner = lease_owner

    def _append_run_event(
        self,
        session: Session,
        *,
        run_id: UUID,
        tenant_id: UUID,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        next_seq = session.scalar(
            select(func.coalesce(func.max(RunEventModel.seq), 0) + 1).where(
                RunEventModel.run_id == run_id
            )
        )
        session.add(
            RunEventModel(
                run_id=run_id,
                tenant_id=tenant_id,
                seq=int(next_seq or 1),
                type=event_type,
                actor="system",
                payload=payload,
            )
        )
        session.flush()

    def _db_now(self, session: Session) -> datetime:
        val = session.execute(text("SELECT clock_timestamp()")).scalar_one()
        assert isinstance(val, datetime)
        return val.astimezone(timezone.utc)

    async def verify_once(self, *, sleep_between_intervals: bool = True) -> bool:
        """Claims and verifies one `verifying` run. Returns True if work was claimed."""
        with self.session_factory() as session:
            repo = VerificationRepository(session)
            claimed = repo.claim_verifying_run(
                lease_owner=self.lease_owner,
                lease_seconds=self.settings.lease_seconds,
            )
            if claimed is None:
                return False

            run_m, exec_m, plan_m = claimed
            assert run_m.lease_token is not None
            run_id = run_m.id
            tenant_id = run_m.tenant_id
            exec_id = exec_m.id
            lease_token = run_m.lease_token
            target_service = plan_m.service or "gateway"
            dispatched_at = exec_m.dispatched_at or exec_m.created_at
            completed_at = exec_m.completed_at or dispatched_at
            action = plan_m.action
            expected_version = plan_m.expected_version
            rollback_to_version = plan_m.rollback_to_version
            action_key = exec_m.action_key

            existing_samples = repo.list_samples(exec_id)
            self._append_run_event(
                session,
                run_id=run_id,
                tenant_id=tenant_id,
                event_type="verification_started",
                payload={
                    "execution_id": str(exec_id),
                    "resumed_samples": len(existing_samples),
                    "verifier_version": self.limits.verifier_version,
                },
            )
            session.commit()

        with get_tracer().start_span(
            "verifier.verify",
            kind="verifier",
            run_id=run_id,
            tenant_id=tenant_id,
            execution_id=exec_id,
            linked_trace_id=format_trace_id(derive_trace_id(run_id)),
            attributes={"run_id": str(run_id), "execution_id": str(exec_id)},
        ):
            return await self._verify_claimed_run(
                run_id=run_id,
                tenant_id=tenant_id,
                exec_id=exec_id,
                lease_token=lease_token,
                target_service=target_service,
                dispatched_at=dispatched_at,
                completed_at=completed_at,
                action=action,
                expected_version=expected_version,
                rollback_to_version=rollback_to_version,
                action_key=action_key,
                existing_samples=existing_samples,
                sleep_between_intervals=sleep_between_intervals,
            )

    async def _verify_claimed_run(
        self,
        *,
        run_id: UUID,
        tenant_id: UUID,
        exec_id: UUID,
        lease_token: UUID,
        target_service: str,
        dispatched_at: datetime,
        completed_at: datetime,
        action: str,
        expected_version: str | None,
        rollback_to_version: str | None,
        action_key: str,
        existing_samples: list[Any],
        sleep_between_intervals: bool = True,
    ) -> bool:
        pre_start, pre_end = compute_pre_window(dispatched_at, self.settings.pre_window_seconds)
        pre_gw = await self.metrics_source.fetch_service_interval(
            "gateway",
            pre_start,
            pre_end,
            step_seconds=self.settings.interval_seconds,
            lag_allowance_seconds=self.settings.max_prometheus_lag_seconds,
        )
        pre_tgt = await self.metrics_source.fetch_service_interval(
            target_service,
            pre_start,
            pre_end,
            step_seconds=self.settings.interval_seconds,
            lag_allowance_seconds=self.settings.max_prometheus_lag_seconds,
        )
        pre_win = WindowMetrics(gateway=pre_gw.to_snapshot(), target=pre_tgt.to_snapshot())

        # Wait settle period only on fresh start (no existing samples)
        if not existing_samples and sleep_between_intervals and self.settings.settle_seconds > 0:
            await asyncio.sleep(self.settings.settle_seconds)

        # Reconstruct assessments from persisted samples (crash-resume safe)
        assessments: list[IntervalAssessment] = []
        for s in existing_samples:
            m = s.metrics
            assessments.append(
                IntervalAssessment(
                    healthy=s.healthy,
                    reasons=list(m.get("reasons", [])),
                    request_count=s.request_count,
                    comparable_load=bool(m.get("comparable_load", False)),
                    improved=bool(m.get("improved", False)),
                    metrics_healthy=bool(m.get("metrics_healthy", s.healthy)),
                    gateway_error_rate=m.get("gateway_error_rate"),
                )
            )

        max_intervals = max(
            self.settings.required_consecutive,
            self.settings.deadline_seconds // max(1, self.settings.interval_seconds),
        )
        start_wall = time.monotonic()
        seq = len(existing_samples) + 1
        final_verdict: VerificationVerdictResult | None = None
        last_state_check = TargetStateCheck(ok=False, reason="target_state_unexpected")
        last_probe_dict: dict[str, Any] = {}
        last_post_metrics: dict[str, Any] = {}
        last_post_end = completed_at + timedelta(seconds=self.settings.settle_seconds)

        try:
            while seq <= max_intervals:
                elapsed = time.monotonic() - start_wall
                if sleep_between_intervals and elapsed >= self.settings.deadline_seconds:
                    break

                w_start, w_end = compute_post_interval(
                    completed_at,
                    seq,
                    settle_seconds=self.settings.settle_seconds,
                    interval_seconds=self.settings.interval_seconds,
                )
                last_post_end = w_end

                with self.session_factory() as session:
                    repo = VerificationRepository(session)
                    repo.heartbeat(run_id, lease_token, self.settings.lease_seconds)
                    db_now = self._db_now(session)
                    session.commit()

                skew = compute_clock_skew_seconds(db_now, datetime.now(timezone.utc))
                gw_m = await self.metrics_source.fetch_service_interval(
                    "gateway",
                    w_start,
                    w_end,
                    step_seconds=self.settings.interval_seconds,
                    lag_allowance_seconds=self.settings.max_prometheus_lag_seconds,
                )
                tgt_m = await self.metrics_source.fetch_service_interval(
                    target_service,
                    w_start,
                    w_end,
                    step_seconds=self.settings.interval_seconds,
                    lag_allowance_seconds=self.settings.max_prometheus_lag_seconds,
                )
                post_win = WindowMetrics(
                    gateway=gw_m.to_snapshot(),
                    target=tgt_m.to_snapshot(),
                    prometheus_lag_seconds=max(
                        gw_m.freshness_lag_seconds or 0.0,
                        tgt_m.freshness_lag_seconds or 0.0,
                    ),
                    clock_skew_seconds=skew,
                )

                if self.target_state_source is not None:
                    last_state_check = await self.target_state_source.check_target_state(
                        service=target_service,
                        action=action,
                        expected_version=expected_version,
                        rollback_to_version=rollback_to_version,
                        dispatched_at=dispatched_at,
                        action_key=action_key,
                    )
                else:
                    last_state_check = TargetStateCheck(ok=False, reason="target_state_unavailable")

                probe_res = await self.probe_runner.run_probe()
                gw_p95_limit = self.limits.services["gateway"].p95_latency_ms_max
                probe_check = probe_res.to_probe_check(max_p95_ms=gw_p95_limit)
                last_probe_dict = probe_res.model_dump(mode="json")

                assessment = evaluate_interval(
                    pre_win, post_win, self.limits, target_service=target_service
                )
                assessments.append(assessment)

                sample_metrics_payload: dict[str, Any] = {
                    "gateway": gw_m.model_dump(mode="json"),
                    "target": tgt_m.model_dump(mode="json"),
                    "reasons": assessment.reasons,
                    "comparable_load": assessment.comparable_load,
                    "improved": assessment.improved,
                    "metrics_healthy": assessment.metrics_healthy,
                    "gateway_error_rate": assessment.gateway_error_rate,
                    "clock_skew_seconds": skew,
                }
                last_post_metrics = sample_metrics_payload

                with self.session_factory() as session:
                    repo = VerificationRepository(session)
                    repo.write_sample(
                        execution_id=exec_id,
                        run_id=run_id,
                        tenant_id=tenant_id,
                        lease_token=lease_token,
                        seq=seq,
                        interval_start=w_start,
                        interval_end=w_end,
                        metrics=sample_metrics_payload,
                        healthy=assessment.healthy,
                        request_count=assessment.request_count,
                        probe=last_probe_dict,
                    )
                    self._append_run_event(
                        session,
                        run_id=run_id,
                        tenant_id=tenant_id,
                        event_type="sample_recorded",
                        payload={
                            "execution_id": str(exec_id),
                            "seq": seq,
                            "healthy": assessment.healthy,
                            "reasons": assessment.reasons,
                        },
                    )
                    session.commit()

                candidate = evaluate_window(
                    assessments,
                    last_state_check,
                    probe_check,
                    self.limits,
                    deadline_reached=False,
                )
                if candidate.verdict in ("recovered", "not_recovered"):
                    final_verdict = candidate
                    break

                seq += 1
                if sleep_between_intervals and seq <= max_intervals:
                    await asyncio.sleep(self.settings.interval_seconds)

            if final_verdict is None:
                # Deadline reached without recovered / decisive not_recovered
                if self.target_state_source is not None and not assessments:
                    last_state_check = await self.target_state_source.check_target_state(
                        service=target_service,
                        action=action,
                        expected_version=expected_version,
                        rollback_to_version=rollback_to_version,
                        dispatched_at=dispatched_at,
                        action_key=action_key,
                    )
                probe_res = await self.probe_runner.run_probe()
                last_probe_dict = probe_res.model_dump(mode="json")
                probe_check = probe_res.to_probe_check(
                    max_p95_ms=self.limits.services["gateway"].p95_latency_ms_max
                )
                final_verdict = evaluate_window(
                    assessments,
                    last_state_check,
                    probe_check,
                    self.limits,
                    deadline_reached=True,
                )
        except LeaseLostError:
            logger.warning("verifier_lease_lost", run_id=str(run_id))
            return True
        except Exception as exc:
            logger.exception("verifier_internal_error", run_id=str(run_id), error=str(exc))
            final_verdict = VerificationVerdictResult(
                verdict="inconclusive",
                reason="verifier_error",
                details={"exception": type(exc).__name__, "message": str(exc)},
            )

        assert final_verdict is not None
        intervals_healthy = sum(1 for a in assessments if a.healthy)

        try:
            with self.session_factory() as session:
                repo = VerificationRepository(session)
                repo.write_result(
                    execution_id=exec_id,
                    run_id=run_id,
                    tenant_id=tenant_id,
                    lease_token=lease_token,
                    verdict=final_verdict.verdict,
                    reason=final_verdict.reason,
                    verifier_version=self.limits.verifier_version,
                    pre_window_start=pre_start,
                    pre_window_end=pre_end,
                    post_window_start=completed_at + timedelta(seconds=self.settings.settle_seconds),
                    post_window_end=last_post_end,
                    pre_metrics={
                        "gateway": pre_gw.model_dump(mode="json"),
                        "target": pre_tgt.model_dump(mode="json"),
                    },
                    post_metrics=last_post_metrics,
                    target_state_check=last_state_check.model_dump(mode="json"),
                    probe_result=last_probe_dict,
                    intervals_healthy=intervals_healthy,
                    intervals_required=self.settings.required_consecutive,
                    load_comparability={
                        "comparable": all(a.comparable_load for a in assessments) if assessments else False
                    },
                    baseline_limits=self.limits.model_dump(mode="json"),
                    window_seconds=self.settings.interval_seconds * self.settings.required_consecutive,
                    transition_run=False,
                )
                self._append_run_event(
                    session,
                    run_id=run_id,
                    tenant_id=tenant_id,
                    event_type="verification_verdict",
                    payload={
                        "execution_id": str(exec_id),
                        "verdict": final_verdict.verdict,
                        "reason": final_verdict.reason,
                    },
                )

                run_row = session.scalar(
                    select(RunModel)
                    .options(load_only(RunModel.id, RunModel.version, RunModel.status))
                    .where(RunModel.id == run_id)
                )
                assert run_row is not None
                ctx = TenantContext(tenant_id=tenant_id, user_id=None, role="system")
                if final_verdict.verdict == "recovered":
                    next_status = "completed"
                    resolution = "verified_recovery"
                elif final_verdict.reason == "verifier_error":
                    next_status = "failed"
                    resolution = "failed"
                else:
                    next_status = "escalated"
                    resolution = "escalated"

                RunService(session).transition(
                    ctx=ctx,
                    run_id=run_id,
                    to_status=next_status,
                    actor="system",
                    expected_version=run_row.version,
                    resolution=resolution,
                    lease_token=lease_token,
                    payload={
                        "execution_id": str(exec_id),
                        "verdict": final_verdict.verdict,
                        "reason": final_verdict.reason,
                    },
                )
                session.execute(
                    text(
                        """
                        UPDATE app.runs
                        SET lease_owner = NULL, lease_token = NULL, lease_expires_at = NULL
                        WHERE id = :run_id
                        """
                    ),
                    {"run_id": run_id},
                )
                session.commit()
        except LeaseLostError:
            logger.warning("verifier_lease_lost_on_finalize", run_id=str(run_id))
            return True

        return True

    def run_watchdog(self, *, now: datetime | None = None) -> int:
        """Escalates `verifying` runs whose deadline + grace period has elapsed."""
        total_cutoff = self.settings.deadline_seconds + self.settings.watchdog_grace_seconds
        escalated = 0
        with self.session_factory() as session:
            if now is not None:
                rows = session.execute(
                    text(
                        """
                        SELECT r.id, r.tenant_id, r.version
                        FROM app.runs r
                        WHERE r.status = 'verifying'
                          AND r.updated_at + make_interval(secs => :cutoff) < :now_ts
                        FOR UPDATE SKIP LOCKED
                        """
                    ),
                    {"cutoff": total_cutoff, "now_ts": now},
                ).fetchall()
            else:
                rows = session.execute(
                    text(
                        """
                        SELECT r.id, r.tenant_id, r.version
                        FROM app.runs r
                        WHERE r.status = 'verifying'
                          AND r.updated_at + make_interval(secs => :cutoff) < clock_timestamp()
                        FOR UPDATE SKIP LOCKED
                        """
                    ),
                    {"cutoff": total_cutoff},
                ).fetchall()

            svc = RunService(session)
            for run_id, tenant_id, version in rows:
                ctx = TenantContext(tenant_id=tenant_id, user_id=None, role="system")
                svc.transition(
                    ctx=ctx,
                    run_id=run_id,
                    to_status="escalated",
                    actor="system",
                    expected_version=version,
                    resolution="escalated",
                    payload={"reason": "verification_timeout"},
                )
                session.execute(
                    text(
                        """
                        UPDATE app.runs
                        SET last_error = '{"code":"verification_timeout"}'::jsonb,
                            lease_owner = NULL,
                            lease_token = NULL,
                            lease_expires_at = NULL
                        WHERE id = :run_id
                        """
                    ),
                    {"run_id": run_id},
                )
                escalated += 1
            session.commit()
        return escalated


async def _run_worker_loop() -> None:
    from sqlalchemy import create_engine

    settings = VerifierSettings()
    db_url = settings.database_url.get_secret_value()
    if db_url.startswith("postgresql://"):
        db_url = "postgresql+psycopg://" + db_url[len("postgresql://") :]
    eng = create_engine(db_url, future=True)
    session_factory = sessionmaker(bind=eng, future=True)
    service = VerifierService(session_factory, settings=settings)

    logger.info("verifier_worker_started", verifier_version=service.limits.verifier_version)
    while True:
        try:
            did_work = await service.verify_once(sleep_between_intervals=True)
            service.run_watchdog()
            if not did_work:
                await asyncio.sleep(settings.poll_interval_seconds)
        except Exception as exc:
            logger.exception("verifier_loop_error", error=str(exc))
            await asyncio.sleep(settings.poll_interval_seconds)


if __name__ == "__main__":
    asyncio.run(_run_worker_loop())
