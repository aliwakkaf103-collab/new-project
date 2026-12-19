"""Synthetic tests for approval-gated people.merge.

The local people registry could be merged via the API but had no chat
executor, so «أبو سامر وسامر الحلبي نفس الشخص» proposals were rejected
in local review. Covers catalog/prompt wiring, fail-closed argument
validation, owner-scoped exact resolution with identity pinning,
missing/ambiguous/self/duplicate selectors, the merged-alias cap (a
merge must never overflow the backup validator's per-person limit),
stale pins failing closed at execution, a real SQLite round-trip with
foreign-user isolation, replay failing closed, approval-transaction
atomicity, and service review pinning without merging. No network, no
contact details, nobody is contacted.
"""
import pytest

from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    resolve_people_merge,
    tool_catalog,
)

NOW = 1_800_000_000.0


def test_people_merge_in_catalog_as_write():
    assert "people.merge" in WRITE_TOOLS
    assert "people.merge" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["people.merge"]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False
    assert len(tool_catalog()) == 111


def test_people_merge_brain_and_prompt_wiring():
    from rex import model_brain

    assert "people.merge" in model_brain.WRITE_TOOLS
    assert "people.merge" not in model_brain.READ_TOOLS
    assert "people.merge" in model_brain.SYRIAN_SYSTEM_PROMPT


def test_normalize_proposal_form():
    assert normalize_tool_call(
        "people.merge",
        {"target": " أبو سامر ", "sources": ["سامر الحلبي"]}, NOW,
    ) == ("people.merge",
          {"target": "أبو سامر", "sources": ["سامر الحلبي"]})


