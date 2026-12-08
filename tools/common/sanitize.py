"""Re-exports deterministic sanitization and untrusted data quarantine from shared.sanitize."""

from __future__ import annotations

from shared.sanitize import (
    _BEARER_PATTERN,
    _CONN_STRING_PATTERN,
    _JWT_PATTERN,
    _KEY_VALUE_SECRET_PATTERN,
    _PREFIXED_KEY_PATTERN,
    INSTRUCTION_PATTERNS,
    QuarantineResult,
    detect_instruction_like_text,
    quarantine,
    redact,
)

__all__ = [
    "_BEARER_PATTERN",
    "_CONN_STRING_PATTERN",
    "_JWT_PATTERN",
    "_KEY_VALUE_SECRET_PATTERN",
    "_PREFIXED_KEY_PATTERN",
    "INSTRUCTION_PATTERNS",
    "QuarantineResult",
    "detect_instruction_like_text",
    "quarantine",
    "redact",
]
