"""Synthetic tests for approval-gated people.update.

Registry name/aliases only: memories mentioning the person are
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
    resolve_updatable_person,
    tool_catalog,
)

NOW = 1_800_000_000.0


def _store_with_users(tmp_path):
    store = Store(tmp_path / "people-update.db")
    owner = store.create_user("pu-owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("pu-other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed(store, owner):
    return store.create_person(
        owner, "أبو سامر", aliases=["العم سامر"], now=NOW + 1)


def _pinned(store, owner, change, selector="العم سامر"):
    row = resolve_updatable_person(store, owner, selector)
    return {"person_id": row["id"], "expected_name": row["name"],
            "expected_aliases": sorted(row["aliases"]), **change}


def test_people_update_in_catalog_as_write():
    assert "people.update" in WRITE_TOOLS
    assert "people.update" not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}["people.update"]
    assert entry["kind"] == "write" and entry["live"] is False
    assert len(tool_catalog()) == 107


def test_people_update_brain_and_prompt_wiring():
    assert "people.update" in model_brain.WRITE_TOOLS
    assert "people.update" in model_brain.SYRIAN_SYSTEM_PROMPT
    assert model_brain.WRITE_TOOLS == WRITE_TOOLS


def test_normalize_proposal_and_pinned_forms():
    assert normalize_tool_call(
        "people.update",
        {"person": "أبو سامر", "aliases": ["سامر", "سامر", "أبو سمرة"]},
        NOW) == ("people.update",
                 {"person": "أبو سامر",
                  "aliases": ["سامر", "أبو سمرة"]})
    pinned = {"person_id": "x1", "expected_name": "أبو سامر",
              "expected_aliases": ["العم سامر"], "new_name": "سامر حداد"}
    assert normalize_tool_call("people.update", pinned, NOW) == (
        "people.update", pinned)


@pytest.mark.parametrize("arguments", [
    {}, {"person": "أبو سامر"}, {"new_name": "x"},
    {"person": "أبو سامر", "new_name": ""},
    {"person": "أبو سامر", "aliases": "سامر"},
    {"person": "أبو سامر", "aliases": [str(i) for i in range(21)]},
    {"person": "أبو سامر", "new_name": "a\x01b"},
    {"person": "أبو سامر", "expected_name": "أبو سامر",
     "new_name": "سامر"},
    {"person_id": "x1", "new_name": "سامر"},
    {"person": "أبو سامر", "new_name": "سامر", "confirm": True},
])
def test_normalize_fails_closed(arguments):
    with pytest.raises(ToolError):
        normalize_tool_call("people.update", arguments, NOW)


def test_update_real_sqlite_isolation_and_memory_untouched(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    _seed(store, owner)
    foreign = store.create_person(other, "أبو سامر", aliases=[], now=NOW + 1)
    result = execute_local_tool(
        store, owner, "people.update",
        _pinned(store, owner, {"new_name": "سامر حداد",
                               "aliases": ["أبو سمرة"]}),
        NOW + 2)["result"]
    assert result["name"] == "سامر حداد"
    assert result["aliases"] == ["أبو سمرة"]
    assert result["previous_name"] == "أبو سامر"
    assert result["memories_touched"] is False
    assert "user_id" not in result
    assert store.list_people(other)[0]["id"] == foreign["id"]
    assert store.list_people(other)[0]["name"] == "أبو سامر"


def test_bare_proposal_and_stale_pin_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.update",
                           {"person": "أبو سامر", "new_name": "سامر"},
                           NOW + 2)
    pinned = _pinned(store, owner, {"new_name": "سامر حداد"})
    store.update_person(owner, pinned["person_id"],
                        aliases=["لقب جديد"], now=NOW + 3)
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, "people.update", pinned, NOW + 4)
    assert store.list_people(owner)[0]["name"] == "أبو سامر"


def test_conflict_noop_and_missing_fail_closed(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    person = _seed(store, owner)
    store.create_person(owner, "ليلى", aliases=["لولو"], now=NOW + 1)
    with pytest.raises(ToolError):  # steal another record's alias
        execute_local_tool(
            store, owner, "people.update",
            _pinned(store, owner, {"aliases": ["لولو"]}), NOW + 2)
    with pytest.raises(ToolError):  # no-op
        execute_local_tool(
            store, owner, "people.update",
            _pinned(store, owner, {"new_name": "أبو سامر"}), NOW + 2)
    with pytest.raises(ProvenanceError):
        store.update_person(owner, "missing", name="x", now=NOW + 2)
    with pytest.raises(ProvenanceError):
        store.update_person(owner, person["id"], now=NOW + 2)
    row = store.list_people(owner)[0]
    assert row["name"] == "أبو سامر" and row["aliases"] == ["العم سامر"]


def test_aliases_clear_and_name_only_keep_aliases(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    person = _seed(store, owner)
    updated = store.update_person(owner, person["id"], name="سامر",
                                  now=NOW + 2)
    assert updated["aliases"] == ["العم سامر"]
    updated = store.update_person(owner, person["id"], aliases=[],
                                  now=NOW + 3)
    assert updated["name"] == "سامر" and updated["aliases"] == []


def test_approval_transaction_rollback(tmp_path):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    pinned = _pinned(store, owner, {"new_name": "سامر حداد"})
    with pytest.raises(RuntimeError):
        with store.lock, store.db:
            execute_local_tool(store, owner, "people.update", pinned,
                               NOW + 2, manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert store.list_people(owner)[0]["name"] == "أبو سامر"


def test_service_review_pins_and_rejects_conflict_noop(tmp_path):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    store.create_person(owner, "ليلى", aliases=["لولو"], now=NOW + 1)
    service = RexService.__new__(RexService)
    service.store = store
    proposal = SimpleNamespace(
        tool="people.update",
        arguments={"person": "العم سامر", "new_name": "سامر حداد"},
        reason_ar="تعديل")
    item, card = service._review_model_proposal(owner, proposal, NOW + 2)
    assert item["status"] == "pending_approval"
    assert item["arguments"]["expected_name"] == "أبو سامر"
    assert item["arguments"]["new_name"] == "سامر حداد"
    assert card["arguments"] == item["arguments"]
    # Review itself changed nothing.
    assert store.list_people(owner)[0]["name"] == "أبو سامر"
    for arguments in ({"person": "أبو سامر", "aliases": ["لولو"]},
                      {"person": "أبو سامر", "new_name": "أبو سامر"},
                      {"person": "مجهول", "new_name": "x"}):
        item, card = service._review_model_proposal(
            owner, SimpleNamespace(tool="people.update",
                                   arguments=arguments, reason_ar=""),
            NOW + 2)
        assert item["status"] == "rejected_local_review" and card is None
