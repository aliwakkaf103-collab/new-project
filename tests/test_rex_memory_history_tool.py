"""Synthetic tests for memory.history (read-only provenance).

No network and no real keys. The model proposes only an exact owned
key plus a bounded limit; execution returns the latest slice
chronologically with truncated value previews and no internal ids,
and fails closed for a key with no history for that user.
"""
import pytest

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


def _snap(value, revision=1, **extra):
    base = {"value": value, "revision": revision, "source": "user",
            "origin": "chat", "category": "fact",
            "review_reason": None, "source_turn": 7}
    base.update(extra)
    return base


class RecordingStore:
    def __init__(self):
        self.history = {("u1", "city"): [
            {"id": 1, "action": "saved", "created_at": NOW - 300,
             "undone_at": None, "before_snapshot": None,
             "after_snapshot": _snap("دمشق", 1)},
            {"id": 2, "action": "corrected", "created_at": NOW - 200,
             "undone_at": None, "before_snapshot": _snap("دمشق", 1),
             "after_snapshot": _snap("أمريكا", 2,
                                     review_reason="user correction")},
            {"id": 3, "action": "corrected", "created_at": NOW - 100,
             "undone_at": NOW - 50,
             "before_snapshot": _snap("أمريكا", 2),
             "after_snapshot": _snap("x" * 900, 3)},
        ]}

    def list_memory_history(self, user_id, key):
        rows = self.history.get((user_id, key))
        if not rows:
            raise StoreError("memory history not found")
        return rows


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["memory.history"] == "read"
    assert "memory.history" in READ_ONLY_TOOLS
    assert "memory.history" not in WRITE_TOOLS


def test_normalize_defaults_and_bounds():
    assert normalize_tool_call(
        "memory.history", {"key": "city"}, NOW)[1] == {
        "key": "city", "limit": 20}
    assert normalize_tool_call(
        "memory.history", {"key": "city", "limit": 1}, NOW)[1] == {
        "key": "city", "limit": 1}
    for bad in ({}, {"limit": 5}, {"key": ""}, {"key": "k" * 121},
                {"key": "city", "limit": 0},
                {"key": "city", "limit": 21},
                {"key": "city", "limit": True},
                {"key": "city", "user_id": "u2"},
                {"key": "city", "history_id": 1}):
        with pytest.raises(ToolError):
            normalize_tool_call("memory.history", bad, NOW)


def test_execute_latest_slice_chronological_and_trimmed():
    env = execute_local_tool(
        RecordingStore(), "u1", "memory.history",
        {"key": "city", "limit": 2}, NOW)
    result = env["result"]
    assert env["live"] is False and env["external_action"] is False
    assert result["key"] == "city"
    assert result["total"] == 3 and result["truncated"] is True
    assert result["citation_scope"] == "owner_only"
    assert [i["action"] for i in result["items"]] == [
        "corrected", "corrected"]
    first, second = result["items"]
    assert first["before_value"] == "دمشق"
    assert first["after_value"] == "أمريكا"
    assert first["revision"] == 2
    assert first["review_reason"] == "user correction"
    assert first["values_truncated"] is False
    assert second["undone_at"] == NOW - 50
    assert len(second["after_value"]) == 500
    assert second["values_truncated"] is True
    for item in result["items"]:
        assert "id" not in item and "source_turn" not in item
        assert "before_snapshot" not in item
        assert "after_snapshot" not in item


def test_execute_full_history_not_truncated():
    result = execute_local_tool(
        RecordingStore(), "u1", "memory.history",
        {"key": "city"}, NOW)["result"]
    assert result["total"] == 3 and result["truncated"] is False
    assert result["items"][0]["action"] == "saved"
    assert result["items"][0]["before_value"] is None
    assert result["items"][0]["after_value"] == "دمشق"


def test_execute_fails_closed_for_unknown_key_and_other_user():
    store = RecordingStore()
    with pytest.raises(StoreError):
        execute_local_tool(store, "u1", "memory.history",
                           {"key": "nope"}, NOW)
    with pytest.raises(StoreError):
        execute_local_tool(store, "u2", "memory.history",
                           {"key": "city"}, NOW)


def test_model_brain_allowlist_and_prompt():
    from rex.model_brain import READ_TOOLS, SYRIAN_SYSTEM_PROMPT
    assert "memory.history" in READ_TOOLS
    assert "memory.history" in SYRIAN_SYSTEM_PROMPT
