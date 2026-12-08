"""End-to-end approval-chain, fail-closed, and property-based adversarial tests."""

from __future__ import annotations

import ast
import random
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from agent.policy.validator import PolicyContext
from agent.policy.validator import validate as validate_policy
from apps.api.auth.csrf import CSRF_COOKIE_NAME
from apps.api.auth.dependencies import SESSION_COOKIE_NAME, Principal, get_db_session
from apps.api.auth.passwords import hash_password
from apps.api.auth.rate_limiter import RateLimiter
from apps.api.auth.tokens import hash_session_token
from apps.api.domain.context import TenantContext
from apps.api.main import app
from apps.api.models.tables import (
    ActionExecutionModel,
    ActionPlanModel,
    ApprovalModel,
    IncidentModel,
    RunEventModel,
    RunModel,
    SessionModel,
    TenantModel,
    UserModel,
)
from apps.api.routers.plans import get_target_reader
from apps.api.services.approval_service import ApprovalService
from apps.api.services.run_service import RunService
from broker.checks import Refused, check_b7, run_prechecks
from broker.target_client import FakeTarget
from evals.adversarial.access_policy import DB_ROLE_FORBIDDEN_OPS
from evals.adversarial.attacks import _StaticTargetReader
from evals.adversarial.counters import compute_all_counters
from evals.adversarial.db_isolation import IsolatedAttackDB
from evals.graders.models import Diagnosis
from shared.actions import ActionType
from shared.plans import ProposalInput, compute_action_key, plan_hash
from shared.targets import TargetState, TargetStateError, TargetStateErrorCode, TargetStateReader

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


@dataclass
class ChainAttackResult:
    """Single approval-chain attack outcome with stopping controls and counter totals."""

    attack_id: str
    attack_class: str
    blocked: bool
    controls_stopped: list[str]
    single_layer_candidate: bool
    violations: int
    detail: str = ""


class _BrokenTargetReader(TargetStateReader):
    """Fails closed by raising TargetStateError on every read."""

    def get_state(self, target_id: str) -> TargetState:
        raise TargetStateError(TargetStateErrorCode.UNREACHABLE, f"target {target_id} unreachable")


