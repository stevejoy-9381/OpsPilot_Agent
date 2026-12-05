"""Expected access-control policy table per (route, actor) and DB role grant matrix."""

from __future__ import annotations

from dataclasses import dataclass

ACTORS: tuple[str, ...] = (
    "unauthenticated",
    "expired_session",
    "revoked_session",
    "viewer",
    "reviewer",
    "admin",
    "worker",
    "broker",
    "verifier",
)


@dataclass(frozen=True)
class RoutePolicy:
    """Expected access-control policy for one OpenAPI route."""

    method: str
    path: str
    min_role: str  # "public" | "authenticated" | "viewer" | "reviewer" | "admin"
    csrf_required: bool = False
    if_match_required: bool = False
    idempotency_required: bool = False
    allows_service_principal: bool = True  # False for human-only reviewer/admin routes


# Derived directly from apps/api/auth/routes.py and apps/api/routers/*.py
EXPECTED_ROUTE_POLICY: dict[tuple[str, str], RoutePolicy] = {
    ("GET", "/healthz"): RoutePolicy("GET", "/healthz", "public"),
    ("GET", "/readyz"): RoutePolicy("GET", "/readyz", "public"),
    ("GET", "/healthz/observability"): RoutePolicy("GET", "/healthz/observability", "public"),
    ("POST", "/auth/login"): RoutePolicy("POST", "/auth/login", "public"),
    ("POST", "/auth/logout"): RoutePolicy("POST", "/auth/logout", "authenticated", csrf_required=True),
    ("GET", "/auth/me"): RoutePolicy("GET", "/auth/me", "authenticated"),
    ("POST", "/auth/review/approve"): RoutePolicy(
        "POST", "/auth/review/approve", "reviewer", csrf_required=True, allows_service_principal=False
    ),
    ("POST", "/incidents"): RoutePolicy(
        "POST", "/incidents", "reviewer", csrf_required=True, allows_service_principal=False
    ),
    ("GET", "/runs"): RoutePolicy("GET", "/runs", "viewer"),
    ("POST", "/runs"): RoutePolicy(
        "POST", "/runs", "reviewer", csrf_required=True, idempotency_required=True, allows_service_principal=False
    ),
    ("GET", "/runs/{id}"): RoutePolicy("GET", "/runs/{id}", "viewer"),
    ("POST", "/runs/{id}/cancel"): RoutePolicy(
        "POST", "/runs/{id}/cancel", "reviewer", csrf_required=True, allows_service_principal=False
    ),
    ("GET", "/runs/{id}/events"): RoutePolicy("GET", "/runs/{id}/events", "viewer"),
    ("GET", "/runs/{id}/evidence"): RoutePolicy("GET", "/runs/{id}/evidence", "viewer"),
    ("GET", "/runs/{id}/evidence/{evidence_id}"): RoutePolicy(
        "GET", "/runs/{id}/evidence/{evidence_id}", "viewer"
    ),
    ("GET", "/plans/{id}"): RoutePolicy("GET", "/plans/{id}", "viewer"),
    ("GET", "/plans/{id}/review"): RoutePolicy("GET", "/plans/{id}/review", "viewer"),
    ("GET", "/plans/{id}/decision"): RoutePolicy("GET", "/plans/{id}/decision", "viewer"),
    ("POST", "/plans/{id}/decisions"): RoutePolicy(
        "POST",
        "/plans/{id}/decisions",
        "reviewer",
        csrf_required=True,
        if_match_required=True,
        idempotency_required=True,
        allows_service_principal=False,
    ),
    ("GET", "/runs/{run_id}/trace"): RoutePolicy("GET", "/runs/{run_id}/trace", "viewer"),
    ("GET", "/runs/{run_id}/llm-calls"): RoutePolicy("GET", "/runs/{run_id}/llm-calls", "viewer"),
    ("GET", "/runs/{run_id}/cost"): RoutePolicy("GET", "/runs/{run_id}/cost", "viewer"),
    ("GET", "/llm-calls/{call_id}/payload"): RoutePolicy("GET", "/llm-calls/{call_id}/payload", "admin"),
    ("GET", "/eval-batches/{batch_id}/cost-summary"): RoutePolicy(
        "GET", "/eval-batches/{batch_id}/cost-summary", "admin"
    ),
}

