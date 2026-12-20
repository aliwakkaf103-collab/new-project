"""Synthetic tests for the approval-gated memory.correct local tool.

No network and no real keys. The store is a recording fake with the
Store.patch_memory shape; execution here stands for the post-approval
tool endpoint path, never direct model execution. A correction must
only ever change an existing owned memory (patch_memory fails closed
on a missing key), never silently create one, and the model must not
be able to set provenance/consent/confidence metadata.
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

    def patch_memory(self, user_id, key, changes, now=None,
                     _manage_transaction=True, _expected_version=None):
        self.calls.append({
            "user_id": user_id, "key": key, "changes": changes,
            "now": now, "_manage_transaction": _manage_transaction,
            "_expected_version": _expected_version,
        })
        return {"memory_key": key, "value": changes["value"],
                "revision": 2, "history_id": 7}


def test_memory_correct_is_a_write_tool_in_catalog():
    assert "memory.correct" in WRITE_TOOLS
    entry = {item["id"]: item for item in tool_catalog()}["memory.correct"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_normalize_key_and_value_trimmed():
    tool, args = normalize_tool_call(
        "memory.correct", {"key": "  الاسم  ", "value": "  علي  "}, NOW)
    assert tool == "memory.correct"
    assert args == {"key": "الاسم", "value": "علي"}


@pytest.mark.parametrize("arguments", [
    {},
    {"value": "علي"},
    {"key": "الاسم"},
    {"key": "", "value": "علي"},
    {"key": "الاسم", "value": "  "},
    {"key": "الاسم", "value": "علي", "source": "user"},
    {"key": "الاسم", "value": "علي", "consent": True},
    {"key": "الاسم", "value": "علي", "confidence": 1.0},
    {"key": "x" * 121, "value": "علي"},
    {"key": "الاسم", "value": "x" * 5001},
    {"key": 5, "value": "علي"},
])
def test_normalize_rejects_invalid_arguments(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("memory.correct", arguments, NOW)


def test_execute_corrects_through_patch_memory_only_value():
    store = RecordingStore()
    envelope = execute_local_tool(
        store, "u1", "memory.correct",
        {"key": "الاسم", "value": "علي",
         "expected_version": "mfv1:fictional"}, NOW,
        manage_transaction=False)
    assert envelope["tool"] == "memory.correct"
    assert envelope["live"] is False
    assert envelope["external_action"] is False
    assert envelope["result"]["value"] == "علي"
    assert store.calls == [{
        "user_id": "u1", "key": "الاسم", "changes": {"value": "علي"},
        "now": NOW, "_manage_transaction": False,
        "_expected_version": "mfv1:fictional",
    }]