@pytest.mark.parametrize("arguments", [
    {},
    {"target": "أبو سامر"},
    {"target": "أبو سامر", "sources": []},
    {"target": "أبو سامر", "sources": ["أ", "ب", "ج", "د", "ه", "و"]},
    {"target": "أبو سامر", "sources": ["سامر", " سامر "]},
    {"target": "", "sources": ["سامر"]},
    {"target": "أبو\x01سامر", "sources": ["سامر"]},
    {"target": "أبو سامر", "sources": [3]},
    {"target": "أبو سامر", "sources": ["سامر"], "user_id": "u2"},
    {"target": {"person_id": "x"}, "sources": ["سامر"]},
    "nope",
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("people.merge", arguments, NOW)


def _store_with_users():
    from rex.store import Store

    store = Store(":memory:")
    owner = store.create_user("owner", "synthetic-password", now=NOW)
    other = store.create_user("other", "synthetic-password", now=NOW)
    return store, owner["id"], other["id"]


def _seed(store, owner):
    target = store.create_person(
        owner, "أبو سامر", aliases=["العم سامر"], now=NOW + 1)
    source = store.create_person(
        owner, "سامر الحلبي", aliases=["أبو السوم"], now=NOW + 2)
    return target, source


def test_resolve_pins_exact_identities():
    store, owner, _other = _store_with_users()
    target, source = _seed(store, owner)
    pinned = resolve_people_merge(
        store, owner, {"target": "العم سامر", "sources": ["أبو السوم"]})
    assert pinned["target"] == {
        "person_id": target["id"], "expected_name": "أبو سامر",
        "expected_aliases": ["العم سامر"]}
    assert pinned["sources"] == [{
        "person_id": source["id"], "expected_name": "سامر الحلبي",
        "expected_aliases": ["أبو السوم"]}]
    # The pinned form re-validates through normalize unchanged.
    assert normalize_tool_call("people.merge", pinned, NOW) == (
        "people.merge", pinned)


def test_resolve_missing_self_and_foreign_fail_closed():
    store, owner, other = _store_with_users()
    target, _source = _seed(store, owner)
    store.create_person(other, "غريب", now=NOW + 3)
    for arguments in (
        {"target": "أبو سامر", "sources": ["مش موجود"]},
        {"target": "أبو سامر", "sources": ["العم سامر"]},
        {"target": "غريب", "sources": ["سامر الحلبي"]},
        {"target": target["id"], "sources": [target["id"]]},
    ):
        with pytest.raises(ToolError):
            resolve_people_merge(store, owner, arguments)


def test_merge_real_sqlite_and_replay_fails_closed():
    store, owner, other = _store_with_users()
    _seed(store, owner)
    store.create_person(other, "أبو سامر", now=NOW + 3)
    pinned = resolve_people_merge(
        store, owner, {"target": "أبو سامر", "sources": ["سامر الحلبي"]})
    out = execute_local_tool(
        store, owner, "people.merge", pinned, NOW + 4)
    result = out["result"]
    assert result["name"] == "أبو سامر"
    assert set(result["aliases"]) == {"العم سامر", "سامر الحلبي", "أبو السوم"}
    assert result["merged_count"] == 1
    assert "user_id" not in result
    assert result["live"] is False
    assert result["external_delivery"] is False
    assert [p["name"] for p in store.list_people(owner)] == ["أبو سامر"]
    # The other owner's registry is untouched.
    assert [p["name"] for p in store.list_people(other)] == ["أبو سامر"]
    # Replaying the same approved payload fails closed (source is gone).
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.merge", pinned, NOW + 5)


def test_bare_proposal_cannot_execute_and_stale_pin_fails_closed():
    store, owner, _other = _store_with_users()
    target, _source = _seed(store, owner)
    with pytest.raises(ToolError):
        execute_local_tool(
            store, owner, "people.merge",
            {"target": "أبو سامر", "sources": ["سامر الحلبي"]}, NOW + 3)
    pinned = resolve_people_merge(
        store, owner, {"target": "أبو سامر", "sources": ["سامر الحلبي"]})
    # Registry changes after the card: a new alias on the target.
    store.db.execute(
        "INSERT INTO person_aliases(id,user_id,person_id,alias,alias_key,"
        "created_at) VALUES('alias-x',?,?, 'لقب جديد', 'لقب جديد', ?)",
        (owner, target["id"], NOW + 4))
    store.db.commit()
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.merge", pinned, NOW + 5)
    assert len(store.list_people(owner)) == 2


def test_merged_alias_cap_fails_closed_everywhere():
    store, owner, _other = _store_with_users()
    store.create_person(
        owner, "الهدف",
        aliases=[f"لقب {index}" for index in range(15)], now=NOW + 1)
    store.create_person(
        owner, "المصدر",
        aliases=[f"اسم {index}" for index in range(10)], now=NOW + 2)
    with pytest.raises(ToolError):
        resolve_people_merge(
            store, owner, {"target": "الهدف", "sources": ["المصدر"]})
    # The store itself (API path included) refuses the overflow too,
    # so an export can never become unrestorable.
    people = {p["name"]: p for p in store.list_people(owner)}
    with pytest.raises(Exception):
        store.merge_people(
            owner, people["الهدف"]["id"], [people["المصدر"]["id"]],
            now=NOW + 3, confirm=True)
    assert len(store.list_people(owner)) == 2


def test_merge_atomic_with_approval_transaction():
    store, owner, _other = _store_with_users()
    _seed(store, owner)
    pinned = resolve_people_merge(
        store, owner, {"target": "أبو سامر", "sources": ["سامر الحلبي"]})
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(
                store, owner, "people.merge", pinned, NOW + 3,
                manage_transaction=False)
            raise RuntimeError("failure after the write")
    assert len(store.list_people(owner)) == 2


def test_service_review_pins_without_merging():
    from rex.service import RexService

    store, owner, _other = _store_with_users()
    _seed(store, owner)

    class Proposal:
        def __init__(self, arguments):
            self.tool = "people.merge"
            self.arguments = arguments
            self.reason_ar = "دمج"
            self.requires_approval = False  # model flag must be ignored

    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, Proposal({"target": "أبو سامر", "sources": ["مش موجود"]}),
        NOW + 3)
    assert item["status"] == "rejected_local_review"
    assert card is None
    item, card = service._review_model_proposal(
        owner, Proposal({"target": "أبو سامر",
                         "sources": ["سامر الحلبي"]}), NOW + 4)
    assert item["status"] == "pending_approval"
    assert item["requires_approval"] is True
    assert card is not None
    # Review alone never merges anyone.
    assert len(store.list_people(owner)) == 2
