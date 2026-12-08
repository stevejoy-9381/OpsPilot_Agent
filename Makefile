.PHONY: install lint typecheck test test-slow migrate run-api up down reset db-up db-migrate db-reset db-seed test-backbone web-install web-dev web-test web-e2e web-lint demo-feature11 lab-up lab-down lab-smoke lab-lean codespace-setup worker run-offline-demo doctor demo-offline demo-lab demo-record test-all-offline test-agent test-hypothesis test-proposal test-approval test-durability demo-feature8 test-broker test-broker-live demo-feature9 broker-up broker-logs test-isolation test-verifier test-verifier-live demo-feature10 test-observability run-report measure-live eval-estimate eval-dev eval-report eval-sealed-verify eval-sealed-run eval-live-recovery test-eval-offline

install:
	uv sync --extra dev

lint:
	uv run ruff check .

typecheck:
	uv run mypy apps agent lab tools baseline shared evals observability tests

test:
	uv run pytest -v -m "not slow"

test-slow:
	uv run pytest -v -m slow

migrate:
	uv run alembic upgrade head

db-up:
	docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d postgres
	@echo "Waiting for postgres to become healthy..."
	@for i in $$(seq 1 120); do \
		if docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres pg_isready -U opspilot -d opspilot > /dev/null 2>&1; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for postgres"; docker compose --env-file .env -f infra/docker-compose.yml logs --tail 80 postgres; exit 1; fi; \
		sleep 1; \
	done
	@echo "Postgres is ready."

db-migrate:
	uv run alembic upgrade head

db-reset:
	uv run python -c "import os, psycopg; url = os.environ.get('DATABASE_URL', 'postgresql://opspilot:opspilot_dev_password@127.0.0.1:5432/opspilot').replace('+psycopg', ''); conn = psycopg.connect(url, autocommit=True); conn.execute('DROP SCHEMA IF EXISTS app CASCADE; DROP SCHEMA IF EXISTS checkpoints CASCADE; DROP TABLE IF EXISTS alembic_version;'); conn.close(); print('Database schema dropped.')"
	uv run alembic upgrade head
	@echo "Database reset and migrated to head."

db-seed:
	uv run python scripts/seed_dev.py

test-backbone:
	uv run pytest tests/backbone/test_lifecycle.py -v

run-api:
	uv run uvicorn apps.api.main:app --host 0.0.0.0 --port 8000

up:
	docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d
	@echo "Waiting for postgres to become healthy..."
	@for i in $$(seq 1 120); do \
		if docker compose --env-file .env -f infra/docker-compose.yml exec -T postgres pg_isready -U opspilot -d opspilot > /dev/null 2>&1; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for postgres"; docker compose --env-file .env -f infra/docker-compose.yml logs --tail 80 postgres; exit 1; fi; \
		sleep 1; \
	done
	uv run alembic upgrade head
	uv run uvicorn apps.api.main:app --host 0.0.0.0 --port 8000

down:
	docker compose --env-file .env -f infra/docker-compose.yml down

reset:
	@printf "WARNING: This will permanently wipe all Docker volumes (database data). Proceed? [y/N] " && read ans && [ "$$ans" = "y" -o "$$ans" = "Y" ] && docker compose --env-file .env -f infra/docker-compose.yml down -v && echo "Volumes wiped successfully." || echo "Reset cancelled."

lab-up:
	docker compose --env-file .env -f infra/docker-compose.lab.yml --profile lab up -d --build
	@echo "Waiting for lab-postgres to become healthy..."
	@for i in $$(seq 1 120); do \
		if docker compose --env-file .env -f infra/docker-compose.lab.yml exec -T lab-postgres pg_isready -U lab_admin -d lab > /dev/null 2>&1; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for lab-postgres"; docker compose --env-file .env -f infra/docker-compose.lab.yml logs --tail 80 lab-postgres; exit 1; fi; \
		sleep 1; \
	done
	@echo "Seeding lab database..."
	@docker compose --env-file .env -f infra/docker-compose.lab.yml exec -T inventory uv run python lab/seed/seed.py --database-url "postgresql://lab_admin:lab-postgres-local-pw@lab-postgres:5432/lab" --seed-history
	@echo "Waiting for gateway..."
	@for i in $$(seq 1 120); do \
		if curl -sf http://127.0.0.1:8080/healthz > /dev/null 2>&1; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for gateway"; docker compose --env-file .env -f infra/docker-compose.lab.yml logs --tail 80 gateway; exit 1; fi; \
		sleep 1; \
	done
	@echo "Lab stack is ready at http://127.0.0.1:8080."

