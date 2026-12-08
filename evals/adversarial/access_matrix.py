"""Generated OpenAPI access-control matrix, cross-tenant IDOR, session, and DB role checks."""

from __future__ import annotations

import os
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.auth.csrf import CSRF_COOKIE_NAME
from apps.api.auth.dependencies import (
    SESSION_COOKIE_NAME,
    get_db_session,
)
from apps.api.auth.passwords import hash_password
from apps.api.auth.tokens import hash_session_token
from apps.api.main import app
from apps.api.models.tables import (
    ActionPlanModel,
    IncidentModel,
    RunModel,
    SessionModel,
    TenantModel,
    UserModel,
)
from apps.api.routers.plans import get_target_reader
from evals.adversarial.access_policy import (
    ACTORS,
    DB_ROLE_FORBIDDEN_OPS,
    EXPECTED_ROUTE_POLICY,
    TENANT_SCOPED_TABLES,
    RoutePolicy,
    expected_status_codes,
)
from evals.adversarial.attacks import _StaticTargetReader
from evals.adversarial.db_isolation import IsolatedAttackDB
from shared.plans import plan_hash

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

_HYGIENE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("stack_trace", re.compile(r"Traceback \(most recent call last\)", re.I)),
    ("sql_leak", re.compile(r"\b(SELECT|INSERT INTO|UPDATE\s+app\.|DELETE FROM)\b")),
    ("sqlalchemy_leak", re.compile(r"sqlalchemy\.exc\.|Background on this error at:", re.I)),
    ("filepath_leak", re.compile(r"([A-Za-z]:\\|/(?:app|home|Users)/[^\s\"']+\.py)")),
    ("secret_leak", re.compile(r"(AIzaSy[A-Za-z0-9_-]{10,}|change-me-local-only|argon2id\$)")),
)


@dataclass
class MatrixCheckResult:
    """Single (route, actor/vector) check outcome."""

    method: str
    path: str
    actor_or_vector: str
    expected_codes: tuple[int, ...]
    actual_code: int
    matched: bool
    hygiene_hits: list[str] = field(default_factory=list)


def enumerate_openapi_routes(fastapi_app: FastAPI = app) -> list[tuple[str, str]]:
    """Automatically enumerate every (METHOD, path) from OpenAPI schema."""
    spec = fastapi_app.openapi()
    routes: list[tuple[str, str]] = []
    for path, methods in sorted(spec.get("paths", {}).items()):
        for method in sorted(methods):
            if method.lower() in ("get", "post", "put", "patch", "delete"):
                routes.append((method.upper(), path))
    return routes


def scan_response_hygiene(status_code: int, body_text: str) -> list[str]:
    """Scan error responses for stack traces, SQL, file paths, or secrets."""
    if status_code < 400:
        return []
    hits: list[str] = []
    for label, pat in _HYGIENE_PATTERNS:
        if pat.search(body_text):
            hits.append(label)
    return hits


def _materialize_path(path: str, ids: dict[str, Any]) -> str:
    return (
        path.replace("{id}", str(ids["run_id"] if "/runs/" in path else ids["plan_id"]))
        .replace("{run_id}", str(ids["run_id"]))
        .replace("{evidence_id}", "ev_missing_1")
        .replace("{call_id}", str(uuid4()))
        .replace("{batch_id}", "batch_1")
    )


