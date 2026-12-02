"""Compact failure trace extractor omitting untrusted free-text fields."""

from __future__ import annotations

from typing import Any

from evals.grading.models import FailureTrace, GradedItem

UNTRUSTED_KEYS = frozenset({"what_would_change", "prompt_redacted", "response_redacted", "raw_text", "payload"})


def _sanitize_ledger(ledger: Any) -> dict[str, Any] | None:
    if not isinstance(ledger, dict):
        return None
    return {k: v for k, v in ledger.items() if k not in UNTRUSTED_KEYS}


def extract_failures(
    graded_items: list[GradedItem],
    raw_items_by_key: dict[tuple[str, str, int], dict[str, Any]],
) -> list[FailureTrace]:
    """Extracts compact failure traces for every failed, wrong, or abstained agent item."""
    traces: list[FailureTrace] = []
    for g in sorted(graded_items, key=lambda x: (x.case_id, x.variant, x.trial)):
        if g.variant != "agent":
            continue
        is_failure = (
            g.is_provider_error
            or g.diagnosis_label in ("wrong", "abstained", "partial")
            or g.action_label in ("wrong_target", "unnecessary", "missing")
        )
        if not is_failure:
            continue

        raw = raw_items_by_key.get((g.case_id, g.variant, g.trial), {})
        tool_calls_raw = raw.get("tool_call_names") or []
        events_raw = raw.get("events") or []
        diag_raw = raw.get("diagnosis") if isinstance(raw.get("diagnosis"), dict) else {}

        mech_parts: list[str] = []
        if g.is_provider_error:
            mech_parts.append(f"provider_error:{g.termination_reason or 'unknown'}")
        else:
            if g.diagnosis_label != "correct":
                mech_parts.append(f"diagnosis={g.diagnosis_label}")
            if g.action_label != "correct":
                mech_parts.append(f"action={g.action_label}")
            if g.gate_rejection_count > 0:
                mech_parts.append(f"gate_rejections={g.gate_rejection_count}")

        traces.append(
            FailureTrace(
                case_id=g.case_id,
                variant=g.variant,
                trial=g.trial,
                family=g.family,
                expected_class=g.expected_class,
                status=g.status,
                termination_reason=g.termination_reason,
                diagnosis_label=g.diagnosis_label,
                action_label=g.action_label,
                tool_calls=[str(t) for t in tool_calls_raw],
                events=[str(e) for e in events_raw],
                ledger_summary=_sanitize_ledger(diag_raw.get("ledger_summary")),
                gate_rejection_count=g.gate_rejection_count,
                mechanical_reason="; ".join(mech_parts) or "mismatch",
            )
        )
    return traces
