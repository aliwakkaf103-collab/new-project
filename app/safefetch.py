"""SSRF guard for user-supplied URLs (external review, item 8). Only http/https, port 80/443,
and every resolved address must be public: loopback, private, link-local (cloud metadata 169.254.169.254),
multicast, reserved and unspecified are refused. Redirects are followed manually and every hop is
re-checked, so a public URL cannot bounce the fetch into the internal network. Response bytes are capped.
Known limit: DNS is resolved at check time, not pinned to the socket (rebinding window documented)."""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

MAX_BYTES = 2_000_000
MAX_REDIRECTS = 3
ALLOWED_PORTS = (None, 80, 443)


class UnsafeUrl(Exception):
    """The URL targets a non-public address or an unsupported scheme/port."""


def _bad_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
            or ip.is_reserved or ip.is_unspecified)


def check_url(url: str) -> str:
    """Raise UnsafeUrl unless the URL is http(s) on a public address. Returns the URL unchanged."""
    p = urlparse((url or "").strip())
    if p.scheme not in ("http", "https"):
        raise UnsafeUrl("scheme")
    host = p.hostname
    if not host:
        raise UnsafeUrl("host")
    if p.port not in ALLOWED_PORTS:
        raise UnsafeUrl("port")
    try:
        ips = [ipaddress.ip_address(host)]  # literal IP: no DNS needed
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except socket.gaierror as e:
            raise UnsafeUrl("dns") from e
        ips = [ipaddress.ip_address(i[4][0]) for i in infos]
    if not ips or any(_bad_ip(ip) for ip in ips):
        raise UnsafeUrl("address")
    return p.geturl()


def guarded_get(url: str, *, timeout: float = 15, headers: dict | None = None) -> bytes:
    """Synchronous fetch with per-hop revalidation and a byte cap. Raises UnsafeUrl / httpx.HTTPError."""
    import httpx
    current = check_url(url)
    with httpx.Client(timeout=timeout, follow_redirects=False, headers=headers or {}) as c:
        for _ in range(MAX_REDIRECTS + 1):
            r = c.get(current)
            if r.is_redirect:
                nxt = httpx.URL(current).join(r.headers["location"])
                current = check_url(str(nxt))  # every hop re-checked: no bounce into the internal network
                continue
            r.raise_for_status()
            return r.content[:MAX_BYTES]
    raise UnsafeUrl("redirects")

async def guarded_post(url: str, data: dict, *, timeout: float = 10) -> tuple[int, dict | None]:
    """POST form data to a public URL with the same SSRF checks as guarded_get.
    Returns (status, parsed-json-or-None). Raises UnsafeUrl / httpx.HTTPError."""
    import httpx
    current = check_url(url)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as c:
        r = await c.post(current, data=data)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, None
