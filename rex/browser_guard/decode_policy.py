"""Body-decode policy for Rex browser reads (batch 6, slice 5).

Pure stdlib, synthetic-only, disabled/unwired. Consumes only the media type
and charset already allowlisted by request_policy.validate_response_headers
plus the decompressed body bytes already bounded by ResponseBudget. It never
sniffs a new type into existence: a body that contradicts its declared type
(binary magic, NUL/control payload, conflicting in-document charset) fails
closed instead of being reinterpreted.
"""
from __future__ import annotations

import re

MAX_BODY_BYTES = 2_000_000
MAX_TEXT_CHARS = 200_000

_ALLOWED_MEDIA = {"text/html", "application/xhtml+xml", "text/plain"}
_ALLOWED_CHARSETS = {"utf-8", "iso-8859-1", "windows-1256"}
_BINARY_MAGICS = (
    b"%PDF-", b"PK\x03\x04", b"\x89PNG", b"\xff\xd8\xff", b"GIF8",
    b"\x1f\x8b", b"MZ", b"\x7fELF",
)
_META_CHARSET = re.compile(
    rb"<meta[^>]{0,200}?charset\s*=\s*[\"']?\s*([A-Za-z0-9._-]+)",
    re.IGNORECASE,
)


class DecodePolicyError(ValueError):
    """Fixed-code rejection; never echoes body content."""


def decode_body(body: bytes, *, media_type: str, charset: str) -> dict:
    """Decode a bounded body strictly under its declared type/charset."""
    if media_type not in _ALLOWED_MEDIA:
        raise DecodePolicyError("bad_content_type")
    if charset not in _ALLOWED_CHARSETS:
        raise DecodePolicyError("bad_charset")
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise DecodePolicyError("bad_body")
    raw = bytes(body)
    if len(raw) > MAX_BODY_BYTES:
        raise DecodePolicyError("too_large")
    if any(raw.startswith(magic) for magic in _BINARY_MAGICS):
        raise DecodePolicyError("type_mismatch")
    if b"\x00" in raw:
        raise DecodePolicyError("type_mismatch")
    # UTF-16/32 BOMs contradict every allowlisted charset.
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise DecodePolicyError("type_mismatch")
    if charset == "utf-8" and raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    elif raw.startswith(b"\xef\xbb\xbf"):
        raise DecodePolicyError("type_mismatch")

    if media_type != "text/plain":
        declared = _META_CHARSET.search(raw[:1024])
        if declared:
            meta = declared.group(1).decode("ascii", "strict").lower()
            if meta not in _ALLOWED_CHARSETS or meta != charset:
                raise DecodePolicyError("charset_conflict")

    try:
        text = raw.decode(charset, "strict")
    except (UnicodeDecodeError, LookupError):
        raise DecodePolicyError("bad_encoding") from None

    controls = sum(
        1 for char in text
        if (ord(char) < 0x20 and char not in "\t\n\r\f") or ord(char) == 0x7F
    )
    if controls:
        raise DecodePolicyError("type_mismatch")

    truncated = len(text) > MAX_TEXT_CHARS
    return {
        "media_type": media_type,
        "charset": charset,
        "text": text[:MAX_TEXT_CHARS],
        "truncated": truncated,
        "byte_count": len(body),
    }
