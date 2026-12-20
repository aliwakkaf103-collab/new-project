"""Fictional canary tests for wave5-5 people.list privacy. Stdlib only."""
import json
import unittest

from rex.people_list_privacy import (
    AUDIENCE_MODEL,
    AUDIENCE_OWNER,
    execute_people_list,
    project_people_list_model,
)

CANARIES = [
    "CANARY-NAME-7f3a", "CANARY-ALIAS-91bc", "canary-phone-0555000111",
    "canary@example.invalid", "CANARY-NOTES-44dd", "person-id-canary-1",
    "user-id-canary-9", "2026-01-02T03:04:05",
]


def rows():
    base = [
        {"id": "person-id-canary-1", "user_id": "user-id-canary-9",
         "name": "CANARY-NAME-7f3a", "aliases": ["CANARY-ALIAS-91bc"],
         "phone": "canary-phone-0555000111", "email": "canary@example.invalid",
         "notes": "CANARY-NOTES-44dd", "relationship": "neighbour",
         "created_at": "2026-01-02T03:04:05",
         "updated_at": "2026-01-02T03:04:05"},
    ]
    base += [
        {"id": f"fictional-{i}", "name": f"شخص خيالي {i}", "aliases": [],
         "relationship": "family", "created_at": 1, "updated_at": 2}
        for i in range(4)
    ]
    base.append(
        {"id": "fictional-sensitive", "name": "شخص خيالي حساس",
         "aliases": ["لقب خيالي"], "relationship": "friend",
         "categories": ["health"], "created_at": 1, "updated_at": 2})
    return base


class PeopleListPrivacyTests(unittest.TestCase):
    def test_model_projection_has_no_canaries_or_rows(self):
        payload = project_people_list_model(rows(), limit=20)
        blob = json.dumps(payload, ensure_ascii=False)
        for canary in CANARIES:
            self.assertNotIn(canary, blob)
        self.assertEqual(payload["items"], [])
        self.assertFalse(payload["identifying_text_included"])
        self.assertNotIn("total", payload)  # bucketed only
        self.assertEqual(payload["total_bucket"], "6-20")  # 6 fictional rows

    def test_query_is_not_an_existence_oracle(self):
        hit = execute_people_list(rows(), audience=AUDIENCE_MODEL,
                                  query="CANARY-NAME-7f3a")
        miss = execute_people_list(rows(), audience=AUDIENCE_MODEL,
                                   query="شخص غير موجود أبدًا")
        empty = execute_people_list(rows(), audience=AUDIENCE_MODEL, query="")
        self.assertEqual(hit, miss)
        self.assertEqual(hit, empty)

    def test_small_cell_suppression(self):
        payload = project_people_list_model(rows())
        # 1 neighbour + sensitive friend excluded -> merged into other;
        # family cell of 4 stays, bucketed.
        self.assertEqual(payload["relationship_buckets"],
                         {"family": "3-5", "other": "1-2"})

    def test_default_and_unknown_audience_fail_closed_to_model(self):
        for kwargs in ({}, {"audience": "external"}, {"audience": ""}):
            payload = execute_people_list(rows(), query="CANARY", **kwargs)
            self.assertEqual(payload["audience"], AUDIENCE_MODEL)
            self.assertNotIn("CANARY-NAME-7f3a",
                             json.dumps(payload, ensure_ascii=False))

    def test_owner_shape_unchanged_and_query_local(self):
        payload = execute_people_list(rows(), audience=AUDIENCE_OWNER,
                                      query="canary-alias-91bc")
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["items"][0]["name"], "CANARY-NAME-7f3a")
        self.assertEqual(payload["items"][0]["aliases"],
                         ["CANARY-ALIAS-91bc"])

    def test_limit_clamped_and_truncated_flag(self):
        many = [{"id": str(i), "name": f"خيالي {i}", "aliases": []}
                for i in range(60)]
        payload = project_people_list_model(many, limit=999)
        self.assertTrue(payload["truncated"])
        self.assertEqual(payload["total_bucket"], "21+")


if __name__ == "__main__":
    unittest.main()
