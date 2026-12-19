"""Synthetic tests for memory.detail + file.detail + notification.detail.

Read-only detail completion beside task/goal/longtask.detail: each
resolves exactly one owned row (exact memory key; file/notification
selector in any status) and projects bounded fields only -- no user
ids, source turns, file content/hashes/overviews, task ids, or
occurrence keys. Missing, foreign, or ambiguous selectors fail
closed; a detail read never mutates.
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
            {"memory_key": "favorite_drink", "value": "شاي " * 600,
             "category": "preference", "person": None,
             "source": "chat", "origin": "user_stated", "revision": 3,
             "consent": True, "confirmed_at": NOW - 500,
             "created_at": NOW - 1000, "updated_at": NOW - 100,
             "user_id": "u1", "source_turn": "turn-9",
             "review_reason": "why", "confidence": 0.9},
            {"memory_key": "favorite_drink_note", "value": "بدون سكر",
             "category": "preference", "person": None,
             "source": "chat", "origin": "user_stated", "revision": 1,
             "consent": True, "confirmed_at": NOW - 400,
             "created_at": NOW - 900, "updated_at": NOW - 90,
             "user_id": "u1", "source_turn": "turn-10"},
        ]
        self.files = [
            {"id": "f1", "user_id": "u1", "name": "تقرير المشروع.pdf",
             "mime": "application/pdf", "format": "pdf",
             "size_bytes": 12345, "created_at": NOW - 2000,
             "safety_status": "safe", "content": "SECRET BODY",
             "sha256": "deadbeef", "overview": {"summary": "x"},
             "content_encoding": "utf8"},
            {"id": "f2", "user_id": "u1", "name": "تقرير المشروع النهائي.pdf",
             "mime": "application/pdf", "format": "pdf",
             "size_bytes": 999, "created_at": NOW - 1000,
             "safety_status": "safe", "content": "OTHER",
             "sha256": "cafe", "overview": {}},
        ]
        self.notifications = [
            {"id": "n1", "user_id": "u1", "task_id": "t1",
             "occurrence_key": "occ-1", "title": "دواء الضغط",
             "status": "read", "due_at": NOW - 3600,
             "original_due_at": NOW - 7200, "created_at": NOW - 7200,
             "read_at": NOW - 3500, "snoozed_until": None,
             "history": [
                 {"action": "snoozed", "original_due_at": NOW - 7200,
                  "due_at": NOW - 3600, "created_at": NOW - 7000},
             ]},
            {"id": "n2", "user_id": "u1", "task_id": "t2",
             "occurrence_key": "occ-2", "title": "دواء الضغط المسائي",
             "status": "unread", "due_at": NOW + 3600,
             "original_due_at": NOW + 3600, "created_at": NOW - 100,
             "read_at": None, "snoozed_until": None, "history": []},
        ]

    def list_memories(self, user_id, query=None):
        if user_id != "u1":
            return []
        if not query:
            return list(self.memories)
        return [r for r in self.memories
                if query in r["memory_key"] or query in r["value"]]

    def get_file(self, user_id, file_id):
        if user_id != "u1":
            return None
        return next((r for r in self.files if r["id"] == file_id), None)

    def list_files(self, user_id):
        return list(self.files) if user_id == "u1" else []

    def get_notification(self, user_id, notification_id):
        if user_id != "u1":
            return None
        return next((r for r in self.notifications
                     if r["id"] == notification_id), None)

    def list_notifications(self, user_id):
        return list(self.notifications) if user_id == "u1" else []


def test_catalog_kind():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    for tool in ("memory.detail", "file.detail", "notification.detail"):
        assert kinds[tool] == "read"
        assert tool in READ_ONLY_TOOLS
        assert tool not in WRITE_TOOLS


def test_memory_detail_exact_key_truncates_and_projects():
    assert normalize_tool_call(
        "memory.detail", {"key": "favorite_drink"}, NOW)[1] == {
        "key": "favorite_drink"}
    result = execute_local_tool(
        RecordingStore(), "u1", "memory.detail",
        {"key": "favorite_drink"}, NOW)["result"]
    assert result["memory_key"] == "favorite_drink"
    assert len(result["value"]) == 2000
    assert result["value_truncated"] is True
    assert result["revision"] == 3
    assert result["consent"] is True
    assert result["citation_scope"] == "owner_only"
    for leaked in ("user_id", "source_turn", "review_reason",
                   "confidence"):
        assert leaked not in result


def test_memory_detail_missing_foreign_fail_closed():
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "memory.detail",
            {"key": "nope"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u2", "memory.detail",
            {"key": "favorite_drink"}, NOW)


def test_memory_detail_rejects_extra_arguments():
    for args in ({}, {"key": "favorite_drink", "limit": 5},
                 {"key": "favorite_drink", "user_id": "u2"},
                 {"query": "شاي"}):
        with pytest.raises(ToolError):
            normalize_tool_call("memory.detail", args, NOW)


def test_file_detail_by_exact_name_metadata_only():
    assert normalize_tool_call(
        "file.detail", {"name": "تقرير المشروع.pdf"}, NOW)[1] == {
        "name": "تقرير المشروع.pdf"}
    result = execute_local_tool(
        RecordingStore(), "u1", "file.detail",
        {"name": "تقرير المشروع.pdf"}, NOW)["result"]
    assert result["id"] == "f1"
    assert result["size_bytes"] == 12345
    assert result["safety_status"] == "safe"
    assert result["citation_scope"] == "owner_only"
    for leaked in ("user_id", "content", "sha256", "overview",
                   "content_encoding"):
        assert leaked not in result


def test_file_detail_by_id_and_ambiguous_missing_foreign():
    result = execute_local_tool(
        RecordingStore(), "u1", "file.detail",
        {"file_id": "f2"}, NOW)["result"]
    assert result["name"].endswith("النهائي.pdf")
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "file.detail",
            {"query": "تقرير"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "file.detail",
            {"name": "غير موجود.pdf"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u2", "file.detail",
            {"file_id": "f1"}, NOW)


def test_file_detail_rejects_extra_arguments():
    for args in ({}, {"file_id": "f1", "name": "x"},
                 {"name": "x", "user_id": "u2"}):
        with pytest.raises(ToolError):
            normalize_tool_call("file.detail", args, NOW)


def test_notification_detail_read_status_by_exact_title():
    assert normalize_tool_call(
        "notification.detail", {"title": "دواء الضغط"}, NOW)[1] == {
        "title": "دواء الضغط"}
    result = execute_local_tool(
        RecordingStore(), "u1", "notification.detail",
        {"title": "دواء الضغط"}, NOW)["result"]
    assert result["id"] == "n1"
    assert result["status"] == "read"
    assert result["history_total"] == 1
    assert result["history"][0]["action"] == "snoozed"
    assert result["citation_scope"] == "owner_only"
    for leaked in ("user_id", "task_id", "occurrence_key"):
        assert leaked not in result


def test_notification_detail_by_id_ambiguous_foreign_missing():
    result = execute_local_tool(
        RecordingStore(), "u1", "notification.detail",
        {"notification_id": "n2"}, NOW)["result"]
    assert result["status"] == "unread"
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "notification.detail",
            {"query": "دواء"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u2", "notification.detail",
            {"notification_id": "n1"}, NOW)
    with pytest.raises(ToolError):
        execute_local_tool(
            RecordingStore(), "u1", "notification.detail",
            {"title": "غير موجود"}, NOW)


def test_notification_detail_rejects_extra_arguments():
    for args in ({}, {"notification_id": "n1", "title": "دواء الضغط"},
                 {"title": "دواء الضغط", "minutes": 15}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.detail", args, NOW)