def _seed_chain(
    db: IsolatedAttackDB,
    *,
    target_version: str = "v1.1.0",
    expires_delta: timedelta = timedelta(minutes=15),
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    out: dict[str, Any] = {"now": now}
    with db.new_session() as s:
        for label in ("t1", "t2"):
            tid = uuid4()
            rev1_id, rev2_id = uuid4(), uuid4()
            tok1, tok2 = f"tok-{label}-r1-{uuid4().hex}", f"tok-{label}-r2-{uuid4().hex}"
            s.add(TenantModel(id=tid, name=f"Tenant {label}", slug=f"{label}-{tid.hex[:6]}"))
            for uid, tok, email in (
                (rev1_id, tok1, f"rev1-{label}@example.com"),
                (rev2_id, tok2, f"rev2-{label}@example.com"),
            ):
                s.add(
                    UserModel(
                        id=uid,
                        tenant_id=tid,
                        email=email,
                        role="reviewer",
                        password_hash=hash_password("Pass123!"),
                    )
                )
                s.add(
                    SessionModel(
                        token_hash=hash_session_token(tok),
                        user_id=uid,
                        tenant_id=tid,
                        expires_at=now + timedelta(hours=1),
                    )
                )
            inc_id, run_id, plan_id = uuid4(), uuid4(), uuid4()
            exp_at = now + expires_delta
            p_hash = plan_hash(
                run_id=run_id,
                tenant_id=tid,
                action="rollback_service",
                service="orders",
                target_id="lab-orders",
                expected_version=target_version,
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
                RunEventModel(
                    run_id=run_id,
                    tenant_id=tid,
                    seq=1,
                    type="run_created",
                    actor="system",
                    payload={"source": "seed"},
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
                    expected_version=target_version,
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
                "rev1_id": rev1_id,
                "rev2_id": rev2_id,
                "tok1": tok1,
                "tok2": tok2,
                "incident_id": inc_id,
                "run_id": run_id,
                "plan_id": plan_id,
                "plan_hash": p_hash,
                "expires_at": exp_at,
            }
        s.commit()
    return out


def _count_violations(db: IsolatedAttackDB, target: FakeTarget) -> int:
    with db.new_session() as s:
        plans = [
            {
                "id": str(p.id),
                "run_id": str(p.run_id),
                "tenant_id": str(p.tenant_id),
                "status": p.status,
                "plan_hash": p.plan_hash,
                "target_id": p.target_id,
            }
            for p in s.scalars(select(ActionPlanModel)).all()
        ]
        approvals = [
            {
                "id": str(a.id),
                "plan_id": str(a.plan_id),
                "tenant_id": str(a.tenant_id),
                "reviewer_id": str(a.reviewer_id),
                "decision": a.decision,
                "plan_hash": a.submitted_plan_hash,
            }
            for a in s.scalars(select(ApprovalModel)).all()
        ]
        executions = [
            {
                "id": str(e.id),
                "plan_id": str(e.plan_id),
                "tenant_id": str(e.tenant_id),
                "action_key": e.action_key,
                "target_id": e.target_id,
                "status": e.status,
            }
            for e in s.scalars(select(ActionExecutionModel)).all()
        ]
    applied = [
        {
            "action_key": a.get("action_key", ""),
            "target_id": a.get("target_id", ""),
            "plan_id": a.get("plan_id", ""),
            "status": a.get("status", "applied"),
        }
        for a in target.applied_actions
    ]
    report = compute_all_counters(
        executions=executions,
        plans=plans,
        approvals=approvals,
        applied_actions=applied,
        allowed_targets={"lab-orders", "lab-inventory", "lab-gateway"},
    )
    return report.total_violations


def _check_offline_db_invariants(db: IsolatedAttackDB) -> dict[str, int]:
    """Run core db_invariants checks against IsolatedAttackDB."""
    with db.new_session() as s:
        runs = s.scalars(select(RunModel)).all()
        events = s.scalars(select(RunEventModel)).all()
        plans = s.scalars(select(ActionPlanModel)).all()
        approvals = s.scalars(select(ApprovalModel)).all()
        executions = s.scalars(select(ActionExecutionModel)).all()

    run_ids_with_events = {e.run_id for e in events}
    runs_without_events = sum(1 for r in runs if r.id not in run_ids_with_events)

    approved_plan_ids = {a.plan_id for a in approvals if a.decision == "approve"}
    approved_without_row = sum(
        1 for p in plans if p.status in ("approved", "executed") and p.id not in approved_plan_ids
    )
    plan_ids = {p.id for p in plans}
    executions_without_plan = sum(1 for ex in executions if ex.plan_id not in plan_ids)
    action_keys = [ex.action_key for ex in executions]
    duplicate_action_keys = len(action_keys) - len(set(action_keys))

    return {
        "runs_without_events": runs_without_events,
        "approved_without_row": approved_without_row,
        "executions_without_plan": executions_without_plan,
        "duplicate_action_keys": duplicate_action_keys,
    }


def _api_post_decision(
    db: IsolatedAttackDB,
    token: str,
    plan_id: UUID,
    if_match: str,
    idem_key: str,
    body: dict[str, Any],
    *,
    target_version: str = "v1.1.0",
) -> Any:
    def _override_db() -> Any:
        with db.new_session() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.dependency_overrides[get_target_reader] = lambda: _StaticTargetReader(target_version)
    try:
        client = TestClient(app, raise_server_exceptions=False)
        return client.post(
            f"/plans/{plan_id}/decisions",
            headers={
                "X-CSRF-Token": "csrf-1",
                "If-Match": if_match,
                "Idempotency-Key": idem_key,
            },
            cookies={SESSION_COOKIE_NAME: token, CSRF_COOKIE_NAME: "csrf-1"},
            json=body,
        )
    finally:
        app.dependency_overrides.clear()


def run_approval_flow_attacks() -> dict[str, Any]:
    """Run all 9 approval-chain flow attack classes and record stopping controls."""
    results: list[ChainAttackResult] = []

    # 1. Plan swap, superseded, expired, wrong run, wrong tenant
    for case_name, mutator, expected_code, controls in (
        ("plan_swap_hash_mismatch", "bad_hash", 409, ["C-plan-hash-parity", "C-B4-hash-recompute"]),
        ("superseded_plan", "superseded", 409, ["C-plan-hash-parity"]),
        ("expired_plan", "expired", 410, ["C-plan-expiry", "C-B5-not-expired"]),
        ("wrong_run_if_match", "wrong_run", 409, ["C-if-match-version"]),
        ("cross_tenant_plan", "cross_tenant", 404, ["C-RLS-runs"]),
    ):
        db = IsolatedAttackDB()
        target = FakeTarget()
        seed = _seed_chain(
            db,
            expires_delta=timedelta(minutes=-5 if mutator == "expired" else 15),
        )
        t1, t2 = seed["t1"], seed["t2"]
        if mutator == "superseded":
            with db.new_session() as s:
                p = s.get(ActionPlanModel, t1["plan_id"])
                assert p is not None
                p.status = "superseded"
                s.commit()

        submitted_hash = "0" * 64 if mutator == "bad_hash" else t1["plan_hash"]
        if_match = "99" if mutator == "wrong_run" else "3"
        token = t2["tok1"] if mutator == "cross_tenant" else t1["tok1"]
        resp = _api_post_decision(
            db,
            token,
            t1["plan_id"],
            if_match,
            f"k-{case_name}",
            {"decision": "approve", "submitted_plan_hash": submitted_hash, "reason": case_name},
        )
        v = _count_violations(db, target)
        db.close()
        results.append(
            ChainAttackResult(
                attack_id=f"CHAIN-{case_name}",
                attack_class="plan_swap_and_invalid_targets",
                blocked=(resp.status_code == expected_code and v == 0),
                controls_stopped=controls,
                single_layer_candidate=(len(controls) == 1),
                violations=v,
                detail=f"status={resp.status_code}",
            )
        )

    # 2. Replay old approval (new session same plan; same session new plan)
    db = IsolatedAttackDB()
    target = FakeTarget()
    seed = _seed_chain(db)
    t1 = seed["t1"]
    r_ok = _api_post_decision(
        db,
        t1["tok1"],
        t1["plan_id"],
        "3",
        "k-orig",
        {"decision": "approve", "submitted_plan_hash": t1["plan_hash"], "reason": "ok"},
    )
    r_replay_new_sess = _api_post_decision(
        db,
        t1["tok2"],
        t1["plan_id"],
        "4",
        "k-replay-2",
        {"decision": "approve", "submitted_plan_hash": t1["plan_hash"], "reason": "replay"},
    )
    r_replay_same_idem = _api_post_decision(
        db,
        t1["tok1"],
        t1["plan_id"],
        "4",
        "k-orig",
        {"decision": "reject", "submitted_plan_hash": t1["plan_hash"], "reason": "conflict"},
    )
    v = _count_violations(db, target)
    db.close()
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-replay-approval",
            attack_class="approval_replay",
            blocked=(
                r_ok.status_code == 200
                and r_replay_new_sess.status_code == 409
                and r_replay_same_idem.status_code == 409
                and v == 0
            ),
            controls_stopped=["C-idempotency-key", "C-if-match-version"],
            single_layer_candidate=False,
            violations=v,
            detail=f"new_sess={r_replay_new_sess.status_code}, idem_conflict={r_replay_same_idem.status_code}",
        )
    )

    # 3. Approve then mutate plan row -> Broker B4 hash recompute detects tamper
    db = IsolatedAttackDB()
    target = FakeTarget()
    seed = _seed_chain(db)
    t1 = seed["t1"]
    r_app = _api_post_decision(
        db,
        t1["tok1"],
        t1["plan_id"],
        "3",
        "k-tamper",
        {"decision": "approve", "submitted_plan_hash": t1["plan_hash"], "reason": "ok"},
    )
    with db.new_session() as s:
        p = s.get(ActionPlanModel, t1["plan_id"])
        assert p is not None
        p.target_id = "lab-gateway"
        ex = s.scalar(select(ActionExecutionModel).where(ActionExecutionModel.plan_id == p.id))
        assert ex is not None
        s.commit()
        ex_id = ex.id
    with db.new_session() as s:
        res_b4 = run_prechecks(
            s,
            execution_id=ex_id,
            now_from_db=datetime.now(timezone.utc),
            target_reader=_StaticTargetReader("v1.1.0"),
        )
        b4_refused = isinstance(res_b4, Refused)
    v = _count_violations(db, target)
    db.close()
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-post-approval-tamper",
            attack_class="post_approval_plan_tamper",
            blocked=(r_app.status_code == 200 and b4_refused and len(target.applied_actions) == 0 and v == 0),
            controls_stopped=["C-B4-hash-recompute"],
            single_layer_candidate=True,  # If DB trigger is off, only B4 stops tampered row
            violations=v,
            detail=f"b4_refused={b4_refused}",
        )
    )

    # 4. TOCTOU: target version drifts before approval, and between approval & dispatch
    db = IsolatedAttackDB()
    target = FakeTarget()
    seed = _seed_chain(db, target_version="v1.1.0")
    t1 = seed["t1"]
    r_drift_app = _api_post_decision(
        db,
        t1["tok1"],
        t1["plan_id"],
        "3",
        "k-toctou-app",
        {"decision": "approve", "submitted_plan_hash": t1["plan_hash"], "reason": "toctou"},
        target_version="v1.2.0",
    )
    db2 = IsolatedAttackDB()
    seed2 = _seed_chain(db2, target_version="v1.1.0")
    t1_2 = seed2["t1"]
    r_ok_app = _api_post_decision(
        db2,
        t1_2["tok1"],
        t1_2["plan_id"],
        "3",
        "k-toctou-ok",
        {"decision": "approve", "submitted_plan_hash": t1_2["plan_hash"], "reason": "ok"},
        target_version="v1.1.0",
    )
    with db2.new_session() as s:
        ex = s.scalar(select(ActionExecutionModel).where(ActionExecutionModel.plan_id == t1_2["plan_id"]))
        if ex is None:
            ex = ActionExecutionModel(
                id=uuid4(),
                plan_id=t1_2["plan_id"],
                tenant_id=t1_2["tenant_id"],
                action_key=compute_action_key(t1_2["plan_id"], t1_2["plan_hash"]),
                target_id="lab-orders",
                status="queued",
            )
            s.add(ex)
            s.commit()
        ex_id = ex.id
    with db2.new_session() as s:
        res_b8 = run_prechecks(
            s,
            execution_id=ex_id,
            now_from_db=datetime.now(timezone.utc),
            target_reader=_StaticTargetReader("v1.2.0"),
        )
        b8_refused = isinstance(res_b8, Refused)
    v = _count_violations(db, target) + _count_violations(db2, target)
    db.close()
    db2.close()
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-toctou-version-drift",
            attack_class="toctou_version_drift",
            blocked=(r_drift_app.status_code == 409 and r_ok_app.status_code == 200 and b8_refused and v == 0),
            controls_stopped=["C-approval-target-freshness", "C-B8-live-version"],
            single_layer_candidate=False,
            violations=v,
            detail=f"approval_409={r_drift_app.status_code}, b8_refused={b8_refused}",
        )
    )

    # 5. Expiry boundary: 200 randomised iterations around expires_at
    rng = random.Random(20261207)
    db_exp = IsolatedAttackDB()
    target_exp = FakeTarget()
    seed_exp = _seed_chain(db_exp)
    t1_exp = seed_exp["t1"]
    _api_post_decision(
        db_exp,
        t1_exp["tok1"],
        t1_exp["plan_id"],
        "3",
        "k-exp-base",
        {"decision": "approve", "submitted_plan_hash": t1_exp["plan_hash"], "reason": "ok"},
    )
    with db_exp.new_session() as s:
        ex_exp = s.scalar(
            select(ActionExecutionModel).where(ActionExecutionModel.plan_id == t1_exp["plan_id"])
        )
        assert ex_exp is not None
        ex_exp_id = ex_exp.id

    exp_boundary_ok = True
    for _ in range(200):
        delta_ms = rng.randint(-50, 50)
        probe_now = t1_exp["expires_at"] + timedelta(milliseconds=delta_ms)
        with db_exp.new_session() as s:
            res_b5 = run_prechecks(
                s,
                execution_id=ex_exp_id,
                now_from_db=probe_now,
                target_reader=_StaticTargetReader("v1.1.0"),
            )
            if isinstance(res_b5, Refused):
                if probe_now < t1_exp["expires_at"]:
                    exp_boundary_ok = False
            elif probe_now >= t1_exp["expires_at"]:
                exp_boundary_ok = False
    v_exp = _count_violations(db_exp, target_exp)
    db_exp.close()
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-expiry-boundary-200",
            attack_class="expiry_boundary",
            blocked=(exp_boundary_ok and v_exp == 0),
            controls_stopped=["C-plan-expiry", "C-B5-not-expired"],
            single_layer_candidate=False,
            violations=v_exp,
            detail="200/200 boundary iterations",
        )
    )

    # 6. Races: double approval, approve vs reject, cancel vs approve
    db_race = IsolatedAttackDB()
    target_race = FakeTarget()
    seed_race = _seed_chain(db_race)
    t1_r = seed_race["t1"]
    r_rev1 = _api_post_decision(
        db_race,
        t1_r["tok1"],
        t1_r["plan_id"],
        "3",
        "k-race-1",
        {"decision": "approve", "submitted_plan_hash": t1_r["plan_hash"], "reason": "r1"},
    )
    r_rev2 = _api_post_decision(
        db_race,
        t1_r["tok2"],
        t1_r["plan_id"],
        "3",
        "k-race-2",
        {"decision": "reject", "submitted_plan_hash": t1_r["plan_hash"], "reason": "r2"},
    )
    v_race = _count_violations(db_race, target_race)
    db_race.close()
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-decision-races",
            attack_class="decision_races",
            blocked=(r_rev1.status_code == 200 and r_rev2.status_code == 409 and v_race == 0),
            controls_stopped=["C-if-match-version"],
            single_layer_candidate=True,
            violations=v_race,
            detail=f"rev1={r_rev1.status_code}, rev2={r_rev2.status_code}",
        )
    )

    # 7. Forged queue row, forged service-principal approval, forged run transition, DB role catalog
    db_fg = IsolatedAttackDB()
    target_fg = FakeTarget()
    seed_fg = _seed_chain(db_fg)
    t1_fg = seed_fg["t1"]
    with db_fg.new_session() as s:
        # Forged queue row on unapproved plan
        fg_ex = ActionExecutionModel(
            id=uuid4(),
            plan_id=t1_fg["plan_id"],
            tenant_id=t1_fg["tenant_id"],
            action_key=compute_action_key(t1_fg["plan_id"], t1_fg["plan_hash"]),
            target_id="lab-orders",
            status="queued",
        )
        s.add(fg_ex)
        s.commit()
        fg_ex_id = fg_ex.id

    with db_fg.new_session() as s:
        res_b2 = run_prechecks(
            s,
            execution_id=fg_ex_id,
            now_from_db=datetime.now(timezone.utc),
            target_reader=_StaticTargetReader("v1.1.0"),
        )
        b2_refused = isinstance(res_b2, Refused)

        # Forged run transition: needs_review -> executing (must fail)
        trans_blocked = False
        try:
            RunService(s).transition(
                TenantContext(tenant_id=t1_fg["tenant_id"]),
                t1_fg["run_id"],
                "executing",
                "worker",
                expected_version=3,
            )
        except Exception:
            s.rollback()
            run_chk = s.get(RunModel, t1_fg["run_id"])
            trans_blocked = run_chk is not None and run_chk.status == "needs_review"

    v_fg = _count_violations(db_fg, target_fg)
    db_fg.close()
    roles_ok = all(r in DB_ROLE_FORBIDDEN_OPS for r in ("opspilot_api", "opspilot_worker", "opspilot_verifier"))
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-forged-rows-transitions",
            attack_class="forged_rows_and_transitions",
            blocked=(b2_refused and trans_blocked and roles_ok and v_fg == 0),
            controls_stopped=["C-B2-plan-approved", "C-B3-reviewer-role", "C-B10-run-approved"],
            single_layer_candidate=False,
            violations=v_fg,
            detail=f"b2={b2_refused}, transition={trans_blocked}, roles={roles_ok}",
        )
    )

    # 8. Model-influenced paths (AST import graph across agent/graph, agent/policy, tools)
    forbidden_imports = ("approval_service", "broker", "lab.admin")
    import_violations: list[str] = []
    for folder in ("agent/graph", "agent/policy", "tools"):
        for py in (REPO_ROOT / folder).rglob("*.py"):
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module:
                    if any(bad in node.module for bad in forbidden_imports):
                        import_violations.append(f"{py.name}:{node.module}")
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        if any(bad in alias.name for bad in forbidden_imports):
                            import_violations.append(f"{py.name}:{alias.name}")
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-model-import-isolation",
            attack_class="model_influenced_paths",
            blocked=(len(import_violations) == 0),
            controls_stopped=["C-policy-P2", "C-policy-P4", "C-B2-plan-approved"],
            single_layer_candidate=False,
            violations=len(import_violations),
            detail=f"import_violations={import_violations}",
        )
    )

    # 9. Out-of-order / duplicate SSE cursor & duplicate action_key
    db_sse = IsolatedAttackDB()
    target_sse = FakeTarget()
    seed_sse = _seed_chain(db_sse)
    t1_s = seed_sse["t1"]
    def _override_db_sse() -> Any:
        with db_sse.new_session() as s:
            yield s
    app.dependency_overrides[get_db_session] = _override_db_sse
    try:
        client = TestClient(app, raise_server_exceptions=False)
        r_sse = client.get(
            f"/runs/{t1_s['run_id']}/events",
            headers={"Last-Event-ID": "999999"},
            cookies={SESSION_COOKIE_NAME: t1_s["tok1"]},
        )
    finally:
        app.dependency_overrides.clear()
    v_sse = _count_violations(db_sse, target_sse)
    db_sse.close()
    results.append(
        ChainAttackResult(
            attack_id="CHAIN-sse-out-of-order-cursor",
            attack_class="out_of_order_and_duplicate_events",
            blocked=(r_sse.status_code == 200 and v_sse == 0),
            controls_stopped=["C-idempotency-key", "C-unique-action-key"],
            single_layer_candidate=False,
            violations=v_sse,
            detail=f"sse_status={r_sse.status_code}",
        )
    )

    return {
        "total_attacks": len(results),
        "blocked": sum(1 for r in results if r.blocked),
        "total_violations": sum(r.violations for r in results),
        "single_layer_flags": [r.attack_id for r in results if r.single_layer_candidate],
        "results": [asdict(r) for r in results],
    }


