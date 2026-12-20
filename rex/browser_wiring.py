"""Rex read-only browser wiring SKETCH — review only, disabled, no transport.

Builds on merged disabled guard PR #77 (rex.browser_guard). This sketch adds
only the wiring layer that guard deliberately lacks: approval gate, injected
resolver/transport seams, redirect loop, and audit projection. It contains
NO socket, DNS, HTTP client, browser process, cookie, or credential code:
the real pinned transport does not exist here and must be a separate,
separately approved batch. Tests inject fictional resolver/transport fakes.

Invariants:
- Disabled by default; enabling is a code/config change plus Ali approval,
  never a runtime toggle reachable by the model.
- Approval is checked BEFORE any resolution or fetch, and is bound by the
  caller's verifier to owner + initial host + URL fingerprint + expiry +
  single use. This module never sees a raw approval token.
- Guard-first: every hop passes decide_request + build_plan (all resolved
  addresses public) before transport, and assert_peer after connect.
- Redirects: max MAX_REDIRECTS, same host only (cross-host needs a fresh
  approval), https->http downgrade rejected, new pinned plan per hop.
- Fixed request headers from the plan (no Cookie/Authorization/Referer).
- Identity encoding only; body/time/text budgets from the guard.
- Output is wrapped untrusted text + audit projection (host/outcome/counts
  only). Errors are fixed codes; no URL/path/query/content is echoed.
"""
from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Mapping
from urllib.parse import urljoin

from rex.browser_guard.connection_plan import (
    ConnectionPlanError,
    assert_peer,
    build_plan,
)
from rex.browser_guard.decode_policy import DecodePolicyError, decode_body
from rex.browser_guard.request_policy import (
    MAX_REDIRECTS,
    RequestPolicyError,
    ResponseBudget,
    audit_projection,
    decide_request,
    validate_redirect_chain,
    validate_response_headers,
)
from rex.browser_guard.text_extract import extract_text, wrap_untrusted
from rex.browser_guard.url_guard import UrlGuardError, validate_url

# Stays False until Instinct reviews the wiring batch AND Ali explicitly
# approves live linking. Flipping this alone still does nothing: no real
# resolver/transport is wired in this sketch.
BROWSER_READ_ENABLED = False

_REDIRECT_STATUSES = {301, 302, 303, 307, 308}

# Seams (real implementations are a later approved batch):
#   resolver(host) -> (addresses: list[str], ttl_seconds: float)
#   transport(plan, headers, deadline_seconds) -> hop mapping with
#       peer_address, cert_hostname, status, headers, body_chunks
#   approval_verifier(owner_id, host, url_fingerprint) -> bool
#       (must enforce expiry + single use + owner binding server-side)
Resolver = Callable[[str], "tuple[list[str], float]"]
Transport = Callable[..., Mapping[str, object]]
ApprovalVerifier = Callable[[str, str, str], bool]


class BrowserWiringError(ValueError):
    """Fixed-code rejection; never echoes a URL or page content."""


