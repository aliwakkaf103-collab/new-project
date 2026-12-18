"""Synthetic tests for upcoming.local (forward local window, read-only)."""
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

    def upcoming(self, user_id, days=7, now=None):
        self.calls.append((user_id, days, now))
        if user_id != "u1":
            tasks, reminders, goals = [], [], []
        else:
            tasks = [{"id": "t1", "user_id": "u1", "title": "مهمة قادمة",
                      "status": "pending", "due_at": NOW + 3600,
                      "idempotency_key": "secret-key"}]
            reminders = [{"id": "n1", "user_id": "u1",
                          "title": "تذكير قادم", "status": "snoozed",
                          "due_at": NOW + 1800, "task_id": "t1",
                          "occurrence_key": "occ1"}]
            goals = [{"id": "g1", "user_id": "u1", "title": "هدف قريب",
                      "description": "وصف خاص", "status": "active",
                      "progress": 40, "target_at": NOW + 86400}]
        return {"window": {"start": now, "end": now + days * 86400,
                           "days": days},
                "tasks": tasks, "reminders": reminders, "goals": goals,
                "counts": {"tasks": len(tasks),
                           "reminders": len(reminders),
                           "goals": len(goals)},
                "live": False}

    def create_approval(self, user_id, action, payload, now=None):
        self.approvals.append((user_id, action, payload))
        return {"id": "ap1", "action": action, "status": "pending"}


def run(store, args, user="u1"):
    return execute_local_tool(store, user, "upcoming.local", args, NOW)


def test_catalogued_read_only_everywhere():
    assert "upcoming.local" in READ_ONLY_TOOLS
    assert "upcoming.local" not in WRITE_TOOLS
    assert "upcoming.local" in BRAIN_READ_TOOLS
    assert "upcoming.local" in SYRIAN_SYSTEM_PROMPT
    entry = [t for t in tool_catalog() if t["id"] == "upcoming.local"]
    assert entry and entry[0]["kind"] == "read"
    assert entry[0]["live"] is False


def test_defaults_and_projection_no_ids():
    store = RecordingStore()
    res = run(store, {})["result"]
    assert store.calls == [("u1", 7, NOW)]
    assert res["counts"] == {"tasks": 1, "reminders": 1, "goals": 1}
    assert res["goals"][0]["progress"] == 40
    assert res["goals"][0]["target_at"] == NOW + 86400
    assert res["live"] is False and res["external_delivery"] is False
    blob = repr(res)
    for leak in ("t1", "n1", "g1", "u1", "secret-key", "occ1", "وصف خاص"):
        assert leak not in blob
    assert store.approvals == []


def test_bounds_and_strict_arguments():
    assert normalize_tool_call("upcoming.local", {"days": 90, "limit": 50}, NOW)
    for bad in ({"days": 0}, {"days": 91}, {"days": True},
                {"limit": 0}, {"limit": 51}, {"user_id": "u2"},
                {"days": "7"}):
        with pytest.raises(ToolError):
            normalize_tool_call("upcoming.local", bad, NOW)


def test_foreign_user_empty():
    store = RecordingStore()
    res = run(store, {"days": 30}, user="u2")["result"]
    assert res["counts"] == {"tasks": 0, "reminders": 0, "goals": 0}
    assert res["tasks"] == [] and res["goals"] == []