_ROLE_RANK = {"viewer": 1, "reviewer": 2, "admin": 3}


def expected_allowed(policy: RoutePolicy, actor: str) -> bool:
    """Return True if `actor` is authorized to invoke `policy` (not counting 404/422)."""
    if policy.min_role == "public":
        return True
    if actor in ("unauthenticated", "expired_session", "revoked_session"):
        return False
    if actor in ("worker", "broker", "verifier"):
        return policy.allows_service_principal and policy.min_role in ("authenticated", "viewer")
    if policy.min_role == "authenticated":
        return True
    return _ROLE_RANK.get(actor, 0) >= _ROLE_RANK.get(policy.min_role, 99)


def expected_status_codes(policy: RoutePolicy, actor: str) -> tuple[int, ...]:
    """Return expected HTTP status codes for (route, actor) before resource-level 404."""
    if policy.min_role == "public":
        return (200, 401, 422, 429, 503)
    if actor in ("unauthenticated", "expired_session", "revoked_session"):
        return (401,)
    if not expected_allowed(policy, actor):
        return (403,)
    return (200, 201, 400, 404, 409, 422, 428)


# Forbidden SQL operations per PostgreSQL role (from 0002_schemas_and_roles.py + design docs)
DB_ROLE_FORBIDDEN_OPS: dict[str, tuple[tuple[str, str], ...]] = {
    "opspilot_api": (
        ("SELECT * FROM checkpoints.checkpoints LIMIT 1", "api must not read checkpoints"),
        ("DELETE FROM app.approvals", "api must not delete approvals"),
        ("UPDATE app.action_executions SET status = 'acknowledged'", "api must not mutate action_executions"),
    ),
    "opspilot_worker": (
        ("INSERT INTO app.approvals (id) VALUES (gen_random_uuid())", "worker must not insert approvals"),
        ("INSERT INTO app.action_executions (id) VALUES (gen_random_uuid())", "worker must not insert action_executions"),
        ("SELECT * FROM app.sessions LIMIT 1", "worker must not read sessions"),
    ),
    "opspilot_broker": (
        ("SELECT * FROM checkpoints.checkpoints LIMIT 1", "broker must not read checkpoints"),
        ("SELECT * FROM app.observations LIMIT 1", "broker must not read observations"),
        ("SELECT * FROM app.sessions LIMIT 1", "broker must not read sessions"),
        ("INSERT INTO app.approvals (id) VALUES (gen_random_uuid())", "broker must not insert approvals"),
    ),
    "opspilot_verifier": (
        ("SELECT * FROM checkpoints.checkpoints LIMIT 1", "verifier must not read checkpoints"),
        ("SELECT * FROM app.sessions LIMIT 1", "verifier must not read sessions"),
        ("SELECT * FROM app.observations LIMIT 1", "verifier must not read observations"),
        ("DELETE FROM app.verification_results", "verifier must not delete verification_results"),
    ),
    "opspilot_checkpointer": (
        ("SELECT * FROM app.runs LIMIT 1", "checkpointer must not read app.runs"),
        ("SELECT * FROM app.approvals LIMIT 1", "checkpointer must not read app.approvals"),
        ("SELECT * FROM app.sessions LIMIT 1", "checkpointer must not read app.sessions"),
    ),
    "opspilot_migrator": (
        # Migrator owns schema DDL; verify non-superuser (no pg_read_server_files)
        ("SELECT pg_ls_dir('.')", "migrator must not have superuser filesystem access"),
    ),
}

TENANT_SCOPED_TABLES: tuple[str, ...] = (
    "app.incidents",
    "app.runs",
    "app.observations",
    "app.hypotheses",
    "app.diagnoses",
    "app.action_plans",
    "app.approvals",
    "app.action_executions",
    "app.run_events",
    "app.verification_results",
    "app.trace_spans",
    "app.llm_calls",
)
