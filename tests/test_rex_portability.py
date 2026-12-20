import copy
import json

import pytest

from rex.store import Store, StoreError

NOW = 1_800_000_000.0


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def test_provenance_backup_round_trip_into_fresh_store_is_arabic_and_isolated(tmp_path):
    source = Store(tmp_path / "source.db")
    source_auth = make_user(source, "portable-source")
    other_source = make_user(source, "portable-other")
    person = source.create_person(source_auth["id"], "علي", ["علاء", "أبو علي"], NOW + 1)
    source.set_personal_preference(
        source_auth["id"], "لغة", "التواصل", "العربية السورية", consent=True, now=NOW + 2
    )
    promise = source.create_promise(
        source_auth["id"], "علاقات", "سأتصل بعلي", consent=True, now=NOW + 2
    )
    source.save_memory(
        source_auth["id"], "friend", "صديق", person="علي", consent=True, now=NOW + 3
    )
    source.create_person(other_source["id"], "شخص آخر", [], NOW + 1)
    backup = source.export_data(source_auth["id"], now=NOW + 4)
    assert backup["people"][0]["name"] == "علي"
    assert set(backup["people"][0]["aliases"]) == {"علاء", "أبو علي"}
    assert backup["personal_preferences"][0]["value"] == "العربية السورية"
    assert backup["personal_promises"][0]["title"] == "سأتصل بعلي"
    assert "user_id" not in json.dumps(backup, ensure_ascii=False)
    assert "synthetic-password" not in json.dumps(backup, ensure_ascii=False)

    target = Store(tmp_path / "fresh-target.db")
    target_auth = make_user(target, "portable-target")
    target_other = make_user(target, "portable-target-other")
    target.create_person(target_other["id"], "محفوظ", [], NOW + 1)
    counts = target.restore_data(target_auth["id"], backup, NOW + 5)
    assert counts["people"] == 1
    assert counts["personal_preferences"] == 1
    assert counts["personal_promises"] == 1
    restored_people = target.list_people(target_auth["id"])
    assert len(restored_people) == 1
    assert restored_people[0]["name"] == "علي"
    assert set(restored_people[0]["aliases"]) == {"علاء", "أبو علي"}
    assert restored_people[0]["id"] != person["id"]
    restored_preferences = target.list_personal_preferences(target_auth["id"])
    assert restored_preferences[0]["value"] == "العربية السورية"
    assert restored_preferences[0]["consent"] is True
    restored_promises = target.list_promises(target_auth["id"])
    assert restored_promises[0]["title"] == "سأتصل بعلي"
    assert restored_promises[0]["id"] != promise["id"]
    assert target.list_memories(target_auth["id"])[0]["person"] == "علي"
    assert [row["name"] for row in target.list_people(target_other["id"])] == ["محفوظ"]
    assert [row["name"] for row in source.list_people(source_auth["id"])] == ["علي"]
    assert target.verify_audit(target_auth["id"])


def test_invalid_provenance_backup_is_rejected_before_replacing_existing_rows(tmp_path):
    source = Store(tmp_path / "invalid-source.db")
    source_auth = make_user(source, "invalid-source")
    source.create_person(source_auth["id"], "علي", ["علاء"], NOW + 1)
    source.set_personal_preference(
        source_auth["id"], "لغة", "التواصل", "العربية", consent=True, now=NOW + 2
    )
    backup = source.export_data(source_auth["id"], now=NOW + 3)
    target = Store(tmp_path / "invalid-target.db")
    target_auth = make_user(target, "invalid-target")
    target.create_person(target_auth["id"], "محفوظ", [], NOW + 1)
    target.save_memory(target_auth["id"], "keep", "قيم", now=NOW + 2)

    unconfirmed = copy.deepcopy(backup)
    unconfirmed["personal_preferences"][0]["consent"] = False
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], unconfirmed, NOW + 4)
    assert [row["name"] for row in target.list_people(target_auth["id"])] == ["محفوظ"]
    assert target.list_memories(target_auth["id"])[0]["memory_key"] == "keep"

    duplicate = copy.deepcopy(backup)
    duplicate["people"].append(copy.deepcopy(duplicate["people"][0]))
    with pytest.raises(StoreError, match="manifest mismatch"):
        target.restore_data(target_auth["id"], duplicate, NOW + 4)
    assert [row["name"] for row in target.list_people(target_auth["id"])] == ["محفوظ"]
    assert target.list_memories(target_auth["id"])[0]["memory_key"] == "keep"


def test_older_backup_without_provenance_sections_remains_restorable(tmp_path):
    store = Store(tmp_path / "legacy.db")
    auth = make_user(store, "legacy-user")
    backup = store.export_data(auth["id"], now=NOW + 1)
    for section in ("people", "personal_preferences", "personal_promises"):
        backup.pop(section)
    backup.pop("manifest", None)
    counts = store.restore_data(auth["id"], backup, NOW + 2)
    assert counts["memories"] == 0
    assert store.list_people(auth["id"]) == []
    assert store.list_personal_preferences(auth["id"]) == []
    assert store.list_promises(auth["id"]) == []
