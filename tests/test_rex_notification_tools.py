"""Synthetic tests for notification.list/snooze/read tools.

No network and no real keys. Covers bounded snooze options, exactly-one
selectors, status-gated resolution (snooze: unread/snoozed; read:
unread), ambiguous/missing/foreign rejection, owner-scoped bounded
listing without internal keys, and service review resolving titles to
exact notification_ids before any approval card.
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
        self.notifications = [
            {"id": "n1", "user_id": "u1", "task_id": "t1",
             "occurrence_key": "k1", "title": "شراء حليب",
             "status": "unread", "due_at": NOW - 60,
             "snoozed_until": None},
            {"id": "n2", "user_id": "u1", "task_id": "t2",
             "occurrence_key": "k2", "title": "اتصال بالطبيب",
             "status": "snoozed", "due_at": NOW + 900,
             "snoozed_until": NOW + 900},
            {"id": "n3", "user_id": "u1", "task_id": "t3",
             "occurrence_key": "k3", "title": "حجز تذكرة",
             "status": "read", "due_at": NOW - 3600,
             "snoozed_until": None},
            {"id": "n4", "user_id": "u1", "task_id": "t4",
             "occurrence_key": "k4", "title": "شراء خبز",
             "status": "unread", "due_at": NOW - 30,
             "snoozed_until": None},
            {"id": "n9", "user_id": "u2", "task_id": "t9",
             "occurrence_key": "k9", "title": "شراء حليب",
             "status": "unread", "due_at": NOW - 60,
             "snoozed_until": None},
        ]
        self.calls = []

    def list_notifications(self, user_id):
        return [dict(r) for r in self.notifications
                if r["user_id"] == user_id]

    def get_notification(self, user_id, notification_id):
        return next((dict(r) for r in self.notifications
                     if r["id"] == notification_id
                     and r["user_id"] == user_id), None)

    def snooze_notification(self, user_id, notification_id, minutes,
                            now=None, _manage_transaction=True):
        self.calls.append(("snooze", notification_id, minutes))
        row = next(r for r in self.notifications
                   if r["id"] == notification_id)
        row["status"] = "snoozed"
        row["due_at"] = row["snoozed_until"] = now + minutes * 60
        return dict(row)

    def mark_notification_read(self, user_id, notification_id, now=None,
                               _manage_transaction=True):
        self.calls.append(("read", notification_id))
        row = next(r for r in self.notifications
                   if r["id"] == notification_id)
        row["status"] = "read"
        return dict(row)


def test_catalog_kinds():
    kinds = {t["id"]: t["kind"] for t in tool_catalog()}
    assert kinds["notification.list"] == "read"
    assert kinds["notification.snooze"] == "write"
    assert kinds["notification.read"] == "write"
    assert "notification.list" in READ_ONLY_TOOLS
    assert {"notification.snooze", "notification.read"} <= WRITE_TOOLS


@pytest.mark.parametrize("minutes", [5, 15, 30, 60])
def test_snooze_bounded_options(minutes):
    _tool, args = normalize_tool_call(
        "notification.snooze", {"title": "شراء حليب", "minutes": minutes}, NOW)
    assert args == {"title": "شراء حليب", "minutes": minutes}


@pytest.mark.parametrize("bad", [0, 1, 10, 45, 120, -15, True, "15", 15.0])
def test_snooze_rejects_unbounded_minutes(bad):
    with pytest.raises(ToolError):
        normalize_tool_call(
            "notification.snooze", {"title": "x", "minutes": bad}, NOW)


def test_snooze_needs_minutes_and_one_selector():
    for bad in ({"title": "x"},
                {"minutes": 15},
                {"title": "x", "query": "y", "minutes": 15},
                {"notification_id": "n1", "title": "x", "minutes": 15},
                {"title": "x", "minutes": 15, "user_id": "u2"}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.snooze", bad, NOW)


def test_read_selector_only():
    _tool, args = normalize_tool_call(
        "notification.read", {"query": "حليب"}, NOW)
    assert args == {"query": "حليب"}
    for bad in ({}, {"title": "x", "minutes": 5},
                {"notification_id": "n1", "confirm": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.read", bad, NOW)


def test_list_normalize_defaults_and_bounds():
    _tool, args = normalize_tool_call("notification.list", {}, NOW)
    assert args == {"status": "unread", "query": None, "limit": 20}
    for bad in ({"status": "pending"}, {"limit": 0}, {"limit": 51},
                {"limit": True}, {"user_id": "u2"}):
        with pytest.raises(ToolError):
            normalize_tool_call("notification.list", bad, NOW)


def test_list_owner_scoped_bounded_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "notification.list",
                             {"status": "all", "limit": 2}, NOW)
    result = out["result"]
    assert result["total"] == 4 and result["truncated"] is True
    assert len(result["items"]) == 2
    for item in result["items"]:
        assert set(item) == {"id", "title", "status", "due_at",
                             "snoozed_until"}
    assert all(i["id"] != "n9" for i in result["items"])


def test_list_status_and_query_filter():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "notification.list",
                             {"query": "شراء"}, NOW)
    assert [i["id"] for i in out["result"]["items"]] == ["n1", "n4"]


def test_snooze_by_title_executes_exact():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "notification.snooze",
                             {"title": "شراء حليب", "minutes": 15}, NOW)
    assert store.calls == [("snooze", "n1", 15)]
    assert out["result"]["status"] == "snoozed"
    assert out["result"]["snoozed_until"] == NOW + 900
    assert "occurrence_key" not in out["result"]


def test_snooze_resnoozes_snoozed():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "notification.snooze",
                             {"notification_id": "n2", "minutes": 60}, NOW)
    assert out["result"]["snoozed_until"] == NOW + 3600


def test_snooze_read_notification_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "notification.snooze",
                           {"notification_id": "n3", "minutes": 5}, NOW)
    assert store.calls == []


def test_read_unread_only():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "notification.read",
                             {"title": "شراء خبز"}, NOW)
    assert out["result"]["status"] == "read"
    for selector in ({"notification_id": "n2"},   # snoozed, not unread
                     {"notification_id": "n3"},   # already read
                     {"notification_id": "n9"},   # foreign
                     {"notification_id": "nope"},
                     {"title": "غير موجود"}):
        with pytest.raises(ToolError):
            execute_local_tool(store, "u1", "notification.read",
                               selector, NOW)


def test_ambiguous_title_fails_closed():
    store = RecordingStore()
    with pytest.raises(ToolError):
        execute_local_tool(store, "u1", "notification.snooze",
                           {"query": "شراء", "minutes": 5}, NOW)
    assert store.calls == []


def test_service_review_resolves_and_rejects():
    from types import SimpleNamespace

    from rex.service import RexService

    store = RecordingStore()
    store.create_approval = lambda *a, **k: {"id": "ap1"}
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(
        tool="notification.snooze",
        arguments={"title": "شراء حليب", "minutes": 30},
        reason_ar="تأجيل")
    item, card = service._review_model_proposal("u1", proposal, NOW)
    assert item["status"] == "pending_approval"
    assert item["arguments"] == {"notification_id": "n1", "minutes": 30}
    assert card["arguments"] == {"notification_id": "n1", "minutes": 30}
    bad = SimpleNamespace(
        tool="notification.read", arguments={"title": "حجز تذكرة"},
        reason_ar="قراءة")
    item, card = service._review_model_proposal("u1", bad, NOW)
    assert item["status"] == "rejected_local_review" and card is None
