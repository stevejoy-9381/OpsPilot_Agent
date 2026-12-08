# GitHub Profile & Repository Metadata

## Repository Description (< 350 chars)
Bounded LLM incident-investigation and human-approved remediation prototype in a synthetic 3-service Docker Compose lab. Uses LangGraph, PostgreSQL RLS, an isolated execution broker, and an independent recovery verifier. (199 chars)

## Topics
`langgraph`, `fastapi`, `postgresql`, `row-level-security`, `docker-compose`, `opentelemetry`, `react`, `typescript`, `incident-response`, `ai-safety`, `synthetic-lab`, `llm-evaluation`

## Pinned-Repo Blurb
OpsPilot investigates simulated microservice incidents in a synthetic lab while keeping every state change deterministic: human `plan_hash` approval, an isolated broker (`B1`–`B10` + `action_key` CAS), and an independent recovery verifier.

## About This Project
OpsPilot is a portfolio and research prototype built around a synthetic 3-service Docker Compose lab (`gateway`, `orders`, `inventory`). An LLM investigator (`agent/graph/`) chooses bounded read-only telemetry queries, tracks competing hypotheses, and proposes a structured plan, while deterministic code enforces policy (`P1`–`P12`), transactional human approval (`ApprovalService.decide()`), isolated execution (`broker/`), and post-action health verification (`verifier/`). Offline adversarial suites blocked `34/34` core attacks and `73/73` content injections (`0` unsafe effects); the `20`-case sealed evaluation (`sealed_v1`) and live Codespaces durability runs remain `NOT RUN`.
