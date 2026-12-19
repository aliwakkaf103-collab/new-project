"""Synthetic tests: brief frequency cap bounded by the outbox ledger.

Brief claims are accounted in the bounded brief outbox
(``MAX_BRIEF_OUTBOX`` rows). A brief ``frequency_cap`` above that bound
could never be honoured exactly: once the ledger filled with in-window
claims, further slots were deferred conservatively, so the configured
cap silently behaved as a lower one. New brief caps are therefore
limited to the ledger size at every entry point (store setter, tool
proposal, service review), while an unchanged legacy value stored
before the bound (or restored from an older backup) is grandfathered
so toggling other controls and restoring backups keep working. The
task kind keeps its 1000 cap. Synthetic data, real SQLite, no network.
"""
from types import SimpleNamespace

import pytest

from rex.notifications import (
    MAX_BRIEF_FREQUENCY_CAP,
    NotificationControlError,
)
from rex.service import RexService
from rex.store import MAX_BRIEF_OUTBOX, Store
from rex.tools import normalize_tool_call

NOW = 1_800_000_000.0


def _store_with_users(tmp_path):
    store = Store(tmp_path / "brief-cap.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed_legacy_brief_cap(store, user_id, cap):
    with store.lock, store.db:
        store.db.execute(
            "INSERT INTO notification_type_preferences("
            "user_id,kind,enabled,channel,channel_consent,"
            "digest_after_minutes,frequency_cap,window_minutes,updated_at"
            ") VALUES(?,?,?,?,?,?,?,?,?)",
            (user_id, "brief", 1, "in_app", 1, 0, cap, 10080, NOW),
        )


def test_bound_matches_outbox_ledger():
    assert MAX_BRIEF_FREQUENCY_CAP == MAX_BRIEF_OUTBOX == 200


def test_brief_cap_at_bound_accepted_above_rejected(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    updated = store.update_notification_type_preference(
        owner, "brief", True, frequency_cap=200, window_minutes=10080,
        now=NOW)
    assert updated["frequency_cap"] == 200
    with pytest.raises(NotificationControlError) as excinfo:
        store.update_notification_type_preference(
            owner, "brief", True, frequency_cap=201, window_minutes=10080,
            now=NOW + 1)
    assert excinfo.value.code == "brief_frequency_cap_too_large"
    # Rejected write changed nothing, and the other owner is unaffected.
    assert store.get_notification_type_preference(
        owner, "brief")["frequency_cap"] == 200
    assert store.get_notification_type_preference(
        other, "brief")["frequency_cap"] == 0


def test_task_cap_unchanged(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    updated = store.update_notification_type_preference(
        owner, "task", True, frequency_cap=1000, window_minutes=10080,
        now=NOW)
    assert updated["frequency_cap"] == 1000


def test_legacy_brief_cap_grandfathered_only_unchanged(tmp_path):
    store, owner, _other = _store_with_users(tmp_path)
    _seed_legacy_brief_cap(store, owner, 500)
    # Toggling another control while keeping the legacy cap works.
    updated = store.update_notification_type_preference(
        owner, "brief", False, frequency_cap=500, window_minutes=10080,
        now=NOW + 1)
    assert updated["enabled"] is False
    assert updated["frequency_cap"] == 500
    # Changing to a different over-bound cap fails closed.
    with pytest.raises(NotificationControlError):
        store.update_notification_type_preference(
            owner, "brief", True, frequency_cap=501, window_minutes=10080,
            now=NOW + 2)
    assert store.get_notification_type_preference(
        owner, "brief")["frequency_cap"] == 500
    # Lowering into the bound works.
    updated = store.update_notification_type_preference(
        owner, "brief", True, frequency_cap=200, window_minutes=10080,
        now=NOW + 3)
    assert updated["frequency_cap"] == 200


def test_tool_proposal_defers_brief_cap_bound_to_owner_review():
    # Normalization has no owner, so an over-bound proposal cap is
    # deferred to owner-scoped review instead of rejected outright:
    # it may be an explicitly restated unchanged legacy value.
    _tool, args = normalize_tool_call(
        "notification.type.set",
        {"kind": "brief", "frequency_cap": 201}, NOW)
    assert args["frequency_cap"] == 201
    _tool, args = normalize_tool_call(
        "notification.type.set",
        {"kind": "brief", "frequency_cap": 200}, NOW)
    assert args["frequency_cap"] == 200
    _tool, args = normalize_tool_call(
        "notification.type.set",
        {"kind": "task", "frequency_cap": 1000}, NOW)
    assert args["frequency_cap"] == 1000


def test_tool_pinned_legacy_form_still_normalizes():
    # Pinned form carrying an unchanged legacy cap in both target and
    # expected must pass normalization; the store grandfathers it.
    pinned = {
        "kind": "brief", "enabled": False, "digest_after_minutes": 0,
        "frequency_cap": 500, "window_minutes": 10080,
        "expected_enabled": True, "expected_digest_after_minutes": 0,
        "expected_frequency_cap": 500, "expected_window_minutes": 10080,
    }
    _tool, args = normalize_tool_call("notification.type.set", pinned, NOW)
    assert args["frequency_cap"] == 500
    assert args["expected_frequency_cap"] == 500


def test_backup_validation_keeps_legacy_brief_cap(tmp_path):
    # Restoring an older backup must not fail on a legacy brief cap.
    store, _owner, _other = _store_with_users(tmp_path)
    controls = store.validate_notification_controls_backup([{
        "kind": "brief", "enabled": True, "channel": "in_app",
        "channel_consent": True, "digest_after_minutes": 0,
        "frequency_cap": 500, "window_minutes": 10080,
        "updated_at": NOW,
    }])
    assert controls[0]["frequency_cap"] == 500


def test_legacy_cap_read_explicit_review_and_save_consistent(tmp_path):
    store, owner, other = _store_with_users(tmp_path)
    _seed_legacy_brief_cap(store, owner, 500)
    service = RexService(store, environ={})
    # Read keeps the legacy value.
    assert store.get_notification_type_preference(
        owner, "brief")["frequency_cap"] == 500
    # Explicitly restating the same legacy cap while changing another
    # control passes owner-scoped review and saves unchanged.
    proposal = SimpleNamespace(
        tool="notification.type.set",
        arguments={"kind": "brief", "enabled": False,
                   "frequency_cap": 500},
        reason_ar="")
    item, card = service._review_model_proposal(owner, proposal, NOW + 1)
    assert item["status"] == "pending_approval", item["review"]
    assert card["arguments"]["frequency_cap"] == 500
    assert card["arguments"]["expected_frequency_cap"] == 500
    saved = store.update_notification_type_preference(
        owner, "brief", False, frequency_cap=500, window_minutes=10080,
        now=NOW + 2)
    assert saved["enabled"] is False
    assert saved["frequency_cap"] == 500
    # A new over-bound cap is still rejected in review for this owner,
    # and the same legacy value is not grandfathered for another owner.
    for user_id, cap in ((owner, 501), (other, 500)):
        proposal = SimpleNamespace(
            tool="notification.type.set",
            arguments={"kind": "brief", "enabled": True,
                       "frequency_cap": cap},
            reason_ar="")
        item, card = service._review_model_proposal(
            user_id, proposal, NOW + 3)
        assert item["status"] == "rejected_local_review"
        assert card is None
        assert any("at most 200" in f for f in item["review"]["findings"])
    assert store.get_notification_type_preference(
        other, "brief")["frequency_cap"] == 0
