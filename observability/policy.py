"""Central observability privacy & export policy and export_view() gate."""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from observability.attributes import (
    ALLOWED_SPAN_ATTRIBUTES,
    MAX_ATTRIBUTE_VALUE_LEN,
    sanitize_attributes,
    sanitize_text,
)
from tools.common.sanitize import redact

StorePromptsMode = Literal["none", "redacted", "hash_only"]
ExportPromptsMode = Literal["never", "hash_only"]

NEVER_EXPORTED_FIELDS: frozenset[str] = frozenset(
    {
        "prompt_redacted",
        "response_redacted",
        "raw_text",
        "messages",
        "reason",
        "reviewer_reason",
        "broker_response",
        "payload",
        "error_detail",
        "settings",
        "alert_payload",
    }
)

_EXPORT_LLM_ALLOWLIST: frozenset[str] = frozenset(
    {
        "id",
        "run_id",
        "node",
        "step_index",
        "purpose",
        "provider",
        "model",
        "model_version",
        "prompt_version",
        "prompt_hash",
        "content_hash",
        "input_tokens",
        "output_tokens",
        "thinking_tokens",
        "cached_tokens",
        "latency_ms",
        "attempt",
        "finish_reason",
        "error_type",
        "request_id",
        "started_at",
        "ended_at",
    }
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")


def _strip_control_and_cap(val: str, max_len: int = MAX_ATTRIBUTE_VALUE_LEN) -> str:
    cleaned = _CONTROL_CHARS_RE.sub("", val)
    cleaned = redact(cleaned)
    if len(cleaned) > max_len:
        return cleaned[:max_len]
    return cleaned


class ObservabilityPolicy(BaseModel):
    """Central policy governing local prompt storage and external export redaction."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    store_prompts: StorePromptsMode = Field(
        default="redacted",
        description="Local Postgres prompt/response storage mode: none | redacted | hash_only",
    )
    max_stored_chars: int = Field(
        default=4096,
        ge=64,
        le=65536,
        description="Maximum stored characters per redacted prompt/response",
    )
    export_prompts: ExportPromptsMode = Field(
        default="never",
        description="External export prompt mode: never (default) | hash_only",
    )
    never_exported_fields: frozenset[str] = Field(
        default=NEVER_EXPORTED_FIELDS,
        description="Fields strictly stripped from all external exports",
    )

    @classmethod
    def from_env(cls) -> ObservabilityPolicy:
        raw_mode = os.getenv("OBS_STORE_PROMPTS", "").strip().lower()
        if raw_mode in ("none", "redacted", "hash_only"):
            store_mode: StorePromptsMode = raw_mode  # type: ignore[assignment]
        elif os.getenv("STORE_REDACTED_PROMPTS_LOCALLY", "true").lower() == "false":
            store_mode = "none"
        else:
            store_mode = "redacted"

        max_chars = int(os.getenv("OBS_MAX_STORED_CHARS", "4096"))
        raw_export = os.getenv("OBS_EXPORT_PROMPTS", "never").strip().lower()
        export_mode: ExportPromptsMode = "hash_only" if raw_export == "hash_only" else "never"

        return cls(
            store_prompts=store_mode,
            max_stored_chars=max_chars,
            export_prompts=export_mode,
        )

    def sanitize_prompt_text(self, text: str | None) -> str | None:
        """Applies local storage policy before queueing."""
        if text is None or self.store_prompts in ("none", "hash_only"):
            return None
        return sanitize_text(text, max_len=self.max_stored_chars)


def get_policy() -> ObservabilityPolicy:
    """Returns the current ObservabilityPolicy resolved from environment config."""
    return ObservabilityPolicy.from_env()


def export_view(
    span_or_call: Mapping[str, Any],
    policy: ObservabilityPolicy | None = None,
) -> dict[str, Any]:
    """The ONLY permitted path to external exporters.

    Applies strict field allowlists, strips NEVER_EXPORTED_FIELDS, hashes tenant_id,
    strips control characters, redacts secrets, and bounds all string sizes.
    """
    active_policy = policy or get_policy()
    never_fields = active_policy.never_exported_fields

    # Detect whether this is a span dict or an LLMCallRecord dict
    is_span = "span_id" in span_or_call and "trace_id" in span_or_call

    if is_span:
        raw_attrs = span_or_call.get("attributes")
        attrs_map = raw_attrs if isinstance(raw_attrs, Mapping) else {}
        clean_attrs, _ = sanitize_attributes(attrs_map)
        # Strip any control characters from string attributes and hash tenant_id if present
        exported_attrs: dict[str, str | int | float | bool] = {}
        for k, v in clean_attrs.items():
            if k in never_fields:
                continue
            if k in ("tenant_id", "opspilot.tenant_id") and isinstance(v, str):
                exported_attrs["tenant_hash"] = hashlib.sha256(v.encode("utf-8")).hexdigest()
                continue
            if isinstance(v, str):
                exported_attrs[k] = _strip_control_and_cap(v, MAX_ATTRIBUTE_VALUE_LEN)
            else:
                exported_attrs[k] = v

        raw_err = span_or_call.get("error_code")
        clean_err = _strip_control_and_cap(str(raw_err), 64) if raw_err is not None else None

        tenant_val = span_or_call.get("tenant_id")
        tenant_hash = (
            hashlib.sha256(str(tenant_val).encode("utf-8")).hexdigest()
            if tenant_val is not None
            else None
        )

        return {
            "trace_id": str(span_or_call.get("trace_id", ""))[:32],
            "span_id": str(span_or_call.get("span_id", ""))[:16],
            "parent_span_id": (
                str(span_or_call["parent_span_id"])[:16]
                if span_or_call.get("parent_span_id") is not None
                else None
            ),
            "run_id": str(span_or_call["run_id"]) if span_or_call.get("run_id") else None,
            "execution_id": (
                str(span_or_call["execution_id"]) if span_or_call.get("execution_id") else None
            ),
            "tenant_hash": tenant_hash,
            "kind": _strip_control_and_cap(str(span_or_call.get("kind", "node")), 16),
            "name": _strip_control_and_cap(str(span_or_call.get("name", "")), 64),
            "status": _strip_control_and_cap(str(span_or_call.get("status", "ok")), 16),
            "duration_ms": float(span_or_call.get("duration_ms", 0.0)),
            "error_code": clean_err,
            "attributes": {
                k: v for k, v in exported_attrs.items() if k in ALLOWED_SPAN_ATTRIBUTES or k == "tenant_hash"
            },
        }

    # LLMCallRecord export view: hashes and metadata only, never prompts/responses/error_detail
    exported_call: dict[str, Any] = {}
    for k in _EXPORT_LLM_ALLOWLIST:
        if k in never_fields or k not in span_or_call:
            continue
        val = span_or_call[k]
        if val is None:
            exported_call[k] = None
        elif isinstance(val, (int, float, bool)):
            exported_call[k] = val
        elif isinstance(val, str):
            exported_call[k] = _strip_control_and_cap(val, MAX_ATTRIBUTE_VALUE_LEN)
        else:
            exported_call[k] = _strip_control_and_cap(str(val), MAX_ATTRIBUTE_VALUE_LEN)

    if span_or_call.get("tenant_id") is not None:
        exported_call["tenant_hash"] = hashlib.sha256(
            str(span_or_call["tenant_id"]).encode("utf-8")
        ).hexdigest()

    return exported_call
