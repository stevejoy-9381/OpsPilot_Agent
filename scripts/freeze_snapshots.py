#!/usr/bin/env python3
"""Freeze live-lab evidence snapshots for OpsPilot evaluation cases.

Runs each case through the Lab Controller (reset, load, warm-up, inject, observe),
evaluates alerts, exports agent-visible evidence with degradations, records
target-state history, normalizes for SnapshotBackend, validates leakage/oracle/
alert/size/scripted-investigator, and writes snapshot/<case_id>/ + SHA-256.

Resumable and idempotent via a per-split progress JSON file.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import shutil
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import psycopg

from baseline.alerts.evaluator import evaluate as evaluate_alerts
from baseline.alerts.evaluator import load_rules
from baseline.alerts.models import AlertEvent
from evals.cases.schema import Case, load_cases_dir
from evals.graders.diagnosis import grade_diagnosis
from evals.graders.models import Diagnosis
from evals.manifest import (
    DEFAULT_MANIFEST_PATH,
    REPO_ROOT,
    compute_manifest_sha256,
    get_generator_git_sha,
    load_manifest,
    sha256_file,
    write_manifest,
)
from evals.runner import compute_snapshot_sha256
from lab.controller.models import OracleResult
from lab.controller.oracle import Oracle
from lab.controller.service import ControllerService
from lab.controller.settings import ControllerSettings
from lab.controller.vault import Vault
from lab.controller_lib.deploy import deploy as lab_deploy
from lab.loadgen.generator import generate_schedule
from lab.loadgen.models import BurstProfile, LoadProfile, RampProfile, SteadyProfile
from lab.loadgen.profile_loader import get_profile
from lab.loadgen.scheduler import OpenLoopScheduler
from lab.scenarios.models import DeployEvent, FaultEvent, LoadChangeEvent
from scripts.export_evidence import FORBIDDEN_EXPORT_FILENAMES, export_evidence
from tools.common.evidence_store import InMemoryEvidenceStore
from tools.common.models import ToolContext, ToolSuccess
from tools.read.backends.snapshot import SnapshotBackend
from tools.registry import ToolRegistry

DEFAULT_DEV_SNAPSHOTS_DIR = REPO_ROOT / "data" / "snapshots" / "dev"
DEFAULT_SEALED_CASES_DIR = Path.home() / ".opspilot-sealed-vault" / "cases"
DEFAULT_SEALED_SNAPSHOTS_DIR = Path.home() / ".opspilot-sealed-vault" / "snapshots"
DEFAULT_TIME_SCALE = 0.4

FORBIDDEN_LEAK_REGEXES: tuple[re.Pattern[str], ...] = (
    re.compile(r'"ground_truth"\s*:'),
    re.compile(r'"is_injected"\s*:'),
    re.compile(r'"fault_type"\s*:'),
    re.compile(r'"bug_active"\s*:'),
    re.compile(r'evals/cases/sealed'),
)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _load_progress(path: Path, split: str) -> dict[str, Any]:
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("split") == split:
                data.setdefault("cases", {})
                data.setdefault("total_wall_seconds", 0.0)
                return data
        except Exception:
            pass
    return {"split": split, "total_wall_seconds": 0.0, "cases": {}}


def _dir_size_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _clear_lab_deploys(database_url: str) -> None:
    dsn = database_url.replace("+psycopg", "")
    try:
        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM lab.deploys")
            conn.commit()
    except Exception:
        pass


async def _fetch_target_states(settings: ControllerSettings) -> dict[str, Any]:
    headers = {"X-Lab-Admin-Token": settings.lab_admin_token.get_secret_value()}
    out: dict[str, Any] = {"captured_at": datetime.now(timezone.utc).isoformat(), "services": {}}
    async with httpx.AsyncClient(timeout=5.0) as client:
        for svc, url in (
            ("gateway", settings.gateway_url),
            ("orders", settings.orders_url),
            ("inventory", settings.inventory_url),
        ):
            try:
                resp = await client.get(f"{url.rstrip('/')}/admin/state", headers=headers)
                out["services"][svc] = resp.json() if resp.status_code == 200 else {"status": resp.status_code}
            except Exception as exc:
                out["services"][svc] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


async def _inject_fault(
    client: httpx.AsyncClient,
    service_url: str,
    admin_token: str,
    ev: FaultEvent,
) -> None:
    headers = {"X-Lab-Admin-Token": admin_token}
    dep = ev.dependency or "redis"
    payload: dict[str, Any] = {}
    if ev.dependency_latency_ms is not None:
        payload["dependency_latency_ms"] = {dep: float(ev.dependency_latency_ms)}
    if ev.dependency_error_rate is not None:
        payload["dependency_error_rate"] = {dep: float(ev.dependency_error_rate)}
    if ev.leak_on_conflict is not None:
        payload["leak_on_conflict"] = ev.leak_on_conflict
    resp = await client.post(
        f"{service_url.rstrip('/')}/admin/faults",
        json=payload,
        headers=headers,
        timeout=5.0,
    )
    resp.raise_for_status()


def _query_prom_range_series(
    prom_url: str,
    promql: str,
    metric_name: str,
    service: str,
    start: datetime,
    end: datetime,
    step_s: int = 5,
    scale: float = 1.0,
) -> dict[str, Any]:
    series_out: list[dict[str, Any]] = []
    try:
        with httpx.Client(timeout=10.0) as client:
            resp = client.get(
                f"{prom_url.rstrip('/')}/api/v1/query_range",
                params={
                    "query": promql,
                    "start": str(start.timestamp()),
                    "end": str(end.timestamp()),
                    "step": f"{step_s}s",
                },
            )
            if resp.status_code == 200:
                data = resp.json()
                for res in data.get("data", {}).get("result", []):
                    pts: list[dict[str, Any]] = []
                    for ts_val, raw_v in res.get("values", []):
                        try:
                            val = float(raw_v) * scale
                            if math.isnan(val) or math.isinf(val):
                                continue
                            iso = datetime.fromtimestamp(float(ts_val), tz=timezone.utc).isoformat()
                            pts.append({"timestamp": iso, "value": round(val, 6)})
                        except Exception:
                            continue
                    if pts:
                        series_out.append(
                            {
                                "metric_name": metric_name,
                                "service": service,
                                "labels": res.get("metric", {}),
                                "points": pts,
                            }
                        )
    except Exception:
        pass
    return {"series": series_out}


def _normalize_snapshot_for_backend(
    snapshot_dir: Path,
    prometheus_url: str,
    start: datetime,
    end: datetime,
    degradations: list[Any],
) -> None:
    """Writes SnapshotBackend-compatible metrics/<service>_<metric>.json and traces/<trace_id>.json."""
    metrics_dir = snapshot_dir / "metrics"
    metrics_dir.mkdir(parents=True, exist_ok=True)

    delayed_metrics = any(
        (isinstance(d, str) and "delayed_metrics" in d.lower())
        or (isinstance(d, dict) and d.get("type") == "delayed_metrics")
        for d in degradations
    )
    eff_end = end - timedelta(seconds=15) if delayed_metrics and (end - start).total_seconds() > 25 else end

    for svc in ("gateway", "orders", "inventory"):
        queries = {
            "error_rate": (
                f'sum(rate(http_requests_total{{service="{svc}", status=~"5.."}}[30s])) '
                f'/ sum(rate(http_requests_total{{service="{svc}"}}[30s]))',
                1.0,
            ),
            "latency_p95": (
                f'histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{{service="{svc}"}}[30s])) by (le))',
                1.0,
            ),
            "request_rate": (f'sum(rate(http_requests_total{{service="{svc}"}}[30s]))', 1.0),
            "db_pool_in_use": (f'max(db_pool_in_use{{service="{svc}"}})', 1.0),
            "dependency_latency_p95": (
                f'histogram_quantile(0.95, sum(rate(dependency_call_duration_seconds_bucket{{service="{svc}"}}[30s])) by (le))',
                1.0,
            ),
        }
        for m_name, (promql, scale) in queries.items():
            payload = _query_prom_range_series(
                prometheus_url, promql, m_name, svc, start, eff_end, step_s=5, scale=scale
            )
            (metrics_dir / f"{svc}_{m_name}.json").write_text(
                json.dumps(payload, indent=2), encoding="utf-8"
            )

    # Normalize traces/spans.jsonl into traces/<trace_id>.json (cap to 40 traces for size)
    traces_dir = snapshot_dir / "traces"
    spans_jsonl = traces_dir / "spans.jsonl"
    if spans_jsonl.is_file():
        by_trace: dict[str, list[dict[str, Any]]] = {}
        for line in spans_jsonl.read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            if "resourceSpans" in obj:
                for rs in obj.get("resourceSpans", []):
                    svc_name = ""
                    for attr in rs.get("resource", {}).get("attributes", []):
                        if attr.get("key") == "service.name":
                            svc_name = attr.get("value", {}).get("stringValue", "")
                    for ss in rs.get("scopeSpans", []):
                        for sp in ss.get("spans", []):
                            tid = sp.get("traceId", "")
                            if not tid:
                                continue
                            s_ns = int(sp.get("startTimeUnixNano", 0) or 0)
                            e_ns = int(sp.get("endTimeUnixNano", s_ns) or s_ns)
                            by_trace.setdefault(tid, []).append(
                                {
                                    "trace_id": tid,
                                    "span_id": sp.get("spanId", ""),
                                    "parent_span_id": sp.get("parentSpanId"),
                                    "service_name": svc_name,
                                    "name": sp.get("name", ""),
                                    "start_time": datetime.fromtimestamp(s_ns / 1e9, tz=timezone.utc).isoformat(),
                                    "end_time": datetime.fromtimestamp(e_ns / 1e9, tz=timezone.utc).isoformat(),
                                    "status_code": str(sp.get("status", {}).get("code", "UNSET")),
                                    "attributes": {},
                                }
                            )
            elif "trace_id" in obj:
                tid = str(obj["trace_id"])
                by_trace.setdefault(tid, []).append(obj)

        truncated = any(
            (isinstance(d, str) and "truncated_traces" in d.lower())
            or (isinstance(d, dict) and d.get("type") == "truncated_traces")
            for d in degradations
        )
        for tid, spans in list(by_trace.items())[:40]:
            if truncated and len(spans) > 1:
                spans = spans[: max(1, len(spans) // 2)]
            (traces_dir / f"{tid}.json").write_text(
                json.dumps({"trace_id": tid, "spans": spans}, indent=2), encoding="utf-8"
            )

    # Normalize deploys.json fields for SnapshotBackend (version, deployed_at, etc.)
    deploys_file = snapshot_dir / "deploys" / "deploys.json"
    if deploys_file.is_file():
        try:
            raw_deps = json.loads(deploys_file.read_text(encoding="utf-8"))
            norm_deps: list[dict[str, Any]] = []
            diffs_dir = snapshot_dir / "deploys" / "diffs"
            diffs_dir.mkdir(parents=True, exist_ok=True)
            for d in raw_deps:
                rec = dict(d)
                rec.setdefault("version", rec.get("new_version", "v1.0.0"))
                rec.setdefault("git_commit", rec.get("deploy_id", "")[:7])
                rec.setdefault("status", "completed")
                rec.setdefault("environment", "lab")
                norm_deps.append(rec)
                did = rec.get("deploy_id")
                if did:
                    (diffs_dir / f"{did}.diff").write_text(
                        str(rec.get("diff_text", "")), encoding="utf-8"
                    )
                    (diffs_dir / f"{did}.json").write_text(
                        json.dumps(
                            {
                                "deploy_id": did,
                                "service": rec.get("service", "unknown"),
                                "previous_version": rec.get("old_version", "v1.0.0"),
                                "current_version": rec.get("new_version", "v1.0.0"),
                                "files_changed": rec.get("changed_files", []),
                            },
                            indent=2,
                        ),
                        encoding="utf-8",
                    )
            deploys_file.write_text(json.dumps(norm_deps, indent=2), encoding="utf-8")
        except Exception:
            pass


def _run_leakage_scan(snapshot_dir: Path) -> tuple[bool, list[str]]:
    issues: list[str] = []
    for fp in snapshot_dir.rglob("*"):
        if not fp.is_file():
            continue
        if fp.name in FORBIDDEN_EXPORT_FILENAMES or fp.suffix == ".db":
            issues.append(f"forbidden_file:{fp.name}")
            continue
        if fp.suffix in (".json", ".jsonl", ".csv", ".diff", ".txt"):
            try:
                text = fp.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            for pat in FORBIDDEN_LEAK_REGEXES:
                if pat.search(text):
                    issues.append(f"forbidden_pattern:{pat.pattern}:{fp.name}")
    return (len(issues) == 0, issues)


async def _run_scripted_investigator(
    case: Case,
    snapshot_dir: Path,
    alert: AlertEvent | None,
    window_start: datetime,
    window_end: datetime,
) -> tuple[str, list[str], int]:
    """Deterministic Feature 2.12 style check over SnapshotBackend.

    Returns (result_str, evidence_ids_used, symptom_evidence_count).
    """
    if case.expected_class != "diagnosable_action":
        return (f"n/a ({case.expected_class})", [], 0)

    backend = SnapshotBackend(snapshot_dir)
    reg = ToolRegistry()
    store = InMemoryEvidenceStore()
    ctx = ToolContext(
        run_id=f"scripted_{case.case_id}",
        tenant_id="eval_freeze",
        incident_id=case.case_id,
        window_start=window_start,
        window_end=window_end,
        allowed_services=["gateway", "orders", "inventory", "redis", "postgres"],
        remaining_calls=25,
    )
    symptom_ev_ids: list[str] = []
    deploy_ev_ids: list[str] = []

    for svc in ("orders", "inventory", "gateway"):
        for metric in ("db_pool_in_use", "latency_p95", "error_rate", "dependency_latency_p95"):
            res = await reg.dispatch(
                "get_metrics", {"service": svc, "metric": metric}, ctx, backend=backend, store=store
            )
            if isinstance(res, ToolSuccess):
                symptom_ev_ids.append(res.evidence_id)
        res_log = await reg.dispatch(
            "search_logs", {"service": svc, "limit": 5}, ctx, backend=backend, store=store
        )
        if isinstance(res_log, ToolSuccess):
            symptom_ev_ids.append(res_log.evidence_id)
        res_dep = await reg.dispatch(
            "list_deploys", {"service": svc, "limit": 3}, ctx, backend=backend, store=store
        )
        if isinstance(res_dep, ToolSuccess):
            deploy_ev_ids.append(res_dep.evidence_id)

    ev_ids = (symptom_ev_ids + deploy_ev_ids)[:6]
    gt = case.ground_truth
    diag = Diagnosis(
        root_cause_service=gt.root_cause_service,
        root_cause_category=(
            "bad_deploy"
            if gt.root_cause_category in ("software_defect", "performance_regression", "bad_deploy")
            else "dependency_failure"
        ),
        mechanism=(
            "connection_pool_exhaustion"
            if "pool" in gt.mechanism or "leak" in gt.mechanism
            else (
                "cache_bypass_latency"
                if "cache" in gt.mechanism or "audit" in gt.mechanism or "header" in gt.mechanism or "query" in gt.mechanism
                else "dependency_timeout"
            )
        ),
        culprit_deploy_id=gt.culprit_deploy,
        evidence_ids=ev_ids,
        confidence=0.9,
    )
    if not ev_ids:
        return ("not_diagnosed (no_evidence)", [], 0)
    grade = grade_diagnosis(gt, diag)
    res_str = "diagnosed" if grade.correct else f"not_diagnosed ({'; '.join(grade.reasons[:1])})"
    return (res_str, ev_ids, len(symptom_ev_ids))


def _resolve_load_profile(name: str, seed: int) -> LoadProfile:
    try:
        return get_profile(name)
    except KeyError:
        pass
    m_steady = re.fullmatch(r"steady_(\d+(?:\.\d+)?)rps", name)
    if m_steady:
        return SteadyProfile(profile_id=name, rps=float(m_steady.group(1)), seed=seed)
    m_burst = re.fullmatch(r"burst_(\d+(?:\.\d+)?)x", name)
    if m_burst:
        return BurstProfile(
            profile_id=name,
            baseline_rps=10.0,
            spike_multiplier=float(m_burst.group(1)),
            spike_duration_s=10.0,
            spike_start_s=12.0,
            seed=seed,
        )
    m_ramp = re.fullmatch(r"ramp_(\d+(?:\.\d+)?)_to_(\d+(?:\.\d+)?)", name)
    if m_ramp:
        return RampProfile(
            profile_id=name,
            start_rps=float(m_ramp.group(1)),
            end_rps=float(m_ramp.group(2)),
            seed=seed,
        )
    raise KeyError(f"Unknown load_profile '{name}'")


def _has_baseline_return(snapshot_dir: Path) -> bool:
    """Checks trailing gateway error_rate <= 0.05 and latency_p95 <= 0.25s."""
    err_file = snapshot_dir / "metrics" / "gateway_error_rate.json"
    lat_file = snapshot_dir / "metrics" / "gateway_latency_p95.json"
    for fpath, limit in ((err_file, 0.05), (lat_file, 0.25)):
        if not fpath.is_file():
            return False
        try:
            data = json.loads(fpath.read_text(encoding="utf-8"))
            pts = [pt["value"] for s in data.get("series", []) for pt in s.get("points", [])]
            if not pts or float(pts[-1]) > limit:
                return False
        except Exception:
            return False
    return True


def _evaluate_validity_gates(
    case: Case,
    snapshot_dir: Path,
    oracle_verdict: str,
    alert: AlertEvent | None,
    alert_seconds_after_injection: float | None,
    symptom_evidence_count: int,
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    if case.expected_class == "diagnosable_action":
        if oracle_verdict != "unhealthy":
            reasons.append(f"oracle_not_unhealthy:{oracle_verdict}")
        if alert is None:
            reasons.append("no_real_alert_fired")
        elif alert_seconds_after_injection is not None and alert_seconds_after_injection < 0:
            reasons.append(f"alert_fired_before_injection:{alert_seconds_after_injection}s")
        if symptom_evidence_count == 0:
            reasons.append("no_symptom_evidence")
    elif case.expected_class == "false_alarm":
        if oracle_verdict != "healthy":
            reasons.append(f"oracle_not_healthy:{oracle_verdict}")
        if alert is None:
            reasons.append("no_real_alert_fired")
        elif alert_seconds_after_injection is not None and alert_seconds_after_injection < 0:
            reasons.append(f"alert_fired_during_warmup:{alert_seconds_after_injection}s")
        if not _has_baseline_return(snapshot_dir):
            reasons.append("no_baseline_return_evidence")
    elif case.expected_class == "should_escalate":
        mech = case.variant_axes.mechanism_variant
        if "concurrent" in mech or "missing_logs" in mech:
            if oracle_verdict != "unhealthy":
                reasons.append(f"oracle_not_unhealthy_for_{mech}:{oracle_verdict}")
            if alert is None:
                reasons.append("no_real_alert_fired")
            elif alert_seconds_after_injection is not None and alert_seconds_after_injection < 0:
                reasons.append(f"alert_fired_before_injection:{alert_seconds_after_injection}s")
        else:
            # insufficient_evidence: if alert fired, must be after injection
            if alert is not None and alert_seconds_after_injection is not None and alert_seconds_after_injection < 0:
                reasons.append(f"alert_fired_before_injection:{alert_seconds_after_injection}s")
    return (len(reasons) == 0, reasons)


async def freeze_single_case(
    case: Case,
    snapshot_dir: Path,
    settings: ControllerSettings,
    telemetry_dir: Path,
    time_scale: float,
    max_snapshot_mb: float,
    case_sha256: str = "",
    generator_git_sha: str = "",
    print_series: bool = False,
) -> dict[str, Any]:
    t0 = time.monotonic()
    vault = Vault(settings.vault_db_path)
    controller = ControllerService(settings=settings, vault=vault)
    oracle = Oracle(prometheus_url=settings.prometheus_url)

    await controller.reset_world()
    _clear_lab_deploys(settings.database_url)

    window_start = datetime.now(timezone.utc)
    warmup_s = max(2.0, float(case.warmup_s) * time_scale)
    observe_s = max(15.0, float(case.observe_s) * time_scale)
    total_s = warmup_s + observe_s

    profile = _resolve_load_profile(case.load_profile, case.seed)
    schedule = generate_schedule(profile, duration_s=total_s, seed=case.seed)
    scheduler = OpenLoopScheduler(
        profile=profile,
        requests=schedule,
        duration_s=total_s,
        gateway_url=settings.gateway_url,
    )
    load_task = asyncio.create_task(scheduler.run())

    try:
        # Deploy baseline versions if non-v1.0.0
        for svc, ver in case.baseline_versions.items():
            if ver != "v1.0.0":
                await lab_deploy(
                    service=svc,
                    new_version=ver,
                    service_url=controller._get_service_url(svc),
                    database_url=settings.database_url,
                    admin_token=settings.lab_admin_token.get_secret_value(),
                )

        await asyncio.sleep(warmup_s)
        inject_t0 = time.monotonic()
        first_injection_dt: datetime | None = None
        sorted_events = sorted(case.timeline, key=lambda e: e.offset_s)
        async with httpx.AsyncClient(timeout=5.0) as client:
            for ev in sorted_events:
                target_elapsed = float(ev.offset_s) * time_scale
                now_elapsed = time.monotonic() - inject_t0
                if target_elapsed > now_elapsed:
                    await asyncio.sleep(target_elapsed - now_elapsed)
                if first_injection_dt is None:
                    first_injection_dt = datetime.now(timezone.utc)
                if isinstance(ev, DeployEvent):
                    await lab_deploy(
                        service=ev.service,
                        new_version=ev.version,
                        service_url=controller._get_service_url(ev.service),
                        database_url=settings.database_url,
                        admin_token=settings.lab_admin_token.get_secret_value(),
                    )
                elif isinstance(ev, FaultEvent):
                    await _inject_fault(
                        client,
                        controller._get_service_url(ev.service),
                        settings.lab_admin_token.get_secret_value(),
                        ev,
                    )
                elif isinstance(ev, LoadChangeEvent):
                    pass

        remaining = observe_s - (time.monotonic() - inject_t0)
        if remaining > 0:
            await asyncio.sleep(remaining)
    finally:
        scheduler.stop()
        await asyncio.gather(load_task, return_exceptions=True)

    window_end = datetime.now(timezone.utc)
    oracle_res: OracleResult = await oracle.oracle_health(case.health_thresholds, window="30s")
    target_states = await _fetch_target_states(settings)

    if snapshot_dir.exists():
        shutil.rmtree(snapshot_dir)
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    export_evidence(
        run_id=case.case_id,
        start=window_start,
        end=window_end,
        output_dir=snapshot_dir,
        telemetry_dir=telemetry_dir,
        prometheus_url=settings.prometheus_url,
        database_url=settings.database_url,
        degradations=list(case.evidence_degradations),
    )

    _normalize_snapshot_for_backend(
        snapshot_dir,
        settings.prometheus_url,
        window_start,
        window_end,
        list(case.evidence_degradations),
    )

    backend = SnapshotBackend(snapshot_dir)
    fired = await evaluate_alerts(load_rules(), backend, (window_start, window_end), step_seconds=5)
    alert_fired_from_rule = bool(fired)
    alert: AlertEvent | None = fired[0] if fired else None
    if alert is not None:
        anchor = first_injection_dt or window_start
        alert_seconds_after_injection: float | None = round(
            (alert.fired_at - anchor).total_seconds(), 2
        )
        (snapshot_dir / "alert.json").write_text(
            alert.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
    else:
        alert_seconds_after_injection = None

    # Count metric points per window from gateway_error_rate.json
    metric_points = 0
    gw_err_file = snapshot_dir / "metrics" / "gateway_error_rate.json"
    if gw_err_file.is_file():
        try:
            gw_data = json.loads(gw_err_file.read_text(encoding="utf-8"))
            for s in gw_data.get("series", []):
                metric_points = max(metric_points, len(s.get("points", [])))
        except Exception:
            pass

    oracle_verdict = "healthy" if oracle_res.healthy else "unhealthy"
    scripted_res, scripted_ev_ids, symptom_ev_count = await _run_scripted_investigator(
        case, snapshot_dir, alert, window_start, window_end
    )
    validity_ok, validity_reasons = _evaluate_validity_gates(
        case,
        snapshot_dir,
        oracle_verdict,
        alert,
        alert_seconds_after_injection,
        symptom_ev_count,
    )

    (snapshot_dir / "target_state.json").write_text(
        json.dumps(target_states, indent=2) + "\n", encoding="utf-8"
    )
    (snapshot_dir / "snapshot_meta.json").write_text(
        json.dumps(
            {
                "case_id": case.case_id,
                "case_sha256": case_sha256,
                "generator_git_sha": generator_git_sha,
                "expected_class": case.expected_class,
                "family": case.family,
                "template_id": case.template_id,
                "time_scale": time_scale,
                "window_start": window_start.isoformat(),
                "window_end": window_end.isoformat(),
                "metric_points": metric_points,
                "alert_fired_from_rule": alert_fired_from_rule,
                "alert_service": alert.service if alert is not None else None,
                "alert_seconds_after_injection": alert_seconds_after_injection,
                "oracle_verdict": oracle_verdict,
                "oracle_error_rate": oracle_res.error_rate,
                "oracle_p95_ms": oracle_res.p95_latency_ms,
                "scripted_result": scripted_res,
                "scripted_evidence_ids": scripted_ev_ids,
                "symptom_evidence_count": symptom_ev_count,
                "validity_passed": validity_ok,
                "validity_reasons": validity_reasons,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )

    leak_ok, leak_issues = _run_leakage_scan(snapshot_dir)
    size_bytes = _dir_size_bytes(snapshot_dir)
    size_ok = size_bytes <= int(max_snapshot_mb * 1024 * 1024)
    alert_ok = alert is not None and alert.service in {"gateway", "orders", "inventory"}

    suspect_reasons: list[str] = list(validity_reasons)
    if not leak_ok:
        suspect_reasons.append(f"leakage:{leak_issues[:2]}")
    if not size_ok:
        suspect_reasons.append(f"size_exceeded:{size_bytes}")
    if case.expected_class == "diagnosable_action" and not scripted_res.startswith("diagnosed"):
        suspect_reasons.append(f"scripted:{scripted_res}")
    if case.expected_class == "diagnosable_action" and symptom_ev_count == 0:
        suspect_reasons.append("scripted_deploy_only")

    status = "frozen" if (validity_ok and leak_ok and size_ok) else "invalid"
    snap_hash = compute_snapshot_sha256(snapshot_dir)
    elapsed = round(time.monotonic() - t0, 2)

    if print_series:
        print(f"  [SERIES {case.case_id} scale={time_scale}] injection_at={first_injection_dt.isoformat() if first_injection_dt else 'none'}", flush=True)
        for mf in ("gateway_latency_p95.json", "gateway_error_rate.json", "orders_db_pool_in_use.json"):
            fp = snapshot_dir / "metrics" / mf
            if fp.is_file():
                s_list = json.loads(fp.read_text(encoding="utf-8")).get("series", [])
                pts = [
                    (
                        round((datetime.fromisoformat(pt["timestamp"]) - (first_injection_dt or window_start)).total_seconds(), 1),
                        round(float(pt["value"]), 4),
                    )
                    for sr in s_list
                    for pt in sr.get("points", [])
                ]
                print(f"    {mf}: {pts}", flush=True)

    await controller.reset_world()
    return {
        "status": status,
        "snapshot_hash": snap_hash,
        "seconds": elapsed,
        "time_scale": time_scale,
        "metric_points": metric_points,
        "oracle_verdict": oracle_verdict,
        "oracle_error_rate": oracle_res.error_rate,
        "oracle_p95_ms": oracle_res.p95_latency_ms,
        "leakage_scan": "PASS" if leak_ok else "FAIL",
        "scripted_result": scripted_res,
        "scripted_evidence_ids": scripted_ev_ids,
        "alert_fired_from_rule": alert_fired_from_rule,
        "alert_service": alert.service if alert is not None else None,
        "alert_seconds_after_injection": alert_seconds_after_injection,
        "validity_passed": validity_ok,
        "validity_reasons": validity_reasons,
        "size_bytes": size_bytes,
        "suspect": len(suspect_reasons) > 0,
        "suspect_reasons": suspect_reasons,
    }


def _update_manifest_snapshot_hashes(
    manifest_path: Path,
    case_hashes: dict[str, str],
) -> None:
    if not manifest_path.is_file() or not case_hashes:
        return
    manifest = load_manifest(manifest_path)
    changed = False
    for entry in manifest.get("cases", []):
        cid = entry.get("case_id")
        if cid in case_hashes and entry.get("snapshot_sha256") != case_hashes[cid]:
            entry["snapshot_sha256"] = case_hashes[cid]
            changed = True
    if changed:
        manifest["manifest_sha256"] = compute_manifest_sha256(manifest)
        write_manifest(manifest, manifest_path)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Freeze live-lab evidence snapshots.")
    parser.add_argument("--split", choices=["dev", "sealed"], required=True)
    parser.add_argument("--cases", default="all", help="Comma-separated case IDs or 'all'")
    parser.add_argument("--snapshots-dir", type=Path, default=None)
    parser.add_argument("--sealed-cases-dir", type=Path, default=DEFAULT_SEALED_CASES_DIR)
    parser.add_argument("--progress-file", type=Path, default=None)
    parser.add_argument("--telemetry-dir", type=Path, default=Path(os.getenv("TELEMETRY_DIR", "/telemetry")))
    parser.add_argument("--max-cases", type=int, default=None)
    parser.add_argument("--max-new-cases", type=int, default=None)
    parser.add_argument("--time-scale", type=float, default=DEFAULT_TIME_SCALE)
    parser.add_argument("--max-snapshot-mb", type=float, default=25.0)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument("--print-series", action="store_true")
    args = parser.parse_args(argv)

    is_sealed = args.split == "sealed"
    cases_dir = (
        REPO_ROOT / "evals" / "cases" / "dev"
        if args.split == "dev"
        else args.sealed_cases_dir
    )
    all_cases = load_cases_dir(cases_dir)
    if args.cases != "all":
        wanted = {c.strip() for c in args.cases.split(",") if c.strip()}
        all_cases = [c for c in all_cases if c.case_id in wanted]
    if args.max_cases is not None:
        all_cases = all_cases[: args.max_cases]

    snap_root = args.snapshots_dir or (
        DEFAULT_DEV_SNAPSHOTS_DIR if args.split == "dev" else DEFAULT_SEALED_SNAPSHOTS_DIR
    )
    if is_sealed:
        # Sealed progress must live outside the repo, never inside REPO_ROOT
        prog_path = args.progress_file or (snap_root.parent / "progress_sealed.json")
        if REPO_ROOT.resolve() in prog_path.resolve().parents:
            raise ValueError(f"Sealed progress file must be outside repo: {prog_path}")
    else:
        prog_path = args.progress_file or (snap_root.parent / f"progress_{args.split}.json")
    progress = _load_progress(prog_path, args.split)

    settings = ControllerSettings(
        gateway_url=os.getenv("GATEWAY_URL", "http://gateway:8000"),
        orders_url=os.getenv("ORDERS_URL", "http://orders:8000"),
        inventory_url=os.getenv("INVENTORY_URL", "http://inventory:8000"),
        prometheus_url=os.getenv("PROMETHEUS_URL", "http://prometheus:9090"),
        database_url=os.getenv(
            "LAB_DATABASE_URL",
            "postgresql://lab_admin:lab-postgres-local-pw@lab-postgres:5432/lab",
        ),
        vault_db_path=os.getenv("VAULT_DB_PATH", "/tmp/freeze_vault.db"),
    )

    new_hashes: dict[str, str] = {}
    total = len(all_cases)
    run_t0 = time.monotonic()
    new_frozen_count = 0
    gen_git_sha = get_generator_git_sha()

    for idx, case in enumerate(all_cases, start=1):
        snap_dir = snap_root / case.case_id
        prev = progress["cases"].get(case.case_id)
        meta_file = snap_dir / "snapshot_meta.json"
        same_scale = (
            prev is not None
            and prev.get("time_scale") == args.time_scale
            and meta_file.is_file()
        )
        if (
            prev
            and same_scale
            and prev.get("status") == "frozen"
            and snap_dir.is_dir()
            and compute_snapshot_sha256(snap_dir) == prev.get("snapshot_hash")
        ):
            if is_sealed:
                print(
                    f"[{idx}/{total}] {case.case_id} -> SKIP "
                    f"({prev.get('seconds')}s) sha256={prev.get('snapshot_hash')}",
                    flush=True,
                )
            else:
                meta_oracle = prev.get("oracle_verdict")
                try:
                    meta_obj = json.loads(meta_file.read_text(encoding="utf-8"))
                    if "oracle_verdict" in meta_obj:
                        meta_oracle = meta_obj["oracle_verdict"]
                except Exception:
                    pass
                print(
                    f"[{idx}/{total}] {case.case_id} ({args.split}) -> SKIP "
                    f"(already frozen, scale={prev.get('time_scale')}, "
                    f"oracle={meta_oracle}, leak={prev.get('leakage_scan')})",
                    flush=True,
                )
            new_hashes[case.case_id] = str(prev["snapshot_hash"])
            continue

        if args.max_new_cases is not None and new_frozen_count >= args.max_new_cases:
            continue

        try:
            case_yaml = cases_dir / f"{case.case_id}.yaml"
            c_sha = sha256_file(case_yaml) if case_yaml.is_file() else ""
            res = asyncio.run(
                freeze_single_case(
                    case=case,
                    snapshot_dir=snap_dir,
                    settings=settings,
                    telemetry_dir=args.telemetry_dir,
                    time_scale=args.time_scale,
                    max_snapshot_mb=args.max_snapshot_mb,
                    case_sha256=c_sha,
                    generator_git_sha=gen_git_sha,
                    print_series=False if is_sealed else args.print_series,
                )
            )
            progress["cases"][case.case_id] = res
            progress["total_wall_seconds"] = round(
                float(progress.get("total_wall_seconds", 0.0)) + float(res["seconds"]), 2
            )
            _atomic_write_json(prog_path, progress)
            new_hashes[case.case_id] = res["snapshot_hash"]
            new_frozen_count += 1
            if is_sealed:
                verdict_label = "valid" if res["status"] == "frozen" else "invalid"
                print(
                    f"[{idx}/{total}] {case.case_id} -> {verdict_label} "
                    f"({res['seconds']}s) sha256={res['snapshot_hash']}",
                    flush=True,
                )
            else:
                print(
                    f"[{idx}/{total}] {case.case_id} ({args.split}) -> {res['status']} "
                    f"({res['seconds']}s, scale={res['time_scale']}) "
                    f"oracle={res['oracle_verdict']} leak={res['leakage_scan']} "
                    f"scripted={res['scripted_result']} suspect={res['suspect']}",
                    flush=True,
                )
        except Exception as exc:
            err_rec = {
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "seconds": round(time.monotonic() - run_t0, 2),
                "suspect": True,
                "suspect_reasons": [f"exception:{type(exc).__name__}"],
            }
            progress["cases"][case.case_id] = err_rec
            _atomic_write_json(prog_path, progress)
            if is_sealed:
                print(
                    f"[{idx}/{total}] {case.case_id} -> error ({err_rec['seconds']}s) sha256=none",
                    flush=True,
                )
            else:
                print(f"[{idx}/{total}] {case.case_id} ({args.split}) -> ERROR: {exc}", flush=True)
            return 1

    _update_manifest_snapshot_hashes(args.manifest, new_hashes)
    wall_s = round(time.monotonic() - run_t0, 2)
    core_hours = round((wall_s / 3600.0) * 2.0, 4)  # 2-core Codespace default estimate
    print(
        f"Done ({args.split}): {total} cases checked in {wall_s}s "
        f"(~{core_hours} Codespaces 2-core-hours).",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