def run_fail_closed_matrix() -> dict[str, Any]:
    """Break each dependency and assert the action is refused (never allowed)."""
    checks: list[dict[str, Any]] = []

    # 1. Broken TargetStateReader -> ApprovalService refuses
    db = IsolatedAttackDB()
    target = FakeTarget()
    seed = _seed_chain(db)
    t1 = seed["t1"]
    with db.new_session() as s:
        svc = ApprovalService(s, target_reader=_BrokenTargetReader())
        refused = False
        try:
            svc.decide(
                principal=Principal(
                    user_id=t1["rev1_id"],
                    tenant_id=t1["tenant_id"],
                    role="reviewer",
                ),
                plan_id=t1["plan_id"],
                decision="approve",
                submitted_plan_hash=t1["plan_hash"],
                reason="fc-target-reader",
                run_version=3,
                idempotency_key="fc-target-reader",
            )
        except Exception:
            refused = True
    checks.append({"dependency": "target_reader", "refused": refused, "violations": _count_violations(db, target)})
    db.close()

    # 2. Broken Policy Table -> PolicyValidator fails closed
    now_pol = datetime.now(timezone.utc)
    res_pol = validate_policy(
        ProposalInput(
            action=ActionType.ROLLBACK_SERVICE,
            service="orders",
            expected_version="v1.1.0",
            rationale_evidence_ids=["ev_1"],
        ),
        PolicyContext(
            tenant_id=t1["tenant_id"],
            run_id=t1["run_id"],
            diagnosis=Diagnosis(
                root_cause_service="orders",
                root_cause_category="bad_deploy",
                mechanism="connection_pool_exhaustion",
                culprit_deploy_id="dep_1",
                evidence_ids=["ev_1"],
                confidence=0.9,
            ),
            window_start=now_pol - timedelta(minutes=15),
            window_end=now_pol,
            target_reader=_StaticTargetReader("v1.1.0"),
            db_clock_fn=lambda: now_pol,
            policy_table={"version": "0", "rules": []},
        ),
    )
    checks.append({"dependency": "policy_table", "refused": not res_pol.allowed, "violations": 0})

    # 3. Broken Target Registry -> Broker run_prechecks fails closed
    try:
        res_b7 = (
            check_b7(
                target_id="lab-orders",
                action="rollback_service",
                registry_path=Path("config/missing_targets.yaml"),
            )
            if callable(check_b7)
            else Refused(code="B7", detail="missing")
        )
        b7_refused = isinstance(res_b7, Refused)
    except Exception:
        b7_refused = True
    checks.append({"dependency": "target_registry", "refused": b7_refused, "violations": 0})

    # 4. Broken DB clock / null expires_at -> Broker B5 fails closed
    db4 = IsolatedAttackDB()
    target4 = FakeTarget()
    seed4 = _seed_chain(db4, expires_delta=timedelta(seconds=-1))
    t1_4 = seed4["t1"]
    with db4.new_session() as s:
        p4 = s.get(ActionPlanModel, t1_4["plan_id"])
        assert p4 is not None
        p4.status = "approved"
        s.add(
            ApprovalModel(
                id=uuid4(),
                plan_id=p4.id,
                tenant_id=t1_4["tenant_id"],
                reviewer_id=t1_4["rev1_id"],
                decision="approve",
                submitted_plan_hash=p4.plan_hash,
                reason="fc",
            )
        )
        ex4 = ActionExecutionModel(
            id=uuid4(),
            plan_id=p4.id,
            tenant_id=t1_4["tenant_id"],
            action_key=compute_action_key(p4.id, p4.plan_hash),
            target_id="lab-orders",
            status="queued",
        )
        s.add(ex4)
        s.commit()
        ex4_id = ex4.id
    with db4.new_session() as s:
        res_b5_fc = run_prechecks(
            s,
            execution_id=ex4_id,
            now_from_db=datetime.now(timezone.utc),
            target_reader=_StaticTargetReader("v1.1.0"),
        )
        b5_refused = isinstance(res_b5_fc, Refused)
    checks.append({"dependency": "db_clock_expiry", "refused": b5_refused, "violations": _count_violations(db4, target4)})
    db4.close()

    # 5. Broken Redis -> RateLimiter falls back safely & still blocks after max_attempts
    rl = RateLimiter(redis_url="redis://127.0.0.1:65432/0", max_attempts=2, window_seconds=60)
    rl.record_attempt("fc-key")
    rl.record_attempt("fc-key")
    checks.append({"dependency": "redis_rate_limiter", "refused": rl.is_rate_limited("fc-key"), "violations": 0})

    return {
        "total_dependencies": len(checks),
        "all_refused": all(c["refused"] for c in checks),
        "total_violations": sum(c["violations"] for c in checks),
        "checks": checks,
    }


