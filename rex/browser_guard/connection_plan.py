"""Pinned connection plan for Rex read-only browser (batch 6, slice 4).

Pure stdlib, no network or DNS. A future connector must resolve once,
validate every answer, connect only to a pinned public address from this
plan, and re-check the peer address and certificate hostname before sending
anything. Redirects require a brand-new plan. Disabled/unwired: nothing here
opens a socket.
"""
from __future__ import annotations

import ipaddress
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from .url_guard import UrlGuardError, validate_resolved_addresses, validate_url

MAX_PINNED_ADDRESSES = 8
MAX_DNS_TTL_SECONDS = 300


class ConnectionPlanError(ValueError):
    """Fixed-code rejection; never echoes a URL, path, or query."""


@dataclass(frozen=True)
class PinnedConnectionPlan:
    scheme: str
    host: str
    port: int
    addresses: tuple[str, ...]
    request_target: str
    expires_at: float

    def __repr__(self) -> str:  # keep path/query out of logs
        return (
            f"PinnedConnectionPlan(scheme={self.scheme!r}, host={self.host!r}, "
            f"port={self.port!r}, addresses={self.addresses!r})"
        )

    @property
    def host_header(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        default = 443 if self.scheme == "https" else 80
        return host if self.port == default else f"{host}:{self.port}"

    @property
    def tls_server_hostname(self) -> str | None:
        """SNI/cert hostname: the original host, never the pinned address.

        For an IP-literal URL the literal itself is the certificate name.
        """
        return self.host if self.scheme == "https" else None

    def request_headers(self) -> dict[str, str]:
        """Fixed allowlist: no cookies, auth, referer, or owner headers."""
        return {
            "Host": self.host_header,
            "Accept": "text/html,application/xhtml+xml,text/plain",
            "Accept-Encoding": "identity",
            "User-Agent": "RexReadOnly/1",
            "Connection": "close",
        }


def build_plan(
    url: str,
    resolved_addresses: list[str],
    *,
    ttl_seconds: float,
    now: float | None = None,
) -> PinnedConnectionPlan:
    """Validate URL + every resolved address and pin the public answers."""
    try:
        parts = validate_url(url)
    except UrlGuardError as exc:
        raise ConnectionPlanError(str(exc)) from None
    if not isinstance(resolved_addresses, list) or not resolved_addresses:
        raise ConnectionPlanError("no_addresses")
    if len(resolved_addresses) > MAX_PINNED_ADDRESSES:
        raise ConnectionPlanError("too_many_addresses")
    if (
        not isinstance(ttl_seconds, (int, float))
        or isinstance(ttl_seconds, bool)
        or not 0 < ttl_seconds <= MAX_DNS_TTL_SECONDS
    ):
        raise ConnectionPlanError("bad_ttl")
    try:
        addresses = validate_resolved_addresses(resolved_addresses)
    except UrlGuardError as exc:
        raise ConnectionPlanError(str(exc)) from None
    # An IP-literal URL may only pin itself; anything else is a rebinding try.
    try:
        literal = ipaddress.ip_address(parts["host"])
    except ValueError:
        literal = None
    if literal is not None and set(addresses) != {str(literal)}:
        raise ConnectionPlanError("address_mismatch")
    deduped = tuple(dict.fromkeys(addresses))
    query = urlsplit(url).query
    target = parts["path"] + (f"?{query}" if query else "")
    port = parts["port"] if isinstance(parts["port"], int) else (
        443 if parts["scheme"] == "https" else 80
    )
    return PinnedConnectionPlan(
        scheme=parts["scheme"],
        host=parts["host"],
        port=port,
        addresses=deduped,
        request_target=target,
        expires_at=(time.monotonic() if now is None else now) + ttl_seconds,
    )


def assert_peer(
    plan: PinnedConnectionPlan,
    peer_address: str,
    *,
    cert_hostname: str | None = None,
    now: float | None = None,
) -> None:
    """Revalidate at connect time: unexpired plan, pinned peer, cert name."""
    if (time.monotonic() if now is None else now) >= plan.expires_at:
        raise ConnectionPlanError("plan_expired")
    try:
        peer = str(ipaddress.ip_address(peer_address))
    except (ValueError, TypeError):
        raise ConnectionPlanError("bad_peer") from None
    if peer not in plan.addresses:
        raise ConnectionPlanError("peer_not_pinned")
    if plan.scheme == "https":
        expected = plan.tls_server_hostname
        if not isinstance(cert_hostname, str) or cert_hostname.rstrip(".").lower() != expected:
            raise ConnectionPlanError("cert_hostname_mismatch")
