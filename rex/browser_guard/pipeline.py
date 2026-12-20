"""End-to-end policy pipeline for Rex read-only browser (batch 6, slice 6).

Pure stdlib, synthetic-only, disabled/unwired: no socket, DNS, or HTTP client
exists here. A caller supplies already-fetched synthetic hop records; this
module only decides whether the whole exchange may be accepted, composing
url_guard, request_policy, connection_plan, decode_policy, and text_extract
in a fixed order. Every redirect hop needs a brand-new pinned plan and peer
check. Results and errors carry fixed codes plus host/count metadata only —
never a URL, path, query, header value, or page content outside the wrapped
untrusted text on success.
"""
from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from urllib.parse import urljoin

from .connection_plan import ConnectionPlanError, assert_peer, build_plan
from .decode_policy import DecodePolicyError, decode_body
from .request_policy import (
    MAX_REDIRECTS,
    RequestPolicyError,
    ResponseBudget,
    audit_projection,
    decide_request,
    validate_redirect_chain,
    validate_response_headers,
)
from .text_extract import extract_text, wrap_untrusted
from .url_guard import UrlGuardError

ENABLED = False  # stays off until Instinct reviews and Ali approves linking

_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
class PipelineError(ValueError):
    """Fixed-code rejection; never echoes a URL or page content."""


def run_synthetic_read(
    *,
    url: str,
    hops: list[Mapping[str, object]],
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Validate a synthetic exchange; fail closed with a fixed code.

    Each hop: resolved_addresses, ttl_seconds, peer_address, cert_hostname
    (https only), status, headers, body_chunks. Redirect hops must carry a
    single Location header and no body; the final hop must be a 200 whose
    headers pass before any chunk is accepted. Compressed bodies are
    rejected here: no decompressor is wired, so identity only.
    """
    if not ENABLED:
        raise PipelineError("disabled")
    return _run(url=url, hops=hops, clock=clock)


def _run(*, url, hops, clock) -> dict:
    started = clock()
    budget = ResponseBudget(clock=clock)
    host = ""
    status: int | None = None
    try:
        if not isinstance(hops, list) or not hops:
            raise PipelineError("no_hops")
        if len(hops) > MAX_REDIRECTS + 1:
            raise PipelineError("redirect_limit")
        locations: list[str] = []
        current = url
        for index, hop in enumerate(hops):
            if not isinstance(hop, Mapping):
                raise PipelineError("bad_hop")
            decided = decide_request("document", current)
            host = str(decided["host"])
            plan = build_plan(
                current,
                hop.get("resolved_addresses"),  # type: ignore[arg-type]
                ttl_seconds=hop.get("ttl_seconds"),  # type: ignore[arg-type]
                now=clock(),
            )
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
                raise PipelineError("bad_chunks")
            if status in _REDIRECT_STATUSES:
                if chunks:
                    raise PipelineError("redirect_body")
                if index == len(hops) - 1:
                    raise PipelineError("redirect_without_hop")
                if not isinstance(headers, Mapping):
                    raise PipelineError("bad_headers")
                lowered = {}
                for name, value in headers.items():
                    if not isinstance(name, str) or not isinstance(value, str):
                        raise PipelineError("bad_headers")
                    key = name.strip().lower()
                    if key in lowered or "\r" in value or "\n" in value:
                        raise PipelineError("bad_headers")
                    lowered[key] = value.strip()
                location = lowered.get("location", "")
                if not location:
                    raise PipelineError("redirect_without_location")
                locations.append(location)
                # Re-validate the whole chain: downgrade/loop fail closed.
                validate_redirect_chain(url, locations)
                current = urljoin(current, location)
                continue
            if index != len(hops) - 1:
                raise PipelineError("extra_hops")
            meta = validate_response_headers(status, headers)  # type: ignore[arg-type]
            if meta["content_encoding"] != "identity":
                raise PipelineError("unsupported_encoding")
            body = bytearray()
            for chunk in chunks:
                budget.feed(chunk)  # type: ignore[arg-type]
                body += bytes(chunk)  # type: ignore[arg-type]
            if meta["declared_length"] is not None and (
                meta["declared_length"] != len(body)
            ):
                raise PipelineError("length_mismatch")
            decoded = decode_body(
                bytes(body),
                media_type=meta["media_type"],
                charset=meta["charset"],
            )
            if meta["media_type"] == "text/plain":
                extracted = {"title": "", "text": decoded["text"],
                             "truncated": decoded["truncated"]}
            else:
                extracted = extract_text(decoded["text"])
                extracted["truncated"] = bool(
                    extracted["truncated"] or decoded["truncated"]
                )
            elapsed_ms = max(0, int((clock() - started) * 1000))
            return {
                "ok": True,
                "host": host,
                "hops": len(hops),
                "title": extracted["title"],
                "untrusted_text": wrap_untrusted(extracted),
                "truncated": extracted["truncated"],
                "audit": audit_projection(
                    host=host, outcome="ok", byte_count=budget.bytes_seen,
                    elapsed_ms=elapsed_ms, status=status,
                ),
            }
        raise PipelineError("redirect_without_hop")
    except PipelineError:
        raise
    except (UrlGuardError, RequestPolicyError, ConnectionPlanError,
            DecodePolicyError) as exc:
        code = str(exc) or "bad_response"
        raise PipelineError(code) from None
