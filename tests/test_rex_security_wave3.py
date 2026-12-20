"""Fictional wave3-1 security-fix tests (F1-F4; no real accounts/data)."""
import pytest
from fastapi.testclient import TestClient

from rex.app import create_app
from rex.security import auth_account_key, auth_host_key, auth_rate_key
from rex.store import ApprovalError, Store

NOW = 1_000_000.0


def _store(tmp_path):
    return Store(str(tmp_path / "rex.db"))


def test_f1_session_issuance_rejects_stale_password_record(tmp_path):
    store = _store(tmp_path)
    auth = store.create_user("Fictional", "fictional-pass-1", NOW)
    with store.lock:
        old_record = store.db.execute(
            "SELECT password FROM users WHERE id=?", (auth["id"],)
        ).fetchone()["password"]
    changed = store.change_password(
        auth["id"], "fictional-pass-1", "fictional-pass-2", auth["token"], NOW + 1
    )
    assert changed is not None
    # A login that verified the old record before the change must not mint.
    assert store.new_session(
        auth["id"], NOW + 2, expected_password_record=old_record
    ) is None
    assert store.login("Fictional", "fictional-pass-1", NOW + 3) is None
    assert store.login("Fictional", "fictional-pass-2", NOW + 4) is not None


def test_f1_second_change_with_old_current_fails(tmp_path):
    store = _store(tmp_path)
    auth = store.create_user("Fictional", "fictional-pass-1", NOW)
    first = store.change_password(
        auth["id"], "fictional-pass-1", "fictional-pass-2", auth["token"], NOW + 1
    )
    assert first is not None
    assert store.change_password(
        auth["id"], "fictional-pass-1", "fictional-pass-3", first["token"], NOW + 2
    ) is None
    assert store.session(first["token"], NOW + 3) is not None


def test_f2_generic_execute_does_not_burn_tool_card(tmp_path):
    store = _store(tmp_path)
    auth = store.create_user("Fictional", "fictional-pass-1", NOW)
    card = store.create_approval(
        auth["id"], "local_tool:memory.search",
        {"tool": "memory.search", "arguments": {"query": "fictional"}}, NOW,
    )
    store.approve(auth["id"], card["id"], NOW + 1)
    with pytest.raises(ApprovalError):
        store.execute_approval(
            auth["id"], card["id"],
            {"tool": "memory.search", "arguments": {"query": "fictional"}},
            NOW + 2, executor=None,
        )
    assert store.get_approval(auth["id"], card["id"])["status"] == "approved"


def test_f2_generic_create_rejects_reserved_prefixes(tmp_path):
    client = TestClient(create_app(tmp_path))
    signup = client.post(
        "/api/auth/signup",
        json={"name": "Fictional", "password": "fictional-pass-1"},
    )
    assert signup.status_code == 200
    csrf = signup.json()["csrf"]
    for action in ("local_tool:memory.search", "integration_factory:demo"):
        res = client.post(
            "/api/approvals",
            json={"action": action, "payload": {}},
            headers={"X-Rex-CSRF": csrf},
        )
        assert res.status_code == 422, action


def test_f3_refund_and_reset_bound_to_reservation_window(tmp_path):
    store = _store(tmp_path)
    keys = [
        (auth_rate_key("10.0.0.1", "victim"), 5),
        (auth_account_key("victim"), 20),
        (auth_host_key("10.0.0.1"), 50),
    ]
    retry, windows = store.reserve_auth_attempt_windowed(keys, NOW)
    assert retry is None and set(windows) == {k for k, _ in keys}
    # Window rolls: fresh failures land in a new window for every key.
    with store.lock, store.db:
        store.db.execute(
            "UPDATE auth_rate_limits SET window_start=?, failures=3", (NOW + 900,)
        )
    store.refund_auth_attempt(keys, windows)
    store.reset_auth_rate_limit(keys[0][0], windows[keys[0][0]])
    with store.lock:
        rows = store.db.execute(
            "SELECT failures FROM auth_rate_limits"
        ).fetchall()
    assert len(rows) == 3
    assert all(row["failures"] == 3 for row in rows)


def test_f4_malformed_audit_row_reports_broken_not_500(tmp_path):
    store = _store(tmp_path)
    auth = store.create_user("Fictional", "fictional-pass-1", NOW)
    assert store.verify_audit_status(auth["id"]) == "unanchored"
    with store.lock, store.db:
        store.db.execute(
            "UPDATE audit SET data='not-json' WHERE user_id=?", (auth["id"],)
        )
    assert store.verify_audit_status(auth["id"]) == "broken_hash"
    items = store.list_audit(auth["id"])
    assert items and items[0]["data"] == {"malformed": True}
