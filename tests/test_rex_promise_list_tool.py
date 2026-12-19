"""Synthetic tests for read-only promise.list.

Consent-gated personal promises existed in the store/API with no chat
executor, so «شو وعودي عندك» proposals were rejected in local review.
Covers catalog/prompt wiring, fail-closed argument validation,
owner-scoped bounded projection (no user_id), status filter,
category/title query filtering, truncation counts, a real SQLite
round-trip with foreign-user isolation, and service review accepting
it as read_only with no approval card. No network, no real keys,
nothing is created, completed, or cancelled.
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


class RecordingStore:
    def __init__(self):
        self.promises = [
            {"id": "p1", "user_id": "u1", "category": "عيلة",
             "title": "أتصل بأمي", "status": "pending", "consent": True,
             "confirmed_at": NOW - 100, "created_at": NOW - 100,
             "updated_at": NOW - 50, "completed_at": None},
            {"id": "p2", "user_id": "u1", "category": "شغل",
             "title": "أبعت التقرير", "status": "completed",
             "consent": True, "confirmed_at": NOW - 90,
             "created_at": NOW - 90, "updated_at": NOW - 10,
             "completed_at": NOW - 10},
            {"id": "p3", "user_id": "u2", "category": "عيلة",
             "title": "وعد غيري", "status": "pending", "consent": True,
             "confirmed_at": NOW, "created_at": NOW,
             "updated_at": NOW, "completed_at": None},
        ]
        self.seen = []

    def list_promises(self, user_id, category=None, status=None):
        self.seen.append((user_id, status))
        return [dict(r) for r in self.promises
                if r["user_id"] == user_id
                and (status is None or r["status"] == status)]


def test_promise_list_in_catalog_not_write():
    assert "promise.list" in READ_ONLY_TOOLS
    assert "promise.list" not in WRITE_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["promise.list"]
    assert entry["kind"] == "read"
    assert entry["live"] is False and entry["external_action"] is False


def test_promise_list_brain_and_prompt_wiring():
    from rex import model_brain

    assert "promise.list" in model_brain.READ_TOOLS
    assert "promise.list" not in model_brain.WRITE_TOOLS
    assert "promise.list" in model_brain.SYRIAN_SYSTEM_PROMPT


@pytest.mark.parametrize("arguments,expected", [
    ({}, {"status": "all", "query": None, "limit": 20}),
    ({"status": "pending", "limit": 5},
     {"status": "pending", "query": None, "limit": 5}),
    ({"query": "أمي"}, {"status": "all", "query": "أمي", "limit": 20}),
])
def test_normalize_defaults(arguments, expected):
    assert normalize_tool_call("promise.list", arguments, NOW) == (
        "promise.list", expected)


@pytest.mark.parametrize("arguments", [
    {"user_id": "u2"},
    {"status": "done"},
    {"status": 3},
    {"limit": 0},
    {"limit": 51},
    {"limit": True},
    {"query": ""},
    {"query": 3},
    {"category": "عيلة"},
    {"confirm": True},
    "nope",
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("promise.list", arguments, NOW)


def test_promise_list_owner_scoped_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "promise.list", {}, NOW)
    result = out["result"]
    assert out["live"] is False and out["external_action"] is False
    assert result["total"] == 2 and result["truncated"] is False
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert [i["id"] for i in result["items"]] == ["p1", "p2"]
    for item in result["items"]:
        assert set(item) == {"id", "category", "title", "status",
                             "consent", "confirmed_at", "created_at",
                             "updated_at", "completed_at"}
    assert store.seen == [("u1", None)]


def test_promise_list_status_filter_and_query():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "promise.list", {"status": "pending"},
        NOW)["result"]
    assert [i["id"] for i in out["items"]] == ["p1"]
    assert store.seen[-1] == ("u1", "pending")
    for query, pid in (("شغل", "p2"), ("أتصل", "p1")):
        out = execute_local_tool(
            store, "u1", "promise.list", {"query": query},
            NOW)["result"]
        assert [i["id"] for i in out["items"]] == [pid]
    # A foreign promise never leaks into the owner's list.
    out = execute_local_tool(
        store, "u1", "promise.list", {"query": "غيري"}, NOW)["result"]
    assert out["total"] == 0 and out["items"] == []


def test_promise_list_truncation():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "promise.list", {"limit": 1}, NOW)["result"]
    assert out["total"] == 2 and out["truncated"] is True
    assert len(out["items"]) == 1


def test_promise_list_real_sqlite_isolation():
    from rex.store import Store

    store = Store(":memory:")
    owner = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    store.create_promise(
        owner["id"], "عيلة", "أتصل بأمي",
        consent=True, confirmed_at=NOW + 1, now=NOW + 1)
    store.create_promise(
        other["id"], "عيلة", "وعد غيري",
        consent=True, confirmed_at=NOW + 2, now=NOW + 2)
    out = execute_local_tool(
        store, owner["id"], "promise.list", {}, NOW + 3)["result"]
    assert out["total"] == 1
    assert out["items"][0]["title"] == "أتصل بأمي"
    assert out["items"][0]["status"] == "pending"
    assert out["items"][0]["consent"] is True
    assert "user_id" not in out["items"][0]
    # Reading changed nothing.
    assert store.list_promises(owner["id"])[0]["status"] == "pending"


def test_service_review_read_only_no_approval():
    from rex.service import RexService

    class Proposal:
        def __init__(self, tool, arguments):
            self.tool = tool
            self.arguments = arguments
            self.reason_ar = "عرض"
            self.requires_approval = True  # model flag must be ignored

    class Store(RecordingStore):
        def create_approval(self, *a, **k):
            raise AssertionError("read tool must not create approval")

    service = RexService.__new__(RexService)
    service.store = Store()
    item, card = service._review_model_proposal(
        "u1", Proposal("promise.list", {}), NOW)
    assert item["status"] == "read_only"
    assert item["requires_approval"] is False
    assert card is None
