"""Fictional approval-card batch tests (preview/dedupe/conditional/v2)."""
import pytest

from rex.store import ApprovalError, Store

NOW = 1_800_000_000.0
PAYLOAD = {"tool": "task.delete", "arguments": {"title": "مهمة وهمية"}}

def make():
    store = Store(":memory:")
    a = store.create_user("u_fictional_a", "fictional-password-1", NOW)
    b = store.create_user("u_fictional_b", "fictional-password-2", NOW)
    return store, a["id"], b["id"]

def test_preview_and_v2():
    store, a, b = make()
    card = store.create_approval(a, "local_tool:task.delete", PAYLOAD, NOW)
    assert card["created"] and card["payload_hash"].startswith("v2:")
    assert card["preview"]["target"]["label"] == "مهمة وهمية"
    assert card["effective_status"] == "pending" and card["expires_in_seconds"] > 0
    other = store.create_approval(b, "local_tool:task.delete", PAYLOAD, NOW)
    assert other["payload_hash"] != card["payload_hash"]  # owner bound

def test_dedupe_same_and_cross_owner():
    store, a, b = make()
    one = store.create_approval(a, "local_tool:task.delete", PAYLOAD, NOW)
    two = store.create_approval(a, "local_tool:task.delete", PAYLOAD, NOW + 60)
    assert two["id"] == one["id"] and two["deduped"] and not two["created"]
    assert two["expires_at"] == one["expires_at"]  # reuse never extends
    assert store.create_approval(b, "local_tool:task.delete", PAYLOAD, NOW)["id"] != one["id"]
    diff = {"tool": "task.delete", "arguments": {"title": "أخرى وهمية"}}
    assert store.create_approval(a, "local_tool:task.delete", diff, NOW)["id"] != one["id"]

def test_terminal_frees_key_and_conditional():
    store, a, _ = make()
    card = store.create_approval(a, "local_tool:task.delete", PAYLOAD, NOW)
    store.reject_approval(a, card["id"], NOW + 1)
    with pytest.raises(ApprovalError):
        store.approve(a, card["id"], NOW + 2)
    fresh = store.create_approval(a, "local_tool:task.delete", PAYLOAD, NOW + 3)
    assert fresh["id"] != card["id"] and fresh["created"]

def test_expired_effective_and_reject_closes():
    store, a, _ = make()
    card = store.create_approval(a, "local_tool:task.delete", PAYLOAD, NOW)
    listed = store.list_approvals(a)[0]
    assert listed["id"] == card["id"]
    with pytest.raises(ApprovalError):
        store.approve(a, card["id"], NOW + 901)
    closed = store.reject_approval(a, card["id"], NOW + 902)
    assert closed["status"] == "rejected"

def test_execute_v2_and_tamper_invalidates():
    store, a, _ = make()
    card = store.create_approval(a, "simulation:fictional", {"x": 1}, NOW)
    store.approve(a, card["id"], NOW + 1)
    result = store.execute_approval(a, card["id"], {"x": 1}, NOW + 2)
    assert result["status"] == "used"
    with pytest.raises(ApprovalError):
        store.reject_approval(a, card["id"], NOW + 3)
    card2 = store.create_approval(a, "simulation:fictional", {"x": 2}, NOW)
    store.approve(a, card2["id"], NOW + 1)
    with pytest.raises(ApprovalError):
        store.execute_approval(a, card2["id"], {"x": 999}, NOW + 2)
    assert store.get_approval(a, card2["id"])["status"] == "invalidated"
