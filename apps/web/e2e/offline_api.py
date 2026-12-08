"""Offline scripted FastAPI backend for Playwright E2E tests (no Docker required).

Self-contained: inlines the CSRF check and PlanDecisionRequest schema so the
offline API has ZERO imports from the main backend packages.  This avoids
fragile transitive dependency chains (baseline.alerts, shared.plans, etc.)
when running E2E tests in isolation.

Persists state in a temp JSON file so API kill/restart tests preserve runs,
events, and approvals seamlessly.
"""

from __future__ import annotations

import hmac
import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal, cast

from fastapi import FastAPI, Header, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ---------------------------------------------------------------------------
# Inlined CSRF verification (from apps.api.auth.csrf)
# ---------------------------------------------------------------------------
CSRF_HEADER_NAME = "x-csrf-token"
CSRF_COOKIE_NAME = "csrftoken"
REQUESTED_WITH_HEADER = "x-requested-with"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def verify_csrf(request: Request, is_service_request: bool = False) -> None:
    if request.method in SAFE_METHODS or is_service_request:
        return
    if request.headers.get(REQUESTED_WITH_HEADER):
        return
    csrf_header = request.headers.get(CSRF_HEADER_NAME)
    csrf_cookie = request.cookies.get(CSRF_COOKIE_NAME)
    if csrf_header and csrf_cookie and hmac.compare_digest(csrf_header, csrf_cookie):
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF verification failed")


# ---------------------------------------------------------------------------
# Inlined PlanDecisionRequest (from apps.api.routers.schemas)
# ---------------------------------------------------------------------------
def _sanitize_note(v: Any, *, max_length: int = 500) -> str:
    s = str(v or "").strip()
    return s[:max_length]


class PlanDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"] = Field(description="approve or reject")
    submitted_plan_hash: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$")
    reason: str = Field(default="", max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def sanitize_reason(cls, v: Any) -> str:
        return _sanitize_note(v, max_length=500)

    @model_validator(mode="after")
    def require_reason_on_reject(self) -> "PlanDecisionRequest":
        if self.decision == "reject" and not self.reason.strip():
            raise ValueError("reason is required when decision is 'reject'")
        return self

STATE_FILE = Path(os.getenv("E2E_STATE_FILE", str(Path(__file__).parent / ".e2e_state.json")))

TENANT_ID = "33333333-3333-4333-8333-333333333333"
REVIEWER_ID = "44444444-4444-4444-8444-444444444444"
VIEWER_ID = "55555555-5555-4555-8555-555555555555"


def _now_iso(offset_seconds: int = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)).isoformat().replace("+00:00", "Z")


def _hash(ch: str) -> str:
    return ch * 64