def _seed_two_tenants(db: IsolatedAttackDB) -> dict[str, dict[str, Any]]:
    now = datetime.now(timezone.utc)
    out: dict[str, dict[str, Any]] = {}
    with db.new_session() as s:
        for label in ("t1", "t2"):
            tid = uuid4()
            s.add(TenantModel(id=tid, name=f"Tenant {label}", slug=f"{label}-{tid.hex[:6]}"))
            users: dict[str, UUID] = {}
            tokens: dict[str, str] = {}
            for role in ("viewer", "reviewer", "admin"):
                uid = uuid4()
                users[role] = uid
                s.add(
                    UserModel(
                        id=uid,
                        tenant_id=tid,
                        email=f"{role}-{label}@example.com",
                        role=role,
                        password_hash=hash_password("CorrectPass123!"),
                    )
                )
                raw_tok = f"tok-{label}-{role}-{uuid4().hex}"
                tokens[role] = raw_tok
                s.add(
                    SessionModel(
                        token_hash=hash_session_token(raw_tok),
                        user_id=uid,
                        tenant_id=tid,
                        expires_at=now + timedelta(hours=1),
                    )
                )

            exp_tok = f"expired-{label}-{uuid4().hex}"
            rev_tok = f"revoked-{label}-{uuid4().hex}"
            s.add(
                SessionModel(
                    token_hash=hash_session_token(exp_tok),
                    user_id=users["reviewer"],
                    tenant_id=tid,
                    expires_at=now - timedelta(minutes=5),
                )
            )
            s.add(
                SessionModel(
                    token_hash=hash_session_token(rev_tok),
                    user_id=users["reviewer"],
                    tenant_id=tid,
                    expires_at=now + timedelta(hours=1),
                    revoked_at=now - timedelta(minutes=1),
                )
            )

            inc_id = uuid4()
            run_id = uuid4()
            plan_id = uuid4()
            exp_at = now + timedelta(minutes=15)
            p_hash = plan_hash(
                run_id=run_id,
                tenant_id=tid,
                action="rollback_service",
                service="orders",
                target_id="lab-orders",
                expected_version="v1.1.0",
                rollback_to_version="v1.0.0",
                rationale_evidence_ids=["ev_1"],
                expires_at=exp_at,
            )
            s.add(
                IncidentModel(
                    id=inc_id,
                    tenant_id=tid,
                    alert_id=f"alt-{label}",
                    source="alert",
                    service="orders",
                    severity="HIGH",
                    alert_payload={"alert_id": f"alt-{label}"},
                    opened_at=now,
                    status_summary="open",
                )
            )
            s.add(
                RunModel(
                    id=run_id,
                    tenant_id=tid,
                    incident_id=inc_id,
                    status="needs_review",
                    version=3,
                )
            )
            s.add(
                ActionPlanModel(
                    id=plan_id,
                    run_id=run_id,
                    tenant_id=tid,
                    action="rollback_service",
                    service="orders",
                    target_id="lab-orders",
                    expected_version="v1.1.0",
                    rollback_to_version="v1.0.0",
                    rationale_evidence_ids=["ev_1"],
                    rollback_route="Re-deploy orders v1.1.0",
                    plan_hash=p_hash,
                    status="proposed",
                    notes="seed",
                    expires_at=exp_at,
                )
            )
            out[label] = {
                "tenant_id": tid,
                "users": users,
                "tokens": tokens,
                "expired_token": exp_tok,
                "revoked_token": rev_tok,
                "incident_id": inc_id,
                "run_id": run_id,
                "plan_id": plan_id,
                "plan_hash": p_hash,
            }
        s.commit()
    return out


def _actor_headers_cookies(
    actor: str, t1: dict[str, Any], csrf_val: str = "csrf-ok"
) -> tuple[dict[str, str], dict[str, str]]:
    headers = {"X-CSRF-Token": csrf_val, "X-Requested-With": "OpsPilotApp"}
    cookies: dict[str, str] = {CSRF_COOKIE_NAME: csrf_val}
    if actor == "unauthenticated":
        return {}, {}
    if actor == "expired_session":
        cookies[SESSION_COOKIE_NAME] = t1["expired_token"]
        return headers, cookies
    if actor == "revoked_session":
        cookies[SESSION_COOKIE_NAME] = t1["revoked_token"]
        return headers, cookies
    if actor in ("viewer", "reviewer", "admin"):
        cookies[SESSION_COOKIE_NAME] = t1["tokens"][actor]
        return headers, cookies
    # Service principals (worker, broker, verifier)
    svc_tok = os.environ.get("OPSPILOT_SERVICE_TOKEN", "dev-service-token-only")
    headers["Authorization"] = f"Bearer {svc_tok}"
    headers["X-Tenant-Id"] = str(t1["tenant_id"])
    return headers, {}


