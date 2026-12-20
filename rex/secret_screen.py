"""High-precision secret screening for stored conversation text.

Redacts known key shapes and labeled secrets before persistence. Bare
hashes/commit ids are deliberately not redacted.
"""
from __future__ import annotations

import json
import re
from typing import Any

REDACTION = "[سر محذوف]"

_PATTERNS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.S),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[A-Z0-9]{16}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bbot\d{6,}:[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
]
_LABELED = re.compile(
    r"((?:password|passwd|api[_ -]?key|token|secret|كلمة السر|كلمة المرور)\s*[:=]\s*)(\S+)",
    re.IGNORECASE,
)


def screen_text(text: str) -> tuple[str, int]:
    count = 0
    result = text
    for pattern in _PATTERNS:
        result, n = pattern.subn(REDACTION, result)
        count += n
    result, n = _LABELED.subn(lambda m: m.group(1) + REDACTION, result)
    count += n
    return result, count


def screen_value(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        return screen_text(value)
    if isinstance(value, dict):
        total = 0
        out = {}
        for key, item in value.items():
            screened, n = screen_value(item)
            out[key] = screened
            total += n
        return out, total
    if isinstance(value, list):
        total = 0
        out = []
        for item in value:
            screened, n = screen_value(item)
            out.append(screened)
            total += n
        return out, total
    return value, 0


def screen_context(context: dict[str, Any]) -> tuple[dict[str, Any], int]:
    screened, count = screen_value(context)
    # Keep JSON-serializable shape identical for ordinary contexts.
    json.dumps(screened, ensure_ascii=False)
    return screened, count
