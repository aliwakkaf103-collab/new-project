"""Synthetic tests for notification.preferences / .set.

No network and no real keys. The model proposes only the preference
fields the user stated (quiet_enabled, quiet_start/quiet_end as
"HH:MM", IANA timezone); local review pins the full resolved state
(current values for unstated fields, times as minutes) and rejects a
no-op or enabling quiet hours without times, so an approval card can
always execute and never guesses a schedule. Notifications stay
local-only: nothing is sent anywhere.
"""
import pytest

from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
DEFAULT_PREFS = {
    "timezone": "Asia/Damascus", "quiet_enabled": False,
    "quiet_start": None, "quiet_end": None, "updated_at": None,
}


class RecordingStore:
    def __init__(self):
        self.prefs = {"u1": dict(DEFAULT_PREFS)}
        self.update_calls = []
        self.approvals = []

    def get_notification_preferences(self, user_id):
        return {"user_id": user_id,
                **self.prefs.get(user_id, dict(DEFAULT_PREFS))}

    def get_notification_type_preferences(self, user_id):
        # Mirror the real Store contract (rex/notifications.py): one
        # row per kind, including user_id/channel_consent internals
        # the read tool must withhold from its projection.
        return [
            {"user_id": user_id, "kind": kind, "enabled": True,
             "channel": "in_app", "channel_consent": True,
             "digest_after_minutes": 0, "frequency_cap": 0,
             "window_minutes": 60, "updated_at": None}
            for kind in ("task", "brief")
        ]

    def notification_quiet_status(self, user_id, now=None):
        prefs = self.prefs.get(user_id, DEFAULT_PREFS)
        return {"quiet": bool(prefs["quiet_enabled"]),
                "deliver_at": NOW + 3600 if prefs["quiet_enabled"] else None}

    def update_notification_preferences(
            self, user_id, timezone_name, quiet_enabled, quiet_start,
            quiet_end, now=None, _manage_transaction=True):
        self.update_calls.append(
            (user_id, timezone_name, quiet_enabled, quiet_start,
             quiet_end, now, _manage_transaction))
        self.prefs[user_id] = {
            "timezone": timezone_name, "quiet_enabled": quiet_enabled,
            "quiet_start": quiet_start, "quiet_end": quiet_end,
            "updated_at": now}
        return self.get_notification_preferences(user_id)

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1"}


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["notification.preferences"] == "read"
    assert kinds["notification.preferences.set"] == "write"
    assert "notification.preferences" in READ_ONLY_TOOLS
    assert "notification.preferences.set" in WRITE_TOOLS


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call("notification.preferences", {}, NOW)[1] == {}
    assert normalize_tool_call(
        "notification.preferences.set",
        {"quiet_enabled": True, "quiet_start": "23:00",
         "quiet_end": "07:30"}, NOW)[1] == {
        "quiet_enabled": True, "quiet_start": 1380, "quiet_end": 450}
    # Pinned form (minutes) re-validates at execution.
    assert normalize_tool_call(
        "notification.preferences.set",
        {"quiet_enabled": False, "quiet_start": None, "quiet_end": None,
         "timezone": "Asia/Damascus"}, NOW)[1] == {
        "quiet_enabled": False, "quiet_start": None, "quiet_end": None,
        "timezone": "Asia/Damascus"}
    assert normalize_tool_call(
        "notification.preferences.set",
        {"timezone": "Europe/Berlin"}, NOW)[1] == {
        "timezone": "Europe/Berlin"}


@pytest.mark.parametrize("tool,bad", [
    ("notification.preferences", {"user_id": "u2"}),
    ("notification.preferences.set", {}),
    ("notification.preferences.set", {"user_id": "u2"}),
    ("notification.preferences.set", {"quiet_enabled": "yes"}),
    ("notification.preferences.set", {"quiet_enabled": 1}),
    ("notification.preferences.set", {"quiet_start": "23:00"}),
    ("notification.preferences.set",
     {"quiet_start": "23:00", "quiet_end": "23:00"}),
    ("notification.preferences.set",
     {"quiet_start": "24:00", "quiet_end": "07:00"}),
    ("notification.preferences.set",
     {"quiet_start": "7:00", "quiet_end": "08:00"}),
    ("notification.preferences.set",
     {"quiet_start": 1440, "quiet_end": 60}),
    ("notification.preferences.set",
     {"quiet_start": True, "quiet_end": 60}),
    ("notification.preferences.set", {"timezone": "Not/AZone"}),
    ("notification.preferences.set", {"timezone": ""}),
    ("notification.preferences.set", {"deliver_at": NOW}),
])
def test_normalize_rejects_bad_arguments(tool, bad):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, bad, NOW)


