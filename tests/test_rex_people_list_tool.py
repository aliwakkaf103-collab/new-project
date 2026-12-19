"""Synthetic tests for read-only people.list.

The local people registry (name + aliases) existed in the store/API
with no chat executor, so «مين مسجل عندك» proposals were rejected in
local review. Covers catalog/prompt wiring, fail-closed argument
validation, owner-scoped bounded projection (no user_id, no contact
details), name/alias query filtering, truncation counts, a real
SQLite round-trip with foreign-user isolation, and service review
accepting it as read_only with no approval card. No network, no real
keys, nobody is added, merged, or contacted.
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
        self.people = [
            {"id": "p1", "user_id": "u1", "name": "أبو سامر",
             "aliases": ["سامر الكبير", "العم سامر"],
             "created_at": NOW - 100, "updated_at": NOW - 50},
            {"id": "p2", "user_id": "u1", "name": "ليلى",
             "aliases": [], "created_at": NOW - 90,
             "updated_at": NOW - 90},
            {"id": "p3", "user_id": "u2", "name": "شخص غيري",
             "aliases": ["سامر"], "created_at": NOW,
             "updated_at": NOW},
        ]
        self.seen_users = []

    def list_people(self, user_id, query=None):
        self.seen_users.append(user_id)
        return [dict(r) for r in self.people if r["user_id"] == user_id]


def test_people_list_in_catalog_not_write():
    assert "people.list" in READ_ONLY_TOOLS
    assert "people.list" not in WRITE_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["people.list"]
    assert entry["kind"] == "read"
    assert entry["live"] is False and entry["external_action"] is False


def test_people_list_brain_and_prompt_wiring():
    from rex import model_brain

    assert "people.list" in model_brain.READ_TOOLS
    assert "people.list" not in model_brain.WRITE_TOOLS
    assert "people.list" in model_brain.SYRIAN_SYSTEM_PROMPT


@pytest.mark.parametrize("arguments,expected", [
    ({}, {"query": None, "limit": 20}),
    ({"query": "سامر", "limit": 5}, {"query": "سامر", "limit": 5}),
    ({"limit": 1}, {"query": None, "limit": 1}),
])
def test_normalize_defaults(arguments, expected):
    assert normalize_tool_call("people.list", arguments, NOW) == (
        "people.list", expected)


@pytest.mark.parametrize("arguments", [
    {"user_id": "u2"},
    {"limit": 0},
    {"limit": 51},
    {"limit": True},
    {"query": ""},
    {"query": 3},
    {"include_aliases": True},
    "nope",
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("people.list", arguments, NOW)


def test_people_list_owner_scoped_projection():
    store = RecordingStore()
    out = execute_local_tool(store, "u1", "people.list", {}, NOW)
    result = out["result"]
    assert out["live"] is False and out["external_action"] is False
    assert result["total"] == 2 and result["truncated"] is False
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert [i["name"] for i in result["items"]] == ["أبو سامر", "ليلى"]
    for item in result["items"]:
        assert set(item) == {"id", "name", "aliases", "created_at",
                             "updated_at"}
    assert store.seen_users == ["u1"]


def test_people_list_query_matches_name_and_alias():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "people.list", {"query": "العم"}, NOW)["result"]
    assert [i["id"] for i in out["items"]] == ["p1"]
    out = execute_local_tool(
        store, "u1", "people.list", {"query": "ليلى"}, NOW)["result"]
    assert [i["id"] for i in out["items"]] == ["p2"]
    # A foreign person's alias never leaks into the owner's list.
    out = execute_local_tool(
        store, "u1", "people.list", {"query": "غيري"}, NOW)["result"]
    assert out["total"] == 0 and out["items"] == []


def test_people_list_truncation():
    store = RecordingStore()
    out = execute_local_tool(
        store, "u1", "people.list", {"limit": 1}, NOW)["result"]
    assert out["total"] == 2 and out["truncated"] is True
    assert len(out["items"]) == 1


def test_people_list_real_sqlite_isolation():
    from rex.store import Store

    store = Store(":memory:")
    owner = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    store.create_person(owner["id"], "أبو سامر",
                        aliases=["العم سامر"], now=NOW + 1)
    store.create_person(other["id"], "شخص غيري", now=NOW + 2)
    out = execute_local_tool(
        store, owner["id"], "people.list", {}, NOW + 3)["result"]
    assert out["total"] == 1
    assert out["items"][0]["name"] == "أبو سامر"
    assert out["items"][0]["aliases"] == ["العم سامر"]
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
        "u1", Proposal("people.list", {}), NOW)
    assert item["status"] == "read_only"
    assert item["requires_approval"] is False
    assert card is None
