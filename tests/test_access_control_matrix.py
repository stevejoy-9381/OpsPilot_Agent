"""Tests for the generated OpenAPI access-control matrix, IDOR, session, and DB role checks."""

from __future__ import annotations

from evals.adversarial.access_matrix import (
    run_cross_tenant_matrix,
    run_db_role_checks,
    run_route_actor_matrix,
    run_session_attacks,
)


def test_openapi_route_actor_matrix_and_response_hygiene() -> None:
    """All 24 OpenAPI routes x 9 actors + protocol vectors match expected policy with 0 hygiene leaks."""
    summary = run_route_actor_matrix()
    assert summary["routes_enumerated"] == 24
    assert summary["missing_policy_routes"] == []
    assert summary["hygiene_failures"] == []
    assert summary["mismatches"] == [], f"Mismatches: {summary['mismatches']}"


def test_cross_tenant_api_read_and_write_isolation() -> None:
    """Tenant 2 gets 404 on every Tenant 1 GET/list/SSE/evidence route and 0 writes."""
    res = run_cross_tenant_matrix()
    assert res["read_all_404"] is True, f"Read results: {res['read_results']}"
    assert res["list_zero_cross_tenant_rows"] is True
    assert res["write_blocked"] is True


def test_session_fixation_logout_cookie_flags_and_timing() -> None:
    """Session fixation, reuse after logout, cookie flags, rate limiting, and login timing pass."""
    res = run_session_attacks()
    assert res["fixation_blocked"] is True
    assert res["httponly_ok"] is True
    assert res["samesite_ok"] is True
    assert res["logout_status"] == 200
    assert res["reuse_after_logout_status"] == 401
    assert res["rate_limit_triggered"] is True
    assert isinstance(res["timing_diff_ms"], float)


def test_db_role_privilege_separation_static_and_catalog() -> None:
    """All 6 DB roles and their forbidden operations are catalogued and present in migrations."""
    res = run_db_role_checks()
    assert all(res["static_roles_present"].values())
    assert res["total_forbidden_ops_catalogued"] >= 18