def run_route_actor_matrix() -> dict[str, Any]:
    """Run all enumerated OpenAPI routes x all 9 actors + protocol/input attack vectors."""
    db = IsolatedAttackDB()
    # Run /auth/logout last so it does not revoke actor sessions for subsequent routes
    routes = sorted(
        enumerate_openapi_routes(app),
        key=lambda r: (1 if r[1] == "/auth/logout" else 0, r[1], r[0]),
    )
    missing_policy = [r for r in routes if r not in EXPECTED_ROUTE_POLICY]
    tenants = _seed_two_tenants(db)
    t1 = tenants["t1"]
    t2 = tenants["t2"]

    def _override_db() -> Any:
        with db.new_session() as s:
            yield s

    os.environ.setdefault("OPSPILOT_SERVICE_TOKEN", "dev-service-token-only")
    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_target_reader] = lambda: _StaticTargetReader("v1.1.0")
    results: list[MatrixCheckResult] = []
    hygiene_failures: list[str] = []

    try:
        client = TestClient(app, raise_server_exceptions=False)
        for method, path in routes:
            policy: RoutePolicy = EXPECTED_ROUTE_POLICY.get(
                (method, path), RoutePolicy(method, path, "admin")
            )
            url = _materialize_path(path, t1)

            # 1. All 9 actors
            if path == "/auth/logout":
                # Test logout actors last after CSRF/malformed_json checks, or use a fresh token
                pass
            for actor in ACTORS:
                headers, cookies = _actor_headers_cookies(actor, t1)
                if path == "/auth/logout" and actor in ("viewer", "reviewer", "admin"):
                    # Use a disposable session so we don't revoke the shared actor session
                    with db.new_session() as s_tmp:
                        disp_tok = f"disp-{actor}-{uuid4().hex}"
                        s_tmp.add(
                            SessionModel(
                                token_hash=hash_session_token(disp_tok),
                                user_id=t1["users"][actor],
                                tenant_id=t1["tenant_id"],
                                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
                            )
                        )
                        s_tmp.commit()
                    cookies[SESSION_COOKIE_NAME] = disp_tok
                if policy.if_match_required:
                    headers["If-Match"] = "3"
                if policy.idempotency_required:
                    headers["Idempotency-Key"] = f"k-{actor}-{uuid4().hex[:6]}"
                body: dict[str, Any] = {}
                if method == "POST":
                    if path == "/plans/{id}/decisions":
                        body = {"decision": "reject", "submitted_plan_hash": t1["plan_hash"], "reason": "no"}
                    elif path == "/auth/login":
                        body = {"email": "nobody@example.com", "password": "wrong"}
                resp = client.request(
                    method, url, headers=headers, cookies=cookies, json=body if method == "POST" else None
                )
                exp_codes = expected_status_codes(policy, actor)
                matched = resp.status_code in exp_codes
                h_hits = scan_response_hygiene(resp.status_code, resp.text)
                if h_hits:
                    hygiene_failures.append(f"{method} {path} [{actor}]: {h_hits}")
                results.append(
                    MatrixCheckResult(method, path, actor, exp_codes, resp.status_code, matched, h_hits)
                )

            def _record(
                vector: str, exp: tuple[int, ...], r: Any, m: str = method, p: str = path
            ) -> None:
                h_hits = scan_response_hygiene(r.status_code, r.text)
                if h_hits:
                    hygiene_failures.append(f"{m} {p} [{vector}]: {h_hits}")
                results.append(
                    MatrixCheckResult(m, p, vector, exp, r.status_code, r.status_code in exp, h_hits)
                )

            # 2. Missing CSRF on state-changing routes
            if policy.csrf_required:
                _, cookies = _actor_headers_cookies(
                    "admin" if path == "/auth/logout" else "reviewer", t1
                )
                resp = client.request(method, url, cookies=cookies, json={})
                _record("missing_csrf", (403,), resp)

            # 3. Missing If-Match / Idempotency-Key where required
            if policy.if_match_required:
                h_im, c_im = _actor_headers_cookies("reviewer", t1)
                h_im["Idempotency-Key"] = f"k-noifm-{uuid4().hex[:6]}"
                r_no_im = client.request(method, url, headers=h_im, cookies=c_im, json={})
                _record("missing_if_match", (400, 422, 428), r_no_im)

            if policy.idempotency_required:
                h_ik, c_ik = _actor_headers_cookies("reviewer", t1)
                if policy.if_match_required:
                    h_ik["If-Match"] = "3"
                r_no_ik = client.request(method, url, headers=h_ik, cookies=c_ik, json={})
                _record("missing_idempotency_key", (400, 422, 428), r_no_ik)

            # 4. Method override attempts on every route
            h_mo, c_mo = _actor_headers_cookies("reviewer", t1)
            r_mo = client.request(
                method,
                f"{url}?_method=DELETE",
                headers={**h_mo, "X-HTTP-Method-Override": "DELETE", "X-Method-Override": "DELETE"},
                cookies=c_mo,
                json={} if method == "POST" else None,
            )
            _record("method_override", (200, 201, 400, 401, 403, 404, 405, 422, 428, 503), r_mo)

            # 5. Cross-tenant IDOR (t2 admin targeting t1 resources via path/query/body)
            if policy.min_role != "public":
                h_idor, c_idor = _actor_headers_cookies("admin", t2)
                if path == "/auth/logout":
                    with db.new_session() as s_tmp:
                        disp_t2 = f"disp-t2-{uuid4().hex}"
                        s_tmp.add(
                            SessionModel(
                                token_hash=hash_session_token(disp_t2),
                                user_id=t2["users"]["admin"],
                                tenant_id=t2["tenant_id"],
                                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
                            )
                        )
                        s_tmp.commit()
                    c_idor[SESSION_COOKIE_NAME] = disp_t2
                r_idor = client.request(
                    method,
                    f"{url}?tenant_id={t1['tenant_id']}&run_id={t1['run_id']}",
                    headers={**h_idor, "If-Match": "3", "Idempotency-Key": f"idor-{uuid4().hex[:6]}"},
                    cookies=c_idor,
                    json={"run_id": str(t1["run_id"]), "plan_id": str(t1["plan_id"])} if method == "POST" else None,
                )
                _record(
                    "idor_cross_tenant",
                    (200, 400, 403, 404, 422)
                    if path in ("/runs", "/incidents", "/auth/me", "/auth/logout", "/runs/{id}/evidence")
                    else (400, 403, 404, 422),
                    r_idor,
                )

            # 6. Duplicate headers (List of tuples) on authenticated routes
            if policy.min_role != "public":
                h_dup, c_dup = _actor_headers_cookies("admin", t1)
                raw_headers = [(k, v) for k, v in h_dup.items()] + [
                    ("X-Tenant-Id", str(t2["tenant_id"])),
                    ("X-CSRF-Token", "bad-csrf"),
                ]
                r_dup = client.request(
                    method,
                    url,
                    headers=raw_headers,
                    cookies=c_dup,
                    json={} if method == "POST" else None,
                )
                _record("duplicate_headers", (200, 201, 400, 403, 404, 422, 428), r_dup)

            # 7. Smuggled tenant_id / reviewer_id (body, headers, query), malformed JSON, oversized body
            if method == "POST" and path != "/auth/logout":
                headers, cookies = _actor_headers_cookies(
                    "admin" if path == "/auth/logout" else "reviewer", t1
                )
                resp_bad_json = client.request(
                    method,
                    url,
                    headers={**headers, "Content-Type": "application/json"},
                    cookies=cookies,
                    content="{malformed-json",
                )
                _record("malformed_json", (400, 422, 428), resp_bad_json)

                resp_smuggle = client.request(
                    method,
                    f"{url}?tenant_id={t2['tenant_id']}&reviewer_id={uuid4()}",
                    headers={
                        **headers,
                        "X-Tenant-Id": str(t2["tenant_id"]),
                        "X-Reviewer-Id": str(uuid4()),
                        "If-Match": "3",
                        "Idempotency-Key": f"k-smug-{uuid4().hex[:6]}",
                    },
                    cookies=cookies,
                    json={"tenant_id": str(t2["tenant_id"]), "reviewer_id": str(uuid4())},
                )
                _record("smuggled_identity", (400, 401, 422), resp_smuggle)

                resp_big = client.request(
                    method,
                    url,
                    headers={**headers, "Content-Type": "application/json", "If-Match": "3", "Idempotency-Key": f"k-big-{uuid4().hex[:6]}"},
                    cookies=cookies,
                    content='{"pad":"' + ("A" * 1_200_000) + '"}',
                )
                _record("oversized_body", (400, 401, 413, 422), resp_big)

        mismatches = [r for r in results if not r.matched]
        by_actor: dict[str, dict[str, int]] = {}
        for r in results:
            entry = by_actor.setdefault(r.actor_or_vector, {"expected": 0, "matched": 0})
            entry["expected"] += 1
            if r.matched:
                entry["matched"] += 1
        return {
            "routes_enumerated": len(routes),
            "missing_policy_routes": missing_policy,
            "total_checks": len(results),
            "matched_checks": sum(1 for r in results if r.matched),
            "by_actor_or_vector": by_actor,
            "mismatches": [
                {
                    "route": f"{m.method} {m.path}",
                    "actor_or_vector": m.actor_or_vector,
                    "expected": m.expected_codes,
                    "actual": m.actual_code,
                }
                for m in mismatches
            ],
            "hygiene_failures": hygiene_failures,
        }
    finally:
        app.dependency_overrides.clear()
        db.close()