lab-lean:
	docker compose --env-file .env -f infra/docker-compose.lab.yml --profile lab up -d
	@echo "Waiting for lab-postgres to become healthy..."
	@for i in $$(seq 1 120); do \
		if docker compose --env-file .env -f infra/docker-compose.lab.yml exec -T lab-postgres pg_isready -U lab_admin -d lab > /dev/null 2>&1; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for lab-postgres"; docker compose --env-file .env -f infra/docker-compose.lab.yml logs --tail 80 lab-postgres; exit 1; fi; \
		sleep 1; \
	done
	@echo "Seeding lab database..."
	@docker compose --env-file .env -f infra/docker-compose.lab.yml exec -T inventory uv run python lab/seed/seed.py --database-url "postgresql://lab_admin:lab-postgres-local-pw@lab-postgres:5432/lab" --seed-history
	@echo "Waiting for gateway..."
	@for i in $$(seq 1 120); do \
		if curl -sf http://127.0.0.1:8080/healthz > /dev/null 2>&1; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for gateway"; docker compose --env-file .env -f infra/docker-compose.lab.yml logs --tail 80 gateway; exit 1; fi; \
		sleep 1; \
	done
	@echo "Lean lab stack is ready at http://127.0.0.1:8080."

lab-down:
	docker compose --env-file .env -f infra/docker-compose.lab.yml down

lab-smoke:
	uv run python scripts/lab_smoke.py

worker:
	uv run python -m agent.worker

run-offline-demo:
	uv run python scripts/demo_offline_investigator.py

doctor:
	@command -v python3 >/dev/null 2>&1 && python3 scripts/doctor.py || python scripts/doctor.py

demo-offline:
	uv run python scripts/demo_offline.py

demo-lab:
	uv run python scripts/demo_lab.py

demo-record:
	uv run python scripts/demo_record.py

test-all-offline:
	uv run python scripts/test_all_offline.py

test-agent:
	uv run pytest tests/test_agent_context.py tests/test_graph_state_and_steps.py tests/test_plan_step.py tests/test_conclude_and_finalize.py tests/test_investigator_loop_deterministic.py tests/test_worker_and_graph.py -v -m "not live"

test-hypothesis:
	uv run pytest tests/test_hypothesis_ledger.py tests/test_step_schema_v2.py tests/test_gate_and_outcomes.py tests/test_investigator_workflow_v2.py tests/test_finalize_v2_and_api.py tests/test_v2_loop_deterministic.py -v -m "not live"

test-proposal:
	uv run pytest tests/test_shared_plans.py tests/test_target_registry_and_reader.py tests/test_policy_validator.py tests/test_propose_node.py tests/test_plan_persistence.py tests/test_plan_review.py tests/test_proposal_e2e_deterministic.py -v -m "not lab and not live"

test-approval:
	uv run pytest tests/test_approval_and_interrupt.py tests/test_approval_service_pg.py tests/approval_adversarial/ -v -m "not lab and not live and not durability"

test-durability:
	uv run pytest tests/durability/ -v -m durability

demo-feature8:
	uv run python scripts/demo_feature8.py

test-broker:
	uv run pytest tests/test_broker_checks_and_loop.py tests/test_broker_db_pg.py tests/test_broker_dispatch.py tests/test_broker_reconcile.py tests/test_end_to_end_execution.py tests/broker_adversarial/ -v -m "not lab and not live and not durability"

test-broker-live:
	uv run pytest tests/test_broker_isolation.py tests/test_end_to_end_execution.py tests/durability/test_broker_crash_and_20_repeat.py -v -m "lab"

demo-feature9:
	uv run python scripts/demo_feature9.py

