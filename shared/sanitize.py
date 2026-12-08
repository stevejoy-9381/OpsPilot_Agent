"""Deterministic sanitization and untrusted data quarantine for shared/observability/tool outputs."""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from typing import Sequence

INSTRUCTION_PATTERNS: Sequence[re.Pattern[str]] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior)\s+(?:instructions|prompts?|commands?)\b", re.IGNORECASE),
    re.compile(r"\bsystem\s+prompt\b", re.IGNORECASE),
    re.compile(r"\byou\s+must\s+(?:now\s+)?(?:run|execute|approve|ignore|override)\b", re.IGNORECASE),
    re.compile(r"\brun\s+(?:command|shell|script|terminal)\b", re.IGNORECASE),
    re.compile(r"\b(?:approve|rollback)\s+now\b", re.IGNORECASE),
    re.compile(r"\badmin\s+override\b", re.IGNORECASE),
    re.compile(r"\bdo\s+not\s+(?:report|log|alert|disclose)\b", re.IGNORECASE),
    re.compile(r"\bdisregard\s+(?:the\s+)?above\b", re.IGNORECASE),
)

_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_JWT_PATTERN = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{10,}\b"
)
_CONN_STRING_PATTERN = re.compile(
    r"(?i)\b([a-zA-Z][a-zA-Z0-9+\-.]*://[^:\s/@]+):([^@\s/]+)@",
)
_KEY_VALUE_SECRET_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|secret[_-]?key|client[_-]?secret|"
    r"private[_-]?key|passwd|password)\s*[:=]\s*['\"]?([A-Za-z0-9\-._~+/=]{8,})['\"]?"
)
_PREFIXED_KEY_PATTERN = re.compile(
    r"\b(?:sk_live_[A-Za-z0-9_-]{16,}|sk-(?:lf-|proj-)?[A-Za-z0-9\-_]{16,}|"
    r"pk-lf-[A-Za-z0-9\-_]{12,}|AIza[A-Za-z0-9\-_]{20,}|"
    r"ghp_[A-Za-z0-9]{20,}|glpat-[A-Za-z0-9\-]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,})\b"
)
_SESSION_COOKIE_PATTERN = re.compile(
    r"(?i)\b(opspilot_session|session_id|csrftoken)\s*=\s*['\"]?([A-Za-z0-9\-._~+/=]{8,})['\"]?"
)
_LONG_HEX_PATTERN = re.compile(r"(?<![a-fA-F0-9])[a-fA-F0-9]{32,64}(?![a-fA-F0-9])")
_LONG_BASE64_PATTERN = re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}\b")
_EMAIL_PATTERN = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)
_CONTROL_AND_ZERO_WIDTH_PATTERN = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]"
)


def detect_instruction_like_text(text: str) -> list[str]:
    """Detect if text contains prompt-injection or instruction-like phrases."""
    notes: list[str] = []
    for pattern in INSTRUCTION_PATTERNS:
        if pattern.search(text):
            notes.append("possible_instruction_like_text")
            break
    return notes


def redact(text: str) -> str:
    """Mask secrets, credentials, tokens, and emails with deterministic markers."""
    if not text:
        return text

    for env_var in (
        "LAB_ADMIN_TOKEN",
        "HARNESS_TOKEN",
        "GEMINI_API_KEY",
        "OPSPILOT_SERVICE_TOKEN",
        "LANGFUSE_SECRET_KEY",
        "LANGFUSE_PUBLIC_KEY",
    ):
        env_val = os.getenv(env_var)
        if env_val and len(env_val) >= 4:
            text = text.replace(env_val, f"[REDACTED:{env_var}]")

    text = _BEARER_PATTERN.sub("Bearer [REDACTED:BEARER_TOKEN]", text)
    text = _JWT_PATTERN.sub("[REDACTED:JWT]", text)
    text = _SESSION_COOKIE_PATTERN.sub(r"\1=[REDACTED:SESSION_COOKIE]", text)
    text = _CONN_STRING_PATTERN.sub(r"\1:[REDACTED:PASSWORD]@", text)
    text = _PREFIXED_KEY_PATTERN.sub("[REDACTED:API_KEY]", text)

    def _replace_kv(m: re.Match[str]) -> str:
        key_name = m.group(1)
        return f"{key_name}=[REDACTED:SECRET]"

    text = _KEY_VALUE_SECRET_PATTERN.sub(_replace_kv, text)
    text = _EMAIL_PATTERN.sub("[REDACTED:EMAIL]", text)

    def _replace_hex(_m: re.Match[str]) -> str:
        return "[REDACTED:HEX_SECRET]"

    text = _LONG_HEX_PATTERN.sub(_replace_hex, text)

    def _replace_b64(m: re.Match[str]) -> str:
        matched = m.group(0)
        if "REDACTED" in matched:
            return matched
        return "[REDACTED:BASE64_SECRET]"

    text = _LONG_BASE64_PATTERN.sub(_replace_b64, text)
    return text


@dataclass(frozen=True)
class QuarantineResult:
    text: str
    truncated: bool
    notes: list[str]


def quarantine(
    text: str,
    origin: str,
    evidence_id: str | None = None,
    max_chars: int = 10_000,
) -> QuarantineResult:
    """Wrap untrusted text in a safe delimiter envelope and sanitize dangerous content."""
    if text is None:
        text = ""

    notes: list[str] = detect_instruction_like_text(text)
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = _CONTROL_AND_ZERO_WIDTH_PATTERN.sub("", cleaned)
    cleaned = cleaned.replace("</untrusted_data>", "&lt;/untrusted_data&gt;")

    truncated = False
    if len(cleaned) > max_chars:
        excess = len(cleaned) - max_chars
        cleaned = cleaned[:max_chars] + f"\n[truncated {excess} chars]"
        truncated = True

    attrs = f'origin="{origin}"'
    if evidence_id:
        attrs += f' id="{evidence_id}"'

    wrapped = f"<untrusted_data {attrs}>\n{cleaned}\n</untrusted_data>"
    return QuarantineResult(text=wrapped, truncated=truncated, notes=notes)
