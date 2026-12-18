"""Synthetic tests for the approval-gated goal.create local tool.

No network and no real keys. The store is a recording fake with the
Store.create_goal shape; execution here stands for the post-approval
tool endpoint path, never direct model execution.
"""
import pytest

from rex.tools import (
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0


class RecordingStore:
    def __init__(self):
        self.calls = []

    def create_goal(self, user_id, title, description="", target_at=None,
                    now=None, _manage_transaction=True):
        self.calls.append({
            "user_id": user_id, "title": title,
            "description": description, "target_at": target_at,
            "now": now, "_manage_transaction": _manage_transaction,
        })
        return {"id": "g1", "title": title, "status": "active",
                "progress": 0, "target_at": target_at}


def test_goal_create_is_a_write_tool_in_catalog():
    assert "goal.create" in WRITE_TOOLS
    entry = {item["id"]: item for item in tool_catalog()}["goal.create"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_normalize_title_only_defaults():
    tool, args = normalize_tool_call(
        "goal.create", {"title": "  تعلم إنكليزي  "}, NOW)
    assert tool == "goal.create"
    assert args == {"title": "تعلم إنكليزي", "description": "",
                    "target_at": None}


def test_normalize_iso_target_at_becomes_epoch():
    _tool, args = normalize_tool_call(
        "goal.create",
        {"title": "هدف", "description": "وصف",
         "target_at": "2027-01-01T09:00:00+00:00"}, NOW)
    assert isinstance(args["target_at"], float)
    assert args["description"] == "وصف"


@pytest.mark.parametrize("arguments", [
    {},
    {"title": ""},
    {"title": "هدف", "status": "completed"},
    {"title": "هدف", "progress": 50},
    {"title": "هدف", "description": 5},
    {"title": "هدف", "target_at": True},
    {"title": "x" * 501},
])
def test_normalize_rejects_invalid_arguments(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("goal.create", arguments, NOW)


def test_execute_creates_goal_through_store():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "goal.create", {"title": "تعلم إنكليزي"}, NOW,
        manage_transaction=False)
    assert envelope["tool"] == "goal.create"
    assert envelope["live"] is False
    assert envelope["external_action"] is False
    assert envelope["result"]["status"] == "active"
    assert store.calls == [{
        "user_id": "u1", "title": "تعلم إنكليزي", "description": "",
        "target_at": None, "now": NOW, "_manage_transaction": False,
    }]
