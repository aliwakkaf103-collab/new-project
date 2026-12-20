"""Fictional auth-hardening tests (no real accounts or data)."""
import threading

import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.security import auth_account_key, auth_host_key, auth_rate_key
from rex.store import Store


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(tmp_path))


def signup(client, name="Fictional User", password="fictional-pass-1"):
    return client.post("/api/auth/signup", json={"name": name, "password": password})


def test_duplicate_and_variant_signup_are_generic(client):
    assert signup(client).status_code == 200
    dup = signup(client, name="fictional user")
    assert dup.status_code == 400
    assert dup.json()["detail"] == "account could not be created"


def test_login_normalized_and_unknown_generic(client):
    signup(client)
    client.post("/api/auth/logout", headers={"X-Rex-CSRF": client.get("/api/me").json()["csrf"]})
    ok = client.post("/api/auth/login",
                     json={"name": "FICTIONAL USER", "password": "fictional-pass-1"})
    assert ok.status_code == 200
    bad = client.post("/api/auth/login",
                      json={"name": "nobody", "password": "fictional-pass-1"})
    assert bad.status_code == 401


def test_reservation_burst_grants_exactly_pair_cap(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    keys = [(auth_rate_key("10.0.0.1", "victim"), 5),
            (auth_account_key("victim"), 20),
            (auth_host_key("10.0.0.1"), 50)]
    granted = []
    def attempt():
        granted.append(store.reserve_auth_attempt(keys, 1_000_000.0) is None)
    threads = [threading.Thread(target=attempt) for _ in range(40)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(granted) == 5
    store.refund_auth_attempt(keys)
    assert store.reserve_auth_attempt(keys, 1_000_001.0) is None


def test_session_cap_and_password_change_revokes_others(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    auth = store.create_user("Fictional", "fictional-pass-1", 1_000_000.0)
    tokens = [auth["token"]] + [
        store.new_session(auth["id"], 1_000_000.0 + i)[0] for i in range(1, 7)
    ]
    assert store.session(tokens[0], 1_000_010.0) is None  # oldest revoked by cap
    changed = store.change_password(
        auth["id"], "fictional-pass-1", "fictional-pass-2", tokens[-1], 1_000_020.0
    )
    assert changed is not None
    assert store.session(tokens[-1], 1_000_021.0) is None
    assert store.login("fictional", "fictional-pass-1", 1_000_022.0) is None
    assert store.login("fictional", "fictional-pass-2", 1_000_023.0) is not None


def test_malformed_record_never_authenticates(tmp_path):
    store = Store(str(tmp_path / "rex.db"))
    auth = store.create_user("Broken", "fictional-pass-1", 1_000_000.0)
    with store.lock, store.db:
        store.db.execute("UPDATE users SET password='junk' WHERE id=?", (auth["id"],))
    assert store.login("Broken", "fictional-pass-1", 1_000_001.0) is None
