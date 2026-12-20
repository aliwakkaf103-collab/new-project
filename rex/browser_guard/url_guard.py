"""SSRF URL guard for Rex read-only browser (batch 6, slice 1).

Pure stdlib, no network, no DNS. Validates the owner-supplied URL and,
separately, the resolved addresses a connector must pin/revalidate at
connect time. Disabled by default: nothing here fetches anything.
Fail-closed with fixed error codes; never echoes the URL back.
"""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit

_ALLOWED_PORTS = {"http": {None, 80}, "https": {None, 443}}
_BLOCKED_SUFFIXES = (".local", ".internal", ".localhost", ".home.arpa")
_NUMERIC_HOST = re.compile(
    r"^(0x[0-9a-f]+|[0-9]+)(\.(0x[0-9a-f]+|[0-9]+))*$", re.IGNORECASE)
# IPv6 transition/embedding prefixes can smuggle a private IPv4 target
# past is_global (e.g. NAT64 64:ff9b::a9fe:a9fe = 169.254.169.254 and
# IPv4-compatible ::127.0.0.1 both report is_global). A read-only
# browser never needs them; reject the whole prefix, fail closed.
_TRANSITION_NETS = tuple(ipaddress.ip_network(n) for n in (
    "64:ff9b::/96",      # NAT64 well-known prefix (RFC 6052)
    "64:ff9b:1::/48",    # NAT64 local-use prefix (RFC 8215)
    "2002::/16",         # 6to4 (RFC 3056)
    "2001::/32",         # Teredo (RFC 4380)
    "::/96",             # IPv4-compatible / unspecified / loopback
))
_LABEL = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")


class UrlGuardError(ValueError):
    """Fixed-code rejection; message is the code only, no URL echo."""


def _public_ip(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        raise UrlGuardError("bad_address") from None
    if isinstance(ip, ipaddress.IPv6Address):
        if any(ip in net for net in _TRANSITION_NETS):
            raise UrlGuardError("non_public_address")
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
    if not ip.is_global:
        raise UrlGuardError("non_public_address")
    return ip


def validate_resolved_addresses(addresses: list[str]) -> list[str]:
    """Every A/AAAA answer must be public; one bad answer rejects all."""
    if not addresses:
        raise UrlGuardError("no_addresses")
    return [str(_public_ip(a)) for a in addresses]


def validate_url(url: str) -> dict:
    """Return {scheme, host, port, path} for a safe public URL or raise."""
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise UrlGuardError("bad_url")
    if "\\" in url or any(ord(c) <= 0x20 or ord(c) == 0x7F for c in url):
        raise UrlGuardError("bad_url")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_PORTS:
        raise UrlGuardError("bad_scheme")
    if parts.username or parts.password:
        raise UrlGuardError("credentials_in_url")
    if parts.fragment:
        raise UrlGuardError("fragment_not_allowed")
    try:
        port = parts.port
    except ValueError:
        raise UrlGuardError("bad_port") from None
    if port not in _ALLOWED_PORTS[scheme]:
        raise UrlGuardError("nonstandard_port")
    host = parts.hostname
    if not host:
        raise UrlGuardError("bad_host")
    host = host.rstrip(".").lower()
    if "%" in host or "_" in host or ".." in host or host.startswith("."):
        raise UrlGuardError("bad_host")
    # IP literal: must be canonical and public.
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return {"scheme": scheme, "host": str(_public_ip(host)),
                "port": port, "path": parts.path or "/"}
    # Reject ambiguous numeric spellings (2130706433, 0x7f000001, 0177.0.0.1).
    if _NUMERIC_HOST.match(host):
        raise UrlGuardError("ambiguous_host")
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES):
        raise UrlGuardError("non_public_host")
    try:
        ascii_host = host.encode("idna").decode("ascii")
    except (UnicodeError, ValueError):
        raise UrlGuardError("bad_host") from None
    labels = ascii_host.split(".")
    if len(labels) < 2 or any(not _LABEL.match(lab) for lab in labels):
        raise UrlGuardError("bad_host")
    if labels[-1].isdigit():
        raise UrlGuardError("ambiguous_host")
    return {"scheme": scheme, "host": ascii_host, "port": port,
            "path": parts.path or "/"}