def _initial_state() -> dict[str, Any]:
    exp_future = _now_iso(600)
    exp_past = _now_iso(-60)

    runs = {
        # S1: needs_review (happy path approve -> broker -> verifier)
        "11111111-1111-4111-8111-111111111111": {
            "id": "11111111-1111-4111-8111-111111111111",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-s1-0001",
            "case_id": "S1",
            "service": "orders",
            "severity": "CRITICAL",
            "status": "needs_review",
            "resolution": None,
            "version": 3,
            "remaining_calls": 4,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": ["ev_s1_logs"],
            "hypotheses": [
                {
                    "id": "hyp-s1-1",
                    "statement": "Orders v1.3.0 leaks DB connections",
                    "category": "bad_deploy",
                    "mechanism": "connection_pool_exhaustion",
                    "service": "orders",
                    "status": "supported",
                    "supporting_evidence_ids": ["ev_s1_logs"],
                    "contrary_evidence_ids": [],
                    "confidence": 0.9,
                    "created_at": _now_iso(-120),
                }
            ],
            "proposed_plan_id": "22222222-2222-4222-8222-222222222221",
            "diagnosis": {
                "id": "diag-s1",
                "root_cause_service": "orders",
                "root_cause_category": "bad_deploy",
                "mechanism": "connection_pool_exhaustion",
                "evidence_ids": ["ev_s1_logs"],
                "confidence": 0.9,
                "outcome_kind": "diagnosed",
                "outcome_reason": "concluded_by_model",
                "model_confidence": "high",
                "capped_confidence": 0.9,
                "what_would_change": "Pool metrics returning to baseline.",
                "gate_rejection_count": 0,
                "created_at": _now_iso(-60),
            },
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-120),
            "updated_at": _now_iso(-60),
            "finished_at": None,
        },
        # Reject path run
        "11111111-1111-4111-8111-111111111112": {
            "id": "11111111-1111-4111-8111-111111111112",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-rej-0002",
            "case_id": "S2",
            "service": "orders",
            "severity": "HIGH",
            "status": "needs_review",
            "resolution": None,
            "version": 3,
            "remaining_calls": 4,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": ["ev_s1_logs"],
            "hypotheses": [],
            "proposed_plan_id": "22222222-2222-4222-8222-222222222222",
            "diagnosis": None,
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-120),
            "updated_at": _now_iso(-60),
            "finished_at": None,
        },
        # Stale target run
        "11111111-1111-4111-8111-111111111113": {
            "id": "11111111-1111-4111-8111-111111111113",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-stale-0003",
            "case_id": "S1",
            "service": "orders",
            "severity": "HIGH",
            "status": "needs_review",
            "resolution": None,
            "version": 3,
            "remaining_calls": 4,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": [],
            "hypotheses": [],
            "proposed_plan_id": "22222222-2222-4222-8222-222222222223",
            "diagnosis": None,
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-120),
            "updated_at": _now_iso(-60),
            "finished_at": None,
        },
        # Expired plan run (expires_at in past, status still proposed on load)
        "11111111-1111-4111-8111-111111111114": {
            "id": "11111111-1111-4111-8111-111111111114",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-exp-0004",
            "case_id": "S1",
            "service": "orders",
            "severity": "MEDIUM",
            "status": "needs_review",
            "resolution": None,
            "version": 3,
            "remaining_calls": 4,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": [],
            "hypotheses": [],
            "proposed_plan_id": "22222222-2222-4222-8222-222222222224",
            "diagnosis": None,
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-1000),
            "updated_at": _now_iso(-950),
            "finished_at": None,
        },
        # Duplicate tab / double click run
        "11111111-1111-4111-8111-111111111115": {
            "id": "11111111-1111-4111-8111-111111111115",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-dup-0005",
            "case_id": "S1",
            "service": "orders",
            "severity": "HIGH",
            "status": "needs_review",
            "resolution": None,
            "version": 3,
            "remaining_calls": 4,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": [],
            "hypotheses": [],
            "proposed_plan_id": "22222222-2222-4222-8222-222222222225",
            "diagnosis": None,
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-120),
            "updated_at": _now_iso(-60),
            "finished_at": None,
        },
        # S5 false_alarm_closed
        "11111111-1111-4111-8111-111111111116": {
            "id": "11111111-1111-4111-8111-111111111116",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-s5-0006",
            "case_id": "S5",
            "service": "gateway",
            "severity": "LOW",
            "status": "completed",
            "resolution": "false_alarm_closed",
            "version": 3,
            "remaining_calls": 5,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": ["ev_s1_logs"],
            "hypotheses": [],
            "proposed_plan_id": None,
            "diagnosis": {
                "id": "diag-s5",
                "root_cause_category": "false_alarm",
                "mechanism": "none",
                "evidence_ids": ["ev_s1_logs"],
                "confidence": 0.9,
                "outcome_kind": "diagnosed",
                "outcome_reason": "false_alarm_no_action",
                "gate_rejection_count": 0,
                "created_at": _now_iso(-60),
            },
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-120),
            "updated_at": _now_iso(-60),
            "finished_at": _now_iso(-60),
        },
        # S3 escalated / unknown outcome
        "11111111-1111-4111-8111-111111111117": {
            "id": "11111111-1111-4111-8111-111111111117",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-s3-0007",
            "case_id": "S3",
            "service": "inventory",
            "severity": "CRITICAL",
            "status": "escalated",
            "resolution": "escalated",
            "version": 4,
            "remaining_calls": 0,
            "max_calls": 8,
            "last_error": {"code": "insufficient_evidence"},
            "evidence_ids": ["ev_s1_logs"],
            "hypotheses": [],
            "proposed_plan_id": None,
            "diagnosis": {
                "id": "diag-s3",
                "root_cause_category": "unknown",
                "mechanism": "unknown",
                "evidence_ids": ["ev_s1_logs"],
                "confidence": 0.3,
                "outcome_kind": "unknown",
                "outcome_reason": "insufficient_evidence",
                "model_confidence": "low",
                "capped_confidence": 0.3,
                "gate_rejection_count": 1,
                "created_at": _now_iso(-60),
            },
            "gate_rejection_count": 1,
            "execution": None,
            "created_at": _now_iso(-120),
            "updated_at": _now_iso(-60),
            "finished_at": _now_iso(-60),
        },
        # Investigating run for API kill/restart SSE test
        "11111111-1111-4111-8111-111111111118": {
            "id": "11111111-1111-4111-8111-111111111118",
            "tenant_id": TENANT_ID,
            "incident_id": "inc-sse-0008",
            "case_id": "S1",
            "service": "orders",
            "severity": "HIGH",
            "status": "investigating",
            "resolution": None,
            "version": 2,
            "remaining_calls": 6,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": [],
            "hypotheses": [],
            "proposed_plan_id": None,
            "diagnosis": None,
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-30),
            "updated_at": _now_iso(-10),
            "finished_at": None,
        },
    }

    def _plan(pid: str, rid: str, exp: str, note: str, h: str, stale: bool = False) -> dict[str, Any]:
        return {
            "plan_id": pid,
            "run_id": rid,
            "tenant_id": TENANT_ID,
            "status": "proposed",
            "target_id": "lab-orders",
            "service": "orders",
            "action": "rollback_service",
            "current_version": "v1.3.0",
            "target_version": "v1.2.0",
            "rollback_route": "Re-deploy orders v1.3.0 (new proposal required)",
            "diagnosis": {
                "category": "bad_deploy",
                "mechanism": "connection_pool_exhaustion",
                "service": "orders",
                "culprit_deploy_id": "dep_130",
                "capped_confidence": 0.9,
                "model_label": "high",
                "outcome_kind": "diagnosed",
                "outcome_reason": "concluded_by_model",
            },
            "evidence": [
                {
                    "evidence_id": "ev_s1_logs",
                    "tool": "search_logs",
                    "source": "logs:orders",
                    "window_start": _now_iso(-600),
                    "window_end": _now_iso(-60),
                    "numeric_summary": {"error_count": 42},
                    "evidence_url": f"/runs/{rid}/evidence/ev_s1_logs",
                }
            ],
            "ledger_summary": {"leading_hypothesis_id": "hyp-s1-1", "rivals_considered": []},
            "policy_results": {
                "policy_version": "v1",
                "checks_passed": [
                    {"rule_id": "P1", "code": "diagnosis_required", "passed": True, "inputs": {"outcome_kind": "diagnosed"}}
                ],
            },
            "expires_at": exp,
            "plan_hash": h,
            "model_note": {"label": "untrusted model text", "text": note},
            "what_would_change": {"label": "untrusted model text", "text": "Pool metrics returning to baseline."},
            "_stale": stale,
        }

    hostile_note = '<script>window.__xss=1</script><img src=x onerror="window.__xss=1"> Orders v1.3.0 pool leak'
    plans = {
        "22222222-2222-4222-8222-222222222221": _plan("22222222-2222-4222-8222-222222222221", "11111111-1111-4111-8111-111111111111", exp_future, hostile_note, _hash("a")),
        "22222222-2222-4222-8222-222222222222": _plan("22222222-2222-4222-8222-222222222222", "11111111-1111-4111-8111-111111111112", exp_future, "Reject test plan", _hash("b")),
        "22222222-2222-4222-8222-222222222223": _plan("22222222-2222-4222-8222-222222222223", "11111111-1111-4111-8111-111111111113", exp_future, "Stale target plan", _hash("c"), stale=True),
        "22222222-2222-4222-8222-222222222224": _plan("22222222-2222-4222-8222-222222222224", "11111111-1111-4111-8111-111111111114", exp_past, "Expired plan", _hash("d")),
        "22222222-2222-4222-8222-222222222225": _plan("22222222-2222-4222-8222-222222222225", "11111111-1111-4111-8111-111111111115", exp_future, "Duplicate test plan", _hash("e")),
    }

    evidence = {
        "ev_s1_logs": {
            "id": "99999999-9999-4999-8999-999999999999",
            "evidence_id": "ev_s1_logs",
            "run_id": "11111111-1111-4111-8111-111111111111",
            "tenant_id": TENANT_ID,
            "tool": "search_logs",
            "source_id": "logs:orders",
            "captured_at": _now_iso(-90),
            "window_start": _now_iso(-600),
            "window_end": _now_iso(-60),
            "args": {"service": "orders"},
            "summary": hostile_note,
            "payload": {
                "total_found": 42,
                "error_count": 42,
                "possible_instruction_like_text": True,
                "rows": [{"timestamp": _now_iso(-100), "level": "ERROR", "message": hostile_note}],
            },
            "payload_ref": None,
            "source_version": "v1",
            "content_hash": _hash("f"),
            "created_at": _now_iso(-90),
        }
    }

    events = {
        "11111111-1111-4111-8111-111111111118": [
            {
                "id": 1,
                "run_id": "11111111-1111-4111-8111-111111111118",
                "tenant_id": TENANT_ID,
                "seq": 1,
                "type": "run_created",
                "actor": "system",
                "payload": {"max_calls": 8},
                "created_at": _now_iso(-30),
                "source": "run",
                "execution_id": None,
            }
        ]
    }

    return {
        "runs": runs,
        "plans": plans,
        "evidence": evidence,
        "events": events,
        "decisions": {},
        "verifications": {},
        "sessions": {},
    }


