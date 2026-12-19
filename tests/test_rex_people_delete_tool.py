"""Synthetic tests for approval-gated people.delete.

Registry record + aliases only: memories mentioning the person are
untouched, nobody is contacted, no network. Real SQLite via Store.
"""
import pytest

from rex import model_brain
from rex.provenance import ProvenanceError
from rex.store import Store
from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_deletable_person,
    tool_catalog,
)

NOW = 1_800_000_000.0


def _store_with_users(tmp_path):
    store = Store(tmp_path / "people-delete.db")
    owner = store.create_user("pd-owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("pd-other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed(store, owner):
    return store.create_person(
        owner, "أبو سامر", aliases=["العم سامر"], now=NOW + 1)


def _pinned(store, owner, selector="العم سامر"):
    row = resolve_deletable_person(store, owner, selector)
    return {"person_id": row["id"], "expected_name": row["name"],
            "expected_aliases": sorted(row["aliases"])}


def test_people_delete_in_catalog_as_write():
    assert "people.delete" in WRITE_TOOLS
    assert "people.delete" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["people.delete"]
    assert entry["kind"] == "write"
    assert entry["live"] is False


def test_people_delete_brain_and_prompt_wiring():
    assert "people.delete" in model_brain.WRITE_TOOLS
    assert "people.delete" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call(
        "people.delete", {"person": "أبو سامر"}, NOW) == (
        "people.delete", {"person": "أبو سامر"})
    pinned = {"person_id": "x1", "expected_name": "أبو سامر",
              "expected_aliases": ["العم سامر"]}
    assert normalize_tool_call("people.delete", pinned, NOW) == (
        "people.delete", pinned)


@pytest.mark.parametrize("arguments", [
    {}, {"person": ""}, {"person": "أبو سامر", "confirm": True},
    {"person_id": "x1"}, {"person": "a\x01b"},
    {"person_id": "x1", "expected_name": "أ", "expected_aliases": ["ب", "ب"]},
    {"person_id": "x1", "expected_name": "أ",
     "expected_aliases": [str(i) for i in range(21)]},
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("people.delete", arguments, NOW)


def test_delete_real_sqlite_isolation_and_memory_untouched(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    _seed(store, owner)
    store.create_person(other, "أبو سامر", aliases=[], now=NOW + 1)
    store.save_memory(owner, "friend", "صديق", now=NOW + 2, person="أبو سامر")
    pinned = _pinned(store, owner)
    result = execute_local_tool(
        store, owner, "people.delete", pinned, NOW + 3)["result"]
    assert result["deleted"] is True
    assert result["alias_count"] == 1
    assert result["memories_touched"] is False
    assert store.list_people(owner) == []
    assert len(store.list_people(other)) == 1
    assert store.list_memories(owner)[0]["person"] == "أبو سامر"
    # Identity freed: the same name can be registered again.
    store.create_person(owner, "أبو سامر", aliases=[], now=NOW + 4)
    # Replay of the old pinned payload fails closed (id is gone).
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.delete", pinned, NOW + 5)


def test_bare_proposal_and_stale_pin_fail_closed(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    _seed(store, owner)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.delete",
                           {"person": "أبو سامر"}, NOW + 2)
    pinned = _pinned(store, owner)
    pinned["expected_aliases"] = []
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.delete", pinned, NOW + 3)
    assert len(store.list_people(owner)) == 1


def test_missing_and_foreign_fail_closed(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    row = _seed(store, owner)
    with pytest.raises(ToolError):
        resolve_deletable_person(store, owner, "مش موجود")
    with pytest.raises(ToolError):
        resolve_deletable_person(store, other, row["id"])
    with pytest.raises(ProvenanceError):
        store.delete_person(owner, row["id"], NOW + 2)  # no confirm
    with pytest.raises(ProvenanceError):
        store.delete_person(other, row["id"], NOW + 2, confirm=True)
    assert len(store.list_people(owner)) == 1


def test_delete_atomic_with_approval_transaction(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    _seed(store, owner)
    pinned = _pinned(store, owner)
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(
                store, owner, "people.delete", pinned, NOW + 3,
                manage_transaction=False)
            raise RuntimeError("failure after the write")
    assert len(store.list_people(owner)) == 1


def test_service_review_pins_without_deleting(tmp_path):
    from rex.service import RexService

    store, owner, _other = _store_with_users(tmp_path)
    _seed(store, owner)

    class Proposal:
        def __init__(self, arguments):
            self.tool = "people.delete"
            self.arguments = arguments
            self.reason_ar = "حذف"
            self.requires_approval = False

    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, Proposal({"person": "مش موجود"}), NOW + 3)
    assert item["status"] == "rejected_local_review"
    assert card is None
    item, card = service._review_model_proposal(
        owner, Proposal({"person": "العم سامر"}), NOW + 4)
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    assert card is not None
    assert len(store.list_people(owner)) == 1