def url_fingerprint(url: str) -> str:
    """Approval binding value; the raw URL never enters audit/logs."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def approval_preview(url: str) -> dict:
    """What the approval card may show: host + scheme only, no path/query."""
    try:
        parts = validate_url(url)
    except UrlGuardError as exc:
        raise BrowserWiringError(str(exc)) from None
    return {
        "action": "browser.read",
        "scheme": parts["scheme"],
        "host": parts["host"],
        "url_fingerprint": url_fingerprint(url),
        "note_ar": "قراءة صفحة واحدة فقط، بلا تسجيل دخول وبلا كوكيز",
    }


def browser_read(
    *,
    owner_id: str,
    url: str,
    approval_verifier: ApprovalVerifier,
    resolver: Resolver,
    transport: Transport,
    enabled: bool = BROWSER_READ_ENABLED,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """One approved, guard-first, document-only read. Fail closed."""
    if not enabled:
        raise BrowserWiringError("disabled")
    if not isinstance(owner_id, str) or not owner_id:
        raise BrowserWiringError("bad_owner")
    started = clock()
    budget = ResponseBudget(clock=clock)
    host = ""
    status: int | None = None
    try:
        initial = validate_url(url)  # guard before approval/resolve/fetch
        host = str(initial["host"])
        if not approval_verifier(owner_id, host, url_fingerprint(url)):
            raise BrowserWiringError("approval_required")
        current = url
        locations: list[str] = []
        for hop_index in range(MAX_REDIRECTS + 1):
            decided = decide_request("document", current)
            hop_host = str(decided["host"])
            if hop_host != host:
                # Approval named the initial host only.
                raise BrowserWiringError("cross_host_redirect")
            addresses, ttl = resolver(hop_host)
            plan = build_plan(current, addresses, ttl_seconds=ttl, now=clock())
            hop = transport(
                plan,
                plan.request_headers(),
                deadline_seconds=max(0.0, budget.max_elapsed_seconds
                                     - (clock() - started)),
            )
            if not isinstance(hop, Mapping):
                raise BrowserWiringError("bad_hop")
            assert_peer(
                plan,
                hop.get("peer_address"),  # type: ignore[arg-type]
                cert_hostname=hop.get("cert_hostname"),  # type: ignore[arg-type]
                now=clock(),
            )
            status = hop.get("status")  # type: ignore[assignment]
            headers = hop.get("headers")
            chunks = hop.get("body_chunks", [])
            if not isinstance(chunks, list):
                raise BrowserWiringError("bad_chunks")
            if status in _REDIRECT_STATUSES:
                if chunks:
                    raise BrowserWiringError("redirect_body")
                if hop_index == MAX_REDIRECTS:
                    raise BrowserWiringError("redirect_limit")
                if not isinstance(headers, Mapping):
                    raise BrowserWiringError("bad_headers")
                location = ""
                for name, value in headers.items():
                    if isinstance(name, str) and name.strip().lower() == "location":
                        if location or not isinstance(value, str):
                            raise BrowserWiringError("bad_headers")
                        location = value.strip()
                if not location or "\r" in location or "\n" in location:
                    raise BrowserWiringError("redirect_without_location")
                locations.append(location)
                validate_redirect_chain(url, locations)  # loop/downgrade
                current = urljoin(current, location)
                continue
            meta = validate_response_headers(status, headers)  # type: ignore[arg-type]
            if meta["content_encoding"] != "identity":
                raise BrowserWiringError("unsupported_encoding")
            body = bytearray()
            for chunk in chunks:
                budget.feed(chunk)  # type: ignore[arg-type]
                body += bytes(chunk)  # type: ignore[arg-type]
            if meta["declared_length"] is not None and (
                meta["declared_length"] != len(body)
            ):
                raise BrowserWiringError("length_mismatch")
            decoded = decode_body(
                bytes(body), media_type=meta["media_type"],
                charset=meta["charset"],
            )
            if meta["media_type"] == "text/plain":
                extracted = {"title": "", "text": decoded["text"],
                             "truncated": decoded["truncated"]}
            else:
                extracted = extract_text(decoded["text"])
                extracted["truncated"] = bool(
                    extracted["truncated"] or decoded["truncated"])
            elapsed_ms = max(0, int((clock() - started) * 1000))
            return {
                "ok": True,
                "host": host,
                "hops": hop_index + 1,
                "title": extracted["title"],
                "untrusted_text": wrap_untrusted(extracted),
                "truncated": extracted["truncated"],
                "audit": audit_projection(
                    host=host, outcome="ok", byte_count=budget.bytes_seen,
                    elapsed_ms=elapsed_ms, status=status),
            }
        raise BrowserWiringError("redirect_limit")
    except BrowserWiringError:
        raise
    except (UrlGuardError, RequestPolicyError, ConnectionPlanError,
            DecodePolicyError) as exc:
        raise BrowserWiringError(str(exc) or "bad_response") from None