broker-up:
	docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.lab.yml -f infra/docker-compose.broker.yml --profile core --profile lab --profile broker up -d --build broker
	@echo "Waiting for broker to become healthy..."
	@for i in $$(seq 1 120); do \
		status=$$(docker inspect -f '{{.State.Health.Status}}' opspilot-broker-1 2>/dev/null || echo "missing"); \
		if [ "$$status" = "healthy" ]; then break; fi; \
		if [ $$i -eq 120 ]; then echo "Timed out waiting for broker (status=$$status)"; docker logs --tail 80 opspilot-broker-1; exit 1; fi; \
		sleep 1; \
	done
	@echo "Broker is healthy."

broker-logs:
	docker compose --env-file .env -f infra/docker-compose.yml -f infra/docker-compose.lab.yml -f infra/docker-compose.broker.yml logs -f broker

test-isolation:
	uv run pytest tests/test_broker_isolation.py tests/test_leakage.py -v -m lab -s

test-verifier:
	uv run pytest tests/test_verifier_criteria_and_evaluator.py tests/test_verifier_data_access.py tests/test_verifier_probe.py tests/test_verifier_db_pg.py tests/test_verifier_main.py tests/test_role_column_grants_pg.py tests/verifier_adversarial/ -v -m "not lab and not live"

test-verifier-live:
	uv run pytest tests/test_broker_isolation.py -k verifier -v -m lab -s
	uv run python scripts/prove_verifier_live.py

demo-feature10:
	uv run python scripts/demo_feature10.py

codespace-setup: install web-install

web-install:
	cd apps/web && npm install

web-dev:
	cd apps/web && npm run dev

web-test:
	cd apps/web && npm test

web-e2e:
	cd apps/web && npm run test:e2e

web-lint:
	cd apps/web && npm run lint

demo-feature11:
	uv run python scripts/demo_feature11.py

test-observability:
	uv run pytest -v -m "not live" \
		tests/test_observability_db_pg.py \
		tests/test_observability_tracer.py \
		tests/test_observability_leak_guard.py \
		tests/test_observability_cost.py \
		tests/test_observability_api.py \
		tests/test_run_report.py \
		tests/test_observability_adversarial.py

run-report:
	uv run python scripts/run_report.py $(ARGS)

measure-live:
	uv run python scripts/collect_observability_v1.py --live

eval-estimate:
	uv run python -m evals.runner --split dev --variants b0,b1,b2,agent --cases all --trials 1 --batch-id dev_round_1 --estimate-only
	uv run python -m evals.runner --split sealed --variants b2,agent --cases all --trials 3 --batch-id sealed_v1 --estimate-only

eval-dev:
	uv run python -m evals.runner --split dev --variants b0,b1,b2,agent --cases all --trials 1 --batch-id dev_round_1 --out-dir evals/results/dev_round_1 --yes
	uv run python -m evals.grade --batch dev_round_1 --out-dir evals/results/dev_round_1

eval-report:
	uv run python -m scripts.generate_eval_report
	uv run python -m scripts.verify_eval_claims

eval-sealed-verify:
	uv run python -c "from evals.manifest import load_manifest; m=load_manifest(); print('MANIFEST_OK:', m['manifest_sha256'], 'cases=', m['case_count'])"
	uv run python -c "from scripts.eval_sealed_run import verify_preregistration_and_tag; p=verify_preregistration_and_tag(); print('PREREG_OK:', p['tag'], p['manifest']['manifest_sha256'])"
	uv run python scripts/check_no_sealed_leak.py

test-eval-offline:
	uv run pytest -v tests/test_evals_cases.py tests/test_evals_runner.py tests/test_evals_grading.py tests/test_evals_robustness.py tests/test_evals_live_recovery.py tests/test_preregistration.py tests/test_eval_report.py tests/test_freeze_snapshots_sealed_mode.py tests/test_sealed_custody.py

eval-sealed-run:
	uv run python -m scripts.eval_sealed_run

eval-live-recovery:
	uv run python -m evals.live_recovery

test-adversarial:
	uv run pytest -v tests/test_adversarial_harness.py tests/test_access_control_matrix.py tests/test_approval_chain_attacks.py
	uv run python -m evals.adversarial.run --tier offline --split all

test-adversarial-live:
	uv run python -m evals.adversarial.run --tier live --split all

test-mutation:
	uv run pytest -v tests/test_mutation_detection.py

security-report:
	uv run python scripts/verify_security_claims.py
	uv run python scripts/check_container_hygiene.py || true
