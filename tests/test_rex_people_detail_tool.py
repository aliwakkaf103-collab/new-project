# Synthetic + real-SQLite tests for read-only people.detail.
#
# The local people registry could be listed but one exact person could
# not be read through chat, so a detail question had to scan a list.
# Covers catalog/prompt wiring, fail-closed argument validation,
# exact name/alias/id resolution, owner-scoped bounded projection
# (no user_id, no contact details), missing/foreign/ambiguous
# selectors failing closed, a real SQLite round-trip with foreign
# isolation, and service review accepting it as read_only with no
# approval card. No network, no real keys, nobody is added, updated,
# merged, deleted, or contacted.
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


def run(store, user_id, person):
    return execute_local_tool(
        store, user_id, "people.detail", {"person": person}, NOW)


def test_people_detail_in_catalog_not_write():
    assert "people.detail" in READ_ONLY_TOOLS
    assert "people.detail" not in WRITE_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["people.detail"]
    assert entry["kind"] == "read"
    assert entry["live"] is False and entry["external_action"] is False
    assert len(tool_catalog()) == 112


def test_people_detail_brain_and_prompt_wiring():
    from rex import model_brain

    assert "people.detail" in model_brain.READ_TOOLS
    assert "people.detail" not in model_brain.WRITE_TOOLS
    assert "people.detail" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_exact_selector_only():
    assert normalize_tool_call(
        "people.detail", {"person": "أبو سامر"}, NOW) == (
            "people.detail", {"person": "أبو سامر"})
    for bad in ({}, {"person": ""}, {"person": "  "}, {"person": 7},
                {"person": "أبو سامر", "query": "سامر"},
                {"person": "أبو سامر", "user_id": "u2"},
                {"person": "أبو\nsامر"}, "nope"):
        with pytest.raises(ToolError):
            normalize_tool_call("people.detail", bad, NOW)


@pytest.mark.parametrize("selector", ["أبو سامر", "العم سامر", "p1"])
def test_people_detail_exact_name_alias_and_id(selector):
    store = RecordingStore()
    out = run(store, "u1", selector)
    result = out["result"]
    assert out["live"] is False and out["external_action"] is False
    assert result == {
        "id": "p1", "name": "أبو سامر",
        "aliases": ["سامر الكبير", "العم سامر"],
        "created_at": NOW - 100, "updated_at": NOW - 50,
        "live": False, "external_delivery": False,
        "citation_scope": "owner_only",
    }
    assert store.seen_users == ["u1"]


def test_people_detail_missing_foreign_and_partial_fail_closed():
    store = RecordingStore()
    # A substring is not an exact selector, a foreign alias/id never
    # leaks, and a missing person is an error rather than a guess.
    for selector in ("سامر", "شخص غيري", "p3", "شخص مفقود"):
        with pytest.raises(ToolError):
            run(store, "u1", selector)


def test_people_detail_ambiguous_legacy_alias_fails_closed():
    store = RecordingStore()
    store.people[1]["aliases"] = ["العم سامر"]
    with pytest.raises(ToolError):
        run(store, "u1", "العم سامر")


def test_people_detail_real_sqlite_isolation():
    from rex.store import Store

    store = Store(":memory:")
    owner = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    store.create_person(owner["id"], "أبو سامر",
                        aliases=["العم سامر"], now=NOW + 1)
    store.create_person(other["id"], "أبو سامر", now=NOW + 2)
    owner_person = store.list_people(owner["id"])[0]
    other_person = store.list_people(other["id"])[0]

    result = run(store, owner["id"], "العم سامر")["result"]
    assert result["id"] == owner_person["id"]
    assert result["name"] == "أبو سامر"
    assert result["aliases"] == ["العم سامر"]
    assert "user_id" not in result
    with pytest.raises(ToolError):
        run(store, owner["id"], other_person["id"])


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
        "u1", Proposal("people.detail", {"person": "أبو سامر"}), NOW)
    assert item["status"] == "read_only"
    assert item["requires_approval"] is False
    assert card is None
