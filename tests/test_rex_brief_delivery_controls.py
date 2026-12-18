from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from rex.store import Store, StoreError

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=ZoneInfo("Asia/Damascus")).timestamp()


def make_user(store: Store, name: str):
    return store.create_user(name, "synthetic-password", now=NOW)


def enable_brief(store: Store, auth: dict, **controls):
    store.update_notification_type_preference(
        auth["id"], "brief", True, now=NOW + 1, **controls
    )
    store.set_brief_schedule(auth["id"], True, 60, NOW, NOW + 1)


def test_brief_digest_release_is_persistent_exactly_once_and_portable(tmp_path):
    source = Store(tmp_path / "brief-digest-source.db")
    auth = make_user(source, "brief-digest-source")
    other = make_user(source, "brief-digest-other")
    enable_brief(source, auth, digest_after_minutes=30)
    first = source.claim_due_briefs(auth["id"], NOW + 2)
    assert first["items"] == []
    assert first["deferred"][0]["reason"] == "digest_delay"
    rows = source.list_brief_outbox(auth["id"])
    assert len(rows) == 1
    assert rows[0]["status"] == "digest"
    release_at = rows[0]["digest_until"]
    assert release_at == rows[0]["due_at"] + 30 * 60
    assert source.list_brief_outbox(other["id"]) == []
    assert source.claim_due_briefs(auth["id"], NOW + 10)["items"] == []
    assert len(source.list_brief_outbox(auth["id"])) == 1

    backup = source.export_data(auth["id"], NOW + 20)
    assert backup["brief_outbox"][0]["status"] == "digest"
    assert backup["brief_outbox"][0]["digest_until"] == release_at
    target = Store(tmp_path / "brief-digest-target.db")
    target_auth = make_user(target, "brief-digest-target")
    target_other = make_user(target, "brief-digest-target-other")
    target.restore_data(target_auth["id"], backup, NOW + 20)
    restored = target.list_brief_outbox(target_auth["id"])
    assert len(restored) == 1 and restored[0]["status"] == "digest"
    assert target.list_brief_outbox(target_other["id"]) == []

    released = target.claim_due_briefs(target_auth["id"], release_at + 1)
    assert len(released["items"]) == 1
    assert released["items"][0]["id"] == restored[0]["id"]
    assert released["external_delivery"] is False
    assert target.claim_due_briefs(target_auth["id"], release_at + 2)["items"] == []
    assert target.list_brief_outbox(target_auth["id"])[0]["status"] == "claimed"
    assert target.list_brief_outbox(target_other["id"]) == []
    assert target.verify_audit(target_auth["id"])


def test_brief_frequency_cap_defers_only_new_registration(tmp_path):
    store = Store(tmp_path / "brief-cap.db")
    auth = make_user(store, "brief-cap")
    enable_brief(store, auth, frequency_cap=1, window_minutes=60)
    first = store.claim_due_briefs(auth["id"], NOW + 2)
    assert len(first["items"]) == 1
    second = store.claim_due_briefs(auth["id"], first["next_at"])
    assert second["items"] == []
    assert second["deferred"][0]["reason"] == "frequency_cap"
    assert len(store.list_brief_outbox(auth["id"])) == 1
    released = store.claim_due_briefs(auth["id"], second["deferred"][0]["deliver_at"])
    assert len(released["items"]) == 1
    assert len(store.list_brief_outbox(auth["id"])) == 2
    assert store.verify_audit(auth["id"])


def test_disabled_brief_type_retains_digest_until_reenabled(tmp_path):
    store = Store(tmp_path / "brief-disabled.db")
    auth = make_user(store, "brief-disabled")
    enable_brief(store, auth, digest_after_minutes=30)
    source = store.claim_due_briefs(auth["id"], NOW + 2)
    assert source["items"] == []
    row = store.list_brief_outbox(auth["id"])[0]
    store.update_notification_type_preference(auth["id"], "brief", False, now=NOW + 3)
    disabled = store.claim_due_briefs(auth["id"], row["digest_until"] + 1)
    assert disabled["items"] == []
    assert disabled["deferred"][0]["reason"] == "type_disabled"
    assert store.list_brief_outbox(auth["id"])[0]["status"] == "digest"
    store.update_notification_type_preference(auth["id"], "brief", True, now=NOW + 4)
    released = store.claim_due_briefs(auth["id"], row["digest_until"] + 2)
    assert len(released["items"]) == 1
    assert store.list_brief_outbox(auth["id"])[0]["status"] == "claimed"


def test_brief_digest_backup_rejects_missing_release_time(tmp_path):
    store = Store(tmp_path / "brief-digest-tamper.db")
    auth = make_user(store, "brief-digest-tamper")
    enable_brief(store, auth, digest_after_minutes=30)
    store.claim_due_briefs(auth["id"], NOW + 2)
    backup = store.export_data(auth["id"], NOW + 3)
    backup["brief_outbox"][0]["digest_until"] = None
    with pytest.raises(StoreError):
        store.restore_data(auth["id"], backup, NOW + 4)
    assert store.list_brief_outbox(auth["id"])[0]["status"] == "digest"
