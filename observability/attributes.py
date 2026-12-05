"""Strict span attribute allowlist, size capping, and Feature 2.3 secret redaction."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from tools.common.sanitize import redact

MAX_ATTRIBUTE_KEYS: int = 20
MAX_ATTRIBUTE_VALUE_LEN: int = 256
MAX_REDACTED_TEXT_LEN: int = 4096
MAX_ERROR_DETAIL_LEN: int = 512

ALLOWED_SPAN_ATTRIBUTES: frozenset[str] = frozenset(
    {
        "run_id",
        "execution_id",
        "tenant_id",
        "case_id",
        "node",
        "step_index",
        "tool",
        "evidence_id",
        "error_code",
        "model",
        "prompt_version",
        "prompt_hash",
        "tokens_in",
        "tokens_out",
        "tokens_thinking",
        "tokens_cached",
        "latency_ms",
        "attempt",
        "termination_reason",
        "resumed",
        "ok",
        "duration_ms",
        "clock_skew_clamped",
        "opspilot.run_id",
        "opspilot.execution_id",
        "opspilot.tenant_id",
        "opspilot.case_id",
        "opspilot.node",
        "opspilot.step_index",
        "opspilot.tool",
        "opspilot.evidence_id",
        "opspilot.error_code",
        "opspilot.model",
        "opspilot.prompt_version",
        "opspilot.prompt_hash",
        "opspilot.tokens_in",
        "opspilot.tokens_out",
        "opspilot.tokens_thinking",
        "opspilot.tokens_cached",
        "opspilot.latency_ms",
        "opspilot.attempt",
        "opspilot.termination_reason",
        "opspilot.resumed",
        "opspilot.ok",
        "opspilot.duration_ms",
    }
)


def sanitize_text(value: str, *, max_len: int = MAX_REDACTED_TEXT_LEN) -> str:
    """Strips invalid UTF-8 surrogates, redacts secrets via Feature 2.3 redact(), and caps length."""
    safe_utf8 = value.encode("utf-8", errors="replace").decode("utf-8")
    cleaned = redact(safe_utf8)
    if len(cleaned) > max_len:
        return cleaned[:max_len]
    return cleaned


def sanitize_attributes(
    attrs: Mapping[str, Any] | None,
) -> tuple[dict[str, str | int | float | bool], int]:
    """Filters attributes to ALLOWED_SPAN_ATTRIBUTES, redacts strings, and bounds key count/length.

    Returns:
        (sanitized_dict, dropped_count)
    """
    if not attrs:
        return {}, 0

    sanitized: dict[str, str | int | float | bool] = {}
    dropped = 0

    for key, val in attrs.items():
        if key not in ALLOWED_SPAN_ATTRIBUTES:
            dropped += 1
            continue
        if len(sanitized) >= MAX_ATTRIBUTE_KEYS:
            dropped += 1
            continue
        if val is None:
            continue
        if isinstance(val, bool):
            sanitized[key] = val
        elif isinstance(val, (int, float)):
            sanitized[key] = val
        elif isinstance(val, str):
            sanitized[key] = sanitize_text(val, max_len=MAX_ATTRIBUTE_VALUE_LEN)
        else:
            # Drop nested dicts, lists, or arbitrary objects
            dropped += 1

    return sanitized, dropped
