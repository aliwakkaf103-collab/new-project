"""Synthetic acceptance cases for the in-process Google simulator; no HTTP client."""
from __future__ import annotations

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from rex.google_simulator import (
    CALENDAR_EVENTS,
    CALENDAR_FREEBUSY,
    CALENDAR_LIST,
    DRIVE_METADATA,
    GMAIL_METADATA,
    MARKER,
    MAX_PAGES,
    GoogleSimulator,
    GoogleSimulatorHarness,
)

WEEKEND = {"start": "2026-12-18T00:00Z", "end": "2026-12-21T00:00Z"}
BERLIN = {"start": "2026-10-25T00:00Z", "end": "2026-10-26T00:00Z"}
MAIL_LIST = "gmail.messages.list"
MAIL_GET = "gmail.messages.get_metadata"
DRIVE_LIST = "drive.files.list"
DRIVE_GET = "drive.files.get_metadata"
CAL_LIST = "calendar.calendarlist.list"
EVENT_LIST = "calendar.events.list"
EVENT_GET = "calendar.events.get"
FREEBUSY = "calendar.freebusy.query"


class GoogleSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.harness = GoogleSimulatorHarness()
        self.a = self.harness.reader("tenant-a")
        self.b = self.harness.reader("tenant-b")

    def mail(self, reader=None, **options):
        reader = self.a if reader is None else reader
        return reader.read("gmail", MAIL_LIST, GMAIL_METADATA, **options)

    def drive(self, reader=None, **options):
        reader = self.a if reader is None else reader
        return reader.read("drive", DRIVE_LIST, DRIVE_METADATA, **options)

    def busy(self, calendar_ids, **window):
        return self.a.read("calendar", FREEBUSY, CALENDAR_FREEBUSY, calendar_ids=calendar_ids, **window)

    def assert_no_items(self, result, status, reason, code, *, last_complete_at=None):
        self.assertEqual((result["status"], result["reason"], result["code"]), (status, reason, code))
        self.assertEqual(result["completeness"], "unavailable")
        self.assertEqual(result["items"], [])
        self.assertIsNone(result["next_page"])
        self.assertEqual(result["last_complete_at"], last_complete_at)
        self.assertNotIn("unread", result)
        self.assertEqual(result["label"], MARKER)
        self.assertFalse(result["live"])

    def test_default_disabled_even_for_valid_local_read(self):
        with patch("rex.google_simulator.fixtures") as loader:
            result = self.mail(GoogleSimulator(), all_pages=True)
            loader.assert_not_called()
        self.assert_no_items(result, "disabled", "disabled", 403)
        for key in ("oauth_enabled", "network_enabled", "real_account_connections"):
            self.assertIs(result[key], False)
        self.assertTrue(result["read_only"])
        self.assertIn("ما ربطنا", result["warning"])

    def test_exact_scope_for_every_allowed_operation(self):
        cases = (
            ("gmail", "gmail.labels.list", GMAIL_METADATA, {}),
            ("gmail", MAIL_LIST, GMAIL_METADATA, {"all_pages": True}),
            ("gmail", MAIL_GET, GMAIL_METADATA, {"id": "msg-1"}),
            ("calendar", CAL_LIST, CALENDAR_LIST, {"all_pages": True}),
            ("calendar", EVENT_LIST, CALENDAR_EVENTS, {"calendar_id": "work", **WEEKEND}),
            ("calendar", EVENT_GET, CALENDAR_EVENTS, {"calendar_id": "work", "id": "evt-1"}),
            ("calendar", FREEBUSY, CALENDAR_FREEBUSY, {"calendar_ids": ["work"], **WEEKEND}),
            ("drive", DRIVE_LIST, DRIVE_METADATA, {"all_pages": True}),
            ("drive", DRIVE_GET, DRIVE_METADATA, {"id": "file-1"}),
        )
        for service, op, scope, options in cases:
            with self.subTest(op=op):
                result = self.a.read(service, op, scope, **options)
                self.assertIn(result["status"], {"complete", "partial"})
                self.assertEqual(result["label"], MARKER)
                self.assertTrue(result["data_only"])
                for wrong in (None, "", scope + " " + DRIVE_METADATA, CALENDAR_LIST if scope != CALENDAR_LIST else CALENDAR_EVENTS):
                    self.assert_no_items(self.a.read(service, op, wrong, **options), "rejected", "scope_denied", 403)

    def test_broad_scopes_and_writes_are_rejected(self):
        for service, op in (("gmail", MAIL_LIST), ("calendar", EVENT_LIST), ("drive", DRIVE_LIST)):
            result = self.a.read(service, op, f"https://www.googleapis.com/auth/{service}.readonly")
            self.assert_no_items(result, "rejected", "scope_denied", 403)
        for service, op, scope in (
            ("gmail", "gmail.send", GMAIL_METADATA),
            ("gmail", "gmail.messages.get_full", GMAIL_METADATA),
            ("gmail", "gmail.attachments.get", GMAIL_METADATA),
            ("drive", "drive.files.download", DRIVE_METADATA),
            ("drive", "drive.files.export", DRIVE_METADATA),
            ("drive", "drive.files.share", DRIVE_METADATA),
            ("calendar", "calendar.events.insert", CALENDAR_EVENTS),
            ("calendar", "calendar.events.rsvp", CALENDAR_EVENTS),
            ("gmail", EVENT_GET, CALENDAR_EVENTS),
            ("docs", "docs.documents.get", DRIVE_METADATA),
        ):
            self.assert_no_items(self.a.read(service, op, scope), "rejected", "unknown_operation", 403)

    def test_invalid_input_fails_closed_without_echo(self):
        for params in (
            {"tenant": "tenant-b"}, {"headers": {"x": "canary"}}, {"q": "INBOX"}, {"page_size": True},
            {"page_size": 11}, {"page_size": 0}, {"subject": "hey\u202e"}, {"subject": []},
            {"start": "2026-12-18T00:00:00"},
            {"start": "2026-12-01T00:00Z", "end": "2026-12-18T00:00Z"}, {"all_pages": "yes"},
        ):
            with self.subTest(keys=tuple(params)):
                self.assert_no_items(self.mail(**params), "rejected", "bad_input", 422)
        self.assert_no_items(self.mail(page="PAGE-CANARY"), "rejected", "page_invalid", 403)
        self.assert_no_items(self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-1", alt="media"),
                             "rejected", "bad_input", 422)
        self.assert_no_items(self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1", format="full"),
                             "rejected", "bad_input", 422)

    def test_metadata_filters_count_only_the_confirmed_scope(self):
        result = self.mail(all_pages=True, label="UNREAD", **WEEKEND)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["unread"], {"value": 2, "kind": "exact_in_scope"})
        self.assertEqual(result["coverage"]["label"], "unread")
        self.assertTrue(result["coverage"]["tenant_bound"])
        self.assertNotIn("tenant", result["coverage"])
        self.assertTrue(result["coverage"]["visible_only"])
        self.assertEqual({row["id"] for row in result["items"]}, {"msg-1", "msg-3"})
        self.assertTrue(all(item.keys() == {"id", "thread_id"} for item in result["items"]))
        details = [self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id=row["id"])["items"][0]
                   for row in result["items"]]
        self.assertIn("بكرا", details[0]["subject"])
        self.assertNotIn("\u202e", details[1]["subject"])
        text = json.dumps(details, ensure_ascii=False)
        for marker in ("PAYLOAD-CANARY", "RAW-CANARY", "attachment-canary", "html", "snippet"):
            self.assertNotIn(marker, text)
        self.assertEqual(len(self.mail(subject="منراجع", all_pages=True)["items"]), 1)
        self.assertEqual(len(self.mail(sender="@example.invalid", all_pages=True)["items"]), 3)

    def test_genuinely_empty_mailbox_is_distinct_from_unavailable(self):
        empty = self.mail(self.b, all_pages=True)
        self.assertEqual((empty["status"], empty["items"]), ("complete", []))
        self.assertEqual(empty["unread"], {"value": 0, "kind": "exact_in_scope"})
        self.harness.script("tenant-b", MAIL_LIST, "unavailable")
        result = self.mail(self.b, all_pages=True)
        self.assert_no_items(result, "unavailable", "unavailable", 503, last_complete_at=empty["last_complete_at"])
        self.assertEqual(result["status_label"], "غير متاحة")

    def test_zero_verified_items_from_fault_are_unavailable_not_partial(self):
        complete = self.mail(self.b, all_pages=True)
        self.assertEqual((complete["status"], complete["items"]), ("complete", []))
        self.assertEqual(complete["unread"], {"value": 0, "kind": "exact_in_scope"})
        self.harness.script("tenant-b", MAIL_LIST, "partial")
        fault = self.mail(self.b, all_pages=True)
        self.assert_no_items(fault, "unavailable", "partial", 503, last_complete_at=complete["last_complete_at"])
        self.assertEqual(fault["status_label"], "غير متاحة")
        self.assertNotIn("قدرنا نقرأ جزء", fault["warning"])

        self.harness.script("tenant-a", FREEBUSY, "partial")
        fault = self.busy(["work"], **WEEKEND)
        self.assert_no_items(fault, "unavailable", "availability_partial", 503)
        self.assertEqual(fault["status_label"], "غير متاحة")

        self.harness.script("tenant-a", MAIL_LIST, "partial")
        fault = self.mail(all_pages=True)
        self.assertEqual((fault["status"], fault["status_label"], len(fault["items"])), ("partial", "جزئية", 1))

    def test_no_account_discovery_and_same_ids_have_tenant_specific_records(self):
        with self.assertRaises(ValueError):
            self.harness.reader("real-address@example.invalid")
        first = self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-1")["items"][0]
        second = self.b.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-1")["items"][0]
        self.assertEqual(first["id"], second["id"])
        self.assertNotEqual(first["name"], second["name"])
        inaccessible = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-4")
        missing = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-missing")
        foreign = self.b.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1")
        self.assertEqual(inaccessible, missing)
        self.assertEqual(missing, foreign)
        self.assert_no_items(inaccessible, "rejected", "not_visible", 404)

    def test_scope_match_does_not_create_a_right(self):
        denied = self.b.read("calendar", FREEBUSY, CALENDAR_FREEBUSY, calendar_ids=["work"], **WEEKEND)
        self.assert_no_items(denied, "rejected", "scope_denied", 403)
        result = self.b.read("calendar", EVENT_LIST, CALENDAR_EVENTS, calendar_id="work", **WEEKEND)
        self.assertEqual(result["status"], "complete")

    def test_expiry_uses_synthetic_clock_and_reset_is_deterministic(self):
        initial = self.mail(all_pages=True)
        self.harness.advance(seconds=7 * 86400 - 1)
        self.assertEqual(self.mail(all_pages=True)["status"], "complete")
        self.harness.advance(seconds=1)
        self.assert_no_items(self.mail(all_pages=True), "rejected", "expired", 401)
        self.harness.reset()
        self.assertEqual(self.harness.audit(), ())
        self.assertEqual(self.mail(all_pages=True), initial)
        other = GoogleSimulatorHarness(seed=123).reader("tenant-a")
        original = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-2")
        different = other.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-2")
        self.assertNotEqual(original["items"], different["items"])

    def test_paging_never_claims_a_slice_is_complete_and_handles_are_bound(self):
        first = self.mail(page_size=1)
        self.assertEqual((first["status"], first["status_label"]), ("partial", "جزئية"))
        self.assertIsNone(first["last_complete_at"])
        self.assertEqual(first["unread"], {"value": 1, "kind": "verified_lower_bound"})
        page = first["next_page"]
        self.assertIsNotNone(page)
        for reader, extra in ((self.b, {}), (self.a, {"subject": "demo"})):
            self.assert_no_items(self.mail(reader, page_size=1, page=page, **extra), "rejected", "page_invalid", 403)
        other_run = GoogleSimulatorHarness().reader("tenant-a")
        self.assert_no_items(self.mail(other_run, page_size=1, page=page), "rejected", "page_invalid", 403)
        second = self.mail(page_size=1, page=page)
        self.assertEqual(second["items"][0]["id"], "msg-2")
        third = self.mail(page_size=1, page=second["next_page"])
        self.assertEqual((third["status"], third["next_page"]), ("partial", None))
        all_rows = self.mail(page_size=1, all_pages=True)
        self.assertEqual((all_rows["status"], len(all_rows["items"])), ("complete", 3))
        self.harness.reset()
        self.assert_no_items(self.mail(page_size=1, page=page), "rejected", "page_invalid", 403)

    def test_cursor_rejected_after_state_change_and_gone_record_not_disclosed(self):
        first = self.mail(page_size=1)
        self.harness.remove("tenant-a", "messages", "msg-1")
        self.assert_no_items(self.mail(page_size=1, page=first["next_page"]), "unavailable", "stale", 410)
        missing = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1")
        self.assert_no_items(missing, "rejected", "not_visible", 404)
        short = self.mail(page_size=1, all_pages=True)
        self.assertEqual(short["unread"], {"value": 1, "kind": "exact_in_scope"})

    def test_mid_walk_revocation_discards_earlier_items_and_success_marker(self):
        self.harness.script("tenant-a", MAIL_LIST, "ok", "revoke")
        self.assert_no_items(self.mail(page_size=1, all_pages=True), "rejected", "scope_denied", 403)
        self.assert_no_items(self.mail(), "rejected", "scope_denied", 403)
        self.assertEqual(self.mail(self.b, all_pages=True)["status"], "complete")
        self.assertEqual([row["reason"] for row in self.harness.audit()][:2], ["page", "scope_denied"])

    def test_mid_walk_expiry_discards_items_instead_of_returning_partial(self):
        self.harness.script("tenant-a", MAIL_LIST, "ok", "expire")
        self.assert_no_items(self.mail(page_size=1, all_pages=True), "rejected", "expired", 401)
        self.assert_no_items(self.drive(all_pages=True), "rejected", "expired", 401)
        self.harness.reset()
        self.assertEqual(self.mail(all_pages=True)["status"], "complete")

    def test_foreign_row_discards_already_collected_items(self):
        self.harness.script("tenant-a", MAIL_LIST, "ok", "foreign_row")
        self.assert_no_items(self.mail(page_size=1, all_pages=True), "rejected", "isolation", 403)
        self.harness.script("tenant-b", DRIVE_LIST, "foreign_row")
        self.assert_no_items(self.drive(self.b, all_pages=True), "rejected", "isolation", 403)

    def test_partial_failure_does_not_advance_last_complete_or_retry(self):
        previous = self.mail(all_pages=True)["last_complete_at"]
        self.harness.advance(seconds=10)
        self.harness.script("tenant-a", MAIL_LIST, "ok", "rate_limit", "unavailable")
        result = self.mail(page_size=1, all_pages=True)
        self.assertEqual((result["status"], result["status_label"], result["code"], result["retry_after"]),
                         ("partial", "جزئية", 429, 60))
        self.assertIn("جزء", result["warning"])
        self.assertEqual(len(result["items"]), 1)
        self.assertIsNone(result["next_page"])
        self.assertEqual(result["last_complete_at"], previous)
        self.assert_no_items(self.mail(), "unavailable", "unavailable", 503, last_complete_at=previous)

    def test_fault_matrix_distinguishes_quota_gone_and_rate_limit(self):
        for reason, code in (("quota", 403), ("gone", 404), ("rate_limit", 429), ("unavailable", 503)):
            self.harness.script("tenant-a", MAIL_GET, reason)
            result = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1")
            self.assert_no_items(result, "unavailable", reason, code)
            self.assertEqual(result["retry_after"], 60 if reason == "rate_limit" else None)
        self.harness.script("tenant-a", MAIL_LIST, "partial")
        result = self.mail(all_pages=True)
        self.assertEqual((result["status"], result["last_complete_at"], len(result["items"])), ("partial", None, 1))

    def test_repeated_pages_deduplicated_and_loops_stopped(self):
        self.harness.script("tenant-a", MAIL_LIST, "ok", "duplicate")
        complete = self.mail(page_size=1, all_pages=True)
        self.assertEqual(complete["unread"], {"value": 2, "kind": "exact_in_scope"})
        self.assertEqual(len(complete["items"]), 3)
        self.harness.script("tenant-a", MAIL_LIST, "ok", "page_loop")
        result = self.mail(page_size=1, all_pages=True)
        self.assertEqual((result["status"], result["reason"], len(result["items"])), ("partial", "page_loop", 1))
        first = self.mail(page_size=1)
        self.harness.script("tenant-a", MAIL_LIST, "page_loop")
        single = self.mail(page_size=1, page=first["next_page"])
        self.assert_no_items(single, "unavailable", "page_loop", 503,
                             last_complete_at=complete["last_complete_at"])

    def test_page_ceiling_is_not_a_false_complete(self):
        result = self.drive(parent_id="bulk", page_size=1, all_pages=True)
        self.assertEqual((result["status"], result["reason"], len(result["items"])), ("partial", "page_limit", MAX_PAGES))
        self.assertIsNone(result["last_complete_at"])
        self.assertIsNone(result["next_page"])
        self.assertEqual(self.drive(parent_id="bulk", all_pages=True)["status"], "complete")

    def test_simulated_sync_expiry_rebuilds_only_a_bounded_listing(self):
        self.harness.script("tenant-a", MAIL_LIST, "expired_sync")
        result = self.mail(all_pages=True)
        self.assertTrue(result["rebuilt"])
        self.assertEqual((result["status"], result["reason"]), ("complete", "rebuilt"))
        self.assertIn("أُعيد بناء", result["warning"])
        self.assertEqual(result["coverage"]["start"], "2026-12-11T09:00:00+00:00")
        self.assertEqual(result["coverage"]["end"], "2026-12-18T09:00:00+00:00")
        for op, service, scope, options in (
            (EVENT_LIST, "calendar", CALENDAR_EVENTS, {"calendar_id": "work", **WEEKEND}),
            (DRIVE_LIST, "drive", DRIVE_METADATA, WEEKEND),
        ):
            self.harness.script("tenant-a", op, "expired_sync")
            result = self.a.read(service, op, scope, all_pages=True, **options)
            self.assertTrue(result["rebuilt"])
            self.assertEqual(result["coverage"]["start"], "2026-12-18T00:00:00+00:00")
        self.harness.reset()
        self.harness.script("tenant-a", MAIL_LIST, "expired_sync", "partial")
        partial = self.mail(all_pages=True)
        self.assertEqual((partial["rebuilt"], partial["status"], partial["last_complete_at"]), (False, "partial", None))
        self.harness.script("tenant-a", MAIL_LIST, "expired_sync", "revoke")
        self.assert_no_items(self.mail(all_pages=True), "rejected", "scope_denied", 403)

    def test_calendar_metadata_recurrence_and_time_kinds(self):
        result = self.a.read("calendar", CAL_LIST, CALENDAR_LIST, all_pages=True)
        self.assertEqual({row["id"] for row in result["items"]}, {"work", "family"})
        self.assertFalse(result["coverage"]["include_shared"])
        shared = self.a.read("calendar", CAL_LIST, CALENDAR_LIST, all_pages=True, include_shared=True)
        self.assertEqual({row["id"] for row in shared["items"]}, {"work", "family", "shared"})
        self.assertTrue(shared["coverage"]["include_shared"])
        work = self.a.read("calendar", EVENT_LIST, CALENDAR_EVENTS, all_pages=True, calendar_id="work", **WEEKEND)
        moved = [item for item in work["items"] if item.get("occurrence_id") == "occurrence-1"]
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0]["start"], "2026-12-19T15:00:00+03:00")
        self.assertIn("cancelled", {item["status"] for item in work["items"]})
        family = self.a.read("calendar", EVENT_LIST, CALENDAR_EVENTS, calendar_id="family", **WEEKEND)
        by_type = {item["time_kind"]: item for item in family["items"]}
        self.assertTrue(by_type["date"]["all_day"])
        self.assertEqual(by_type["date"]["start"], "2026-12-18")
        self.assertIsNone(by_type["floating"]["timezone"])
        self.assert_no_items(self.a.read("calendar", EVENT_LIST, CALENDAR_EVENTS, calendar_id="shared", **BERLIN),
                             "rejected", "not_visible", 404)
        ambiguous = self.a.read("calendar", EVENT_LIST, CALENDAR_EVENTS, calendar_id="shared",
                                include_shared=True, **BERLIN)["items"][0]
        self.assertEqual(ambiguous["possible_offsets"], ["+02:00", "+01:00"])
        encoded = json.dumps(work)
        self.assertNotIn("DESCRIPTION-CANARY", encoded)
        self.assertNotIn("attendees", encoded)

    def test_freebusy_shows_no_titles_and_does_not_claim_free_if_uncertain(self):
        result = self.busy(["work", "family"], **WEEKEND)
        by_calendar = {item["calendar_id"]: item for item in result["items"]}
        self.assertEqual((result["status"], result["reason"]), ("partial", "availability_partial"))
        self.assertEqual(by_calendar["family"]["completeness"], "partial")
        self.assertEqual(by_calendar["work"]["completeness"], "complete")
        self.assertEqual(len(by_calendar["work"]["busy"]), 2)  # Cancelled occurrence is not busy.
        self.assertNotIn("title", json.dumps(result))
        self.assert_no_items(self.busy(["shared"], **BERLIN), "rejected", "not_visible", 404)
        ambiguous = self.busy(["shared"], include_shared=True, **BERLIN)
        self.assertEqual(ambiguous["status"], "partial")
        self.assertEqual(ambiguous["items"][0]["busy"], [])
        self.assert_no_items(self.busy(["work", "private"], **WEEKEND), "rejected", "not_visible", 404)
        self.harness.remove("tenant-a", "calendars", "shared")
        self.assert_no_items(self.busy(["work", "shared"], **WEEKEND), "rejected", "not_visible", 404)

    def test_drive_search_folder_and_no_content(self):
        ordinary = self.drive(all_pages=True)
        self.assertFalse(ordinary["coverage"]["include_shared"])
        self.assertNotIn("file-shared", {item["id"] for item in ordinary["items"]})
        shared = self.drive(all_pages=True, include_shared=True, name="مشترك")
        self.assertTrue(shared["coverage"]["include_shared"])
        self.assertTrue(shared["items"][0]["shared"])
        self.assertNotIn("FILE-CONTENT-CANARY", json.dumps(shared))
        huge = self.drive(parent_id="drafts", all_pages=True)
        self.assertEqual(huge["items"][0]["size"], 10**10)
        self.assertEqual(huge["items"][0]["parent_id"], "drafts")
        self.assertEqual(huge["items"][0]["parent_visibility"], "confirmed")
        self.assert_no_items(self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-trash", include_shared=True),
                             "rejected", "not_visible", 404)
        self.harness.remove("tenant-a", "files", "drafts")
        orphan = self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-huge")
        self.assertIsNone(orphan["items"][0]["parent_id"])
        self.assertEqual(orphan["items"][0]["parent_visibility"], "unconfirmed")
        self.assert_no_items(self.drive(parent_id="drafts"), "rejected", "not_visible", 404)

    def test_drive_shared_visibility_revocation_keeps_fixture_and_metadata_scope(self):
        options = {"include_shared": True, "page_size": 2}
        page = self.drive(**options)
        while page["next_page"] is not None:
            before = page["next_page"]
            page = self.drive(page=before, **options)
            if any(item["id"] == "file-shared" for item in page["items"]):
                break
        else:
            self.fail("expected the collected cursor to lead to the shared file")
        detail = self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-shared", include_shared=True)
        self.assertEqual((detail["status"], detail["items"][0]["id"]), ("complete", "file-shared"))
        self.assert_no_items(self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-shared"),
                             "rejected", "not_visible", 404)
        fixture = deepcopy(self.harness._rows["tenant-a"]["files"])

        self.harness.revoke_file_visibility("tenant-a", "file-shared")

        self.assertEqual(self.harness._rows["tenant-a"]["files"], fixture)
        self.assert_no_items(self.drive(page=before, **options), "unavailable", "stale", 410)
        listed = self.drive(all_pages=True, include_shared=True)
        self.assertEqual(listed["status"], "complete")
        self.assertTrue(listed["coverage"]["include_shared"])
        identities = {item["id"] for item in listed["items"]}
        self.assertNotIn("file-shared", identities)
        self.assertIn("file-1", identities)
        self.assert_no_items(self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="file-shared", include_shared=True),
                             "rejected", "not_visible", 404)
        self.assert_no_items(self.drive(page=before, **options), "unavailable", "stale", 410,
                             last_complete_at=listed["last_complete_at"])

    def test_response_mutation_does_not_write_to_fixtures(self):
        snapshot = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1")
        result = self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1")
        result["items"][0]["subject"] = "changed"
        result["items"][0]["labels"].append("changed")
        result["coverage"]["filters"].append("changed")
        self.assertEqual(self.a.read("gmail", MAIL_GET, GMAIL_METADATA, id="msg-1"), snapshot)

    def test_shared_calendar_revocation_and_label_oracle(self):
        self.harness.revoke_calendar_visibility("tenant-a", "shared")
        listed = self.a.read("calendar", CAL_LIST, CALENDAR_LIST, all_pages=True, include_shared=True)
        self.assertEqual({row["id"] for row in listed["items"]}, {"work", "family"})
        self.assert_no_items(
            self.a.read("calendar", EVENT_LIST, CALENDAR_EVENTS, calendar_id="shared",
                        include_shared=True, **BERLIN), "rejected", "not_visible", 404)
        with self.assertRaises(ValueError):
            self.harness.revoke_calendar_visibility("tenant-a", "work")
        # Unknown label and known-but-empty label return the same shape.
        unknown = self.mail(all_pages=True, label="unrecognized", **WEEKEND)
        empty = self.mail(all_pages=True, label="work", **WEEKEND)
        for result in (unknown, empty):
            self.assertEqual((result["status"], result["items"]), ("complete", []))
            self.assertEqual(result["unread"], {"value": 0, "kind": "exact_in_scope"})
        self.assertEqual(
            {k: v for k, v in unknown.items() if k != "coverage"},
            {k: v for k, v in empty.items() if k != "coverage"})

    def test_audit_contains_only_known_codes_and_metadata(self):
        self.a.read("gmail", MAIL_LIST, "SCOPE-CANARY")
        self.a.read("gmail", "OP-CANARY", GMAIL_METADATA)
        self.mail(subject="QUERY-CANARY", all_pages=True)
        self.mail(page="PAGE-CANARY")
        self.a.read("drive", DRIVE_GET, DRIVE_METADATA, id="resource-canary")
        first, second, *rest = self.harness.audit()
        self.assertIsNone(first["scope"])
        self.assertEqual(second["operation"], "unknown")
        for row in (first, second, *rest):
            self.assertEqual(row.keys(), {"method", "tenant", "service", "operation", "scope", "reason", "at", "generation"})
            self.assertEqual(row["method"], "READ")
        self.assertNotIn("canary", json.dumps(self.harness.audit()).casefold())
        self.assertNotIn("QUERY-CANARY".casefold(), repr(self.harness._last).casefold())
        first["operation"] = "changed"
        self.assertEqual(self.harness.audit()[0]["operation"], MAIL_LIST)


if __name__ == "__main__":
    unittest.main()
