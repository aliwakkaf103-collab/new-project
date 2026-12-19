"""Synthetic tests for read-only preference.list.

Consent-gated personal preferences existed in the store/API with no
chat executor, so «شو تفضيلاتي عندك» proposals were rejected in local
review. Covers catalog/prompt wiring, fail-closed argument
validation, owner-scoped bounded projection (no user_id, value
preview truncated), category/key/value query filtering, truncation
counts, a real SQLite round-trip with foreign-user isolation, and
service review accepting it as read_only with no approval card. No
network, no real keys, nothing is saved, changed, or deleted.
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
        self.preferences = [
            {"user_id": "u1", "category": "food", "key": "breakfast",
             "value": "مناقيش زعتر", "consent": True,
             "confirmed_at": NOW - 100, "created_at": NOW - 100,
             "updated_at": NOW - 50},
            {"user_id": "u1", "category": "music", "key": "genre",
             "value": "طرب " * 200, "consent": True,
             "confirmed_at": NOW - 90, "created_at": NOW - 90,
             "updated_at": NOW - 90},
            {"user_id": "u2", "category": "food", "key": "breakfast",
             "value": "تفضيل غيري", "consent": True,
             "confirmed_at": NOW, "created_at": NOW,
             "updated_at": NOW},
        ]
        self.seen_users = []

    def list_personal_preferences(self, user_id, category=None):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.preferences
                if r["user_id"] == user_id]


def test_preference_list_in_catalog_not_write():
    assert "preference.list" in READ_ONLY_TOOLS
    assert "preference.list" not in WRITE_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["preference.list"]
    assert entry["kind"] == "read"
    assert entry["live"] is False and entry["external_action"] is False


def test_preference_list_brain_and_prompt_wiring():
    from rex import model_brain

    assert "preference.list" in model_brain.READ_TOOLS
    assert "preference.list" not in model_brain.WRITE_TOOLS
    assert "preference.list" in model_brain.SYRIAN_SYSTEM_PROMPT


@pytest.mark.parametrize("arguments,expected", [
    ({}, {"query": None, "limit": 20}),
    ({"query": "food", "limit": 5}, {"query": "food", "limit": 5}),
    ({"limit": 1}, {"query": None, "limit": 1}),
])
def test_normalize_defaults(arguments, expected):
    assert normalize_tool_call("preference.list", arguments, NOW) == (
        "preference.list", expected)


@pytest.mark.parametrize("arguments", [
    {"user_id": "u2"},
    {"limit": 0},
    {"limit": 51},
    {"limit": True},
    {"query": ""},
    {"query": 3},
    {"category": "food"},
    {"include_values": True},
    "nope",
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("preference.list", arguments, NOW)


def test_preference_list_owner_scoped_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "preference.list", {}, NOW)
    result = out["result"]
    assert out["live"] is False and out["external_action"] is False
    assert result["total"] == 2 and result["truncated"] is False
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert [i["key"] for i in result["items"]] == ["breakfast", "genre"]
    for item in result["items"]:
        assert set(item) == {"category", "key", "value",
                             "value_truncated", "consent",
                             "confirmed_at", "updated_at"}
    assert result["items"][0]["value"] == "مناقيش زعتر"
    assert result["items"][0]["value_truncated"] is False
    assert len(result["items"][1]["value"]) == 500
    assert result["items"][1]["value_truncated"] is True
    assert store.seen_users == ["u1"]


def test_preference_list_query_matches_category_key_value():
    store = RecordingStore()
    for query, key in (("food", "breakfast"), ("genre", "genre"),
                       ("مناقيش", "breakfast")):
        out = execute_local_tool(
            store, "u1", "preference.list", {"query": query},
            NOW)["result"]
        assert [i["key"] for i in out["items"]] == [key]
    # A foreign preference never leaks into the owner's list.
    out = execute_local_tool(
        store, "u1", "preference.list", {"query": "غيري"}, NOW)["result"]
    assert out["total"] == 0 and out["items"] == []


def test_preference_list_truncation():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "preference.list", {"limit": 1}, NOW)["result"]
    assert out["total"] == 2 and out["truncated"] is True
    assert len(out["items"]) == 1


def test_preference_list_real_sqlite_isolation():
    from rex.store import Store

    store = Store(":memory:")
    owner = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    store.set_personal_preference(
        owner["id"], "food", "breakfast", "مناقيش زعتر",
        consent=True, confirmed_at=NOW + 1, now=NOW + 1)
    store.set_personal_preference(
        other["id"], "food", "breakfast", "تفضيل غيري",
        consent=True, confirmed_at=NOW + 2, now=NOW + 2)
    out = execute_local_tool(
        store, owner["id"], "preference.list", {}, NOW + 3)["result"]
    assert out["total"] == 1
    assert out["items"][0]["value"] == "مناقيش زعتر"
    assert out["items"][0]["consent"] is True
    assert "user_id" not in out["items"][0]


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
        "u1", Proposal("preference.list", {}), NOW)
    assert item["status"] == "read_only"
    assert item["requires_approval"] is False
    assert card is None
