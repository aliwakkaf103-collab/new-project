"""Synthetic tests for conversation.preferences / .set.

No network and no real keys. The model proposes only the preference
fields the user stated (enabled, max_turns, clear_history); local
review pins the full resolved state (current values for unstated
fields, clear_history defaulting to False so stored history is never
wiped by omission) and rejects a no-op, so an approval card can
always execute and never guesses. Conversation context stays opt-in
and local-only: disabling alone keeps stored turns, and no turn text
is ever returned.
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
DEFAULT_PREFS = {"enabled": False, "max_turns": 20, "updated_at": None}


class RecordingStore:
    def __init__(self):
        self.prefs = {"u1": dict(DEFAULT_PREFS)}
        self.stored = {"u1": 0}
        self.set_calls = []
        self.approvals = []

    def get_conversation_preferences(self, user_id):
        return dict(self.prefs.get(user_id, DEFAULT_PREFS))

    def count_conversation_turns(self, user_id):
        return self.stored.get(user_id, 0)

    def set_conversation_preferences(
            self, user_id, enabled, max_turns=20, now=None, *,
            clear=False, _manage_transaction=True):
        self.set_calls.append(
            (user_id, enabled, max_turns, now, clear,
             _manage_transaction))
        if clear:
            self.stored[user_id] = 0
        self.prefs[user_id] = {
            "enabled": enabled, "max_turns": max_turns,
            "updated_at": now}
        return self.get_conversation_preferences(user_id)

    def create_approval(self, user_id, action, payload, now):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1"}


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["conversation.preferences"] == "read"
    assert kinds["conversation.preferences.set"] == "write"
    assert "conversation.preferences" in READ_ONLY_TOOLS
    assert "conversation.preferences.set" in WRITE_TOOLS


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call("conversation.preferences", {}, NOW)[1] == {}
    assert normalize_tool_call(
        "conversation.preferences.set", {"enabled": True}, NOW)[1] == {
        "enabled": True}
    assert normalize_tool_call(
        "conversation.preferences.set",
        {"max_turns": 50, "clear_history": True}, NOW)[1] == {
        "max_turns": 50, "clear_history": True}
    # Pinned form re-validates at execution.
    assert normalize_tool_call(
        "conversation.preferences.set",
        {"enabled": False, "max_turns": 20,
         "clear_history": False}, NOW)[1] == {
        "enabled": False, "max_turns": 20, "clear_history": False}


@pytest.mark.parametrize("tool,bad", [
    ("conversation.preferences", {"user_id": "u2"}),
    ("conversation.preferences.set", {}),
    ("conversation.preferences.set", {"user_id": "u2"}),
    ("conversation.preferences.set", {"enabled": "yes"}),
    ("conversation.preferences.set", {"enabled": 1}),
    ("conversation.preferences.set", {"max_turns": 0}),
    ("conversation.preferences.set", {"max_turns": 101}),
    ("conversation.preferences.set", {"max_turns": True}),
    ("conversation.preferences.set", {"max_turns": 20.5}),
    ("conversation.preferences.set", {"clear_history": "yes"}),
    ("conversation.preferences.set", {"clear_history": 1}),
    ("conversation.preferences.set", {"turns": []}),
])
def test_normalize_rejects_bad_arguments(tool, bad):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, bad, NOW)


def test_read_preferences_owner_scoped_no_turn_text():
    store = RecordingStore()
    store.prefs["u1"] = {"enabled": True, "max_turns": 30,
                         "updated_at": NOW - 60}
    store.stored["u1"] = 7
    out = execute_local_tool(
        store, "u1", "conversation.preferences", {}, NOW)
    result = out["result"]
    assert result["enabled"] is True
    assert result["max_turns"] == 30
    assert result["stored_turns"] == 7
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert "user_id" not in result
    assert "turns" not in result and "content" not in result


def test_execute_requires_pinned_form_and_rejects_noop():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "conversation.preferences.set",
            {"enabled": True}, NOW)
    # Same state, nothing to clear: stale/no-op card fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, "u1", "conversation.preferences.set",
            {"enabled": False, "max_turns": 20,
             "clear_history": True}, NOW)
    assert store.set_calls == []


def test_execute_pinned_form_updates_and_clear_counts():
    store = RecordingStore()
    store.prefs["u1"] = {"enabled": True, "max_turns": 20,
                         "updated_at": NOW - 60}
    store.stored["u1"] = 5
    out = execute_local_tool(
        store, "u1", "conversation.preferences.set",
        {"enabled": False, "max_turns": 20, "clear_history": True}, NOW)
    assert out["result"]["enabled"] is False
    assert out["result"]["cleared_turns"] == 5
    assert out["result"]["stored_turns"] == 0
    assert out["result"]["external_delivery"] is False
    assert store.set_calls[0][:5] == ("u1", False, 20, NOW, True)


def test_execute_disable_alone_keeps_stored_history():
    store = RecordingStore()
    store.prefs["u1"] = {"enabled": True, "max_turns": 20,
                         "updated_at": NOW - 60}
    store.stored["u1"] = 5
    out = execute_local_tool(
        store, "u1", "conversation.preferences.set",
        {"enabled": False, "max_turns": 20, "clear_history": False}, NOW)
    assert out["result"]["cleared_turns"] == 0
    assert out["result"]["stored_turns"] == 5


def _review(store, tool, arguments):
    from types import SimpleNamespace

    from rex.service import RexService

    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(tool=tool, arguments=arguments,
                               reason_ar="سياق")
    return service._review_model_proposal("u1", proposal, NOW)


def test_service_review_pins_current_unstated_fields():
    store = RecordingStore()
    store.prefs["u1"] = {"enabled": False, "max_turns": 30,
                         "updated_at": NOW - 60}
    store.stored["u1"] = 3
    item, card = _review(
        store, "conversation.preferences.set", {"enabled": True})
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    # Unstated max_turns pins the current value; clear defaults False.
    assert item["arguments"] == {
        "enabled": True, "max_turns": 30, "clear_history": False}
    assert card["arguments"] == item["arguments"]
    assert card["executed"] is False
    assert store.set_calls == []  # review never mutates
    assert store.approvals[0][1] == \
        "local_tool:conversation.preferences.set"
    assert any("stored_turns=3" in f
               for f in item["review"]["findings"])


def test_service_review_rejects_noop_and_clear_with_nothing_stored():
    store = RecordingStore()
    item, card = _review(
        store, "conversation.preferences.set", {"enabled": False})
    assert item["status"] == "rejected_local_review"
    assert card is None
    # Clearing when nothing is stored and nothing else changes is a
    # dead card; reject visibly.
    item, card = _review(
        store, "conversation.preferences.set", {"clear_history": True})
    assert item["status"] == "rejected_local_review"
    assert card is None
    assert store.approvals == []


def test_service_review_clear_only_with_stored_history_passes():
    store = RecordingStore()
    store.stored["u1"] = 4
    item, card = _review(
        store, "conversation.preferences.set", {"clear_history": True})
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {
        "enabled": False, "max_turns": 20, "clear_history": True}
    assert card["executed"] is False
