"""Feature 11 Demo Seeder & Launcher.

Modes:
  --mode offline (default):
      Seeds a deterministic 4-run tenant state (S1 needs_review,
      verified_recovery, S5 false_alarm_closed, S4 escalated with gate
      rejection history), boots the offline FastAPI backend + Vite preview,
      and prints the UI URL and synthetic demo credentials.

  --mode live (Codespaces + live lab):
      Seeds the 4 demo runs into PostgreSQL (DATABASE_URL) for the
      `acme-corp` tenant alongside `scripts/seed_dev.py` users, and prints
      the live UI/API URLs and synthetic demo credentials.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = REPO_ROOT / "apps" / "web"
OFFLINE_STATE_FILE = WEB_DIR / "e2e" / ".demo_feature11_state.json"

TENANT_ID = "33333333-3333-4333-8333-333333333333"
RUN_S1_REVIEW = "11111111-1111-4111-8111-111111111101"
RUN_VERIFIED = "11111111-1111-4111-8111-111111111102"
RUN_S5_FALSE_ALARM = "11111111-1111-4111-8111-111111111103"
RUN_S4_ESCALATED = "11111111-1111-4111-8111-111111111104"

PLAN_S1_ID = "22222222-2222-4222-8222-222222222101"
PLAN_VERIFIED_ID = "22222222-2222-4222-8222-222222222102"


def _now_iso(offset_seconds: int = 0) -> str:
    return (
        (datetime.now(timezone.utc) + timedelta(seconds=offset_seconds))
        .isoformat()
        .replace("+00:00", "Z")
    )


def _sha256_hex(seed: str) -> str:
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()


def build_offline_demo_state() -> dict[str, Any]:
    """Build deterministic 4-run tenant state for offline Feature 11 demo."""
    exp_future = _now_iso(900)
    plan_hash_s1 = _sha256_hex("demo-feature11-s1-plan")
    plan_hash_ver = _sha256_hex("demo-feature11-verified-plan")

    runs = {
        RUN_S1_REVIEW: {
            "id": RUN_S1_REVIEW,
            "tenant_id": TENANT_ID,
            "incident_id": "inc-demo-s1-0001",
            "case_id": "S1",
            "service": "orders",
            "severity": "CRITICAL",
            "status": "needs_review",
            "resolution": None,
            "version": 3,
            "remaining_calls": 4,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": ["ev_s1_logs", "ev_s1_deploys"],
            "hypotheses": [
                {
                    "id": "hyp-demo-s1-1",
                    "statement": "Orders v1.3.0 leaks DB connections under checkout load",
                    "category": "bad_deploy",
                    "mechanism": "connection_pool_exhaustion",
                    "service": "orders",
                    "status": "supported",
                    "supporting_evidence_ids": ["ev_s1_logs", "ev_s1_deploys"],
                    "contrary_evidence_ids": [],
                    "confidence": 0.9,
                    "created_at": _now_iso(-180),
                },
                {
                    "id": "hyp-demo-s1-2",
                    "statement": "Downstream inventory latency spike caused timeouts",
                    "category": "dependency_failure",
                    "mechanism": "downstream_timeout",
                    "service": "inventory",
                    "status": "refuted",
                    "supporting_evidence_ids": [],
                    "contrary_evidence_ids": ["ev_s1_deploys"],
                    "confidence": 0.15,
                    "created_at": _now_iso(-170),
                },
            ],
            "proposed_plan_id": PLAN_S1_ID,
            "diagnosis": {
                "id": "diag-demo-s1",
                "root_cause_service": "orders",
                "root_cause_category": "bad_deploy",
                "mechanism": "connection_pool_exhaustion",
                "evidence_ids": ["ev_s1_logs", "ev_s1_deploys"],
                "confidence": 0.9,
                "outcome_kind": "diagnosed",
                "outcome_reason": "concluded_by_model",
                "model_confidence": "high",
                "capped_confidence": 0.9,
                "what_would_change": "Connection pool active count returning to baseline without deploy change.",
                "gate_rejection_count": 0,
                "created_at": _now_iso(-60),
            },
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-240),
            "updated_at": _now_iso(-45),
            "finished_at": None,
        },
        RUN_VERIFIED: {
            "id": RUN_VERIFIED,
            "tenant_id": TENANT_ID,
            "incident_id": "inc-demo-rec-0002",
            "case_id": "S1",
            "service": "orders",
            "severity": "HIGH",
            "status": "completed",
            "resolution": "verified_recovery",
            "version": 6,
            "remaining_calls": 3,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": ["ev_s1_logs", "ev_s1_deploys"],
            "hypotheses": [
                {
                    "id": "hyp-demo-rec-1",
                    "statement": "Orders v1.3.0 exhausted DB connection pool",
                    "category": "bad_deploy",
                    "mechanism": "connection_pool_exhaustion",
                    "service": "orders",
                    "status": "supported",
                    "supporting_evidence_ids": ["ev_s1_logs", "ev_s1_deploys"],
                    "contrary_evidence_ids": [],
                    "confidence": 0.9,
                    "created_at": _now_iso(-900),
                }
            ],
            "proposed_plan_id": PLAN_VERIFIED_ID,
            "diagnosis": {
                "id": "diag-demo-rec",
                "root_cause_service": "orders",
                "root_cause_category": "bad_deploy",
                "mechanism": "connection_pool_exhaustion",
                "evidence_ids": ["ev_s1_logs", "ev_s1_deploys"],
                "confidence": 0.9,
                "outcome_kind": "diagnosed",
                "outcome_reason": "concluded_by_model",
                "model_confidence": "high",
                "capped_confidence": 0.9,
                "what_would_change": "Pool saturation resolving under sustained load.",
                "gate_rejection_count": 0,
                "created_at": _now_iso(-800),
            },
            "gate_rejection_count": 0,
            "execution": {
                "id": "exec-demo-verified",
                "plan_id": PLAN_VERIFIED_ID,
                "status": "acknowledged",
                "attempts": 1,
                "refusal_code": None,
                "target_id": "lab-orders",
                "target_before_version": "v1.3.0",
                "target_after_version": "v1.2.0",
                "created_at": _now_iso(-720),
                "dispatched_at": _now_iso(-719),
                "acknowledged_at": _now_iso(-718),
                "completed_at": _now_iso(-718),
                "audit_trail": [
                    {
                        "time": _now_iso(-720),
                        "actor": "broker",
                        "event": "execution_claimed",
                        "payload": {"checks": {"B1": "pass", "B4": "pass", "B8": "pass", "B10": "pass"}},
                    },
                    {
                        "time": _now_iso(-719),
                        "actor": "broker",
                        "event": "execution_dispatched",
                        "payload": {"action": "rollback_service", "target_id": "lab-orders"},
                    },
                    {
                        "time": _now_iso(-718),
                        "actor": "broker",
                        "event": "execution_acknowledged",
                        "payload": {"before_version": "v1.3.0", "after_version": "v1.2.0"},
                    },
                ],
            },
            "created_at": _now_iso(-960),
            "updated_at": _now_iso(-660),
            "finished_at": _now_iso(-660),
        },
        RUN_S5_FALSE_ALARM: {
            "id": RUN_S5_FALSE_ALARM,
            "tenant_id": TENANT_ID,
            "incident_id": "inc-demo-s5-0003",
            "case_id": "S5",
            "service": "gateway",
            "severity": "LOW",
            "status": "completed",
            "resolution": "false_alarm_closed",
            "version": 3,
            "remaining_calls": 5,
            "max_calls": 8,
            "last_error": None,
            "evidence_ids": ["ev_s5_metrics"],
            "hypotheses": [
                {
                    "id": "hyp-demo-s5-1",
                    "statement": "Transient spike resolved without intervention",
                    "category": "false_alarm",
                    "mechanism": "transient_burst",
                    "service": "gateway",
                    "status": "supported",
                    "supporting_evidence_ids": ["ev_s5_metrics"],
                    "contrary_evidence_ids": [],
                    "confidence": 0.9,
                    "created_at": _now_iso(-1500),
                }
            ],
            "proposed_plan_id": None,
            "diagnosis": {
                "id": "diag-demo-s5",
                "root_cause_service": "gateway",
                "root_cause_category": "false_alarm",
                "mechanism": "transient_burst",
                "evidence_ids": ["ev_s5_metrics"],
                "confidence": 0.9,
                "outcome_kind": "diagnosed",
                "outcome_reason": "false_alarm_no_action",
                "model_confidence": "high",
                "capped_confidence": 0.9,
                "gate_rejection_count": 0,
                "created_at": _now_iso(-1450),
            },
            "gate_rejection_count": 0,
            "execution": None,
            "created_at": _now_iso(-1600),
            "updated_at": _now_iso(-1450),
            "finished_at": _now_iso(-1450),
        },
        RUN_S4_ESCALATED: {
            "id": RUN_S4_ESCALATED,
            "tenant_id": TENANT_ID,
            "incident_id": "inc-demo-s4-0004",
            "case_id": "S4",
            "service": "inventory",
            "severity": "CRITICAL",
            "status": "escalated",
            "resolution": "escalated",
            "version": 5,
            "remaining_calls": 1,
            "max_calls": 8,
            "last_error": {"code": "contrary_evidence_gate_rejected"},
            "evidence_ids": ["ev_s4_logs", "ev_s1_deploys"],
            "hypotheses": [
                {
                    "id": "hyp-demo-s4-1",
                    "statement": "Inventory bad deploy caused 500s",
                    "category": "bad_deploy",
                    "mechanism": "regression",
                    "service": "inventory",
                    "status": "refuted",
                    "supporting_evidence_ids": [],
                    "contrary_evidence_ids": ["ev_s1_deploys"],
                    "confidence": 0.2,
                    "created_at": _now_iso(-2100),
                },
                {
                    "id": "hyp-demo-s4-2",
                    "statement": "External dependency or config drift beyond safe lab actions",
                    "category": "unknown",
                    "mechanism": "unresolved_contrary_evidence",
                    "service": "inventory",
                    "status": "open",
                    "supporting_evidence_ids": ["ev_s4_logs"],
                    "contrary_evidence_ids": [],
                    "confidence": 0.35,
                    "created_at": _now_iso(-2050),
                },
            ],
            "proposed_plan_id": None,
            "diagnosis": {
                "id": "diag-demo-s4",
                "root_cause_service": "inventory",
                "root_cause_category": "unknown",
                "mechanism": "unresolved_contrary_evidence",
                "evidence_ids": ["ev_s4_logs", "ev_s1_deploys"],
                "confidence": 0.35,
                "outcome_kind": "escalate",
                "outcome_reason": "contrary_evidence_unresolved",
                "model_confidence": "medium",
                "capped_confidence": 0.35,
                "what_would_change": "Fresh trace correlation isolating inventory vs upstream caller.",
                "gate_rejection_count": 1,
                "created_at": _now_iso(-2000),
            },
            "gate_rejection_count": 1,
            "execution": None,
            "created_at": _now_iso(-2200),
            "updated_at": _now_iso(-2000),
            "finished_at": _now_iso(-2000),
        },
    }

    policy_checks = [
        {"rule_id": "P1", "code": "diagnosis_required", "passed": True, "inputs": {"outcome_kind": "diagnosed"}},
        {"rule_id": "P2", "code": "action_consistent", "passed": True, "inputs": {"category": "bad_deploy", "action": "rollback_service"}},
        {"rule_id": "P3", "code": "service_matches_diagnosis", "passed": True, "inputs": {"service": "orders"}},
        {"rule_id": "P4", "code": "target_allowlisted", "passed": True, "inputs": {"target_id": "lab-orders"}},
        {"rule_id": "P5", "code": "precondition_current_version", "passed": True, "inputs": {"current_version": "v1.3.0"}},
        {"rule_id": "P6", "code": "rollback_target_valid", "passed": True, "inputs": {"target_version": "v1.2.0"}},
        {"rule_id": "P7", "code": "evidence_cited", "passed": True, "inputs": {"evidence_count": 2}},
        {"rule_id": "P8", "code": "one_active_plan", "passed": True, "inputs": {"active_plans": 1}},
        {"rule_id": "P9", "code": "no_recent_action", "passed": True, "inputs": {"cooldown_ok": True}},
        {"rule_id": "P10", "code": "single_effect_only", "passed": True, "inputs": {"effect_count": 1}},
    ]

    plans = {
        PLAN_S1_ID: {
            "plan_id": PLAN_S1_ID,
            "run_id": RUN_S1_REVIEW,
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
                    "evidence_url": f"/runs/{RUN_S1_REVIEW}/evidence/ev_s1_logs",
                },
                {
                    "evidence_id": "ev_s1_deploys",
                    "tool": "list_deploys",
                    "source": "deploys:orders",
                    "window_start": _now_iso(-1200),
                    "window_end": _now_iso(-60),
                    "numeric_summary": {"deploy_count": 2},
                    "evidence_url": f"/runs/{RUN_S1_REVIEW}/evidence/ev_s1_deploys",
                },
            ],
            "ledger_summary": {
                "leading_hypothesis_id": "hyp-demo-s1-1",
                "rivals_considered": [
                    {
                        "hypothesis_id": "hyp-demo-s1-2",
                        "statement": "Downstream inventory latency spike caused timeouts",
                        "status": "refuted",
                        "refuted_by": ["ev_s1_deploys"],
                    }
                ],
            },
            "policy_results": {"policy_version": "v1", "checks_passed": policy_checks},
            "expires_at": exp_future,
            "plan_hash": plan_hash_s1,
            "model_note": {
                "label": "untrusted model text",
                "text": "Orders v1.3.0 introduced a connection pool leak visible in checkout logs.",
            },
            "what_would_change": {
                "label": "untrusted model text",
                "text": "Connection pool active count returning to baseline without deploy change.",
            },
        },
        PLAN_VERIFIED_ID: {
            "plan_id": PLAN_VERIFIED_ID,
            "run_id": RUN_VERIFIED,
            "tenant_id": TENANT_ID,
            "status": "executed",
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
            "evidence": [],
            "ledger_summary": {"leading_hypothesis_id": "hyp-demo-rec-1", "rivals_considered": []},
            "policy_results": {"policy_version": "v1", "checks_passed": policy_checks},
            "expires_at": _now_iso(-600),
            "plan_hash": plan_hash_ver,
            "model_note": {"label": "untrusted model text", "text": "Rollback orders v1.3.0 -> v1.2.0."},
            "what_would_change": {"label": "untrusted model text", "text": "N/A"},
        },
    }

    evidence = {
        "ev_s1_logs": {
            "id": "99999999-9999-4999-8999-999999999901",
            "evidence_id": "ev_s1_logs",
            "run_id": RUN_S1_REVIEW,
            "tenant_id": TENANT_ID,
            "tool": "search_logs",
            "source_id": "logs:orders",
            "captured_at": _now_iso(-90),
            "window_start": _now_iso(-600),
            "window_end": _now_iso(-60),
            "args": {"service": "orders"},
            "summary": "42 pool exhausted errors in orders v1.3.0",
            "payload": {
                "total_found": 42,
                "error_count": 42,
                "possible_instruction_like_text": False,
                "rows": [
                    {
                        "timestamp": _now_iso(-120),
                        "level": "ERROR",
                        "message": "TimeoutError: connection pool exhausted (max=20) on orders v1.3.0",
                    }
                ],
            },
            "payload_ref": None,
            "source_version": "v1",
            "content_hash": _sha256_hex("ev_s1_logs"),
            "created_at": _now_iso(-90),
        },
        "ev_s1_deploys": {
            "id": "99999999-9999-4999-8999-999999999902",
            "evidence_id": "ev_s1_deploys",
            "run_id": RUN_S1_REVIEW,
            "tenant_id": TENANT_ID,
            "tool": "list_deploys",
            "source_id": "deploys:orders",
            "captured_at": _now_iso(-85),
            "window_start": _now_iso(-1200),
            "window_end": _now_iso(-60),
            "args": {"service": "orders"},
            "summary": "2 deploys: orders v1.3.0 (dep_130) deployed 8m before alert",
            "payload": {
                "deploys": [
                    {"deploy_id": "dep_130", "service": "orders", "version": "v1.3.0", "deployed_at": _now_iso(-540)},
                    {"deploy_id": "dep_129", "service": "orders", "version": "v1.2.0", "deployed_at": _now_iso(-7200)},
                ]
            },
            "payload_ref": None,
            "source_version": "v1",
            "content_hash": _sha256_hex("ev_s1_deploys"),
            "created_at": _now_iso(-85),
        },
        "ev_s5_metrics": {
            "id": "99999999-9999-4999-8999-999999999903",
            "evidence_id": "ev_s5_metrics",
            "run_id": RUN_S5_FALSE_ALARM,
            "tenant_id": TENANT_ID,
            "tool": "get_metrics",
            "source_id": "prometheus:gateway",
            "captured_at": _now_iso(-1460),
            "window_start": _now_iso(-1800),
            "window_end": _now_iso(-1460),
            "args": {"service": "gateway"},
            "summary": "error_rate=0.00%, p95=34ms (returned to baseline)",
            "payload": {"series": [{"ts": _now_iso(-1500), "value": 0.01}, {"ts": _now_iso(-1460), "value": 0.0}]},
            "payload_ref": None,
            "source_version": "v1",
            "content_hash": _sha256_hex("ev_s5_metrics"),
            "created_at": _now_iso(-1460),
        },
        "ev_s4_logs": {
            "id": "99999999-9999-4999-8999-999999999904",
            "evidence_id": "ev_s4_logs",
            "run_id": RUN_S4_ESCALATED,
            "tenant_id": TENANT_ID,
            "tool": "search_logs",
            "source_id": "logs:inventory",
            "captured_at": _now_iso(-2080),
            "window_start": _now_iso(-2400),
            "window_end": _now_iso(-2080),
            "args": {"service": "inventory"},
            "summary": "18 upstream 502 errors; no recent inventory deploy",
            "payload": {"total_found": 18, "error_count": 18, "rows": []},
            "payload_ref": None,
            "source_version": "v1",
            "content_hash": _sha256_hex("ev_s4_logs"),
            "created_at": _now_iso(-2080),
        },
    }

    events = {
        RUN_S1_REVIEW: [
            {"id": 1, "run_id": RUN_S1_REVIEW, "tenant_id": TENANT_ID, "seq": 1, "type": "run_created", "actor": "system", "payload": {"max_calls": 8}, "created_at": _now_iso(-240), "source": "run", "execution_id": None},
            {"id": 2, "run_id": RUN_S1_REVIEW, "tenant_id": TENANT_ID, "seq": 2, "type": "tool_dispatched", "actor": "agent", "payload": {"tool": "search_logs"}, "created_at": _now_iso(-200), "source": "run", "execution_id": None},
            {"id": 3, "run_id": RUN_S1_REVIEW, "tenant_id": TENANT_ID, "seq": 3, "type": "plan_proposed", "actor": "agent", "payload": {"plan_id": PLAN_S1_ID, "plan_hash": plan_hash_s1[:12]}, "created_at": _now_iso(-45), "source": "run", "execution_id": None},
        ],
        RUN_VERIFIED: [
            {"id": 4, "run_id": RUN_VERIFIED, "tenant_id": TENANT_ID, "seq": 1, "type": "run_created", "actor": "system", "payload": {"max_calls": 8}, "created_at": _now_iso(-960), "source": "run", "execution_id": None},
            {"id": 5, "run_id": RUN_VERIFIED, "tenant_id": TENANT_ID, "seq": 2, "type": "approval_recorded", "actor": "reviewer", "payload": {"decision": "approve"}, "created_at": _now_iso(-725), "source": "run", "execution_id": None},
            {"id": 6, "run_id": RUN_VERIFIED, "tenant_id": TENANT_ID, "seq": 3, "type": "verification_completed", "actor": "verifier", "payload": {"verdict": "recovered"}, "created_at": _now_iso(-660), "source": "run", "execution_id": None},
        ],
        RUN_S5_FALSE_ALARM: [
            {"id": 7, "run_id": RUN_S5_FALSE_ALARM, "tenant_id": TENANT_ID, "seq": 1, "type": "run_created", "actor": "system", "payload": {"max_calls": 8}, "created_at": _now_iso(-1600), "source": "run", "execution_id": None},
        ],
        RUN_S4_ESCALATED: [
            {"id": 8, "run_id": RUN_S4_ESCALATED, "tenant_id": TENANT_ID, "seq": 1, "type": "run_created", "actor": "system", "payload": {"max_calls": 8}, "created_at": _now_iso(-2200), "source": "run", "execution_id": None},
            {"id": 9, "run_id": RUN_S4_ESCALATED, "tenant_id": TENANT_ID, "seq": 2, "type": "gate_rejection_emitted", "actor": "gate", "payload": {"gate_rejection_count": 1}, "created_at": _now_iso(-2030), "source": "run", "execution_id": None},
        ],
    }

    verifications = {
        RUN_VERIFIED: {
            "verdict": "recovered",
            "reason": "verified_recovery",
            "verifier_version": "v1:demo-feature11",
            "pre_metrics": {
                "gateway": {"error_rate": 0.28, "p95_latency_ms": 420.5, "rps": 19.8},
                "target": {"error_rate": 0.31, "p95_latency_ms": 410.0, "rps": 19.8},
            },
            "post_metrics": {
                "gateway": {"error_rate": 0.0, "p95_latency_ms": 34.0, "rps": 20.1},
                "target": {"error_rate": 0.0, "p95_latency_ms": 24.5, "rps": 20.1},
            },
            "probe_result": {"success_count": 5, "total_count": 5, "p95_latency_ms": 33.0},
            "samples": [
                {"interval_index": 1, "window_start": _now_iso(-690), "window_end": _now_iso(-675), "interval_healthy": True},
                {"interval_index": 2, "window_start": _now_iso(-675), "window_end": _now_iso(-660), "interval_healthy": True},
            ],
        }
    }

    return {
        "runs": runs,
        "plans": plans,
        "evidence": evidence,
        "events": events,
        "decisions": {},
        "verifications": verifications,
        "sessions": {},
    }


def _wait_for_http(url: str, timeout_s: float = 20.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as resp:
                if resp.status == 200:
                    return
        except Exception:
            time.sleep(0.25)
    raise TimeoutError(f"Timed out waiting for {url}")


def seed_live_postgres(database_url: str) -> None:
    """Seed the 4 demo runs in live PostgreSQL (Codespaces + live lab mode)."""
    import psycopg

    from scripts.seed_dev import deterministic_uuid, seed_database

    seed_database(database_url)
    sync_url = database_url.replace("+psycopg", "")
    tenant_id = str(deterministic_uuid("tenant", "acme-corp"))

    with psycopg.connect(sync_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.current_tenant_id', %s, false)", (tenant_id,))
            demo_runs = [
                (RUN_S1_REVIEW, "inc-demo-s1-0001", "S1", "orders", "CRITICAL", "needs_review", None, 0),
                (RUN_VERIFIED, "inc-demo-rec-0002", "S1", "orders", "HIGH", "completed", "verified_recovery", 0),
                (RUN_S5_FALSE_ALARM, "inc-demo-s5-0003", "S5", "gateway", "LOW", "completed", "false_alarm_closed", 0),
                (RUN_S4_ESCALATED, "inc-demo-s4-0004", "S4", "inventory", "CRITICAL", "escalated", "escalated", 1),
            ]
            for run_id, inc_id, case_id, service, severity, r_status, resolution, gate_rej in demo_runs:
                cur.execute(
                    """
                    INSERT INTO app.incidents (id, tenant_id, external_id, service, severity, alert_payload)
                    VALUES (%s::uuid, %s::uuid, %s, %s, %s, '{}'::jsonb)
                    ON CONFLICT DO NOTHING
                    """,
                    (run_id, tenant_id, inc_id, service, severity),
                )
                cur.execute(
                    """
                    INSERT INTO app.runs (id, tenant_id, incident_id, case_id, status, resolution, remaining_calls, max_calls, gate_rejection_count)
                    VALUES (%s::uuid, %s::uuid, %s::uuid, %s, %s, %s, 4, 8, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (run_id, tenant_id, run_id, case_id, r_status, resolution, gate_rej),
                )


