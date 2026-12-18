"""Synthetic tests for read-only memory.list / file.list.

No network and no real keys. «شو بتذكر عني» / «شو عندي ملفات» had no
local executor (only targeted memory.search/file.search), so such model
proposals were rejected in local review. Covers fail-closed argument
validation, owner-scoped bounded projections (no provenance metadata,
no file content/sha/overview), query filtering, truncation counts, and
service review accepting them as read_only with no approval card.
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
        self.memories = [
            {"memory_key": "favorite_drink", "value": "شاي",
             "category": "preference", "updated_at": NOW - 10,
             "user_id": "u1", "source": "chat", "consent": True,
             "revision": 3, "origin": "internal"},
            {"memory_key": "city", "value": "دمشق", "category": "fact",
             "updated_at": NOW - 20, "user_id": "u1", "source": "chat",
             "consent": True, "revision": 1, "origin": "internal"},
            {"memory_key": "secret_other", "value": "غيري",
             "category": "fact", "updated_at": NOW, "user_id": "u2",
             "source": "chat", "consent": True, "revision": 1,
             "origin": "internal"},
        ]
        self.files = [
            {"id": "f1", "name": "عقد الإيجار.pdf", "mime": "application/pdf",
             "size_bytes": 1234, "created_at": NOW - 5,
             "safety_status": "clean", "user_id": "u1",
             "sha256": "deadbeef", "overview": {"summary": "داخلي"},
             "content": "نص الملف"},
            {"id": "f2", "name": "صورة.png", "mime": "image/png",
             "size_bytes": 99, "created_at": NOW - 50,
             "safety_status": "clean", "user_id": "u1",
             "sha256": "cafe", "overview": {}, "content": "x"},
            {"id": "f3", "name": "ملف غيري.txt", "mime": "text/plain",
             "size_bytes": 1, "created_at": NOW, "safety_status": "clean",
             "user_id": "u2", "sha256": "beef", "overview": {},
             "content": "y"},
        ]
        self.seen_users = []

    def list_memories(self, user_id, query=None):
        self.seen_users.append(user_id)
        rows = [dict(r) for r in self.memories if r["user_id"] == user_id]
        if query:
            rows = [r for r in rows
                    if query in r["memory_key"] or query in r["value"]]
        return rows

    def list_files(self, user_id):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.files if r["user_id"] == user_id]


def test_list_tools_in_catalog_not_write():
    for tool in ("memory.list", "file.list"):
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS
        entry = {i["id"]: i for i in tool_catalog()}[tool]
        assert entry["kind"] == "read"
        assert entry["live"] is False and entry["external_action"] is False


@pytest.mark.parametrize("tool,arguments,expected", [
    ("memory.list", {}, {"query": None, "limit": 20}),
    ("memory.list", {"query": "شاي", "limit": 5},
     {"query": "شاي", "limit": 5}),
    ("file.list", {}, {"query": None, "limit": 20}),
    ("file.list", {"limit": 1}, {"query": None, "limit": 1}),
])
def test_normalize_defaults(tool, arguments, expected):
    assert normalize_tool_call(tool, arguments, NOW) == (tool, expected)


@pytest.mark.parametrize("tool,arguments", [
    ("memory.list", {"user_id": "u2"}),
    ("memory.list", {"limit": 0}),
    ("memory.list", {"limit": 51}),
    ("memory.list", {"limit": True}),
    ("memory.list", {"query": ""}),
    ("memory.list", {"query": 3}),
    ("memory.list", {"include_superseded": True}),
    ("file.list", {"user_id": "u2"}),
    ("file.list", {"limit": -1}),
    ("file.list", {"content": True}),
    ("file.list", "nope"),
])
def test_normalize_fails_closed(tool, arguments):
    with pytest.raises(ToolError):
        normalize_tool_call(tool, arguments, NOW)


def test_memory_list_owner_scoped_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "memory.list", {}, NOW)
    result = out["result"]
    assert out["live"] is False and out["external_action"] is False
    assert result["total"] == 2 and result["truncated"] is False
    assert [i["memory_key"] for i in result["items"]] == [
        "favorite_drink", "city"]
    for item in result["items"]:
        assert set(item) == {"memory_key", "value", "category",
                             "updated_at"}
    assert store.seen_users == ["u1"]


def test_memory_list_query_and_truncation():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "memory.list", {"limit": 1}, NOW)["result"]
    assert out["total"] == 2 and out["truncated"] is True
    assert len(out["items"]) == 1
    out = execute_local_tool(
        store, "u1", "memory.list", {"query": "دمشق"}, NOW)["result"]
    assert [i["memory_key"] for i in out["items"]] == ["city"]


def test_file_list_owner_scoped_projection_no_content():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "file.list", {}, NOW)
    result = out["result"]
    assert result["total"] == 2 and result["truncated"] is False
    assert [i["id"] for i in result["items"]] == ["f1", "f2"]
    for item in result["items"]:
        assert set(item) == {"id", "name", "mime", "size_bytes",
                             "created_at", "safety_status"}
    assert store.seen_users == ["u1"]


def test_file_list_query_and_truncation():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "file.list", {"query": "عقد"}, NOW)["result"]
    assert [i["id"] for i in out["items"]] == ["f1"]
    out = execute_local_tool(
        store, "u1", "file.list", {"limit": 1}, NOW)["result"]
    assert out["total"] == 2 and out["truncated"] is True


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
    for tool in ("memory.list", "file.list"):
        item, card = service._review_model_proposal(
            "u1", Proposal(tool, {}), NOW)
        assert item["status"] == "read_only"
        assert item["requires_approval"] is False
        assert card is None