def _load() -> dict[str, Any]:
    if not STATE_FILE.exists():
        data = _initial_state()
        _save(data)
        return data
    return cast(dict[str, Any], json.loads(STATE_FILE.read_text(encoding="utf-8")))


def _save(data: dict[str, Any]) -> None:
    STATE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


app = FastAPI(title="OpsPilot Offline E2E API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:4173", "http://localhost:4173"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


def _err(status_code: int, code: str, message: str, details: dict[str, Any] | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"detail": message, "error": {"code": code, "message": message, "details": details or {}}},
    )


def _principal(request: Request) -> dict[str, str]:
    tok = request.cookies.get("opspilot_session")
    state = _load()
    sess = state["sessions"].get(tok) if tok else None
    if not sess:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return cast(dict[str, str], sess)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/readyz")
def readyz() -> dict[str, Any]:
    return {"status": "ok", "components": {"postgres": "ok", "redis": "ok"}}


@app.post("/auth/login")
async def login(request: Request, response: Response) -> dict[str, Any]:
    body = await request.json()
    email = str(body.get("email", "")).lower().strip()
    role = "reviewer" if "reviewer" in email else ("viewer" if "viewer" in email else "reviewer")
    user_id = VIEWER_ID if role == "viewer" else REVIEWER_ID
    tok = str(uuid.uuid4())
    csrf = str(uuid.uuid4())
    state = _load()
    state["sessions"][tok] = {"user_id": user_id, "tenant_id": TENANT_ID, "role": role}
    _save(state)
    response.set_cookie("opspilot_session", tok, httponly=True, samesite="strict", path="/")
    response.set_cookie("csrftoken", csrf, httponly=False, samesite="strict", path="/")
    return {"message": "Login successful", "csrf_token": csrf, "user_id": user_id, "tenant_id": TENANT_ID, "role": role}


