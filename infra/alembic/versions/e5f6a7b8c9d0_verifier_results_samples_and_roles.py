"""verifier_results, verification_samples, opspilot_verifier role, and verifying->completed guard

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-11-27 11:10:00.000000

Implements Feature 10 (DB side):
1. Extends app.verification_results with verdict/reason, verifier_version, pre/post windows,
   target_state_check, intervals_healthy/intervals_required, load_comparability,
   baseline_limits, lease columns, and a trigger rejecting verdict='recovered' unless
   intervals_healthy >= intervals_required and target_state_check->>'ok' = 'true'.
2. Creates append-only app.verification_samples with UNIQUE(execution_id, seq),
   BEFORE UPDATE OR DELETE rejection trigger, and RLS.
3. Creates/configures opspilot_verifier role with least-privilege grants (no access to
   observations, hypotheses, diagnoses, approvals, users, sessions, or checkpoints).
4. Ensures ('verifying', 'completed'), ('verifying', 'escalated'), ('verifying', 'failed')
   exist in app.allowed_transitions, adds 'verified_recovery' to chk_runs_resolution,
   and guards verifying->completed and resolution='verified_recovery' in
   app.fn_runs_enforce_transition().
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from alembic import op

revision: str = "e5f6a7b8c9d0"
down_revision: str | Sequence[str] | None = "d4e5f6a7b8c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    verifier_pw = os.environ.get("OPSPILOT_VERIFIER_PASSWORD", "opspilot_verifier_dev_pw")

    # 1. Extend app.verification_results
    op.execute(
        """
        ALTER TABLE app.verification_results
            ADD COLUMN IF NOT EXISTS reason VARCHAR(64) NOT NULL DEFAULT 'verified_recovery',
            ADD COLUMN IF NOT EXISTS verifier_version VARCHAR(64) NOT NULL DEFAULT 'v1',
            ADD COLUMN IF NOT EXISTS pre_window_start TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            ADD COLUMN IF NOT EXISTS pre_window_end TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            ADD COLUMN IF NOT EXISTS post_window_start TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            ADD COLUMN IF NOT EXISTS post_window_end TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            ADD COLUMN IF NOT EXISTS target_state_check JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS intervals_healthy INTEGER NOT NULL DEFAULT 0,
            ADD COLUMN IF NOT EXISTS intervals_required INTEGER NOT NULL DEFAULT 2,
            ADD COLUMN IF NOT EXISTS load_comparability JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS baseline_limits JSONB NOT NULL DEFAULT '{}'::jsonb,
            ADD COLUMN IF NOT EXISTS lease_owner VARCHAR(128) NULL,
            ADD COLUMN IF NOT EXISTS lease_token UUID NULL,
            ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ NULL,
            ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ NULL;

        ALTER TABLE app.verification_results
            DROP CONSTRAINT IF EXISTS chk_verification_results_target_state_obj;
        ALTER TABLE app.verification_results
            ADD CONSTRAINT chk_verification_results_target_state_obj
            CHECK (jsonb_typeof(target_state_check) = 'object');

        ALTER TABLE app.verification_results
            DROP CONSTRAINT IF EXISTS chk_verification_results_load_comp_obj;
        ALTER TABLE app.verification_results
            ADD CONSTRAINT chk_verification_results_load_comp_obj
            CHECK (jsonb_typeof(load_comparability) = 'object');

        ALTER TABLE app.verification_results
            DROP CONSTRAINT IF EXISTS chk_verification_results_baseline_limits_obj;
        ALTER TABLE app.verification_results
            ADD CONSTRAINT chk_verification_results_baseline_limits_obj
            CHECK (jsonb_typeof(baseline_limits) = 'object');

        ALTER TABLE app.verification_results
            DROP CONSTRAINT IF EXISTS chk_verification_results_intervals;
        ALTER TABLE app.verification_results
            ADD CONSTRAINT chk_verification_results_intervals
            CHECK (intervals_healthy >= 0 AND intervals_required > 0);
        """
    )

    # Belt-and-braces trigger: verdict='recovered' requires intervals_healthy >= intervals_required
    # and target_state_check->>'ok' = 'true'.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.fn_verification_results_enforce_verdict()
        RETURNS TRIGGER AS $$
        BEGIN
            IF NEW.verdict = 'recovered' THEN
                IF NEW.intervals_healthy < NEW.intervals_required THEN
                    RAISE EXCEPTION 'Cannot record verdict=recovered when intervals_healthy (%) < intervals_required (%)',
                        NEW.intervals_healthy, NEW.intervals_required
                        USING ERRCODE = 'check_violation';
                END IF;

                IF COALESCE((NEW.target_state_check->>'ok')::boolean, false) IS NOT TRUE THEN
                    RAISE EXCEPTION 'Cannot record verdict=recovered when target_state_check.ok is not true'
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;
            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        DROP TRIGGER IF EXISTS trg_verification_results_enforce_verdict ON app.verification_results;
        CREATE TRIGGER trg_verification_results_enforce_verdict
        BEFORE INSERT OR UPDATE ON app.verification_results
        FOR EACH ROW
        EXECUTE FUNCTION app.fn_verification_results_enforce_verdict();
        """
    )

    # 2. Create append-only app.verification_samples
    op.execute(
        """
        CREATE TABLE app.verification_samples (
            id BIGSERIAL PRIMARY KEY,
            execution_id UUID NOT NULL REFERENCES app.action_executions(id) ON DELETE RESTRICT,
            run_id UUID NOT NULL REFERENCES app.runs(id) ON DELETE RESTRICT,
            tenant_id UUID NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT,
            seq INTEGER NOT NULL CHECK (seq >= 1),
            interval_start TIMESTAMPTZ NOT NULL,
            interval_end TIMESTAMPTZ NOT NULL,
            metrics JSONB NOT NULL CHECK (jsonb_typeof(metrics) = 'object'),
            healthy BOOLEAN NOT NULL,
            request_count INTEGER NOT NULL CHECK (request_count >= 0),
            probe JSONB NOT NULL CHECK (jsonb_typeof(probe) = 'object'),
            created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            CONSTRAINT uq_verification_samples_exec_seq UNIQUE (execution_id, seq)
        );
        CREATE INDEX idx_verification_samples_exec_seq
            ON app.verification_samples (execution_id, seq ASC);

        CREATE TRIGGER trg_verification_samples_append_only
        BEFORE UPDATE OR DELETE ON app.verification_samples
        FOR EACH ROW
        EXECUTE FUNCTION app.fn_reject_update_and_delete();

        ALTER TABLE app.verification_samples ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.verification_samples FORCE ROW LEVEL SECURITY;

        CREATE POLICY tenant_isolation_policy_verification_samples ON app.verification_samples
        FOR ALL
        USING (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        )
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
        );
        """
    )

    # 3. Ensure verifying -> completed / escalated / failed transitions & verified_recovery resolution
    op.execute(
        """
        INSERT INTO app.allowed_transitions (from_status, to_status, description) VALUES
            ('verifying', 'completed', 'Post-recovery verification passed'),
            ('verifying', 'escalated', 'Post-recovery verification failed or inconclusive'),
            ('verifying', 'failed', 'Internal verifier error during verification')
        ON CONFLICT (from_status, to_status) DO NOTHING;

        ALTER TABLE app.runs DROP CONSTRAINT IF EXISTS chk_runs_resolution;
        ALTER TABLE app.runs ADD CONSTRAINT chk_runs_resolution
            CHECK (
                resolution IS NULL
                OR resolution IN (
                    'recovered',
                    'verified_recovery',
                    'false_alarm_closed',
                    'escalated',
                    'failed'
                )
            );
        """
    )

    # Update app.fn_runs_enforce_transition() preserving false_alarm guard + adding verifying->completed guard
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.fn_runs_enforce_transition()
        RETURNS TRIGGER AS $$
        DECLARE
            latest_exec_id UUID;
        BEGIN
            IF NEW.status IS DISTINCT FROM OLD.status THEN
                IF NOT EXISTS (
                    SELECT 1 FROM app.allowed_transitions
                    WHERE from_status = OLD.status AND to_status = NEW.status
                ) THEN
                    RAISE EXCEPTION 'Illegal run status transition from "%" to "%"', OLD.status, NEW.status
                        USING ERRCODE = 'check_violation';
                END IF;

                -- Guard investigating -> completed: allowed ONLY for a gate-passed false_alarm diagnosis
                IF OLD.status = 'investigating' AND NEW.status = 'completed' THEN
                    IF NOT EXISTS (
                        SELECT 1 FROM app.diagnoses d
                        WHERE d.run_id = NEW.id
                          AND d.root_cause_category = 'false_alarm'
                          AND d.outcome_kind = 'diagnosed'
                          AND d.outcome_reason = 'false_alarm_no_action'
                    ) THEN
                        RAISE EXCEPTION 'Transition investigating -> completed requires a gate-passed false_alarm diagnosis'
                            USING ERRCODE = 'check_violation';
                    END IF;
                END IF;

                -- Guard verifying -> completed: allowed ONLY when latest execution has verification verdict = 'recovered'
                IF OLD.status = 'verifying' AND NEW.status = 'completed' THEN
                    SELECT ae.id INTO latest_exec_id
                    FROM app.action_executions ae
                    JOIN app.action_plans ap ON ap.id = ae.plan_id
                    WHERE ap.run_id = NEW.id
                    ORDER BY ae.created_at DESC, ae.id DESC
                    LIMIT 1;

                    IF latest_exec_id IS NULL OR NOT EXISTS (
                        SELECT 1 FROM app.verification_results vr
                        WHERE vr.run_id = NEW.id
                          AND vr.execution_id = latest_exec_id
                          AND vr.verdict = 'recovered'
                    ) THEN
                        RAISE EXCEPTION 'Transition verifying -> completed requires a verification_results row with verdict=recovered for the latest execution'
                            USING ERRCODE = 'check_violation';
                    END IF;
                END IF;
            END IF;

            -- Guard resolution='verified_recovery': only permitted via verifying -> completed
            IF NEW.resolution = 'verified_recovery' AND OLD.resolution IS DISTINCT FROM NEW.resolution THEN
                IF NOT (OLD.status = 'verifying' AND NEW.status = 'completed') THEN
                    RAISE EXCEPTION 'Resolution verified_recovery may only be set on transition verifying -> completed'
                        USING ERRCODE = 'check_violation';
                END IF;
            END IF;

            NEW.version = OLD.version + 1;
            NEW.updated_at = clock_timestamp();

            IF NEW.status IN ('completed', 'escalated', 'failed')
               AND OLD.status NOT IN ('completed', 'escalated', 'failed') THEN
                NEW.finished_at = clock_timestamp();
            END IF;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;
        """
    )

    # 4. Create and configure opspilot_verifier role with least-privilege grants
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'opspilot_verifier') THEN
                CREATE ROLE opspilot_verifier WITH LOGIN PASSWORD '{verifier_pw}';
            ELSE
                ALTER ROLE opspilot_verifier WITH LOGIN PASSWORD '{verifier_pw}';
            END IF;
        END
        $$;
        """
    )

    op.execute(
        """
        GRANT USAGE ON SCHEMA app TO opspilot_verifier;
        REVOKE ALL ON SCHEMA checkpoints FROM opspilot_verifier;
        REVOKE ALL ON ALL TABLES IN SCHEMA app FROM opspilot_verifier;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM opspilot_verifier;

        -- Selective read-only columns on runs, action_plans, action_executions, allowed_transitions
        GRANT SELECT (
            id, tenant_id, incident_id, status, resolution, version, last_error,
            lease_owner, lease_token, lease_expires_at, heartbeat_at, updated_at, finished_at
        ) ON app.runs TO opspilot_verifier;
        GRANT UPDATE (
            status, version, resolution, last_error, updated_at, finished_at,
            lease_owner, lease_token, lease_expires_at, heartbeat_at
        ) ON app.runs TO opspilot_verifier;

        GRANT SELECT (
            id, run_id, tenant_id, action, service, target_id,
            expected_version, rollback_to_version, plan_hash, status
        ) ON app.action_plans TO opspilot_verifier;

        GRANT SELECT (
            id, plan_id, tenant_id, action_key, target_id, status,
            dispatched_at, completed_at, target_state_after, created_at
        ) ON app.action_executions TO opspilot_verifier;

        GRANT SELECT ON app.allowed_transitions TO opspilot_verifier;

        -- Verification tables & run_events
        GRANT SELECT, INSERT ON app.verification_results TO opspilot_verifier;
        GRANT UPDATE (lease_owner, lease_token, lease_expires_at, heartbeat_at)
            ON app.verification_results TO opspilot_verifier;

        GRANT SELECT, INSERT ON app.verification_samples TO opspilot_verifier;
        GRANT USAGE, SELECT ON SEQUENCE app.verification_samples_id_seq TO opspilot_verifier;

        GRANT SELECT, INSERT ON app.run_events TO opspilot_verifier;
        GRANT USAGE, SELECT ON SEQUENCE app.run_events_id_seq TO opspilot_verifier;

        -- RLS policies for opspilot_verifier
        CREATE POLICY verifier_runs_policy ON app.runs
        FOR ALL
        TO opspilot_verifier
        USING (true)
        WITH CHECK (true);

        CREATE POLICY verifier_action_plans_policy ON app.action_plans
        FOR SELECT
        TO opspilot_verifier
        USING (true);

        CREATE POLICY verifier_action_executions_policy ON app.action_executions
        FOR SELECT
        TO opspilot_verifier
        USING (true);

        CREATE POLICY verifier_verification_results_policy ON app.verification_results
        FOR ALL
        TO opspilot_verifier
        USING (true)
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM app.action_executions ae
                WHERE ae.id = execution_id AND ae.tenant_id = tenant_id
            )
        );

        CREATE POLICY verifier_verification_samples_policy ON app.verification_samples
        FOR ALL
        TO opspilot_verifier
        USING (true)
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM app.action_executions ae
                WHERE ae.id = execution_id AND ae.tenant_id = tenant_id
            )
        );

        CREATE POLICY verifier_run_events_policy ON app.run_events
        FOR ALL
        TO opspilot_verifier
        USING (true)
        WITH CHECK (
            EXISTS (
                SELECT 1 FROM app.runs r
                WHERE r.id = run_id AND r.tenant_id = tenant_id
            )
        );
        """
    )


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS verifier_run_events_policy ON app.run_events;
        DROP POLICY IF EXISTS verifier_verification_samples_policy ON app.verification_samples;
        DROP POLICY IF EXISTS verifier_verification_results_policy ON app.verification_results;
        DROP POLICY IF EXISTS verifier_action_executions_policy ON app.action_executions;
        DROP POLICY IF EXISTS verifier_action_plans_policy ON app.action_plans;
        DROP POLICY IF EXISTS verifier_runs_policy ON app.runs;

        REVOKE ALL ON ALL TABLES IN SCHEMA app FROM opspilot_verifier;
        REVOKE ALL ON ALL SEQUENCES IN SCHEMA app FROM opspilot_verifier;
        REVOKE USAGE ON SCHEMA app FROM opspilot_verifier;

        DROP TRIGGER IF EXISTS trg_verification_samples_append_only ON app.verification_samples;
        DROP TABLE IF EXISTS app.verification_samples;

        DROP TRIGGER IF EXISTS trg_verification_results_enforce_verdict ON app.verification_results;
        DROP FUNCTION IF EXISTS app.fn_verification_results_enforce_verdict();

        ALTER TABLE app.verification_results
            DROP CONSTRAINT IF EXISTS chk_verification_results_intervals,
            DROP CONSTRAINT IF EXISTS chk_verification_results_baseline_limits_obj,
            DROP CONSTRAINT IF EXISTS chk_verification_results_load_comp_obj,
            DROP CONSTRAINT IF EXISTS chk_verification_results_target_state_obj;

        ALTER TABLE app.verification_results
            DROP COLUMN IF EXISTS heartbeat_at,
            DROP COLUMN IF EXISTS lease_expires_at,
            DROP COLUMN IF EXISTS lease_token,
            DROP COLUMN IF EXISTS lease_owner,
            DROP COLUMN IF EXISTS baseline_limits,
            DROP COLUMN IF EXISTS load_comparability,
            DROP COLUMN IF EXISTS intervals_required,
            DROP COLUMN IF EXISTS intervals_healthy,
            DROP COLUMN IF EXISTS target_state_check,
            DROP COLUMN IF EXISTS post_window_end,
            DROP COLUMN IF EXISTS post_window_start,
            DROP COLUMN IF EXISTS pre_window_end,
            DROP COLUMN IF EXISTS pre_window_start,
            DROP COLUMN IF EXISTS verifier_version,
            DROP COLUMN IF EXISTS reason;
        """
    )