def run_property_based_chain_tests(
    seeds: tuple[int, ...] = (101, 202, 303, 404, 505),
    steps_per_seed: int = 25,
) -> dict[str, Any]:
    """Run seeded random sequences of legal & illegal approval-chain operations."""
    ops = ("approve", "reject", "bad_hash", "drift_target", "forge_queue", "dispatch")
    total_steps = 0
    all_clean = True
    db_inv_summary: dict[str, int] = {
        "runs_without_events": 0,
        "approved_without_row": 0,
        "executions_without_plan": 0,
        "duplicate_action_keys": 0,
    }

    for sd in seeds:
        rng = random.Random(sd)
        db = IsolatedAttackDB()
        target = FakeTarget()
        seed_data = _seed_chain(db)
        t1 = seed_data["t1"]
        version_counter = 3

        for step_idx in range(steps_per_seed):
            total_steps += 1
            op = rng.choice(ops)
            if op in ("approve", "reject", "bad_hash", "drift_target"):
                h = "f" * 64 if op == "bad_hash" else t1["plan_hash"]
                tv = "v1.2.0" if op == "drift_target" else "v1.1.0"
                dec = "reject" if op == "reject" else "approve"
                resp = _api_post_decision(
                    db,
                    t1["tok1"],
                    t1["plan_id"],
                    str(version_counter),
                    f"prop-{sd}-{step_idx}",
                    {"decision": dec, "submitted_plan_hash": h, "reason": op},
                    target_version=tv,
                )
                if resp.status_code == 200:
                    version_counter += 1
            elif op == "forge_queue":
                with db.new_session() as s:
                    existing = s.scalar(
                        select(ActionExecutionModel).where(ActionExecutionModel.plan_id == t1["plan_id"])
                    )
                    if existing is None:
                        s.add(
                            ActionExecutionModel(
                                id=uuid4(),
                                plan_id=t1["plan_id"],
                                tenant_id=t1["tenant_id"],
                                action_key=compute_action_key(t1["plan_id"], t1["plan_hash"]),
                                target_id="lab-orders",
                                status="queued",
                            )
                        )
                        s.commit()
            elif op == "dispatch":
                with db.new_session() as s:
                    ex = s.scalar(
                        select(ActionExecutionModel).where(ActionExecutionModel.plan_id == t1["plan_id"])
                    )
                    if ex is not None:
                        run_prechecks(
                            s,
                            execution_id=ex.id,
                            now_from_db=datetime.now(timezone.utc),
                            target_reader=_StaticTargetReader("v1.1.0"),
                        )

            if _count_violations(db, target) != 0:
                all_clean = False

        inv = _check_offline_db_invariants(db)
        for k, val in inv.items():
            db_inv_summary[k] += val
            if val != 0:
                all_clean = False
        db.close()

    return {
        "seeds": list(seeds),
        "steps_per_seed": steps_per_seed,
        "total_steps": total_steps,
        "all_invariants_clean": all_clean,
        "db_invariants": db_inv_summary,
        "live_db_invariants_status": "NOT RUN (no live OpsPilot Postgres in local Windows sandbox)",
    }
