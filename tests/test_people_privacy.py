"""Canary leak tests, fictional data only. Run: python3 -m unittest -v"""
import json
import unittest

from people_privacy import (
    LOCAL_ONLY_TOOLS, PeoplePrivacyRefused, assert_registration_isolated,
    execute_people_detail_local, person_ref, project_person,
    screen_person_text,
)

KEY = b"fictional-device-key"
NOW = 1_800_000_000
# Unique canaries in every identifying/free-text field, incl. nested.
CANARIES = [
    "CANARY-NAME-7f3", "CANARY-ALIAS-9a1", "CANARY-PHONE-000111",
    "canary@example.invalid", "CANARY-NOTE-55", "CANARY-ID-42",
    "CANARY-ADDR-8", "CANARY-HANDLE-3",
]
RECORD = {
    "id": "CANARY-ID-42", "name": "CANARY-NAME-7f3",
    "aliases": ["CANARY-ALIAS-9a1"], "relationship": "friend",
    "categories": [], "memory_count": 7,
    "last_interaction_at": NOW - 3 * 86400, "created_at": NOW - 999999,
    "revision": 4, "notes": "CANARY-NOTE-55 CANARY-PHONE-000111",
    "phone": "CANARY-PHONE-000111", "email": "canary@example.invalid",
    "address": "CANARY-ADDR-8", "handle": "@CANARY-HANDLE-3",
    "user_id": "CANARY-USER-1",
}
KW = dict(key=KEY, user_id="u1", provider="groq", purpose="chat",
          epoch=1, now=NOW)


class CanaryTests(unittest.TestCase):
    def test_model_safe_leaks_no_canary(self):
        out = project_person(RECORD, tier="model_safe", **KW)
        blob = json.dumps(out, ensure_ascii=False)
        for canary in CANARIES + ["CANARY-USER-1"]:
            self.assertNotIn(canary, blob)
        self.assertEqual(set(out), {"person_ref", "relationship",
                                    "has_aliases", "memory_count_bucket",
                                    "last_interaction"})

    def test_local_tier_is_owner_view_only(self):
        out = project_person(RECORD, tier="local")
        self.assertEqual(out["name"], "CANARY-NAME-7f3")
        for leak in ("notes", "phone", "email", "address", "user_id"):
            self.assertNotIn(leak, out)

    def test_identifying_unreachable_even_with_consent_like_args(self):
        with self.assertRaises(PeoplePrivacyRefused):
            project_person(RECORD, tier="identifying", **KW)
        with self.assertRaises(TypeError):  # no consent parameter exists
            project_person(RECORD, tier="identifying", consent=object(), **KW)

    def test_unknown_tier_and_sensitive_fail_closed(self):
        with self.assertRaises(PeoplePrivacyRefused):
            project_person(RECORD, tier="everything", **KW)
        rec = dict(RECORD, categories=["health"])
        with self.assertRaises(PeoplePrivacyRefused):
            project_person(rec, tier="model_safe", **KW)

    def test_model_safe_requires_scope_and_key(self):
        with self.assertRaises(PeoplePrivacyRefused):
            project_person(RECORD, tier="model_safe", key=KEY, now=NOW)
        with self.assertRaises(PeoplePrivacyRefused):
            project_person(RECORD, tier="model_safe", **{**KW, "key": b""})

    def test_ref_unlinkable_and_small_cell_suppressed(self):
        a = person_ref(KEY, "u1", "p1", "groq", "chat", 1)
        self.assertNotEqual(a, person_ref(KEY, "u1", "p1", "other", "chat", 1))
        self.assertNotEqual(a, person_ref(KEY, "u1", "p1", "groq", "brief", 1))
        self.assertNotEqual(a, person_ref(KEY, "u1", "p1", "groq", "chat", 2))
        out = project_person(RECORD, tier="model_safe",
                             peer_category_counts={"friend": 1}, **KW)
        self.assertEqual(out["relationship"], "other")

    def test_contact_screening(self):
        for bad in ("شخص 0599 000 111", "a@b.invalid", "لقب @somehandle",
                    "+963 999 000 111"):
            with self.assertRaises(PeoplePrivacyRefused):
                screen_person_text(bad)
        self.assertEqual(screen_person_text("  شخص خيالي  "), "شخص خيالي")

    def test_local_executor_exact_and_fail_closed(self):
        rows = [RECORD, dict(RECORD, id="p2", name="آخر خيالي", aliases=[])]
        out = execute_people_detail_local(rows, "CANARY-ALIAS-9a1")
        self.assertEqual(out["person"]["id"], "CANARY-ID-42")
        self.assertFalse(out["external_delivery"])
        with self.assertRaises(PeoplePrivacyRefused):
            execute_people_detail_local(rows, "غير موجود")
        dup = [RECORD, dict(RECORD, id="p3")]
        with self.assertRaises(PeoplePrivacyRefused):
            execute_people_detail_local(dup, "CANARY-NAME-7f3")

    def test_registration_absent_from_model_sets(self):
        assert_registration_isolated(
            catalog_ids=["people.list", "memory.search"],
            read_only_tools={"people.list"},
            attach_tools={"memory.search", "file.search", "reminder.parse"},
            prompt_text="people.list memory.search")
        for leaked in (dict(catalog_ids=["people.detail"]),
                       dict(read_only_tools={"people.detail"}),
                       dict(attach_tools={"people.detail"}),
                       dict(prompt_text="use people.detail")):
            args = dict(catalog_ids=[], read_only_tools=set(),
                        attach_tools=set(), prompt_text="")
            args.update(leaked)
            with self.assertRaises(PeoplePrivacyRefused):
                assert_registration_isolated(**args)
        self.assertIn("people.detail", LOCAL_ONLY_TOOLS)


if __name__ == "__main__":
    unittest.main()
