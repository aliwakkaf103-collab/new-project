"""Item 8: SSRF guard — private/loopback/metadata addresses, odd schemes and redirect bounces are refused."""
import socket

import pytest

from app.safefetch import UnsafeUrl, check_url, guarded_get


def test_loopback_and_private_refused():
    for url in ("http://127.0.0.1/x", "http://localhost/", "http://10.0.0.5/a", "http://192.168.1.1/",
                "http://169.254.169.254/latest/meta-data", "http://[::1]/", "http://0.0.0.0/"):
        with pytest.raises(UnsafeUrl):
            check_url(url)


def test_schemes_and_ports_refused():
    for url in ("file:///etc/passwd", "ftp://example.com/x", "gopher://x/", "http://example.com:22/"):
        with pytest.raises(UnsafeUrl):
            check_url(url)


def test_public_url_passes(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("93.184.216.34", 80))])
    assert check_url("http://example.com/feed") == "http://example.com/feed"


def test_dns_to_private_refused(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("10.1.2.3", 80))])
    with pytest.raises(UnsafeUrl):
        check_url("http://evil.example/")


def test_redirect_into_private_blocked(monkeypatch):
    import httpx
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(302, headers={"location": "http://169.254.169.254/meta"})
        return httpx.Response(200, content=b"secret")

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("93.184.216.34", 80))])
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real_client(transport=httpx.MockTransport(handler), timeout=5))
    with pytest.raises(UnsafeUrl):
        guarded_get("http://example.com/start")


def test_redirect_to_public_followed(monkeypatch):
    import httpx
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(301, headers={"location": "https://example.com/final"})
        return httpx.Response(200, content=b"ok-body")

    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("93.184.216.34", 80))])
    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real_client(transport=httpx.MockTransport(handler), timeout=5))
    assert guarded_get("http://example.com/start") == b"ok-body"
    assert len(calls) == 2
