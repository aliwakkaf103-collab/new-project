"""Rex people-privacy implementation prep (wave3-6, 2026-12-21).

Local-only preparation against main b73dd2e; NOT wired, pushed or merged.
Implements wave2-8 design gates 1-4 for the first shippable slice only:

- ``local`` tier: owner-session view (id/name/aliases/counts/revision).
- ``model_safe`` tier: allowlist de-identified projection.
- ``identifying`` tier: UNREACHABLE in this module. There is no consent
  type, no display-name projection path, and requesting the tier raises
  unconditionally. It may only arrive in a later reviewed bundle with a
  consent store + Arabic consent/approval UI (wave2-8 gate 5).

Registration contract: ``people.detail`` lives in LOCAL_ONLY_TOOLS, a
registry deliberately separate from rex.tools.TOOL_DEFINITIONS, so it is
absent from tool_catalog(), the model prompt (built from catalog/read
sets), READ_ONLY_TOOLS and LONG_TASK_ATTACH_TOOLS. normalize_tool_call()
rejects it as unknown_tool for model proposals; only an owner-session
route may call execute_people_detail_local() directly.
"""
from __future__ import annotations

import hashlib
import hmac
import re
from typing import Any, Iterable

TIER_LOCAL = "local"
TIER_MODEL_SAFE = "model_safe"
# Named only so requests fail closed with a clear reason; never projected.
TIER_IDENTIFYING = "identifying"
REACHABLE_TIERS = frozenset({TIER_LOCAL, TIER_MODEL_SAFE})

SENSITIVE_CATEGORIES = frozenset({
    "health", "religion", "politics", "ethnicity", "sexuality",
    "finances", "exact_location", "contact", "credentials", "minors",
})
RELATIONSHIP_VOCAB = frozenset({
    "family", "friend", "colleague", "neighbour", "service", "other",
})
MIN_CELL = 3
MAX_ALIASES = 20

# Separate registry: NOT merged into TOOL_DEFINITIONS / catalog / prompt.
LOCAL_ONLY_TOOLS = {
    "people.detail": {
        "title": "تفاصيل شخص محلي",
        "kind": "read",
        "audience": "owner_session_only",
        "description": (
            "عرض شخص واحد مسجل محليًا عند المستخدم (اسم وأسماء بديلة "
            "وعدّادات) داخل جلسته فقط؛ لا يظهر للنموذج ولا يُرفق "
            "بمهمة طويلة ولا يغادر الجهاز."
        ),
    },
}


class PeoplePrivacyRefused(Exception):
    """Fail-closed refusal: caller must keep the data local / not share."""


# --- contact-data screening (wave2-8 gate 4) -----------------------------
# A phone/email/handle typed as a name or alias must be refused at
# add/update time so it cannot ride local -> UI -> chat unscreened.
_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+\.[^\s@]+")
_PHONE_RE = re.compile(r"(?:\+?\d[\s\-().]*){7,}\d")
_HANDLE_RE = re.compile(r"(?:^|\s)@[A-Za-z0-9_]{3,}")


def screen_person_text(value: str) -> str:
    """Return stripped name/alias or raise if it looks like contact data."""
    if not isinstance(value, str) or not value.strip():
        raise PeoplePrivacyRefused("empty person text")
    text = value.strip()
    if len(text) > 120 or any(ord(c) < 32 for c in text):
        raise PeoplePrivacyRefused("invalid person text")
    if _EMAIL_RE.search(text) or _HANDLE_RE.search(text):
        raise PeoplePrivacyRefused("contact data not allowed in name/alias")
    digits = sum(c.isdigit() for c in text)
    if digits >= 7 and _PHONE_RE.search(text):
        raise PeoplePrivacyRefused("contact data not allowed in name/alias")
    return text


# --- projection -----------------------------------------------------------
def _bucket_count(n: int) -> str:
    if n <= 0:
        return "0"
    if n <= 2:
        return "1-2"
    if n <= 5:
        return "3-5"
    if n <= 20:
        return "6-20"
    return "21+"


