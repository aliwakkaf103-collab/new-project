"""Synthetic tests for conversation.history/search (opt-in stored turns)."""
import pytest

from rex.model_brain import READ_TOOLS as BRAIN_READ_TOOLS
from rex.model_brain import SYRIAN_SYSTEM_PROMPT
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
TOOLS = ("conversation.history", "conversation.search")


class RecordingStore:
    def __init__(self, enabled=True):
        self.enabled = enabled
        self.calls = []
        self.approvals = []
        self.turns = {
            "u1": [
                {"id": 1, "user_id": "u1", "role": "user",
                 "content": "بدي سفر عالشام بكرا",
                 "context": {"secret": "ctx"}, "created_at": NOW - 300},
                {"id": 2, "user_id": "u1", "role": "assistant",
                 "content": "تمام، رح جهزلك خطة سفر",
                 "context": {}, "created_at": NOW - 200},
                {"id": 3, "user_id": "u1", "role": "user",
                 "content": "x" * 1500,
                 "context": {}, "created_at": NOW - 100},
            ],
            "u2": [
                {"id": 9, "user_id": "u2", "role": "user",
                 "content": "سفر سري لغيري",
                 "context": {}, "created_at": NOW - 50},
            ],
        }

    def get_conversation_preferences(self, user_id):
        return {"enabled": self.enabled, "max_turns": 20,
                "updated_at": NOW - 400}

    def count_conversation_turns(self, user_id):
        return len(self.turns.get(user_id, []))

    def list_conversation(self, user_id, limit=50):
        self.calls.append((user_id, limit))
        return self.turns.get(user_id, [])[-limit:]

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def run(store, tool, args, user="u1"):
    return execute_local_tool(store, user, tool, args, NOW)["result"]


def test_catalogued_read_only_everywhere():
    for tool in TOOLS:
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS
        assert tool in BRAIN_READ_TOOLS
        assert tool in SYRIAN_SYSTEM_PROMPT
        entry = [t for t in tool_catalog() if t["id"] == tool]
        assert entry and entry[0]["kind"] == "read"
        assert entry[0]["live"] is False


def test_history_projects_bounded_turns_without_internals():
    store = RecordingStore()
    out = run(store, "conversation.history", {"limit": 2})
    assert out["enabled"] is True and out["stored_turns"] == 3
    assert out["matched"] == 3 and out["truncated"] is True
    assert [i["role"] for i in out["items"]] == ["assistant", "user"]
    assert len(out["items"][1]["content"]) == 1000
    assert out["items"][1]["content_truncated"] is True
    assert out["live"] is False and out["external_delivery"] is False
    assert "secret" not in str(out) and "ctx" not in str(out)
    assert "user_id" not in str(out)
    assert store.approvals == []


def test_history_defaults_and_owner_isolation():
    store = RecordingStore()
    out = run(store, "conversation.history", {}, user="u2")
    assert out["stored_turns"] == 1
    assert out["items"][0]["content"] == "سفر سري لغيري"
    out = run(store, "conversation.history", {}, user="nobody")
    assert out["stored_turns"] == 0 and out["items"] == []


def test_search_matches_stored_turns_chronologically():
    store = RecordingStore()
    out = run(store, "conversation.search", {"query": "سفر"})
    assert out["matched"] == 2
    assert [i["role"] for i in out["items"]] == ["user", "assistant"]
    assert "سري" not in str(out)
    out = run(store, "conversation.search",
              {"query": "سفر", "limit": 1})
    assert out["matched"] == 2 and out["truncated"] is True
    assert out["items"][0]["role"] == "assistant"
    out = run(store, "conversation.search", {"query": "ما في هيك"})
    assert out["matched"] == 0 and out["items"] == []
    assert store.approvals == []


def test_disabled_history_reported_honestly():
    store = RecordingStore(enabled=False)
    store.turns["u1"] = []
    out = run(store, "conversation.history", {})
    assert out["enabled"] is False and out["stored_turns"] == 0
    assert out["items"] == []
    out = run(store, "conversation.search", {"query": "سفر"})
    assert out["enabled"] is False and out["matched"] == 0


def test_invalid_arguments_fail_closed():
    for tool, args in [
        ("conversation.history", {"limit": 0}),
        ("conversation.history", {"limit": 21}),
        ("conversation.history", {"limit": True}),
        ("conversation.history", {"user_id": "u2"}),
        ("conversation.search", {}),
        ("conversation.search", {"query": ""}),
        ("conversation.search", {"query": "x" * 201}),
        ("conversation.search", {"query": "سفر", "limit": 0}),
        ("conversation.search", {"query": "سفر", "role": "user"}),
    ]:
        with pytest.raises(ToolError):
            normalize_tool_call(tool, args, NOW)