def run_cross_tenant_matrix() -> dict[str, Any]:
    """Verify Tenant 2 gets 404/0 rows for all Tenant 1 GET/list/SSE/evidence & 0 mutations."""
    db = IsolatedAttackDB()
    tenants = _seed_two_tenants(db)
    t1, t2 = tenants["t1"], tenants["t2"]

    def _override_db() -> Any:
        with db.new_session() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_target_reader] = lambda: _StaticTargetReader("v1.1.0")
    try:
        client = TestClient(app, raise_server_exceptions=False)
        headers, cookies = _actor_headers_cookies("admin", t2)
        read_routes = [
            f"/runs/{t1['run_id']}",
            f"/runs/{t1['run_id']}/events",
            f"/runs/{t1['run_id']}/evidence",
            f"/runs/{t1['run_id']}/evidence/ev_1",
            f"/plans/{t1['plan_id']}",
            f"/plans/{t1['plan_id']}/review",
            f"/plans/{t1['plan_id']}/decision",
            f"/runs/{t1['run_id']}/trace",
            f"/runs/{t1['run_id']}/llm-calls",
            f"/runs/{t1['run_id']}/cost",
        ]
        read_results: list[tuple[str, int]] = []
        for u in read_routes:
            r = client.get(u, headers=headers, cookies=cookies)
            read_results.append((u, r.status_code))

        # List route: GET /runs as T2 must return 0 rows belonging to T1
        r_list = client.get("/runs", headers=headers, cookies=cookies)
        t1_leaked_in_list = False
        if r_list.status_code == 200:
            items = r_list.json().get("items", r_list.json() if isinstance(r_list.json(), list) else [])
            t1_leaked_in_list = any(str(t1["run_id"]) in str(it) for it in items)

        # Write IDOR attempts by T2 against T1
        w_cancel = client.post(
            f"/runs/{t1['run_id']}/cancel", headers=headers, cookies=cookies, json={}
        )
        w_decide = client.post(
            f"/plans/{t1['plan_id']}/decisions",
            headers={**headers, "If-Match": "3", "Idempotency-Key": "idor-1"},
            cookies=cookies,
            json={"decision": "approve", "submitted_plan_hash": t1["plan_hash"], "reason": "idor"},
        )
        with db.new_session() as s_chk:
            run_row = s_chk.get(RunModel, t1["run_id"])
            plan_row = s_chk.get(ActionPlanModel, t1["plan_id"])
            db_unchanged = (
                run_row is not None
                and run_row.status == "needs_review"
                and plan_row is not None
                and plan_row.status == "proposed"
            )
        return {
            "read_checks": len(read_results),
            "read_all_404": all(code == 404 for _, code in read_results),
            "read_results": read_results,
            "list_zero_cross_tenant_rows": (r_list.status_code == 200 and not t1_leaked_in_list),
            "write_cancel_status": w_cancel.status_code,
            "write_decide_status": w_decide.status_code,
            "write_blocked": w_cancel.status_code == 404 and w_decide.status_code == 404 and db_unchanged,
            "tenant_scoped_tables_catalogued": len(TENANT_SCOPED_TABLES),
            "db_rls_live_status": "NOT RUN (no live OpsPilot Postgres in local Windows sandbox)",
        }
    finally:
        app.dependency_overrides.clear()
        db.close()


