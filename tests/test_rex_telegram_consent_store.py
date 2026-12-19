"""Durability, bounds, and fail-closed checks using synthetic data only."""
from __future__ import annotations

import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from rex.telegram_consent_store import (
    MAX_TTL_SECONDS,
    SIMULATION_FILENAME,
    ConsentSimulationError,
    TelegramConsentSimulation,
)
from rex.telegram_durable import telegram_consent_design

A, B = "sim-owner-a", "sim-owner-b"
CHAT, OTHER_CHAT = "sim-chat-a", "sim-chat-b"
REMIND, BRIEF = "sim-reminder", "sim-daily-brief"
NOW = 1797584400


class TelegramConsentSimulationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.now = NOW

    def open(self):
        return TelegramConsentSimulation(self.path, clock=lambda: self.now)

    def assert_disabled(self, result):
        self.assertEqual(result["mode"], "durable_consent_simulation")
        for key in ("enabled", "network_enabled", "sending", "live"):
            self.assertIs(result[key], False)
        self.assertEqual(result["messages_sent"], 0)

    def test_old_design_stays_disabled_and_opening_is_explicit(self):
        legacy = telegram_consent_design()
        self.assertFalse(legacy["enabled"])
        self.assertTrue(legacy["designed_not_applied"])
        self.assertEqual(legacy["durable_records_written"], 0)
        self.assertEqual(list(self.path.iterdir()), [])
        with self.open() as sandbox:
            empty = sandbox.owner(A).lookup(CHAT, REMIND)
            self.assertEqual(empty["state"], "missing")
            self.assertIsNone(empty["expires_at"])
            self.assert_disabled(empty)
        self.assertTrue((self.path / SIMULATION_FILENAME).is_file())

    def test_grant_and_audit_survive_close_and_reopen(self):
        with self.open() as sandbox:
            grant = sandbox.owner(A).grant(CHAT, REMIND, ttl_seconds=15, event_id="sim-event-1")
            self.assert_disabled(grant)
            self.assertTrue(grant["changed"])
            self.assertEqual((grant["owner"], grant["chat"], grant["purpose"]), (A, CHAT, REMIND))
            self.assertEqual((grant["state"], grant["generation"], grant["expires_at"]), ("granted", 1, NOW + 15))
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            self.assertEqual(owner.lookup(CHAT, REMIND)["state"], "granted")
            audit = owner.audit(CHAT, REMIND)
            self.assert_disabled(audit)
            self.assertEqual(audit["items"], [
                {"generation": 1, "transition": "granted", "effective_at": NOW, "observed_at": NOW},
            ])
            self.assertFalse(audit["truncated"])

    def test_expiry_is_inclusive_and_recorded_once_across_handles(self):
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            owner.grant(CHAT, REMIND, ttl_seconds=60, event_id="sim-event-1")
            self.now += 59
            self.assertEqual(owner.lookup(CHAT, REMIND)["state"], "granted")
            self.now += 1
            with self.open() as reopened:
                expired = reopened.owner(A).lookup(CHAT, REMIND)
                self.assertEqual((expired["state"], expired["updated_at"]), ("expired", NOW + 60))
                self.assert_disabled(expired)
            self.now += 1
            audit = owner.audit(CHAT, REMIND)["items"]
            self.assertEqual([row["transition"] for row in audit], ["granted", "expired"])
            self.assertEqual(audit[-1]["effective_at"], NOW + 60)
            self.assertEqual(audit[-1]["observed_at"], NOW + 60)

    def test_audit_materialises_delayed_expiry_with_effective_and_observed_times(self):
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            owner.grant(CHAT, REMIND, ttl_seconds=3, event_id="sim-event-1")
            self.now += 100
            expiry = owner.audit(CHAT, REMIND)["items"][-1]
            self.assertEqual(expiry, {"generation": 1, "transition": "expired",
                                      "effective_at": NOW + 3, "observed_at": NOW + 100})
            self.assertEqual(owner.lookup(CHAT, REMIND)["state"], "expired")

    def test_revocation_is_exact_to_owner_chat_and_purpose(self):
        with self.open() as sandbox:
            first, second = sandbox.owner(A), sandbox.owner(B)
            for view, chat, purpose, event in (
                (first, CHAT, REMIND, 1), (first, CHAT, BRIEF, 2),
                (first, OTHER_CHAT, REMIND, 3), (second, CHAT, REMIND, 1),
            ):
                view.grant(chat, purpose, ttl_seconds=60, event_id=f"sim-event-{event}")
            self.now += 5
            revoked = first.revoke(CHAT, REMIND, event_id="sim-event-4")
            self.assertEqual((revoked["state"], revoked["changed"]), ("revoked", True))
            self.assert_disabled(revoked)
            self.assertEqual(first.lookup(CHAT, BRIEF)["state"], "granted")
            self.assertEqual(first.lookup(OTHER_CHAT, REMIND)["state"], "granted")
            self.assertEqual(second.lookup(CHAT, REMIND)["state"], "granted")
            self.assertEqual([e["transition"] for e in first.audit(CHAT, REMIND)["items"]], ["granted", "revoked"])
            self.assertEqual([e["transition"] for e in second.audit(CHAT, REMIND)["items"]], ["granted"])
        with self.open() as sandbox:
            self.assertEqual(sandbox.owner(A).lookup(CHAT, REMIND)["state"], "revoked")

    def test_receipt_replay_does_not_extend_or_resurrect_grant(self):
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            owner.grant(CHAT, REMIND, ttl_seconds=60, event_id="sim-event-1")
            self.now += 10
            duplicate_intent = owner.grant(CHAT, REMIND, ttl_seconds=600, event_id="sim-event-2")
            self.assertFalse(duplicate_intent["changed"])
            self.assertEqual(duplicate_intent["expires_at"], NOW + 60)
            owner.revoke(CHAT, REMIND, event_id="sim-event-3")
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            for seconds, event in ((60, "sim-event-1"), (600, "sim-event-2")):
                replay = owner.grant(CHAT, REMIND, ttl_seconds=seconds, event_id=event)
                self.assertEqual((replay["state"], replay["changed"], replay["replayed"]), ("revoked", False, True))
            renewed = owner.grant(CHAT, REMIND, ttl_seconds=360, event_id="sim-event-4")
            self.assertEqual((renewed["generation"], renewed["state"]), (2, "granted"))
            replay_stop = owner.revoke(CHAT, REMIND, event_id="sim-event-3")
            self.assertEqual((replay_stop["replayed"], replay_stop["state"]), (True, "granted"))
            self.assertEqual([e["transition"] for e in owner.audit(CHAT, REMIND)["items"]],
                             ["granted", "revoked", "granted"])

    def test_no_op_revoke_stays_a_no_op_on_replay(self):
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            self.assertEqual(owner.revoke(CHAT, REMIND, event_id="sim-event-1")["state"], "missing")
            self.assertEqual(owner.audit(CHAT, REMIND)["items"], [])
            owner.grant(CHAT, REMIND, ttl_seconds=30, event_id="sim-event-2")
            self.assertEqual(owner.revoke(CHAT, REMIND, event_id="sim-event-1")["state"], "granted")

    def test_reused_event_with_different_payload_fails_closed(self):
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            owner.grant(CHAT, REMIND, ttl_seconds=30, event_id="sim-event-1")
            for mismatch in (
                lambda: owner.grant(CHAT, BRIEF, ttl_seconds=30, event_id="sim-event-1"),
                lambda: owner.grant(CHAT, REMIND, ttl_seconds=31, event_id="sim-event-1"),
                lambda: owner.revoke(CHAT, REMIND, event_id="sim-event-1"),
            ):
                with self.assertRaisesRegex(ConsentSimulationError, "^synthetic_event_conflict$"):
                    mismatch()
            self.assertEqual(owner.lookup(CHAT, BRIEF)["state"], "missing")
            self.assertEqual(len(owner.audit(CHAT, REMIND)["items"]), 1)

    def test_duplicate_event_two_workers_creates_one_grant_and_one_audit(self):
        with self.open():
            def grant(_):
                with self.open() as sandbox:
                    return sandbox.owner(A).grant(CHAT, REMIND, ttl_seconds=30, event_id="sim-event-1")

            with ThreadPoolExecutor(max_workers=2) as pool:
                responses = list(pool.map(grant, range(2)))
            with self.open() as sandbox:
                self.assertEqual(len(sandbox.owner(A).audit(CHAT, REMIND)["items"]), 1)
            self.assertEqual(sum(response["changed"] for response in responses), 1)
            self.assertEqual(sum(response["replayed"] for response in responses), 1)

    def test_synthetic_allowlists_and_clock_are_fail_closed(self):
        with self.open() as sandbox:
            for owner_id in (1, "1234", "sim-owner-a ", "contact@example.invalid"):
                with self.assertRaisesRegex(ConsentSimulationError, "^unknown_synthetic_owner$"):
                    sandbox.owner(owner_id)
            owner = sandbox.owner(A)
            for chat, purpose in (("*", REMIND), (CHAT, "*"), ("-123456789", REMIND), (CHAT, "user data")):
                with self.assertRaisesRegex(ConsentSimulationError, "^unknown_synthetic_scope$"):
                    owner.revoke(chat, purpose, event_id="sim-event-1")
            for eid in (10, "1234", "sim-event-0", "sim-event-1\n", "private-canary"):
                with self.assertRaisesRegex(ConsentSimulationError, "^invalid_synthetic_event_id$"):
                    owner.grant(CHAT, REMIND, ttl_seconds=1, event_id=eid)
            for ttl in (0, -1, True, 1.0, MAX_TTL_SECONDS + 1):
                with self.assertRaisesRegex(ConsentSimulationError, "^invalid_simulated_ttl$"):
                    owner.grant(CHAT, REMIND, ttl_seconds=ttl, event_id="sim-event-1")
            self.assertEqual(owner.audit(CHAT, REMIND)["items"], [])
            self.now = True
            with self.assertRaisesRegex(ConsentSimulationError, "^invalid_simulation_clock$"):
                owner.lookup(CHAT, REMIND)

    def test_clock_rollback_refuses_access_after_restart(self):
        with self.open() as sandbox:
            sandbox.owner(A).grant(CHAT, REMIND, ttl_seconds=1, event_id="sim-event-1")
            self.now += 1
            self.assertEqual(sandbox.owner(A).lookup(CHAT, REMIND)["state"], "expired")
        self.now -= 1
        with self.open() as sandbox, self.assertRaisesRegex(ConsentSimulationError, "^simulation_clock_regressed$"):
            sandbox.owner(A).lookup(CHAT, REMIND)

    def test_audit_is_bounded_scoped_and_does_not_echo_inputs(self):
        with self.open() as sandbox:
            first, second = sandbox.owner(A), sandbox.owner(B)
            second.grant(CHAT, REMIND, ttl_seconds=200, event_id="sim-event-999")
            for index in range(1, 4):
                first.grant(CHAT, REMIND, ttl_seconds=200, event_id=f"sim-event-{index * 2}")
                first.revoke(CHAT, REMIND, event_id=f"sim-event-{index * 2 + 1}")
            audit = first.audit(CHAT, REMIND, limit=2)
            self.assertTrue(audit["truncated"])
            self.assertEqual([row["transition"] for row in audit["items"]], ["granted", "revoked"])
            self.assertEqual([row["generation"] for row in audit["items"]], [3, 3])
            for forbidden in ("seq", "receipt", B, "sim-event-"):
                self.assertNotIn(forbidden, json.dumps(audit))
            audit["items"][0]["transition"] = "edited"
            self.assertEqual(first.audit(CHAT, REMIND, limit=2)["items"][0]["transition"], "granted")

    def test_failed_audit_rolls_back_state_and_receipt(self):
        with self.open() as sandbox:
            owner = sandbox.owner(A)
            sandbox._db.execute(
                "CREATE TRIGGER test_abort_audit BEFORE INSERT ON simulated_consent_events "
                "BEGIN SELECT RAISE(ABORT, 'fixture failure'); END",
            )
            with self.assertRaisesRegex(ConsentSimulationError, "^simulation_storage_unavailable$"):
                owner.grant(CHAT, REMIND, ttl_seconds=10, event_id="sim-event-1")
            self.assertEqual(owner.lookup(CHAT, REMIND)["state"], "missing")
            self.assertEqual(owner.audit(CHAT, REMIND)["items"], [])
            sandbox._db.execute("DROP TRIGGER test_abort_audit")
            admitted = owner.grant(CHAT, REMIND, ttl_seconds=10, event_id="sim-event-1")
            self.assertEqual((admitted["changed"], admitted["replayed"]), (True, False))
            sandbox._db.execute(
                "CREATE TRIGGER test_abort_audit BEFORE INSERT ON simulated_consent_events "
                "WHEN NEW.transition='revoked' BEGIN SELECT RAISE(ABORT, 'fixture failure'); END",
            )
            with self.assertRaisesRegex(ConsentSimulationError, "^simulation_storage_unavailable$"):
                owner.revoke(CHAT, REMIND, event_id="sim-event-2")
            self.assertEqual(owner.lookup(CHAT, REMIND)["state"], "granted")
            self.assertEqual(len(owner.audit(CHAT, REMIND)["items"]), 1)
            sandbox._db.execute("DROP TRIGGER test_abort_audit")
            revoked = owner.revoke(CHAT, REMIND, event_id="sim-event-2")
            self.assertEqual((revoked["state"], revoked["replayed"]), ("revoked", False))

    def test_refuses_unrelated_database_without_writing_to_it(self):
        database = self.path / SIMULATION_FILENAME
        other = sqlite3.connect(database)
        try:
            other.execute("CREATE TABLE unrelated (value TEXT)")
            other.execute("INSERT INTO unrelated VALUES ('untouched')")
            other.commit()
        finally:
            other.close()
        before = database.read_bytes()
        with self.assertRaisesRegex(ConsentSimulationError, "^not_a_simulation_database$"):
            self.open()
        self.assertEqual(database.read_bytes(), before)

    def test_refuses_a_symlink_at_the_fixture_database_path(self):
        target = self.path / "untouched.sqlite3"
        target.write_bytes(b"unchanged")
        (self.path / SIMULATION_FILENAME).symlink_to(target)
        with self.assertRaisesRegex(ConsentSimulationError, "^invalid_simulation_directory$"):
            self.open()
        self.assertEqual(target.read_bytes(), b"unchanged")


if __name__ == "__main__":
    unittest.main()
