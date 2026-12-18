"""Synthetic tests for brief.schedule / brief.schedule.set.

No network and no real keys. The model proposes only enabled plus an
optional bounded interval the user stated; local review pins the exact
interval (current one when unstated) and rejects a no-op, so an
approval card can always execute and never guesses a schedule.
Delivery stays local-only: nothing is sent anywhere.
"""
import pytest

from rex.tools import (
    BRIEF_INTERVAL_OPTIONS,
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.schedules = {
            "u1": {"enabled": False, "interval_minutes": 1440,
                   "next_at": None, "updated_at": None},
        }
        self.set_calls = []
        self.approvals = []

    def get_brief_schedule(self, user_id):
        return dict(self.schedules.get(user_id, {
            "enabled": False, "interval_minutes": 1440,
            "next_at": None, "updated_at": None}))

    def set_brief_schedule(self, user_id, enabled, interval_minutes,
                           next_at=None, now=None,
                           _manage_transaction=True):
        self.set_calls.append((user_id, enabled, interval_minutes,
                               next_at, now, _manage_transaction))
        self.schedules[user_id] = {
            "enabled": enabled, "interval_minutes": interval_minutes,
            "next_at": next_at, "updated_at": now}
        return dict(self.schedules[user_id])

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1"}


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["brief.schedule"] == "read"
    assert kinds["brief.schedule.set"] == "write"
    assert "brief.schedule" in READ_ONLY_TOOLS
    assert "brief.schedule.set" in WRITE_TOOLS


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call("brief.schedule", {}, NOW)[1] == {}
    assert normalize_tool_call(
        "brief.schedule.set", {"enabled": True}, NOW)[1] == {"enabled": True}
    for interval in BRIEF_INTERVAL_OPTIONS:
        assert normalize_tool_call(
            "brief.schedule.set",
            {"enabled": True, "interval_minutes": interval}, NOW)[1] == {
            "enabled": True, "interval_minutes": interval}
    assert normalize_tool_call(
        "brief.schedule.set", {"enabled": False}, NOW)[1] == {"enabled": False}


@pytest.mark.parametrize("tool,bad", [
    ("brief.schedule", {"user_id": "u2"}),
    ("brief.schedule", {"limit": 5}),
    ("brief.schedule.set", {}),
    ("brief.schedule.set", {"interval_minutes": 1440}),
    ("brief.schedule.set", {"enabled": "yes"}),
    ("brief.schedule.set", {"enabled": 1}),
    ("brief.schedule.set", {"enabled": None}),
    ("brief.schedule.set", {"enabled": True, "interval_minutes": 45}),
    ("brief.schedule.set", {"enabled": True, "interval_minutes": 0}),
    ("brief.schedule.set", {"enabled": True, "interval_minutes": -60}),
    ("brief.schedule.set", {"enabled": True, "interval_minutes": True}),
    ("brief.schedule.set", {"enabled": True, "interval_minutes": "1440"}),
    ("brief.schedule.set", {"enabled": True, "interval_minutes": 1440.0}),
    ("brief.schedule.set", {"enabled": True, "next_at": NOW}),
    ("brief.schedule.set", {"enabled": True, "user_id": "u2"}),
    ("brief.schedule.set", {"enabled": True, "confirm": True}),
])
def test_normalize_rejects(tool, bad):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, bad, NOW)


def test_read_schedule_is_owner_scoped_and_local_only():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "brief.schedule", {}, NOW)
    assert out["result"] == {
        "enabled": False, "interval_minutes": 1440, "next_at": None,
        "updated_at": None, "citation_scope": "owner_only",
        "live": False, "external_delivery": False}
    assert out["external_action"] is False and out["live"] is False
    assert store.set_calls == []


def test_execute_requires_pinned_interval_and_rejects_noop():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "brief.schedule.set",
                           {"enabled": True}, NOW)
    # Already disabled at 1440: disabling again changes nothing.
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "brief.schedule.set",
                           {"enabled": False, "interval_minutes": 1440}, NOW)
    assert store.set_calls == []


def test_execute_enable_first_brief_after_interval():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "brief.schedule.set",
        {"enabled": True, "interval_minutes": 1440}, NOW)
    assert store.set_calls == [("u1", True, 1440, NOW + 1440 * 60, NOW, True)]
    assert out["result"]["enabled"] is True
    assert out["result"]["next_at"] == NOW + 1440 * 60
    assert out["result"]["external_delivery"] is False


def test_execute_shorten_interval_pulls_next_at_earlier_not_past():
    store = RecordingStore()
    store.schedules["u1"] = {"enabled": True, "interval_minutes": 1440,
                             "next_at": NOW + 20 * 3600, "updated_at": NOW - 60}
    out = execute_local_tool(
        store, "u1", "brief.schedule.set",
        {"enabled": True, "interval_minutes": 60}, NOW)
    assert out["result"]["next_at"] == NOW + 3600
    # Lengthening keeps the sooner already-scheduled slot.
    store.schedules["u1"] = {"enabled": True, "interval_minutes": 60,
                             "next_at": NOW + 1800, "updated_at": NOW - 60}
    out = execute_local_tool(
        store, "u1", "brief.schedule.set",
        {"enabled": True, "interval_minutes": 1440}, NOW)
    assert out["result"]["next_at"] == NOW + 1800


def test_execute_disable_keeps_next_at_and_interval():
    store = RecordingStore()
    store.schedules["u1"] = {"enabled": True, "interval_minutes": 360,
                             "next_at": NOW + 3600, "updated_at": NOW - 60}
    out = execute_local_tool(
        store, "u1", "brief.schedule.set",
        {"enabled": False, "interval_minutes": 360}, NOW)
    assert out["result"]["enabled"] is False
    assert out["result"]["next_at"] == NOW + 3600
    assert out["result"]["interval_minutes"] == 360


def _review(store, tool, arguments):
    from types import SimpleNamespace

    from rex.service import RexService

    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(tool=tool, arguments=arguments,
                               reason_ar="موجز")
    return service._review_model_proposal("u1", proposal, NOW)


def test_service_review_pins_current_interval():
    store = RecordingStore()
    item, card = _review(store, "brief.schedule.set", {"enabled": True})
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    # Unstated interval pins the current 1440, never an invented one.
    assert item["arguments"] == {"enabled": True, "interval_minutes": 1440}
    assert card["arguments"] == item["arguments"]
    assert card["executed"] is False
    assert store.set_calls == []  # review never mutates
    assert store.approvals[0][1] == "local_tool:brief.schedule.set"
    assert any("enabled=False" in f for f in item["review"]["findings"])


def test_service_review_rejects_noop_and_bad_interval():
    store = RecordingStore()
    item, card = _review(store, "brief.schedule.set", {"enabled": False})
    assert item["status"] == "rejected_local_review"
    assert card is None
    assert store.approvals == []

    item, card = _review(
        store, "brief.schedule.set",
        {"enabled": True, "interval_minutes": 45})
    assert item["status"] == "rejected_local_review"
    assert card is None
    assert store.approvals == []
    assert store.set_calls == []


def test_service_review_read_tool_needs_no_approval():
    store = RecordingStore()
    item, card = _review(store, "brief.schedule", {})
    assert item["status"] == "read_only"
    assert item["requires_approval"] is False
    assert card is None
    assert store.approvals == []
