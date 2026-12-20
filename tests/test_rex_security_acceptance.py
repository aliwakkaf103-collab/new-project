"""Executable, synthetic session and CSRF acceptance evidence.

The cases in this file are intentionally local HTTP/store regressions.  They do
not represent a browser security audit or a production identity certification.
"""

from __future__ import annotations

import hashlib
import os

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.store import SESSION_TTL

NOW = 1_800_000_000.0
PASSWORD = "synthetic-password"


def signup(client: TestClient, name: str) -> dict:
    response = client.post(
        "/api/auth/signup", json={"name": name, "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()


def csrf(auth: dict) -> dict[str, str]:
    return {"X-Rex-CSRF": auth["csrf"]}


def save_memory(client: TestClient, auth: dict, key: str, value: str):
    return client.post(
        "/api/memories",
        headers=csrf(auth),
        json={"key": key, "value": value},
    )


def test_sc_01_session_cookie_is_http_only_and_token_is_hashed(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        response = client.post(
            "/api/auth/signup",
            json={"name": "synthetic-cookie", "password": PASSWORD},
        )
        assert response.status_code == 200
        cookie = response.headers["set-cookie"]
        assert "HttpOnly" in cookie
        assert "SameSite=lax" in cookie
        assert "Path=/" in cookie
        assert f"Max-Age={SESSION_TTL}" in cookie
        assert "Secure" not in cookie
        token = response.cookies["rex_session"]
        stored_hash = app.state.store.db.execute(
            "SELECT token_hash FROM sessions"
        ).fetchone()[0]
        assert stored_hash != token
        assert stored_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
        assert app.state.store.session(token, NOW) is not None


def test_sc_02_https_and_forwarded_https_set_secure_cookie(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app, base_url="https://testserver") as client:
        response = client.post(
            "/api/auth/signup",
            json={"name": "synthetic-https", "password": PASSWORD},
        )
        assert response.status_code == 200
        assert "Secure" in response.headers["set-cookie"]

    # Forwarded proto is honored only behind an explicitly trusted proxy;
    # the deployment proxy must sanitize this header.
    os.environ["REX_TRUSTED_PROXY"] = "1"
    try:
        with TestClient(app) as client:
            response = client.post(
                "/api/auth/signup",
                headers={"x-forwarded-proto": "https"},
                json={"name": "synthetic-forwarded", "password": PASSWORD},
            )
            assert response.status_code == 200
            assert "Secure" in response.headers["set-cookie"]
    finally:
        os.environ.pop("REX_TRUSTED_PROXY", None)


def test_sc_03_anonymous_unknown_and_expired_sessions_fail_closed(tmp_path):
    clock = [NOW]
    app = create_app(tmp_path, clock=lambda: clock[0])
    with TestClient(app) as client:
        assert client.get("/api/me").status_code == 401
        client.cookies.set("rex_session", "synthetic-unknown-token")
        assert client.get("/api/me").status_code == 401
        client.cookies.clear()

        signup(client, "synthetic-expiry")
        token = client.cookies["rex_session"]
        assert client.get("/api/me").status_code == 200
        clock[0] += SESSION_TTL + 1
        assert client.get("/api/me").status_code == 401
        # Expiry is enforced by the store, not only by the browser cookie age.
        assert app.state.store.session(token, clock[0]) is None
        assert app.state.store.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


def test_sc_04_logout_requires_csrf_and_revokes_the_presented_session(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = signup(client, "synthetic-logout")
        assert client.post("/api/auth/logout").status_code == 403
        assert client.get("/api/me").status_code == 200
        response = client.post("/api/auth/logout", headers=csrf(auth))
        assert response.status_code == 200
        assert "rex_session=" in response.headers["set-cookie"]
        assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize(
    ("case", "expected_status"),
    [
        ("missing", 403),
        ("empty", 403),
        ("wrong", 403),
        ("cross_origin_without_header", 403),
        ("valid", 201),
    ],
    ids=["SC-05-missing", "SC-05-empty", "SC-05-wrong", "SC-05-cross-origin", "SC-05-valid"],
)
def test_sc_05_csrf_regression_matrix(tmp_path, case, expected_status):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = signup(client, f"synthetic-csrf-{case}")
        headers = {}
        if case == "empty":
            headers = {"X-Rex-CSRF": ""}
        elif case == "wrong":
            headers = {"X-Rex-CSRF": "synthetic-wrong-token"}
        elif case == "cross_origin_without_header":
            headers = {"Origin": "https://attacker.invalid"}
        elif case == "valid":
            headers = csrf(auth)
        response = client.post(
            "/api/memories",
            headers=headers,
            json={"key": "matrix", "value": "synthetic-matrix-value"},
        )
        assert response.status_code == expected_status, response.text
        items = client.get("/api/memories").json()["items"]
        assert len(items) == (1 if expected_status == 201 else 0)


def test_sc_06_csrf_and_owner_data_are_isolated_between_synthetic_users(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as first, TestClient(app) as second:
        first_auth = signup(first, "synthetic-owner-a")
        second_auth = signup(second, "synthetic-owner-b")
        assert save_memory(first, first_auth, "shared", "first-only").status_code == 201
        assert save_memory(second, second_auth, "shared", "second-only").status_code == 201

        # A token from one owner is not a CSRF credential for another owner.
        assert first.post(
            "/api/memories",
            headers={"X-Rex-CSRF": second_auth["csrf"]},
            json={"key": "cross-owner", "value": "must-not-exist"},
        ).status_code == 403
        assert second.post(
            "/api/memories",
            headers={"X-Rex-CSRF": first_auth["csrf"]},
            json={"key": "cross-owner", "value": "must-not-exist"},
        ).status_code == 403
        assert [item["value"] for item in first.get("/api/memories").json()["items"]] == [
            "first-only"
        ]
        assert [item["value"] for item in second.get("/api/memories").json()["items"]] == [
            "second-only"
        ]


def test_sc_07_login_issues_a_fresh_session_token(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        signup(client, "synthetic-rotation")
        old_token = client.cookies["rex_session"]
        response = client.post(
            "/api/auth/login",
            json={"name": "synthetic-rotation", "password": PASSWORD},
        )
        assert response.status_code == 200
        new_token = response.cookies["rex_session"]
        assert new_token != old_token
        assert client.get("/api/me").status_code == 200


def test_sc_08_security_headers_and_no_cross_origin_cors_remain_in_place(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = signup(client, "synthetic-headers")
        response = client.get(
            "/api/me", headers={"Origin": "https://attacker.invalid"}
        )
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["cache-control"] == "no-store"
        assert "access-control-allow-origin" not in response.headers
        assert client.post(
            "/api/memories",
            headers={"Origin": "https://attacker.invalid"},
            json={"key": "headers", "value": "must-not-exist"},
        ).status_code == 403
        assert client.get("/api/memories").json()["items"] == []
        assert auth["csrf"]