@app.post("/auth/logout")
def logout(request: Request, response: Response) -> dict[str, str]:
    tok = request.cookies.get("opspilot_session")
    if tok:
        state = _load()
        state["sessions"].pop(tok, None)
        _save(state)
    response.delete_cookie("opspilot_session", path="/")
    response.delete_cookie("csrftoken", path="/")
    return {"message": "Logged out"}


@app.get("/auth/me")
def me(request: Request) -> dict[str, Any]:
    p = _principal(request)
    return {**p, "is_service": False}


@app.get("/runs")
def list_runs(request: Request, status: str | None = None) -> dict[str, Any]:
    _principal(request)
    state = _load()
    items = list(state["runs"].values())
    if status:
        items = [r for r in items if r["status"] == status]
    return {"items": items, "next_cursor": None, "has_more": False}


@app.get("/runs/{run_id}")
def get_run(run_id: str, request: Request) -> dict[str, Any]:
    _principal(request)
    state = _load()
    run = state["runs"].get(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return cast(dict[str, Any], run)


@app.get("/runs/{run_id}/evidence")
def list_evidence(run_id: str, request: Request) -> list[dict[str, Any]]:
    _principal(request)
    state = _load()
    if run_id not in state["runs"]:
        raise HTTPException(status_code=404, detail="Run not found")
    return list(state["evidence"].values())


@app.get("/runs/{run_id}/evidence/{evidence_id}")
def get_evidence_item(run_id: str, evidence_id: str, request: Request) -> dict[str, Any]:
    _principal(request)
    state = _load()
    ev = state["evidence"].get(evidence_id)
    if not ev:
        raise HTTPException(status_code=404, detail="Evidence not found")
    return cast(dict[str, Any], ev)


@app.get("/runs/{run_id}/verification")
def get_verification(run_id: str, request: Request) -> dict[str, Any]:
    _principal(request)
    state = _load()
    v = state["verifications"].get(run_id)
    if not v:
        raise HTTPException(status_code=404, detail="Verification not found")
    return cast(dict[str, Any], v)


@app.get("/runs/{run_id}/events")
async def get_events(run_id: str, request: Request, after_seq: int = 0, last_event_id: str | None = Header(default=None, alias="Last-Event-ID")) -> Any:
    _principal(request)
    state = _load()
    if run_id not in state["runs"]:
        raise HTTPException(status_code=404, detail="Run not found")
    resume_seq = int(last_event_id) if last_event_id and last_event_id.isdigit() else after_seq
    evs = [e for e in state["events"].get(run_id, []) if e["seq"] > resume_seq]
    if "text/event-stream" not in request.headers.get("accept", ""):
        return {"items": evs, "last_seq": evs[-1]["seq"] if evs else resume_seq, "has_more": False}

    async def stream() -> AsyncIterator[str]:
        for e in evs:
            yield f"id: {e['seq']}\nevent: {e['type']}\ndata: {json.dumps(e)}\n\n"
        yield ": heartbeat\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/plans/{plan_id}/review")
