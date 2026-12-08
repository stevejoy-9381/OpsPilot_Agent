"""Re-exports deterministic sanitization and untrusted data quarantine from shared.sanitize."""

from __future__ import annotations

from shared.sanitize import (
    INSTRUCTION_PATTERNS,
    QuarantineResult,
    detect_instruction_like_text,
    quarantine,
    redact,
)

__all__ = [
    "INSTRUCTION_PATTERNS",
    "QuarantineResult",
    "detect_instruction_like_text",
    "quarantine",
    "redact",
]
