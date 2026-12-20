"""Redirect, request, response-budget, and audit policy for Rex browser reads.

Pure stdlib and synthetic-only: this module performs no network or DNS work.
It is the second local slice of batch 6 and remains disabled/unwired until the
queued batches land and Instinct reviews the eventual prototype PR.
"""
from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping
from urllib.parse import urljoin, urlsplit

from .url_guard import UrlGuardError, validate_url

MAX_REDIRECTS = 5
MAX_RESPONSE_BYTES = 2_000_000
MAX_TEXT_CHARS = 200_000
MAX_ELAPSED_SECONDS = 15.0

_BLOCKED_REQUEST_KINDS = {
    "script", "stylesheet", "image", "font", "media", "websocket", "worker",
    "service_worker", "object", "embed", "form", "download", "popup",
    "subresource", "other",
}
_ALLOWED_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}
_ALLOWED_CHARSETS = {"utf-8", "iso-8859-1", "windows-1256"}
_ALLOWED_ENCODINGS = {"", "identity", "gzip", "deflate", "br"}
_ALLOWED_OUTCOMES = {
    "ok", "blocked_url", "blocked_request", "redirect_limit", "too_large",
    "timeout", "bad_response", "fetch_error",
}


class RequestPolicyError(ValueError):
    """Fixed-code policy rejection; never echoes a URL or page content."""


def _effective_port(parts: Mapping[str, object]) -> int:
    port = parts["port"]
    if isinstance(port, int):
        return port
    return 443 if parts["scheme"] == "https" else 80


def _chain_key(url: str, parts: Mapping[str, object]) -> str:
    query = urlsplit(url).query
    material = "\0".join((
        str(parts["scheme"]),
        str(parts["host"]),
        str(_effective_port(parts)),
        str(parts["path"]),
        query,
    ))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def validate_redirect_chain(initial_url: str, locations: list[str]) -> dict:
    """Validate every redirect hop and return metadata only.

    Relative locations are resolved against the previous URL. HTTPS may not
    downgrade to HTTP, exact loops fail closed, and no path/query is returned.
    """
    if not isinstance(locations, list) or len(locations) > MAX_REDIRECTS:
        raise RequestPolicyError("redirect_limit")

    current_url = initial_url
    try:
        current = validate_url(current_url)
    except UrlGuardError as exc:
        raise RequestPolicyError(str(exc)) from None
    seen = {_chain_key(current_url, current)}

    for location in locations:
        if (
            not isinstance(location, str)
            or not location
            or len(location) > 2048
            or "\\" in location
            or any(ord(char) <= 0x20 or ord(char) == 0x7F for char in location)
        ):
            raise RequestPolicyError("bad_redirect")
        next_url = urljoin(current_url, location)
        try:
            nxt = validate_url(next_url)
        except UrlGuardError as exc:
            raise RequestPolicyError(str(exc)) from None
        if current["scheme"] == "https" and nxt["scheme"] == "http":
            raise RequestPolicyError("https_downgrade")
        key = _chain_key(next_url, nxt)
        if key in seen:
            raise RequestPolicyError("redirect_loop")
        seen.add(key)
        current_url, current = next_url, nxt

    return {
        "hops": len(locations),
        "final_scheme": current["scheme"],
        "final_host": current["host"],
    }


def decide_request(kind: str, url: str) -> dict:
    """Allow only the main document; batch 1 fetches no subresources."""
    if kind != "document":
        if kind in _BLOCKED_REQUEST_KINDS:
            raise RequestPolicyError("blocked_request_kind")
        raise RequestPolicyError("unknown_request_kind")
    try:
        parts = validate_url(url)
    except UrlGuardError as exc:
        raise RequestPolicyError(str(exc)) from None
    return {"scheme": parts["scheme"], "host": parts["host"]}