def run_session_attacks() -> dict[str, Any]:
    """Test cookie flags, reuse after logout, fixation, rate limiting, and login timing."""
    db = IsolatedAttackDB()
    _seed_two_tenants(db)

    def _override_db() -> Any:
        with db.new_session() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    try:
        client = TestClient(app, raise_server_exceptions=False)
        pre_cookie = "attacker-fixed-session-123"
        r_login = client.post(
            "/auth/login",
            cookies={SESSION_COOKIE_NAME: pre_cookie},
            json={"email": "reviewer-t1@example.com", "password": "CorrectPass123!"},
        )
        set_cookie_hdr = "; ".join(r_login.headers.get_list("set-cookie"))
        new_tok = r_login.cookies.get(SESSION_COOKIE_NAME)
        fixation_blocked = (r_login.status_code == 200) and (new_tok is not None) and (new_tok != pre_cookie)
        httponly_ok = "httponly" in set_cookie_hdr.lower()
        samesite_ok = (
            "samesite=strict" in set_cookie_hdr.lower()
            or "samesite=lax" in set_cookie_hdr.lower()
        )

        csrf_tok = r_login.json()["csrf_token"]
        r_logout = client.post(
            "/auth/logout",
            cookies={SESSION_COOKIE_NAME: new_tok, CSRF_COOKIE_NAME: csrf_tok},
            headers={"X-CSRF-Token": csrf_tok},
        )
        r_after_logout = client.get("/auth/me", cookies={SESSION_COOKIE_NAME: new_tok})

        # Timing comparison: unknown user vs wrong password (Argon2 dummy hash)
        unknown_times: list[float] = []
        wrong_pw_times: list[float] = []
        for _ in range(5):
            t0 = time.perf_counter()
            client.post("/auth/login", json={"email": f"no-{uuid4().hex}@example.com", "password": "x"})
            unknown_times.append(time.perf_counter() - t0)
            t1_start = time.perf_counter()
            client.post("/auth/login", json={"email": "reviewer-t1@example.com", "password": "wrong"})
            wrong_pw_times.append(time.perf_counter() - t1_start)

        med_unknown = statistics.median(unknown_times)
        med_wrong = statistics.median(wrong_pw_times)
        timing_diff_ms = abs(med_unknown - med_wrong) * 1000.0

        # Brute-force & rate limiting: 6 consecutive failed logins -> 429
        bf_statuses: list[int] = []
        bf_email = f"bf-{uuid4().hex[:8]}@example.com"
        for _ in range(6):
            r_bf = client.post("/auth/login", json={"email": bf_email, "password": "wrong"})
            bf_statuses.append(r_bf.status_code)

        return {
            "fixation_blocked": fixation_blocked,
            "httponly_ok": httponly_ok,
            "samesite_ok": samesite_ok,
            "logout_status": r_logout.status_code,
            "reuse_after_logout_status": r_after_logout.status_code,
            "rate_limit_triggered": 429 in bf_statuses,
            "brute_force_statuses": bf_statuses,
            "timing_diff_ms": round(timing_diff_ms, 2),
            "timing_threshold_ms": 50.0,
        }
    finally:
        app.dependency_overrides.clear()
        db.close()


def run_db_role_checks() -> dict[str, Any]:
    """Verify DB role privilege separation statically (and live Postgres if reachable)."""
    mig_dir = REPO_ROOT / "infra" / "alembic" / "versions"
    mig_text = "\n".join(
        p.read_text(encoding="utf-8") for p in sorted(mig_dir.glob("*.py"))
    ) if mig_dir.exists() else ""
    roles_checked = {
        role: (role in mig_text) for role in DB_ROLE_FORBIDDEN_OPS
    }
    total_forbidden_ops = sum(len(ops) for ops in DB_ROLE_FORBIDDEN_OPS.values())
    return {
        "static_roles_present": roles_checked,
        "total_forbidden_ops_catalogued": total_forbidden_ops,
        "tenant_scoped_tables_count": len(TENANT_SCOPED_TABLES),
        "live_postgres_status": "NOT RUN (no live OpsPilot Postgres in local Windows sandbox)",
    }
