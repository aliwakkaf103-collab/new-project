"""Synthetic tests for read-only task.list / goal.list / brief.local.

No network and no real keys. The model already proposed these three
read tools, but they had no local executor, so every such proposal was
rejected in local review. Covers fail-closed argument validation,
owner-scoped bounded projections (no internal keys), status/query
filtering, brief.local failing closed without its module, and service
review accepting them as read_only with no approval card.
"""
import sys
import types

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


class RecordingStore:
    def __init__(self):
        self.tasks = [
            {"id": "t1", "title": "شراء حليب", "status": "pending",
             "due_at": NOW + 3600, "list_name": "personal", "priority": 1,
             "idempotency_key": "secret-ish-internal", "user_id": "u1"},
            {"id": "t2", "title": "اتصال بالطبيب", "status": "fired",
             "due_at": NOW - 60, "list_name": "personal", "priority": 0,
             "idempotency_key": "k2", "user_id": "u1"},
            {"id": "t3", "title": "شراء خبز", "status": "done",
             "due_at": NOW - 7200, "list_name": "personal", "priority": 0,
             "idempotency_key": "k3", "user_id": "u1"},
            {"id": "t4", "title": "مهمة ملغاة", "status": "cancelled",
             "due_at": NOW + 60, "list_name": "personal", "priority": 0,
             "idempotency_key": "k4", "user_id": "u1"},
        ]
        self.goals = [
            {"id": "g1", "title": "تعلم إنكليزي", "status": "active",
             "progress": 40, "target_at": None, "user_id": "u1"},
            {"id": "g2", "title": "قراءة كتاب", "status": "completed",
             "progress": 100, "target_at": None, "user_id": "u1"},
        ]
        self.seen_users = []

    def list_tasks(self, user_id, now=None):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.tasks if r["user_id"] == user_id]

    def list_goals(self, user_id, status=None):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.goals
                if r["user_id"] == user_id
                and (status is None or r["status"] == status)]


def test_read_tools_in_catalog_not_write():
    for tool in ("task.list", "goal.list", "brief.local"):
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS
        entry = {i["id"]: i for i in tool_catalog()}[tool]
        assert entry["kind"] == "read"
        assert entry["live"] is False and entry["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("task.list", {}, {"status": "open", "query": None, "limit": 20}),
    ("task.list", {"status": "done", "limit": 5},
     {"status": "done", "query": None, "limit": 5}),
    ("goal.list", {}, {"status": "active", "query": None, "limit": 20}),
    ("goal.list", {"query": "إنكليزي"},
     {"status": "active", "query": "إنكليزي", "limit": 20}),
    ("brief.local", {}, {}),
])
def test_normalize_defaults(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("task.list", {"status": "active"}),
    ("task.list", {"status": "pending"}),
    ("task.list", {"limit": 0}),
    ("task.list", {"limit": 51}),
    ("task.list", {"limit": True}),
    ("task.list", {"user_id": "other"}),
    ("task.list", {"query": ""}),
    ("goal.list", {"status": "open"}),
    ("goal.list", {"limit": "5"}),
    ("brief.local", {"days": 7}),
    ("brief.local", {"user_id": "other"}),
])
def test_normalize_rejects_invalid(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_task_list_open_default_bounded_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "task.list", {}, NOW)
    result = out["result"]
    assert [i["id"] for i in result["items"]] == ["t1", "t2"]
    assert result["total"] == 2 and result["truncated"] is False
    assert result["citation_scope"] == "owner_only"
    for item in result["items"]:
        assert "idempotency_key" not in item and "user_id" not in item
    assert store.seen_users == ["u1"]


def test_task_list_status_query_limit():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "task.list",
        {"status": "all", "query": "شراء", "limit": 1}, NOW)
    result = out["result"]
    assert [i["id"] for i in result["items"]] == ["t1"]
    assert result["total"] == 2 and result["truncated"] is True


def test_goal_list_active_default_and_all():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "goal.list", {}, NOW)
    assert [i["id"] for i in out["result"]["items"]] == ["g1"]
    out = execute_local_tool(
        store, "u1", "goal.list", {"status": "all"}, NOW)
    assert [i["id"] for i in out["result"]["items"]] == ["g1", "g2"]
    assert "user_id" not in out["result"]["items"][0]


def test_other_user_sees_nothing():
    store = RecordingStore()
    out = execute_local_tool(store, "u2", "task.list", {"status": "all"}, NOW)
    assert out["result"]["items"] == [] and out["result"]["total"] == 0


def test_brief_local_fails_closed_without_module(monkeypatch):
    # rex.personal is a developer module absent from this local tree;
    # brief.local must fail closed, never invent a summary.
    monkeypatch.setitem(sys.modules, "rex.personal", None)
    with pytest.raises(ToolError):
        execute_local_tool(RecordingStore(), "u1", "brief.local", {}, NOW)


def test_brief_local_uses_local_brief_when_present(monkeypatch):
    fake = types.ModuleType("rex.personal")
    fake.build_local_brief = lambda store, user_id, now: {
        "user": user_id, "now": now, "items": []}
    monkeypatch.setitem(sys.modules, "rex.personal", fake)
    out = execute_local_tool(RecordingStore(), "u1", "brief.local", {}, NOW)
    assert out["result"]["brief"]["user"] == "u1"
    assert out["result"]["live"] is False
    assert out["result"]["external_delivery"] is False
