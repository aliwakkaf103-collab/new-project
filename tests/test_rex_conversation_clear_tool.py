"""Synthetic tests for conversation.clear (approval-gated)."""
import pytest

from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.model_brain import WRITE_TOOLS as BRAIN_WRITE_TOOLS
from rex.store import StoreError
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self, count=3):
        self.count = count
        self.cleared = []

    def count_conversation_turns(self, user_id):
        return self.count

    def clear_conversation(self, user_id, now=None, *,
                           expected_count=None,
                           _manage_transaction=True):
        if expected_count is not None and expected_count != self.count:
            raise StoreError(
                "conversation history changed since approval")
        self.cleared.append((user_id, expected_count,
                             _manage_transaction))
        cleared, self.count = self.count, 0
        return cleared


def test_catalogued_write_everywhere():
    assert "conversation.clear" in WRITE_TOOLS
    assert "conversation.clear" not in READ_ONLY_TOOLS
    assert "conversation.clear" in BRAIN_WRITE_TOOLS
    assert "conversation.clear" in SYRIAN_SYSTEM_PROMPT
    kinds = {row["id"]: row["kind"] for row in tool_catalog()}
    assert kinds["conversation.clear"] == "write"


def test_proposal_form_strict():
    assert normalize_tool_call("conversation.clear", {}, NOW)[1] == {}
    pinned = {"expected_count": 3}
    assert normalize_tool_call(
        "conversation.clear", pinned, NOW)[1] == pinned
    for bad in ({"expected_count": 0}, {"expected_count": -1},
                {"expected_count": True}, {"expected_count": 1.5},
                {"expected_count": "3"}, {"expected_count": 100001},
                {"user_id": "u2"}, {"enabled": False},
                {"expected_count": 3, "force": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("conversation.clear", bad, NOW)


def test_bare_proposal_never_executes():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "conversation.clear", {}, NOW)
    assert store.cleared == [] and store.count == 3


def test_pinned_clear_projection():
    store = RecordingStore()
    result = execute_local_tool(
        store, "u1", "conversation.clear",
        {"expected_count": 3}, NOW)["result"]
    assert result == {"cleared_turns": 3, "stored_turns": 0,
                      "live": False, "external_delivery": False}
    assert store.cleared == [("u1", 3, True)]
    assert store.count == 0


def test_stale_count_fails_closed():
    store = RecordingStore(count=4)  # a turn was saved after the card
    with pytest.raises(StoreError):
        execute_local_tool(store, "u1", "conversation.clear",
                           {"expected_count": 3}, NOW)
    assert store.cleared == [] and store.count == 4