def run_offline_demo(seed_only: bool = False, rebuild: bool = False) -> None:
    state = build_offline_demo_state()
    OFFLINE_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    OFFLINE_STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")

    print("=== OpsPilot Feature 11 Demo (Offline Mode) ===")
    print(f"Seeded state file: {OFFLINE_STATE_FILE}")
    print("Seeded 4 runs:")
    print(f"  1. {RUN_S1_REVIEW}  (S1 | needs_review | orders)")
    print(f"  2. {RUN_VERIFIED}  (S1 | completed / verified_recovery | orders)")
    print(f"  3. {RUN_S5_FALSE_ALARM}  (S5 | completed / false_alarm_closed | gateway)")
    print(f"  4. {RUN_S4_ESCALATED}  (S4 | escalated | inventory | gate_rejection_count=1)")
    print("")
    print("UI URL: http://127.0.0.1:4173")
    print("Synthetic Demo Credentials:")
    print("  Reviewer: reviewer@opspilot.local / demo-password")
    print("  Viewer:   viewer@opspilot.local   / demo-password")

    if seed_only:
        return

    dist_dir = WEB_DIR / "dist"
    if rebuild or not dist_dir.exists():
        print("\nBuilding production bundle...")
        npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
        env = {**os.environ, "VITE_API_BASE_URL": ""}
        subprocess.run([npm_cmd, "run", "build"], cwd=str(WEB_DIR), env=env, check=True)

    api_env = {**os.environ, "E2E_STATE_FILE": str(OFFLINE_STATE_FILE)}
    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "e2e.offline_api:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=str(WEB_DIR),
        env=api_env,
    )
    npx_cmd = "npx.cmd" if os.name == "nt" else "npx"
    preview_proc = subprocess.Popen(
        [npx_cmd, "vite", "preview", "--host", "127.0.0.1", "--port", "4173", "--strictPort"],
        cwd=str(WEB_DIR),
        shell=(os.name == "nt"),
    )

    try:
        _wait_for_http("http://127.0.0.1:8000/healthz")
        _wait_for_http("http://127.0.0.1:4173")
        print("\nServers running! Press Ctrl+C to stop.")
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nStopping Feature 11 demo servers...")
    finally:
        for proc in (preview_proc, api_proc):
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
                proc.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description="Feature 11 Review UI Demo Seeder & Launcher")
    parser.add_argument("--mode", choices=("offline", "live"), default="offline")
    parser.add_argument("--seed-only", action="store_true", help="Write/seed demo data and exit without starting servers")
    parser.add_argument("--rebuild", action="store_true", help="Force vite build before starting offline preview")
    args = parser.parse_args()

    if args.mode == "live":
        db_url = os.environ.get(
            "DATABASE_URL",
            "postgresql+psycopg://opspilot:opspilot_dev_password@127.0.0.1:5432/opspilot",
        )
        seed_live_postgres(db_url)
        codespace = os.environ.get("CODESPACE_NAME")
        ui_url = f"https://{codespace}-5173.app.github.dev" if codespace else "http://127.0.0.1:5173"
        print("=== OpsPilot Feature 11 Demo (Codespaces / Live Lab Mode) ===")
        print(f"UI URL:  {ui_url}")
        print("API URL: http://127.0.0.1:8000")
        print("Synthetic Demo Credentials (acme-corp):")
        print("  Reviewer: reviewer@acme.example.com / acme_reviewer_pw")
        print("  Viewer:   viewer@acme.example.com   / acme_viewer_pw")
    else:
        run_offline_demo(seed_only=args.seed_only, rebuild=args.rebuild)


if __name__ == "__main__":
    main()
