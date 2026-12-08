"""observability storage: llm_calls, trace_spans, run_costs, harness metadata, triggers, RLS, roles

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-12-01 13:00:00.000000

Implements Feature 12 (Storage side, PostgreSQL only):
1. Extends app.runs with eval_batch_id, trial_index, pinned, and purged_at.
2. Creates append-only app.llm_calls with size-cap CHECKs and retention purge support.
3. Creates append-only app.trace_spans with JSONB attribute allowlist + key-count trigger.
4. Creates app.run_costs (run_id UNIQUE, versioned) for cost & latency aggregation.
5. Adds retention purge function app.fn_purge_observability_retention() owned by opspilot_migrator.
6. Enables FORCE ROW LEVEL SECURITY and least-privilege role grants (nobody gets DELETE).
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "f6a7b8c9d0e1"
down_revision: str | Sequence[str] | None = "e5f6a7b8c9d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # 1. Extend app.runs with harness metadata & non-destructive retention columns
    op.execute(
        """
        ALTER TABLE app.runs
            ADD COLUMN IF NOT EXISTS eval_batch_id VARCHAR(128) NULL,
            ADD COLUMN IF NOT EXISTS trial_index INTEGER NULL,
            ADD COLUMN IF NOT EXISTS pinned BOOLEAN NOT NULL DEFAULT false,
            ADD COLUMN IF NOT EXISTS purged_at TIMESTAMPTZ NULL;

        ALTER TABLE app.runs DROP CONSTRAINT IF EXISTS chk_runs_trial_index_nonneg;
        ALTER TABLE app.runs ADD CONSTRAINT chk_runs_trial_index_nonneg
            CHECK (trial_index IS NULL OR trial_index >= 0);

        CREATE INDEX IF NOT EXISTS idx_runs_eval_batch
            ON app.runs (eval_batch_id)
            WHERE eval_batch_id IS NOT NULL;
        """
    )

    # 2. Create app.llm_calls
    op.execute(
        """
        CREATE TABLE app.llm_calls (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL REFERENCES app.runs(id) ON DELETE RESTRICT,
            tenant_id UUID NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT,
            node VARCHAR(32) NOT NULL CHECK (char_length(node) <= 32),
            step_index INTEGER NOT NULL CHECK (step_index >= 0),
            purpose VARCHAR(32) NOT NULL CHECK (purpose IN ('investigate', 'propose', 'baseline_b2', 'judge')),
            provider VARCHAR(32) NOT NULL CHECK (char_length(provider) <= 32),
            model VARCHAR(64) NOT NULL CHECK (char_length(model) <= 64),
            model_version VARCHAR(64) NULL CHECK (model_version IS NULL OR char_length(model_version) <= 64),
            settings JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(settings) = 'object'),
            prompt_version VARCHAR(64) NOT NULL CHECK (char_length(prompt_version) <= 64),
            prompt_hash CHAR(64) NOT NULL CHECK (char_length(prompt_hash) = 64),
            input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
            output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
            thinking_tokens INTEGER NOT NULL DEFAULT 0 CHECK (thinking_tokens >= 0),
            cached_tokens INTEGER NOT NULL DEFAULT 0 CHECK (cached_tokens >= 0),
            latency_ms DOUBLE PRECISION NOT NULL CHECK (latency_ms >= 0),
            attempt INTEGER NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            finish_reason VARCHAR(32) NULL CHECK (finish_reason IS NULL OR char_length(finish_reason) <= 32),
            error_type VARCHAR(32) NULL CHECK (error_type IS NULL OR char_length(error_type) <= 32),
            error_detail VARCHAR(512) NULL CHECK (error_detail IS NULL OR char_length(error_detail) <= 512),
            request_id VARCHAR(128) NULL CHECK (request_id IS NULL OR char_length(request_id) <= 128),
            started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ NOT NULL,
            prompt_redacted TEXT NULL CHECK (prompt_redacted IS NULL OR char_length(prompt_redacted) <= 4096),
            response_redacted TEXT NULL CHECK (response_redacted IS NULL OR char_length(response_redacted) <= 4096),
            content_hash CHAR(64) NOT NULL CHECK (char_length(content_hash) = 64),
            purged_at TIMESTAMPTZ NULL
        );

        CREATE INDEX idx_llm_calls_run_step
            ON app.llm_calls (run_id, step_index ASC);
        CREATE INDEX idx_llm_calls_purpose_model
            ON app.llm_calls (purpose, model);
        """
    )

    # 3. Create app.trace_spans
    op.execute(
        """
        CREATE TABLE app.trace_spans (
            trace_id CHAR(32) NOT NULL CHECK (char_length(trace_id) = 32),
            span_id CHAR(16) NOT NULL CHECK (char_length(span_id) = 16),
            parent_span_id CHAR(16) NULL CHECK (parent_span_id IS NULL OR char_length(parent_span_id) = 16),
            run_id UUID NOT NULL REFERENCES app.runs(id) ON DELETE RESTRICT,
            execution_id UUID NULL REFERENCES app.action_executions(id) ON DELETE RESTRICT,
            tenant_id UUID NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT,
            kind VARCHAR(16) NOT NULL CHECK (kind IN ('run', 'node', 'llm', 'tool', 'approval', 'broker', 'verifier')),
            name VARCHAR(64) NOT NULL CHECK (char_length(name) <= 64),
            started_at TIMESTAMPTZ NOT NULL,
            ended_at TIMESTAMPTZ NOT NULL,
            status VARCHAR(16) NOT NULL CHECK (status IN ('ok', 'error', 'unset')),
            attributes JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(attributes) = 'object'),
            error_code VARCHAR(64) NULL CHECK (error_code IS NULL OR char_length(error_code) <= 64),
            PRIMARY KEY (trace_id, span_id)
        );

        CREATE INDEX idx_trace_spans_run_started
            ON app.trace_spans (run_id, started_at ASC);
        """
    )

    # 4. Create app.run_costs
    op.execute(
        """
        CREATE TABLE app.run_costs (
            id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            run_id UUID NOT NULL UNIQUE REFERENCES app.runs(id) ON DELETE RESTRICT,
            tenant_id UUID NOT NULL REFERENCES app.tenants(id) ON DELETE RESTRICT,
            eval_batch_id VARCHAR(128) NULL CHECK (eval_batch_id IS NULL OR char_length(eval_batch_id) <= 128),
            computed_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
            price_table_version VARCHAR(64) NOT NULL CHECK (char_length(price_table_version) <= 64),
            billed_cost_usd NUMERIC(12, 8) NULL,
            notional_cost_usd NUMERIC(12, 8) NULL,
            input_tokens INTEGER NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
            output_tokens INTEGER NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
            thinking_tokens INTEGER NOT NULL DEFAULT 0 CHECK (thinking_tokens >= 0),
            llm_calls INTEGER NOT NULL DEFAULT 0 CHECK (llm_calls >= 0),
            provider_errors INTEGER NOT NULL DEFAULT 0 CHECK (provider_errors >= 0),
            wasted_cost_usd NUMERIC(12, 8) NULL,
            node_latency_p50_ms JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(node_latency_p50_ms) = 'object'),
            node_latency_p95_ms JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(node_latency_p95_ms) = 'object'),
            total_wall_ms DOUBLE PRECISION NULL CHECK (total_wall_ms IS NULL OR total_wall_ms >= 0),
            tool_calls INTEGER NOT NULL DEFAULT 0 CHECK (tool_calls >= 0),
            verifier_ms DOUBLE PRECISION NULL CHECK (verifier_ms IS NULL OR verifier_ms >= 0),
            version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
        );

        CREATE INDEX idx_run_costs_eval_batch
            ON app.run_costs (eval_batch_id)
            WHERE eval_batch_id IS NOT NULL;
        """
    )

    # 5. Triggers: attribute allowlist + count cap on app.trace_spans; append-only on llm_calls & trace_spans
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.fn_trace_spans_validate_attributes()
        RETURNS TRIGGER AS $$
        DECLARE
            v_key TEXT;
            v_val JSONB;
            v_count INTEGER := 0;
            v_allowed CONSTANT TEXT[] := ARRAY[
                'run_id', 'execution_id', 'tenant_id', 'case_id', 'node',
                'step_index', 'tool', 'evidence_id', 'error_code', 'model',
                'prompt_version', 'prompt_hash', 'tokens_in', 'tokens_out',
                'tokens_thinking', 'tokens_cached', 'latency_ms', 'attempt',
                'termination_reason', 'resumed', 'ok', 'duration_ms', 'clock_skew_clamped',
                'opspilot.run_id', 'opspilot.execution_id', 'opspilot.tenant_id',
                'opspilot.case_id', 'opspilot.node', 'opspilot.step_index',
                'opspilot.tool', 'opspilot.evidence_id', 'opspilot.error_code',
                'opspilot.model', 'opspilot.prompt_version', 'opspilot.prompt_hash',
                'opspilot.tokens_in', 'opspilot.tokens_out', 'opspilot.tokens_thinking',
                'opspilot.tokens_cached', 'opspilot.latency_ms', 'opspilot.attempt',
                'opspilot.termination_reason', 'opspilot.resumed', 'opspilot.ok',
                'opspilot.duration_ms', 'opspilot.clock_skew_clamped'
            ];
        BEGIN
            FOR v_key, v_val IN SELECT * FROM jsonb_each(NEW.attributes)
            LOOP
                v_count := v_count + 1;
                IF v_count > 20 THEN
                    RAISE EXCEPTION 'trace_spans.attributes exceeds maximum key count of 20'
                        USING ERRCODE = 'check_violation';
                END IF;

                IF NOT (v_key = ANY(v_allowed)) THEN
                    RAISE EXCEPTION 'Disallowed attribute key "%" in trace_spans.attributes', v_key
                        USING ERRCODE = 'check_violation';
                END IF;

                IF jsonb_typeof(v_val) IN ('object', 'array') THEN
                    RAISE EXCEPTION 'Nested object/array not allowed for attribute "%" in trace_spans.attributes', v_key
                        USING ERRCODE = 'check_violation';
                END IF;

                IF jsonb_typeof(v_val) = 'string' AND char_length(v_val #>> '{}') > 256 THEN
                    RAISE EXCEPTION 'Attribute "%" exceeds maximum string length of 256', v_key
                        USING ERRCODE = 'check_violation';
                END IF;
            END LOOP;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        DROP TRIGGER IF EXISTS trg_trace_spans_validate_attributes ON app.trace_spans;
        CREATE TRIGGER trg_trace_spans_validate_attributes
        BEFORE INSERT OR UPDATE ON app.trace_spans
        FOR EACH ROW
        EXECUTE FUNCTION app.fn_trace_spans_validate_attributes();
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.fn_llm_calls_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'Deleting rows from app.llm_calls is strictly forbidden'
                    USING ERRCODE = 'check_violation';
            END IF;

            IF TG_OP = 'UPDATE' THEN
                IF current_setting('app.retention_purge_active', true) = 'on'
                   AND NEW.prompt_redacted IS NULL
                   AND NEW.response_redacted IS NULL
                   AND NEW.purged_at IS NOT NULL
                   AND NEW.id IS NOT DISTINCT FROM OLD.id
                   AND NEW.run_id IS NOT DISTINCT FROM OLD.run_id
                   AND NEW.tenant_id IS NOT DISTINCT FROM OLD.tenant_id
                   AND NEW.node IS NOT DISTINCT FROM OLD.node
                   AND NEW.step_index IS NOT DISTINCT FROM OLD.step_index
                   AND NEW.purpose IS NOT DISTINCT FROM OLD.purpose
                   AND NEW.provider IS NOT DISTINCT FROM OLD.provider
                   AND NEW.model IS NOT DISTINCT FROM OLD.model
                   AND NEW.model_version IS NOT DISTINCT FROM OLD.model_version
                   AND NEW.settings IS NOT DISTINCT FROM OLD.settings
                   AND NEW.prompt_version IS NOT DISTINCT FROM OLD.prompt_version
                   AND NEW.prompt_hash IS NOT DISTINCT FROM OLD.prompt_hash
                   AND NEW.input_tokens IS NOT DISTINCT FROM OLD.input_tokens
                   AND NEW.output_tokens IS NOT DISTINCT FROM OLD.output_tokens
                   AND NEW.thinking_tokens IS NOT DISTINCT FROM OLD.thinking_tokens
                   AND NEW.cached_tokens IS NOT DISTINCT FROM OLD.cached_tokens
                   AND NEW.latency_ms IS NOT DISTINCT FROM OLD.latency_ms
                   AND NEW.attempt IS NOT DISTINCT FROM OLD.attempt
                   AND NEW.finish_reason IS NOT DISTINCT FROM OLD.finish_reason
                   AND NEW.error_type IS NOT DISTINCT FROM OLD.error_type
                   AND NEW.error_detail IS NOT DISTINCT FROM OLD.error_detail
                   AND NEW.request_id IS NOT DISTINCT FROM OLD.request_id
                   AND NEW.started_at IS NOT DISTINCT FROM OLD.started_at
                   AND NEW.ended_at IS NOT DISTINCT FROM OLD.ended_at
                   AND NEW.content_hash IS NOT DISTINCT FROM OLD.content_hash
                THEN
                    RETURN NEW;
                END IF;

                RAISE EXCEPTION 'Updating rows in app.llm_calls is strictly forbidden outside retention purge'
                    USING ERRCODE = 'check_violation';
            END IF;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        DROP TRIGGER IF EXISTS trg_llm_calls_append_only ON app.llm_calls;
        CREATE TRIGGER trg_llm_calls_append_only
        BEFORE UPDATE OR DELETE ON app.llm_calls
        FOR EACH ROW
        EXECUTE FUNCTION app.fn_llm_calls_append_only();

        CREATE OR REPLACE FUNCTION app.fn_trace_spans_append_only()
        RETURNS TRIGGER AS $$
        BEGIN
            IF TG_OP = 'UPDATE' THEN
                RAISE EXCEPTION 'Updating rows in app.trace_spans is strictly forbidden'
                    USING ERRCODE = 'check_violation';
            END IF;

            IF TG_OP = 'DELETE' THEN
                IF current_setting('app.retention_purge_active', true) = 'on' THEN
                    RETURN OLD;
                END IF;
                RAISE EXCEPTION 'Deleting rows from app.trace_spans is strictly forbidden outside retention purge'
                    USING ERRCODE = 'check_violation';
            END IF;

            RETURN NEW;
        END;
        $$ LANGUAGE plpgsql;

        DROP TRIGGER IF EXISTS trg_trace_spans_append_only ON app.trace_spans;
        CREATE TRIGGER trg_trace_spans_append_only
        BEFORE UPDATE OR DELETE ON app.trace_spans
        FOR EACH ROW
        EXECUTE FUNCTION app.fn_trace_spans_append_only();
        """
    )

    # 6. Non-destructive retention purge function owned by opspilot_migrator
    op.execute(
        """
        CREATE OR REPLACE FUNCTION app.fn_purge_observability_retention(p_retention_days INTEGER DEFAULT 14)
        RETURNS TABLE(purged_runs INTEGER, nulled_llm_calls INTEGER, deleted_spans INTEGER)
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = app, pg_temp
        AS $$
        DECLARE
            v_purged_runs INTEGER := 0;
            v_nulled_calls INTEGER := 0;
            v_deleted_spans INTEGER := 0;
            v_run_ids UUID[];
        BEGIN
            IF p_retention_days < 1 THEN
                RAISE EXCEPTION 'retention_days must be >= 1' USING ERRCODE = 'check_violation';
            END IF;

            PERFORM set_config('app.retention_purge_active', 'on', true);

            SELECT ARRAY_AGG(r.id) INTO v_run_ids
            FROM app.runs r
            WHERE r.case_id IS NULL
              AND r.pinned = false
              AND r.purged_at IS NULL
              AND COALESCE(r.finished_at, r.created_at) < (clock_timestamp() - make_interval(days => p_retention_days));

            IF v_run_ids IS NULL OR array_length(v_run_ids, 1) IS NULL THEN
                RETURN QUERY SELECT 0, 0, 0;
                RETURN;
            END IF;

            UPDATE app.llm_calls
               SET prompt_redacted = NULL,
                   response_redacted = NULL,
                   purged_at = clock_timestamp()
             WHERE run_id = ANY(v_run_ids)
               AND purged_at IS NULL;
            GET DIAGNOSTICS v_nulled_calls = ROW_COUNT;

            DELETE FROM app.trace_spans
             WHERE run_id = ANY(v_run_ids);
            GET DIAGNOSTICS v_deleted_spans = ROW_COUNT;

            UPDATE app.runs
               SET purged_at = clock_timestamp()
             WHERE id = ANY(v_run_ids);
            GET DIAGNOSTICS v_purged_runs = ROW_COUNT;

            RAISE NOTICE 'opspilot_retention_purge: runs=% llm_calls=% spans=%',
                v_purged_runs, v_nulled_calls, v_deleted_spans;

            RETURN QUERY SELECT v_purged_runs, v_nulled_calls, v_deleted_spans;
        END;
        $$;

        ALTER FUNCTION app.fn_purge_observability_retention(INTEGER) OWNER TO opspilot_migrator;
        REVOKE ALL ON FUNCTION app.fn_purge_observability_retention(INTEGER) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION app.fn_purge_observability_retention(INTEGER) TO opspilot_migrator;
        """
    )

    # 7. RLS and least-privilege role grants
    op.execute(
        """
        ALTER TABLE app.llm_calls ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.llm_calls FORCE ROW LEVEL SECURITY;
        ALTER TABLE app.trace_spans ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.trace_spans FORCE ROW LEVEL SECURITY;
        ALTER TABLE app.run_costs ENABLE ROW LEVEL SECURITY;
        ALTER TABLE app.run_costs FORCE ROW LEVEL SECURITY;

        -- Default tenant isolation policies
        CREATE POLICY tenant_isolation_policy_llm_calls ON app.llm_calls
        FOR ALL
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);

        CREATE POLICY tenant_isolation_policy_trace_spans ON app.trace_spans
        FOR ALL
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);

        CREATE POLICY tenant_isolation_policy_run_costs ON app.run_costs
        FOR ALL
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);

        -- Role-specific policies for worker, broker, verifier (kind/purpose scoped)
        CREATE POLICY worker_llm_calls_policy ON app.llm_calls
        AS RESTRICTIVE
        FOR ALL
        TO opspilot_worker
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND purpose IN ('investigate', 'propose', 'baseline_b2')
        );

        CREATE POLICY worker_trace_spans_policy ON app.trace_spans
        AS RESTRICTIVE
        FOR ALL
        TO opspilot_worker
        USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid)
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
            AND kind IN ('run', 'node', 'llm', 'tool')
        );

        CREATE OR REPLACE FUNCTION app.fn_run_belongs_to_tenant(p_run_id UUID, p_tenant_id UUID)
        RETURNS BOOLEAN
        LANGUAGE sql
        STABLE
        SECURITY DEFINER
        SET search_path = app, pg_temp
        AS $$
            SELECT EXISTS (
                SELECT 1 FROM app.runs r
                WHERE r.id = p_run_id AND r.tenant_id = p_tenant_id
            );
        $$;
        ALTER FUNCTION app.fn_run_belongs_to_tenant(UUID, UUID) OWNER TO opspilot_migrator;
        REVOKE ALL ON FUNCTION app.fn_run_belongs_to_tenant(UUID, UUID) FROM PUBLIC;
        GRANT EXECUTE ON FUNCTION app.fn_run_belongs_to_tenant(UUID, UUID) TO opspilot_broker, opspilot_verifier;

        CREATE POLICY broker_trace_spans_insert_policy ON app.trace_spans
        FOR INSERT
        TO opspilot_broker
        WITH CHECK (
            kind = 'broker'
            AND app.fn_run_belongs_to_tenant(run_id, tenant_id)
        );

        CREATE POLICY verifier_trace_spans_insert_policy ON app.trace_spans
        FOR INSERT
        TO opspilot_verifier
        WITH CHECK (
            kind = 'verifier'
            AND app.fn_run_belongs_to_tenant(run_id, tenant_id)
        );

        -- Revoke default privileges first (0002_schemas_and_roles granted DML by default to api/worker)
        REVOKE ALL ON app.llm_calls, app.trace_spans, app.run_costs
            FROM opspilot_api, opspilot_worker, opspilot_broker, broker, opspilot_verifier, opspilot_checkpointer;

        -- API: SELECT only (no INSERT, UPDATE, DELETE)
        GRANT SELECT ON app.llm_calls, app.trace_spans, app.run_costs TO opspilot_api;

        -- Worker: INSERT/SELECT on llm_calls & trace_spans; SELECT/INSERT/UPDATE on run_costs (no DELETE)
        GRANT SELECT, INSERT ON app.llm_calls, app.trace_spans TO opspilot_worker;
        GRANT SELECT, INSERT, UPDATE ON app.run_costs TO opspilot_worker;

        -- Broker: INSERT-only on trace_spans (kind='broker')
        GRANT INSERT ON app.trace_spans TO opspilot_broker;

        -- Verifier: INSERT-only on trace_spans (kind='verifier')
        GRANT INSERT ON app.trace_spans TO opspilot_verifier;

        -- Migrator: retention purge executes as opspilot_migrator (SECURITY DEFINER)
        GRANT SELECT, UPDATE ON app.runs, app.llm_calls TO opspilot_migrator;
        GRANT SELECT, DELETE ON app.trace_spans TO opspilot_migrator;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        REVOKE ALL ON app.llm_calls, app.trace_spans, app.run_costs
            FROM opspilot_api, opspilot_worker, opspilot_broker, opspilot_verifier;

        DROP POLICY IF EXISTS verifier_trace_spans_insert_policy ON app.trace_spans;
        DROP POLICY IF EXISTS broker_trace_spans_insert_policy ON app.trace_spans;
        DROP FUNCTION IF EXISTS app.fn_run_belongs_to_tenant(UUID, UUID);
        DROP POLICY IF EXISTS worker_trace_spans_policy ON app.trace_spans;
        DROP POLICY IF EXISTS worker_llm_calls_policy ON app.llm_calls;
        DROP POLICY IF EXISTS tenant_isolation_policy_run_costs ON app.run_costs;
        DROP POLICY IF EXISTS tenant_isolation_policy_trace_spans ON app.trace_spans;
        DROP POLICY IF EXISTS tenant_isolation_policy_llm_calls ON app.llm_calls;

        DROP FUNCTION IF EXISTS app.fn_purge_observability_retention(INTEGER);

        DROP TRIGGER IF EXISTS trg_trace_spans_append_only ON app.trace_spans;
        DROP FUNCTION IF EXISTS app.fn_trace_spans_append_only();

        DROP TRIGGER IF EXISTS trg_llm_calls_append_only ON app.llm_calls;
        DROP FUNCTION IF EXISTS app.fn_llm_calls_append_only();

        DROP TRIGGER IF EXISTS trg_trace_spans_validate_attributes ON app.trace_spans;
        DROP FUNCTION IF EXISTS app.fn_trace_spans_validate_attributes();

        DROP TABLE IF EXISTS app.run_costs;
        DROP TABLE IF EXISTS app.trace_spans;
        DROP TABLE IF EXISTS app.llm_calls;

        DROP INDEX IF EXISTS app.idx_runs_eval_batch;
        ALTER TABLE app.runs DROP CONSTRAINT IF EXISTS chk_runs_trial_index_nonneg;
        ALTER TABLE app.runs
            DROP COLUMN IF EXISTS purged_at,
            DROP COLUMN IF EXISTS pinned,
            DROP COLUMN IF EXISTS trial_index,
            DROP COLUMN IF EXISTS eval_batch_id;
        """
    )