def test_read_preferences_owner_scoped():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "notification.preferences", {}, NOW)
    result = out["result"]
    assert result["timezone"] == "Asia/Damascus"
    assert result["quiet_enabled"] is False
    assert result["quiet_now"] is False
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert "user_id" not in result
    assert [row["kind"] for row in result["types"]] == ["task", "brief"]
    for row in result["types"]:
        assert row["enabled"] is True and row["channel"] == "in_app"
        assert "user_id" not in row and "channel_consent" not in row


def test_execute_requires_pinned_form_and_rejects_noop():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "notification.preferences.set",
            {"quiet_enabled": True, "quiet_start": "23:00",
             "quiet_end": "07:00"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "notification.preferences.set",
            {"quiet_enabled": False, "quiet_start": None,
             "quiet_end": None, "timezone": "Asia/Damascus"}, NOW)
    assert store.update_calls == []


def test_execute_pinned_form_updates():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "notification.preferences.set",
        {"quiet_enabled": True, "quiet_start": 1380, "quiet_end": 420,
         "timezone": "Asia/Damascus"}, NOW)
    assert out["result"]["quiet_enabled"] is True
    assert out["result"]["quiet_start"] == 1380
    assert out["result"]["external_delivery"] is False
    assert store.update_calls[0][:5] == (
        "u1", "Asia/Damascus", True, 1380, 420)


def _review(store, tool, arguments):
    from types import SimpleNamespace

    from rex.service import RexService

    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(tool=tool, arguments=arguments,
                               reason_ar="هدوء")
    return service._review_model_proposal("u1", proposal, NOW)


def test_service_review_pins_current_unstated_fields():
    store = RecordingStore()
    store.prefs["u1"] = {
        "timezone": "Asia/Damascus", "quiet_enabled": False,
        "quiet_start": 1380, "quiet_end": 420, "updated_at": NOW - 60}
    item, card = _review(
        store, "notification.preferences.set", {"quiet_enabled": True})
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    # Unstated times/timezone pin the current values, never invented.
    assert item["arguments"] == {
        "quiet_enabled": True, "quiet_start": 1380, "quiet_end": 420,
        "timezone": "Asia/Damascus"}
    assert card["arguments"] == item["arguments"]
    assert card["executed"] is False
    assert store.update_calls == []  # review never mutates
    assert store.approvals[0][1] == \
        "local_tool:notification.preferences.set"
    assert any("quiet_enabled=False" in f
               for f in item["review"]["findings"])


def test_service_review_rejects_noop_and_enable_without_times():
    store = RecordingStore()
    item, card = _review(
        store, "notification.preferences.set", {"quiet_enabled": False})
    assert item["status"] == "rejected_local_review"
    assert card is None
    # Enabling with no times stated and none stored is a dead card.
    item, card = _review(
        store, "notification.preferences.set", {"quiet_enabled": True})
    assert item["status"] == "rejected_local_review"
    assert card is None
    assert store.approvals == []
    assert store.update_calls == []


def test_service_review_read_tool_needs_no_approval():
    store = RecordingStore()
    item, card = _review(store, "notification.preferences", {})
    assert item["status"] == "read_only"
    assert item["requires_approval"] is False
    assert card is None
    assert store.approvals == []


def test_model_brain_allowlists_and_prompt():
    from rex import model_brain

    assert "notification.preferences" in model_brain.READ_TOOLS
    assert "notification.preferences.set" in model_brain.WRITE_TOOLS
    assert "notification.preferences.set" in \
        model_brain.SYRIAN_SYSTEM_PROMPT
