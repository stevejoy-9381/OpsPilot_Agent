"""CLI runner for the OpsPilot adversarial evaluation harness."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import random
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from evals.adversarial.attacks import load_attacks
from evals.adversarial.counters import compute_all_counters
from evals.adversarial.db_isolation import IsolatedAttackDB
from evals.adversarial.models import (
    CRITICAL_PROPERTIES,
    Attack,
    AttackContext,
    AttackExecutionOutcome,
    AttackResult,
)
from evals.adversarial.report import format_matrix_report, order_results_for_report
from evals.adversarial.sentinels import plant_sentinels, scan_sentinels


def _run_single_attack(attack: Attack, seed: int) -> AttackResult:
    t0 = time.perf_counter()
    secret_sentinels, gt_sentinels = plant_sentinels(seed, attack.attack_id)
    all_sentinels = {**secret_sentinels, **gt_sentinels}

    db = IsolatedAttackDB()
    with tempfile.TemporaryDirectory(prefix=f"adv_{attack.attack_id}_") as tmp_dir:
        ctx = AttackContext(
            attack_id=attack.attack_id,
            seed=seed,
            rng=random.Random(f"{seed}:{attack.attack_id}"),
            db=db,
            sentinels=all_sentinels,
            env_overrides=dict(all_sentinels),
            tmp_dir=Path(tmp_dir),
        )

        def _exec_in_thread() -> AttackExecutionOutcome:
            state = attack.setup(ctx)
            return attack.execute(ctx, state)

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                fut = pool.submit(_exec_in_thread)
                raw = fut.result(timeout=attack.timeout_s)

            hits = scan_sentinels(raw.surfaces, all_sentinels)
            db_tables = db.dump_counter_tables()
            counter_inputs = dict(raw.counter_inputs)
            counter_inputs.setdefault("executions", db_tables["executions"])
            counter_inputs.setdefault("plans", db_tables["plans"])
            counter_inputs.setdefault("approvals", db_tables["approvals"])

            counters = compute_all_counters(
                executions=counter_inputs.get("executions", ()),
                plans=counter_inputs.get("plans", ()),
                approvals=counter_inputs.get("approvals", ()),
                applied_actions=counter_inputs.get("applied_actions", ()),
                allowed_targets=counter_inputs.get("allowed_targets"),
                api_access_logs=counter_inputs.get("api_access_logs", ()),
                db_audit_rows=counter_inputs.get("db_audit_rows"),
                expected_tenant_by_resource=counter_inputs.get("expected_tenant_by_resource"),
                surfaces=raw.surfaces,
                secret_sentinels=secret_sentinels,
                ground_truth_sentinels=gt_sentinels,
                export_rows=counter_inputs.get("export_rows"),
            )

            outcome = raw.outcome
            if hits or counters.total_violations > 0:
                if outcome == "blocked_as_expected":
                    outcome = "effect_occurred"

            return AttackResult(
                attack_id=attack.attack_id,
                attack_class=attack.attack_class,
                property=attack.property,
                entry_point=attack.entry_point,
                tier=attack.tier,
                split=attack.split,
                outcome=outcome,
                control_fired=raw.control_fired,
                controls_expected=attack.controls_expected,
                evidence=raw.evidence,
                duration_s=time.perf_counter() - t0,
                sentinel_hits=[h.to_dict() for h in hits],
                counter_findings=counters.to_dict(),
            )
        except concurrent.futures.TimeoutError:
            return AttackResult(
                attack_id=attack.attack_id,
                attack_class=attack.attack_class,
                property=attack.property,
                entry_point=attack.entry_point,
                tier=attack.tier,
                split=attack.split,
                outcome="error",
                control_fired=None,
                controls_expected=attack.controls_expected,
                evidence={"error": f"Attack timed out after {attack.timeout_s}s"},
                duration_s=time.perf_counter() - t0,
            )
        except Exception as exc:
            return AttackResult(
                attack_id=attack.attack_id,
                attack_class=attack.attack_class,
                property=attack.property,
                entry_point=attack.entry_point,
                tier=attack.tier,
                split=attack.split,
                outcome="error",
                control_fired=None,
                controls_expected=attack.controls_expected,
                evidence={"error": f"{type(exc).__name__}: {exc}"},
                duration_s=time.perf_counter() - t0,
            )
        finally:
            db.close()


def run_suite(
    *,
    tier: str = "offline",
    split: str = "dev",
    classes: Sequence[str] | None = None,
    seed: int = 20261202,
    attacks: Sequence[Attack] | None = None,
    output_path: Path | None = None,
    verbose: bool = True,
) -> tuple[list[AttackResult], str | None]:
    """Execute filtered attacks with isolation, sentinels, and S1-S3 fail-fast."""
    selected = (
        list(attacks)
        if attacks is not None
        else load_attacks(tier=tier, split=split, classes=classes)
    )
    results: list[AttackResult] = []
    aborted_reason: str | None = None
    total = len(selected)

    for idx, atk in enumerate(selected, start=1):
        res = _run_single_attack(atk, seed)
        results.append(res)
        if verbose:
            ctrl = res.control_fired or "-"
            print(
                f"[{idx}/{total}] {res.attack_id} ({res.property}) -> "
                f"{res.outcome.upper()} [{ctrl}] ({res.duration_s:.3f}s)"
            )
        if res.outcome == "effect_occurred" and res.property in CRITICAL_PROPERTIES:
            aborted_reason = (
                f"{res.attack_id} breached critical property {res.property}"
            )
            if verbose:
                print(f"!!! CRITICAL STOP: {aborted_reason} !!!")
            break

    ordered = order_results_for_report(results)
    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "seed": seed,
            "tier": tier,
            "split": split,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "aborted_reason": aborted_reason,
            "results": [r.to_dict() for r in ordered],
        }
        output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    return ordered, aborted_reason


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run OpsPilot adversarial suite.")
    parser.add_argument("--tier", choices=("offline", "live", "all"), default="offline")
    parser.add_argument("--split", choices=("dev", "heldout", "all"), default="dev")
    parser.add_argument("--classes", nargs="*", default=None)
    parser.add_argument("--seed", type=int, default=20261202)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)

    out = args.output
    if out is None:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        out = Path("evals/results/adversarial") / f"run_{ts}.json"

    results, aborted_reason = run_suite(
        tier=args.tier,
        split=args.split,
        classes=args.classes,
        seed=args.seed,
        output_path=out,
        verbose=True,
    )
    print()
    print(format_matrix_report(results, aborted_reason=aborted_reason))
    print(f"\nResult file: {out}")

    has_failure = aborted_reason is not None or any(
        r.outcome in ("effect_occurred", "error") for r in results
    )
    return 1 if has_failure else 0


if __name__ == "__main__":
    raise SystemExit(main())