def validate_response_headers(status: int, headers: Mapping[str, str]) -> dict:
    """Validate a final response before any body bytes are accepted."""
    if status != 200:
        raise RequestPolicyError("bad_status")
    if not isinstance(headers, Mapping):
        raise RequestPolicyError("bad_headers")
    lowered: dict[str, str] = {}
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise RequestPolicyError("bad_headers")
        key = name.strip().lower()
        if not key or key in lowered or "\r" in value or "\n" in value:
            raise RequestPolicyError("bad_headers")
        lowered[key] = value.strip()

    content_type = lowered.get("content-type", "")
    pieces = [piece.strip() for piece in content_type.split(";")]
    media_type = pieces[0].lower() if pieces else ""
    if media_type not in _ALLOWED_CONTENT_TYPES:
        raise RequestPolicyError("bad_content_type")
    charset = "utf-8"
    seen_parameters: set[str] = set()
    for parameter in pieces[1:]:
        if not parameter:
            continue
        name, separator, value = parameter.partition("=")
        parameter_name = name.strip().lower()
        if (
            not separator
            or parameter_name != "charset"
            or parameter_name in seen_parameters
        ):
            raise RequestPolicyError("bad_content_type")
        seen_parameters.add(parameter_name)
        charset = value.strip().strip('"').lower()
        if charset not in _ALLOWED_CHARSETS:
            raise RequestPolicyError("bad_charset")

    encoding = lowered.get("content-encoding", "").lower()
    if encoding not in _ALLOWED_ENCODINGS:
        raise RequestPolicyError("bad_content_encoding")

    if "transfer-encoding" in lowered and "content-length" in lowered:
        raise RequestPolicyError("bad_headers")

    declared_length = None
    if "content-length" in lowered:
        raw_length = lowered["content-length"]
        if not raw_length.isdigit():
            raise RequestPolicyError("bad_content_length")
        declared_length = int(raw_length)
        if declared_length > MAX_RESPONSE_BYTES:
            raise RequestPolicyError("too_large")

    return {
        "media_type": media_type,
        "charset": charset,
        "content_encoding": encoding or "identity",
        "declared_length": declared_length,
    }


class ResponseBudget:
    """Streaming decompressed-byte and overall-deadline budget."""

    def __init__(
        self,
        *,
        max_bytes: int = MAX_RESPONSE_BYTES,
        max_text_chars: int = MAX_TEXT_CHARS,
        max_elapsed_seconds: float = MAX_ELAPSED_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_bytes <= 0 or max_text_chars <= 0 or max_elapsed_seconds <= 0:
            raise ValueError("budgets must be positive")
        self.max_bytes = max_bytes
        self.max_text_chars = max_text_chars
        self.max_elapsed_seconds = max_elapsed_seconds
        self._clock = clock
        self._started = clock()
        self.bytes_seen = 0

    def _check_deadline(self) -> None:
        if self._clock() - self._started > self.max_elapsed_seconds:
            raise RequestPolicyError("timeout")

    def feed(self, chunk: bytes) -> int:
        """Accept one already-decompressed chunk or reject the whole read."""
        self._check_deadline()
        if not isinstance(chunk, (bytes, bytearray, memoryview)):
            raise RequestPolicyError("bad_chunk")
        self.bytes_seen += len(chunk)
        if self.bytes_seen > self.max_bytes:
            raise RequestPolicyError("too_large")
        self._check_deadline()
        return self.bytes_seen

    def bound_text(self, text: str) -> tuple[str, bool]:
        self._check_deadline()
        if not isinstance(text, str):
            raise RequestPolicyError("bad_text")
        return text[: self.max_text_chars], len(text) > self.max_text_chars


def audit_projection(
    *, host: str, outcome: str, byte_count: int, elapsed_ms: int, status: int | None
) -> dict:
    """Return the only fields allowed in a browser-read audit record."""
    if outcome not in _ALLOWED_OUTCOMES:
        raise RequestPolicyError("bad_outcome")
    if (
        not isinstance(byte_count, int)
        or isinstance(byte_count, bool)
        or byte_count < 0
        or not isinstance(elapsed_ms, int)
        or isinstance(elapsed_ms, bool)
        or elapsed_ms < 0
        or (
            status is not None
            and (
                not isinstance(status, int)
                or isinstance(status, bool)
                or not 100 <= status <= 599
            )
        )
    ):
        raise RequestPolicyError("bad_audit_counts")
    if (
        not isinstance(host, str)
        or not host
        or any(char in host for char in "/?#@:[]\\%_")
        or any(ord(char) <= 0x20 or ord(char) == 0x7F for char in host)
    ):
        raise RequestPolicyError("bad_audit_host")
    try:
        validated = validate_url(f"https://{host}/")
    except (UrlGuardError, TypeError):
        raise RequestPolicyError("bad_audit_host") from None
    return {
        "host": validated["host"],
        "outcome": outcome,
        "byte_count": byte_count,
        "elapsed_ms": elapsed_ms,
        "status": status,
    }
