from fastapi.testclient import TestClient

from rex.app import create_app
from rex.security import AUTH_RATE_LIMIT, auth_rate_key
from rex.store import Store

NOW = 1_800_000_000.0


def test_auth_rate_limit_is_hashed_persistent_and_expires(tmp_path):
    path = tmp_path / "auth-rate.db"
    store = Store(path)
    key = auth_rate_key("testclient", " synthetic-user ")
    assert len(key) == 64
    assert "synthetic-user" not in key
    for _ in range(AUTH_RATE_LIMIT):
        store.record_auth_failure(key, NOW)
    assert store.auth_rate_retry_after(key, NOW) == 900
    assert store.auth_rate_retry_after(key, NOW + 100) == 800
    store.close()
    reopened = Store(path)
    assert reopened.auth_rate_retry_after(key, NOW + 100) == 800
    assert reopened.auth_rate_retry_after(key, NOW + 901) is None
    reopened.reset_auth_rate_limit(key)
    assert reopened.auth_rate_retry_after(key, NOW + 100) is None
    row = reopened.db.execute("SELECT key_hash FROM auth_rate_limits").fetchone()
    assert row is None or "synthetic-user" not in row["key_hash"]
    reopened.close()


def test_login_rate_limit_returns_retry_after_and_expires(tmp_path):
    clock = [NOW]
    app = create_app(tmp_path, clock=lambda: clock[0])
    with TestClient(app) as client:
        signup = client.post(
            "/api/auth/signup", json={"name": "rate-user", "password": "synthetic-password"}
        )
        assert signup.status_code == 200
        for _ in range(AUTH_RATE_LIMIT):
            response = client.post(
                "/api/auth/login", json={"name": "rate-user", "password": "wrong-password"}
            )
            assert response.status_code == 401
        blocked = client.post(
            "/api/auth/login", json={"name": "rate-user", "password": "synthetic-password"}
        )
        assert blocked.status_code == 429
        assert int(blocked.headers["retry-after"]) > 0
        clock[0] += 901
        allowed = client.post(
            "/api/auth/login", json={"name": "rate-user", "password": "synthetic-password"}
        )
        assert allowed.status_code == 200


def test_successful_login_resets_only_its_attempt_window(tmp_path):
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        assert client.post(
            "/api/auth/signup", json={"name": "reset-user", "password": "synthetic-password"}
        ).status_code == 200
        for _ in range(4):
            assert client.post(
                "/api/auth/login", json={"name": "reset-user", "password": "wrong-password"}
            ).status_code == 401
        assert client.post(
            "/api/auth/login", json={"name": "reset-user", "password": "synthetic-password"}
        ).status_code == 200
        for _ in range(4):
            assert client.post(
                "/api/auth/login", json={"name": "reset-user", "password": "wrong-password"}
            ).status_code == 401
        assert client.post(
            "/api/auth/login", json={"name": "reset-user", "password": "synthetic-password"}
        ).status_code == 200


def test_security_headers_csrf_and_no_cross_origin_cors(tmp_path):
    # Use an explicit app so this test remains independent of other API fixtures.
    app = create_app(tmp_path, clock=lambda: NOW)
    with TestClient(app) as client:
        auth = client.post(
            "/api/auth/signup", json={"name": "headers-user", "password": "synthetic-password"}
        ).json()
        response = client.get(
            "/api/me", headers={"Origin": "https://example.invalid"}
        )
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert response.headers["cache-control"] == "no-store"
        assert "access-control-allow-origin" not in response.headers
        mutation = client.post(
            "/api/memories",
            json={"key": "k", "value": "v"},
            headers={"Origin": "https://example.invalid"},
        )
        assert mutation.status_code == 403
        assert auth["csrf"]