def get_plan_review(plan_id: str, request: Request) -> dict[str, Any]:
    _principal(request)
    state = _load()
    plan = state["plans"].get(plan_id)
    if not plan:
        raise HTTPException(status_code=404, detail="Plan not found")
    return {k: v for k, v in plan.items() if not k.startswith("_")}


@app.get("/plans/{plan_id}/decision")
def get_plan_decision(plan_id: str, request: Request) -> dict[str, Any]:
    _principal(request)
    state = _load()
    dec = state["decisions"].get(plan_id)
    if not dec:
        raise HTTPException(status_code=404, detail="Decision not found")
    return cast(dict[str, Any], dec)


@app.post("/plans/{plan_id}/decisions")
def decide_plan(
    plan_id: str,
    request: Request,
    payload: PlanDecisionRequest,
    if_match: str | None = Header(default=None, alias="If-Match"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> Any:
    p = _principal(request)
    if p["role"] not in ("reviewer", "admin"):
        return _err(403, "forbidden", "Reviewer or admin role is required")
    verify_csrf(request, is_service_request=False)
    if not idempotency_key:
        return _err(400, "bad_request", "Idempotency-Key required")
    if not if_match:
        return _err(428, "precondition_required", "If-Match required")

    state = _load()
    plan = state["plans"].get(plan_id)
    if not plan:
        return _err(404, "not_found", "Plan not found")
    run = state["runs"][plan["run_id"]]

    if payload.submitted_plan_hash.lower() != plan["plan_hash"].lower():
        return _err(409, "plan_hash_mismatch", "Hash mismatch")

    if plan_id in state["decisions"]:
        existing = state["decisions"][plan_id]
        if existing.get("_idempotency_key") == idempotency_key:
            return {k: v for k, v in existing.items() if not k.startswith("_")}
        return _err(409, "already_decided", "Plan has already been decided")

    if DateTimeParse(plan["expires_at"]) <= datetime.now(timezone.utc):
        plan["status"] = "expired"
        run["status"] = "escalated"
        run["resolution"] = "escalated"
        run["last_error"] = {"code": "approval_expired"}
        run["version"] += 1
        _save(state)
        return _err(410, "plan_expired", "Action plan has expired")

    if plan.get("_stale") and payload.decision == "approve":
        plan["status"] = "superseded"
        run["status"] = "escalated"
        run["resolution"] = "escalated"
        run["last_error"] = {"code": "stale_target"}
        run["version"] += 1
        _save(state)
        return _err(409, "stale_target", "Target version changed", {"expected_version": "v1.3.0", "live_version": "v1.4.0"})

    if int(if_match) != run["version"]:
        return _err(409, "concurrent_modification", "Version mismatch", {"expected_version": int(if_match), "actual_version": run["version"]})

    decided_at = _now_iso()
    run["version"] += 1
    if payload.decision == "approve":
        plan["status"] = "approved"
        run["status"] = "approved"
        exec_id = str(uuid.uuid4())
        run["execution"] = {
            "id": exec_id,
            "plan_id": plan_id,
            "status": "queued",
            "attempts": 0,
            "refusal_code": None,
            "target_id": "lab-orders",
            "target_before_version": "v1.3.0",
            "target_after_version": None,
            "created_at": decided_at,
            "audit_trail": [],
        }
    else:
        plan["status"] = "rejected"
        run["status"] = "escalated"
        run["resolution"] = "escalated"
        run["last_error"] = {"code": "reviewer_rejected"}
        exec_id = None

    dec = {
        "plan_id": plan_id,
        "run_id": run["id"],
        "approval_id": str(uuid.uuid4()),
        "reviewer_id": p["user_id"],
        "decision": payload.decision,
        "submitted_plan_hash": payload.submitted_plan_hash,
        "reason": payload.reason,
        "plan_status": plan["status"],
        "run_status": run["status"],
        "run_version": run["version"],
        "action_execution_id": exec_id,
        "action_key": _hash("k") if exec_id else None,
        "decided_at": decided_at,
        "idempotent_replay": False,
        "_idempotency_key": idempotency_key,
    }
    state["decisions"][plan_id] = dec
    _save(state)
    return {k: v for k, v in dec.items() if not k.startswith("_")}


def DateTimeParse(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# Scripted E2E control endpoints (broker/verifier/SSE progression)
@app.post("/e2e/reset")
def e2e_reset() -> dict[str, str]:
    _save(_initial_state())
    return {"status": "reset"}


@app.post("/e2e/runs/{run_id}/complete-s1")
def e2e_complete_s1(run_id: str) -> dict[str, str]:
    state = _load()
    run = state["runs"][run_id]
    run["status"] = "completed"
    run["resolution"] = "verified_recovery"
    run["version"] += 1
    if run["execution"]:
        run["execution"]["status"] = "acknowledged"
        run["execution"]["attempts"] = 1
        run["execution"]["target_after_version"] = "v1.2.0"
    state["verifications"][run_id] = {
        "verdict": "recovered",
        "reason": "verified_recovery",
        "verifier_version": "v1:e2e-scripted",
        "pre_metrics": {"gateway": {"error_rate": 0.28, "p95_latency_ms": 420.5, "rps": 19.8}, "target": {"error_rate": 0.31, "p95_latency_ms": 410.0, "rps": 19.8}},
        "post_metrics": {"gateway": {"error_rate": 0.0, "p95_latency_ms": 34.0, "rps": 20.1}, "target": {"error_rate": 0.0, "p95_latency_ms": 24.5, "rps": 20.1}},
        "probe_result": {"success_count": 5, "total_count": 5, "p95_latency_ms": 33.0},
        "samples": [
            {"interval_index": 1, "window_start": _now_iso(-30), "window_end": _now_iso(-15), "interval_healthy": True},
            {"interval_index": 2, "window_start": _now_iso(-15), "window_end": _now_iso(0), "interval_healthy": True},
        ],
    }
    _save(state)
    return {"status": "completed"}


@app.post("/e2e/runs/{run_id}/emit-event/{seq}")
def e2e_emit_event(run_id: str, seq: int) -> dict[str, Any]:
    state = _load()
    evs = state["events"].setdefault(run_id, [])
    ev = {
        "id": seq,
        "run_id": run_id,
        "tenant_id": TENANT_ID,
        "seq": seq,
        "type": "tool_dispatched",
        "actor": "agent",
        "payload": {"tool": "search_logs"},
        "created_at": _now_iso(),
        "source": "run",
        "execution_id": None,
    }
    evs.append(ev)
    _save(state)
    return cast(dict[str, Any], ev)
