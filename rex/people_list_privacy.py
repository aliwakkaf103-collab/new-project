"""Rex people.list model-visibility fix prep (wave5-5, 2026-12-21).

Local-only preparation against main b73dd2e; NOT wired, pushed or merged.

Problem (flagged in wave3-6): ``people.list`` is in READ_ONLY_TOOLS and
TOOL_DEFINITIONS, the Syrian model prompt tells the model to propose it
for "who is registered / what are X's aliases", and the executor returns
``id + name + aliases + created_at + updated_at``. Any tool-result loop
to an external model therefore carries identifying text. The ``query``
argument is additionally an existence oracle: query a guessed name and
``total`` confirms whether that person is registered.

Fix shape (allowlist projection, never scrubbing; wave2-8 rules):

- Owner audience (authenticated UI/REST only): unchanged local shape
  (id/name/aliases/dates), query honoured locally.
- Model audience (default, fail-closed): counts only. No names, aliases,
  ids, exact dates, exact totals, or per-person rows at all in this
  slice, because execute_local_tool has no device key / provider /
  purpose plumbing for scoped ``person_ref`` values (wave3-6). When that
  plumbing lands, model_safe rows from people_privacy.project_person may
  replace counts; identifying text still never projects.
- ``query`` is ignored for the model audience: the result is byte-for-
  byte identical whatever name is queried, so it cannot confirm or deny
  that a person is registered.
- Relationship cells smaller than MIN_CELL merge into ``other`` and every
  count is bucketed, so "my one neighbour" cannot re-identify.
- Sensitive-category rows contribute only to the bucketed total; they
  are never singled out (no withheld/sensitive count is emitted).
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Iterable

MIN_CELL = 3
MAX_LIMIT = 50
RELATIONSHIP_VOCAB = frozenset({
    "family", "friend", "colleague", "neighbour", "service", "other",
})
SENSITIVE_CATEGORIES = frozenset({
    "health", "religion", "politics", "ethnicity", "sexuality",
    "finances", "exact_location", "contact", "credentials", "minors",
})

AUDIENCE_OWNER = "owner"
AUDIENCE_MODEL = "model"


def bucket_count(n: int) -> str:
    if n <= 0:
        return "0"
    if n <= 2:
        return "1-2"
    if n <= 5:
        return "3-5"
    if n <= 20:
        return "6-20"
    return "21+"


def _relationship(row: dict) -> str:
    rel = row.get("relationship")
    return rel if rel in RELATIONSHIP_VOCAB else "other"


def _is_sensitive(row: dict) -> bool:
    return bool(set(row.get("categories") or []) & SENSITIVE_CATEGORIES)


def project_people_list_model(rows: Iterable[dict], *, limit: int = 20) -> dict:
    """Counts-only model-bound projection. No query parameter exists.

    Deliberately takes no query/selector: a model-supplied name must not
    influence the result in any way (existence-oracle defence).
    """
    rows = [r for r in rows if isinstance(r, dict)]
    limit = max(1, min(int(limit or 20), MAX_LIMIT))
    visible = [r for r in rows if not _is_sensitive(r)]
    cells = Counter(_relationship(r) for r in visible)
    merged: Counter = Counter()
    for rel, count in cells.items():
        merged[rel if count >= MIN_CELL else "other"] += count
    return {
        "items": [],
        "total_bucket": bucket_count(len(rows)),
        "relationship_buckets": {
            rel: bucket_count(count) for rel, count in sorted(merged.items())
        },
        "with_aliases_bucket": bucket_count(
            sum(1 for r in visible if r.get("aliases"))),
        "truncated": len(rows) > limit,
        "audience": AUDIENCE_MODEL,
        "identifying_text_included": False,
        "live": False,
        "external_delivery": False,
        "citation_scope": "owner_only",
    }


def project_people_list_owner(rows: Iterable[dict], *, query: str = "",
                              limit: int = 20,
                              normalise=None) -> dict:
    """Owner-session shape: today's local result, query honoured locally.

    Must only be rendered to the authenticated owner (UI/REST). Never
    place this dict in model context, briefs, or retained results.
    """
    rows = [r for r in rows if isinstance(r, dict)]
    limit = max(1, min(int(limit or 20), MAX_LIMIT))
    if query:
        norm = normalise or (lambda s: " ".join(str(s).casefold().split()))
        wanted = norm(query)
        rows = [
            r for r in rows
            if wanted in norm(r.get("name", ""))
            or any(wanted in norm(a) for a in (r.get("aliases") or []))
        ]
    return {
        "items": [
            {
                "id": r["id"], "name": r["name"],
                "aliases": list(r.get("aliases") or [])[:20],
                "created_at": r.get("created_at"),
                "updated_at": r.get("updated_at"),
            }
            for r in rows[:limit]
        ],
        "total": len(rows),
        "truncated": len(rows) > limit,
        "audience": AUDIENCE_OWNER,
        "live": False,
        "external_delivery": False,
        "citation_scope": "owner_only",
    }


def execute_people_list(rows: Iterable[dict], *, audience: str = AUDIENCE_MODEL,
                        query: str = "", limit: int = 20,
                        normalise=None) -> dict[str, Any]:
    """Audience-split executor. Unknown audience fails closed to model.

    Default is model: every existing caller that does not explicitly opt
    into owner (authenticated route only) gets the counts-only shape,
    and its query is dropped before projection.
    """
    if audience == AUDIENCE_OWNER:
        return project_people_list_owner(
            rows, query=query, limit=limit, normalise=normalise)
    return project_people_list_model(rows, limit=limit)
