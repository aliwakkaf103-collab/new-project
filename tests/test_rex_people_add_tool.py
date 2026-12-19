"""Synthetic tests for approval-gated people.add.

The local people registry could be created via the API but had no chat
executor, so «سجّل أبو سامر» proposals were rejected in local review.
Covers catalog/prompt wiring, fail-closed argument validation with
canonical alias de-duplication, duplicate/full-registry rejection in
local review (no dead approval card), a real SQLite round-trip with
foreign-user isolation, replay failing closed, and approval-transaction
atomicity. No network, no contact details, nobody is merged/contacted.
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


def test_people_add_in_catalog_as_write():
    assert "people.add" in WRITE_TOOLS
    assert "people.add" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["people.add"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False


def test_people_add_brain_and_prompt_wiring():
    from rex import model_brain

    assert "people.add" in model_brain.WRITE_TOOLS
    assert "people.add" not in model_brain.READ_TOOLS
    assert "people.add" in model_brain.SYRIAN_SYSTEM_PROMPT


@pytest.mark.parametrize("arguments,expected", [
    ({"name": "أبو سامر"}, {"name": "أبو سامر", "aliases": []}),
    ({"name": " أبو سامر ", "aliases": ["العم سامر", "العم  سامر",
                                        "أبو سامر"]},
     {"name": "أبو سامر", "aliases": ["العم سامر"]}),
])
def test_normalize_canonical(arguments, expected):
    assert normalize_tool_call("people.add", arguments, NOW) == (
        "people.add", expected)


@pytest.mark.parametrize("arguments", [
    {},
    {"name": ""},
    {"name": "x" * 121},
    {"name": "أبو\x01سامر"},
    {"name": "أبو سامر", "user_id": "u2"},
    {"name": "أبو سامر", "phone": "123"},
    {"name": "أبو سامر", "aliases": "العم"},
    {"name": "أبو سامر", "aliases": ["x"] * 21},
    {"name": "أبو سامر", "aliases": [""]},
    {"name": "أبو سامر", "aliases": [3]},
    "nope",
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("people.add", arguments, NOW)


def _store_with_users():
    from rex.store import Store

    store = Store(":memory:")
    owner = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    return store, owner["id"], other["id"]


def test_people_add_real_sqlite_and_replay_fails_closed():
    store, owner, other = _store_with_users()
    out = execute_local_tool(
        store, owner, "people.add",
        {"name": "أبو سامر", "aliases": ["العم سامر"]}, NOW + 1)
    result = out["result"]
    assert result["name"] == "أبو سامر"
    assert result["aliases"] == ["العم سامر"]
    assert "user_id" not in result
    assert result["live"] is False
    assert result["external_delivery"] is False
    # Replaying the same approved payload must not register twice.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "people.add",
            {"name": "أبو سامر", "aliases": ["العم سامر"]}, NOW + 2)
    # An alias colliding with an existing identity also fails closed.
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "people.add",
            {"name": "شخص جديد", "aliases": ["العم سامر"]}, NOW + 3)
    assert len(store.list_people(owner)) == 1
    # The same name under another owner is a separate registry.
    execute_local_tool(
        store, other, "people.add", {"name": "أبو سامر"}, NOW + 4)
    assert len(store.list_people(other)) == 1


def test_people_add_atomic_with_approval_transaction():
    store, owner, _other = _store_with_users()
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(
                store, owner, "people.add", {"name": "ليلى"}, NOW + 1,
                manage_transaction=False)
            raise RuntimeError("failure after the write")
    assert store.list_people(owner) == []


def test_service_review_duplicate_rejected_fresh_pending():
    from rex.service import RexService

    store, owner, _other = _store_with_users()
    store.create_person(owner, "أبو سامر", aliases=["العم سامر"],
                        now=NOW + 1)

    class Proposal:
        def __init__(self, arguments):
            self.tool = "people.add"
            self.arguments = arguments
            self.reason_ar = "تسجيل"
            self.requires_approval = False  # model flag must be ignored

    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, Proposal({"name": "العم سامر"}), NOW + 2)
    assert item["status"] == "rejected_local_review"
    assert card is None
    item, card = service._review_model_proposal(
        owner, Proposal({"name": "ليلى", "aliases": ["لولو"]}), NOW + 3)
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    assert card is not None
    # Review alone never registers the person.
    assert [p["name"] for p in store.list_people(owner)] == ["أبو سامر"]