def _bucket_recency(now: int, ts: int | None) -> str:
    if ts is None:
        return "unknown"
    days = max(0, (now - int(ts)) // 86400)
    if days <= 1:
        return "today"
    if days <= 7:
        return "this_week"
    if days <= 30:
        return "this_month"
    if days <= 180:
        return "this_half_year"
    return "older"


def person_ref(key: bytes, user_id: str, person_id: str, provider: str,
               purpose: str, epoch: int) -> str:
    """Opaque handle unlinkable across provider/purpose/epoch."""
    if not key:
        raise PeoplePrivacyRefused("device key required for person_ref")
    msg = f"{user_id}\x00{person_id}\x00{provider}\x00{purpose}\x00{epoch}".encode()
    return "person_" + hmac.new(key, msg, hashlib.sha256).hexdigest()[:16]


def project_person(record: dict, *, tier: str, key: bytes = b"",
                   user_id: str = "", provider: str = "", purpose: str = "",
                   epoch: int = 0, now: int = 0,
                   peer_category_counts: dict | None = None) -> dict:
    """Allowlist projection. Identifying tier is unreachable: always raises.

    Extra keyword arguments (e.g. a consent-like object smuggled by a
    caller) cannot enable it — there is no parameter that unlocks it.
    """
    if tier == TIER_IDENTIFYING:
        raise PeoplePrivacyRefused(
            "identifying tier unreachable: no consent store/UI in this slice")
    if tier == TIER_LOCAL:
        return {
            "id": record["id"],
            "name": record.get("name"),
            "aliases": list(record.get("aliases") or [])[:MAX_ALIASES],
            "relationship": record.get("relationship"),
            "memory_count": int(record.get("memory_count") or 0),
            "revision": int(record.get("revision") or 0),
        }
    if tier != TIER_MODEL_SAFE:
        raise PeoplePrivacyRefused(f"unknown tier {tier!r}")
    if set(record.get("categories") or []) & SENSITIVE_CATEGORIES:
        raise PeoplePrivacyRefused("sensitive category: stays local")
    if not (provider and purpose and user_id):
        raise PeoplePrivacyRefused("model_safe needs user/provider/purpose scope")
    relationship = record.get("relationship")
    if relationship not in RELATIONSHIP_VOCAB:
        relationship = "other"
    if peer_category_counts is not None and \
            peer_category_counts.get(relationship, 0) < MIN_CELL:
        relationship = "other"
    # Allowlist only: name/aliases/notes/contact/dates/raw id never project.
    return {
        "person_ref": person_ref(key, user_id, str(record["id"]),
                                 provider, purpose, epoch),
        "relationship": relationship,
        "has_aliases": bool(record.get("aliases")),
        "memory_count_bucket": _bucket_count(int(record.get("memory_count") or 0)),
        "last_interaction": _bucket_recency(now, record.get("last_interaction_at")),
    }


# --- local-only executor --------------------------------------------------
def _identity(text: str) -> str:
    return " ".join(str(text).casefold().split())


def execute_people_detail_local(rows: Iterable[dict], selector: str) -> dict:
    """Owner-session only: exactly one owned row by id or exact name/alias.

    ``rows`` must already be owner-scoped (store.list_people(user_id)).
    Ambiguous/missing fails closed; result is the local tier and must be
    rendered to the owner only — never retained in long-task results,
    briefs, or model context.
    """
    if not isinstance(selector, str) or not selector.strip():
        raise PeoplePrivacyRefused("selector required")
    wanted = _identity(selector)
    matches = [
        r for r in rows
        if r.get("id") == selector
        or _identity(str(r.get("name", ""))) == wanted
        or any(_identity(str(a)) == wanted for a in r.get("aliases") or [])
    ]
    if len(matches) != 1:
        raise PeoplePrivacyRefused(
            "ambiguous_person" if matches else "not_found")
    return {"person": project_person(matches[0], tier=TIER_LOCAL),
            "citation_scope": "owner_only", "live": False,
            "external_delivery": False}


def assert_registration_isolated(*, catalog_ids: Iterable[str],
                                 read_only_tools: Iterable[str],
                                 attach_tools: Iterable[str],
                                 prompt_text: str = "") -> None:
    """Integration guard: local-only tools appear in none of the model sets."""
    catalog, read_only, attach = set(catalog_ids), set(read_only_tools), set(attach_tools)
    for tool in LOCAL_ONLY_TOOLS:
        if tool in catalog or tool in read_only or tool in attach:
            raise PeoplePrivacyRefused(f"{tool} leaked into model registry")
        if tool in prompt_text:
            raise PeoplePrivacyRefused(f"{tool} leaked into model prompt")
