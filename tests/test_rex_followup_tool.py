"""Synthetic tests for followup.local (missed local window, read-only)."""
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


class RecordingStore:
    def __init__(self):
        self.calls = []
        self.approvals = []

    def follow_up(self, user_id, days=7, now=None):
        self.calls.append((user_id, days, now))
        if user_id != "u1":
            tasks, reminders = [], []
        else:
            tasks = [{"id": "t1", "user_id": "u1", "title": "مهمة فائتة",
                      "status": "pending", "due_at": NOW - 3600,
                      "idempotency_key": "secret-key"}]
            reminders = [{"id": "n1", "user_id": "u1",
                          "title": "تذكير فائت", "status": "unread",
                          "due_at": NOW - 1800, "task_id": "t1",
                          "occurrence_key": "occ1"}]
        return {"window": {"start": now - days * 86400, "end": now,
                           "days": days},
                "tasks": tasks, "reminders": reminders, "promises": [],
                "counts": {"tasks": len(tasks),
                           "reminders": len(reminders), "promises": 0},
                "live": False}

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def run(store, args, user="u1"):
    return execute_local_tool(store, user, "followup.local", args, NOW)


def test_catalogued_read_only_everywhere():
    assert "followup.local" in READ_ONLY_TOOLS
    assert "followup.local" not in WRITE_TOOLS
    assert "followup.local" in BRAIN_READ_TOOLS
    assert "followup.local" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "followup.local"]
    assert entry and entry[0]["kind"] == "read"
    assert entry[0]["live"] is False


def test_defaults_and_projection_no_ids():
    store = RecordingStore()
    out = run(store, {})
    res = out["result"]
    assert store.calls == [("u1", 7, NOW)]
    assert res["counts"] == {"tasks": 1, "reminders": 1, "promises": 0}
    assert res["promises"] == [] and res["promises_tracked"] is False
    assert res["live"] is False and res["external_delivery"] is False
    blob = repr(res)
    for leak in ("t1", "n1", "u1", "secret-key", "occ1"):
        assert leak not in blob
    assert store.approvals == []


def test_bounds_and_strict_arguments():
    assert normalize_tool_call("followup.local", {"days": 90, "limit": 50}, NOW)
    for bad in ({"days": 0}, {"days": 91}, {"days": True},
                {"limit": 0}, {"limit": 51}, {"user_id": "u2"},
                {"days": "7"}):
        with pytest.raises(ToolError):
            normalize_tool_call("followup.local", bad, NOW)


def test_foreign_user_empty_and_limit_truncation():
    store = RecordingStore()
    res = run(store, {"days": 30}, user="u2")["result"]
    assert res["counts"]["tasks"] == 0 and res["tasks"] == []
    res = run(store, {"limit": 1})["result"]
    assert res["truncated"] is False  # one each, limit 1 fits
