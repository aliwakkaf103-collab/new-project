"""Offline, owner-scoped provenance helpers for Rex.

This module deliberately contains no network clients, provider credentials, or
external actions.  The mixin is composed into :class:`rex.store.Store`; all
methods use the store's lock, transaction, audit, and memory-history machinery.
"""
from __future__ import annotations

import math
import secrets
import time
import unicodedata
from contextlib import nullcontext
from typing import Any

MAX_PEOPLE_PER_USER = 200
MAX_ALIASES_PER_PERSON = 20
MAX_PERSONAL_ITEMS_PER_USER = 500


class ProvenanceError(ValueError):
    """A safe, client-visible provenance validation error."""

    def __init__(self, message: str, code: str = "invalid_provenance"):
        super().__init__(message)
        self.code = code


def identity(value: str) -> str:
    """Return a comparison key without changing the stored Arabic text."""
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _text(value: Any, label: str, maximum: int, *, preserve: bool = False) -> str:
    if not isinstance(value, str):
        raise ProvenanceError(f"invalid {label}")
    result = value if preserve else value.strip()
    if not result or len(result) > maximum or "\x00" in result:
        raise ProvenanceError(f"invalid {label}")
    if not preserve and any(ord(character) < 32 for character in result):
        raise ProvenanceError(f"invalid {label}")
    return result


def _category(value: Any) -> str:
    return _text(value, "category", 80)


def _aliases(value: Any) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > MAX_ALIASES_PER_PERSON:
        raise ProvenanceError("invalid person aliases")
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        alias = _text(raw, "person alias", 120)
        key = identity(alias)
        if key not in seen:
            seen.add(key)
            result.append(alias)
    return result


def _consent(consent: Any, confirmed_at: Any, now: float) -> float:
    if consent is not True:
        raise ProvenanceError("explicit consent is required", "consent_required")
    if confirmed_at is None:
        confirmed_at = now
    if (
        isinstance(confirmed_at, bool)
        or not isinstance(confirmed_at, (int, float))
        or not math.isfinite(float(confirmed_at))
        or float(confirmed_at) < 0
    ):
        raise ProvenanceError("invalid consent confirmation time")
    return float(confirmed_at)


def _boolean(value: Any) -> bool:
    return bool(value)


class ProvenanceMixin:
    """Store methods for local people, consent, and promise records."""

    def _person_dict_locked(self, row: Any) -> dict[str, Any]:
        aliases = self.db.execute(
            """
            SELECT alias FROM person_aliases
            WHERE user_id=? AND person_id=? ORDER BY alias_key,alias
            """,
            (row["user_id"], row["id"]),
        ).fetchall()
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "name": row["name"],
            "aliases": [item["alias"] for item in aliases],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _person_row_locked(self, user_id: str, person_id: str) -> Any:
        if not isinstance(person_id, str) or not person_id:
            raise ProvenanceError("invalid person id", "not_found")
        return self.db.execute(
            "SELECT * FROM person_registry WHERE user_id=? AND id=?",
            (user_id, person_id),
        ).fetchone()

    def list_people(self, user_id: str, query: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM person_registry WHERE user_id=? ORDER BY name_key,name",
                (user_id,),
            ).fetchall()
            result = [self._person_dict_locked(row) for row in rows]
        if query is not None:
            if not isinstance(query, str) or len(query) > 120:
                raise ProvenanceError("invalid person query")
            needle = identity(query)
            result = [
                item for item in result
                if not needle or needle in {
                    identity(item["name"]), *(identity(alias) for alias in item["aliases"])
                }
            ]
        return result

    def create_person(
        self, user_id: str, name: str, aliases: list[str] | None = None,
        now: float | None = None, *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        canonical = _text(name, "person name", 120)
        alias_list = _aliases(aliases)
        canonical_key = identity(canonical)
        alias_list = [alias for alias in alias_list if identity(alias) != canonical_key]
        # _manage_transaction=False lets an approval executor create the
        # person inside its approval transaction, so a later failure
        # rolls the person back with the approval consumption.
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            count = self.db.execute(
                "SELECT COUNT(*) FROM person_registry WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            if count >= MAX_PEOPLE_PER_USER:
                raise ProvenanceError("person registry limit reached")
            occupied = {
                identity(row["name"])
                for row in self.db.execute(
                    "SELECT name FROM person_registry WHERE user_id=?", (user_id,)
                ).fetchall()
            }
            occupied.update(
                identity(row["alias"])
                for row in self.db.execute(
                    "SELECT alias FROM person_aliases WHERE user_id=?", (user_id,)
                ).fetchall()
            )
            if canonical_key in occupied or any(identity(alias) in occupied for alias in alias_list):
                raise ProvenanceError("person identity already exists", "duplicate_identity")
            if len({canonical_key, *(identity(alias) for alias in alias_list)}) != 1 + len(alias_list):
                raise ProvenanceError("duplicate person alias")
            person_id = secrets.token_urlsafe(12)
            self.db.execute(
                """
                INSERT INTO person_registry(id,user_id,name,name_key,created_at,updated_at)
                VALUES(?,?,?,?,?,?)
                """,
                (person_id, user_id, canonical, canonical_key, now, now),
            )
            for alias in alias_list:
                self.db.execute(
                    """
                    INSERT INTO person_aliases(
                        id,user_id,person_id,alias,alias_key,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (secrets.token_urlsafe(12), user_id, person_id, alias, identity(alias), now),
                )
            self._audit_locked(
                user_id, "person.created", {"person_id": person_id, "alias_count": len(alias_list)}, now
            )
            row = self._person_row_locked(user_id, person_id)
            return self._person_dict_locked(row)

    def merge_people(
        self, user_id: str, target_id: str, source_ids: list[str],
        now: float | None = None, *, confirm: bool = False,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Merge only after explicit confirmation; never contact another service."""
        if confirm is not True:
            raise ProvenanceError("confirmed merge required", "confirmation_required")
        if (
            not isinstance(source_ids, list) or not source_ids or len(source_ids) > 20
            or any(not isinstance(source_id, str) or not source_id for source_id in source_ids)
        ):
            raise ProvenanceError("invalid source people")
        if len(set(source_ids)) != len(source_ids) or target_id in source_ids:
            raise ProvenanceError("invalid source people")
        now = float(time.time() if now is None else now)
        # _manage_transaction=False lets an approval executor merge
        # inside its approval transaction, so a later failure rolls
        # the merge back with the approval consumption.
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            target = self._person_row_locked(user_id, target_id)
            if target is None:
                raise ProvenanceError("target person not found", "not_found")
            sources = [self._person_row_locked(user_id, source_id) for source_id in source_ids]
            if any(row is None for row in sources):
                raise ProvenanceError("source person not found", "not_found")
            allowed_ids = {target_id, *source_ids}
            target_identities = {identity(target["name"])}
            target_identities.update(
                identity(row["alias"]) for row in self.db.execute(
                    "SELECT alias FROM person_aliases WHERE user_id=? AND person_id=?",
                    (user_id, target_id),
                ).fetchall()
            )
            source_identities: set[str] = set()
            for source in sources:
                source_identities.add(identity(source["name"]))
                source_identities.update(
                    identity(row["alias"]) for row in self.db.execute(
                        "SELECT alias FROM person_aliases WHERE user_id=? AND person_id=?",
                        (user_id, source["id"]),
                    ).fetchall()
                )
            # An identity owned by a third person must not be silently stolen.
            for row in self.db.execute(
                "SELECT id,name FROM person_registry WHERE user_id=?", (user_id,)
            ).fetchall():
                if row["id"] not in allowed_ids and identity(row["name"]) in source_identities:
                    raise ProvenanceError("person identity belongs to another record", "identity_conflict")
            for row in self.db.execute(
                "SELECT person_id,alias FROM person_aliases WHERE user_id=?", (user_id,)
            ).fetchall():
                if row["person_id"] not in allowed_ids and identity(row["alias"]) in source_identities:
                    raise ProvenanceError("person alias belongs to another record", "identity_conflict")

            # The merged alias set must stay within the per-person cap
            # the backup validator enforces, or a later export could
            # never restore; refuse the merge instead of overflowing.
            resulting_aliases = (target_identities | source_identities) - {
                identity(target["name"])
            }
            if len(resulting_aliases) > MAX_ALIASES_PER_PERSON:
                raise ProvenanceError(
                    "merged person would exceed the alias limit",
                    "alias_limit",
                )
            memory_rows = self.db.execute(
                """
                SELECT memories.memory_key,memory_metadata.person
                FROM memories JOIN memory_metadata
                    ON memory_metadata.user_id=memories.user_id
                    AND memory_metadata.memory_key=memories.memory_key
                WHERE memories.user_id=?
                """,
                (user_id,),
            ).fetchall()
            merged_identities = target_identities | source_identities
            matching_keys = [
                row["memory_key"] for row in memory_rows
                if row["person"] is not None and identity(row["person"]) in merged_identities
            ]
            for key in matching_keys:
                before = self._memory_row_locked(user_id, key)
                if before is None:
                    continue
                self.db.execute(
                    """
                    UPDATE memory_metadata SET person=?,revision=revision+1,
                        review_reason='person_merge' WHERE user_id=? AND memory_key=?
                    """,
                    (target["name"], user_id, key),
                )
                self.db.execute(
                    "UPDATE memories SET updated_at=? WHERE user_id=? AND memory_key=?",
                    (now, user_id, key),
                )
                after = self._memory_row_locked(user_id, key)
                self.db.execute(
                    """
                    UPDATE memory_derivatives SET status='needs_review',updated_at=?
                    WHERE user_id=? AND memory_key=? AND status='active'
                    """,
                    (now, user_id, key),
                )
                self._memory_event_locked(
                    user_id, key, "corrected", before, after, now, "person.merged",
                )

            known = target_identities
            for source in sources:
                for alias in self.db.execute(
                    "SELECT * FROM person_aliases WHERE user_id=? AND person_id=?",
                    (user_id, source["id"]),
                ).fetchall():
                    key = identity(alias["alias"])
                    if key in known:
                        continue
                    self.db.execute(
                        "UPDATE person_aliases SET person_id=? WHERE id=? AND user_id=?",
                        (target_id, alias["id"], user_id),
                    )
                    known.add(key)
                if identity(source["name"]) not in known:
                    self.db.execute(
                        """
                        INSERT INTO person_aliases(
                            id,user_id,person_id,alias,alias_key,created_at
                        ) VALUES(?,?,?,?,?,?)
                        """,
                        (
                            secrets.token_urlsafe(12), user_id, target_id,
                            source["name"], identity(source["name"]), now,
                        ),
                    )
                    known.add(identity(source["name"]))
                self.db.execute(
                    "DELETE FROM person_registry WHERE user_id=? AND id=?",
                    (user_id, source["id"]),
                )
            self.db.execute(
                "UPDATE person_registry SET updated_at=? WHERE user_id=? AND id=?",
                (now, user_id, target_id),
            )
            self._audit_locked(
                user_id, "person.merged",
                {
                    "person_id": target_id, "merged_count": len(sources),
                    "updated_memory_count": len(matching_keys),
                },
                now,
            )
            refreshed = self._person_row_locked(user_id, target_id)
            return {
                "item": self._person_dict_locked(refreshed),
                "merged_count": len(sources),
                "updated_memory_count": len(matching_keys),
            }

    def update_person(
        self, user_id: str, person_id: str, name: str | None = None,
        aliases: list[str] | None = None, now: float | None = None,
        *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Rename / replace aliases of one owned registry record.

        At least one of ``name``/``aliases`` must be supplied; an
        unstated field keeps its current value.  A resulting identity
        (name or alias) already owned by a *different* record is
        refused, never stolen, and a no-op edit is refused so an
        approval card can never approve a change that changes
        nothing.  Memories mentioning the person are untouched.
        """
        if name is None and aliases is None:
            raise ProvenanceError("person update needs a change")
        now = float(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            row = self._person_row_locked(user_id, person_id)
            if row is None:
                raise ProvenanceError("person not found", "not_found")
            current = self._person_dict_locked(row)
            new_name = current["name"] if name is None else _text(
                name, "person name", 120)
            new_aliases = current["aliases"] if aliases is None else _aliases(aliases)
            new_aliases = [
                alias for alias in new_aliases
                if identity(alias) != identity(new_name)
            ]
            if (identity(new_name) == identity(current["name"])
                    and {identity(a) for a in new_aliases}
                    == {identity(a) for a in current["aliases"]}
                    and new_name == current["name"]):
                raise ProvenanceError("person unchanged", "unchanged")
            wanted = {identity(new_name), *(identity(a) for a in new_aliases)}
            for other in self.db.execute(
                "SELECT id,name FROM person_registry WHERE user_id=? AND id<>?",
                (user_id, person_id),
            ).fetchall():
                if identity(other["name"]) in wanted:
                    raise ProvenanceError(
                        "person identity belongs to another record",
                        "identity_conflict")
            for other in self.db.execute(
                "SELECT alias FROM person_aliases "
                "WHERE user_id=? AND person_id<>?",
                (user_id, person_id),
            ).fetchall():
                if identity(other["alias"]) in wanted:
                    raise ProvenanceError(
                        "person alias belongs to another record",
                        "identity_conflict")
            self.db.execute(
                "UPDATE person_registry SET name=?,name_key=?,updated_at=? "
                "WHERE user_id=? AND id=?",
                (new_name, identity(new_name), now, user_id, person_id),
            )
            self.db.execute(
                "DELETE FROM person_aliases WHERE user_id=? AND person_id=?",
                (user_id, person_id))
            for alias in new_aliases:
                self.db.execute(
                    """
                    INSERT INTO person_aliases(
                        id,user_id,person_id,alias,alias_key,created_at
                    ) VALUES(?,?,?,?,?,?)
                    """,
                    (secrets.token_urlsafe(12), user_id, person_id,
                     alias, identity(alias), now),
                )
            self._audit_locked(
                user_id, "person.updated",
                {"person_id": person_id, "alias_count": len(new_aliases),
                 "name_changed": new_name != current["name"]}, now)
            return self._person_dict_locked(
                self._person_row_locked(user_id, person_id))

    def delete_person(
        self, user_id: str, person_id: str, now: float | None = None,
        *, confirm: bool = False, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        """Delete one registry record + aliases after confirmation.

        Memories that mention the person are the owner's own records
        and are deliberately untouched; only the registry identity
        (name + aliases) is removed, freeing those identities.
        """
        if confirm is not True:
            raise ProvenanceError(
                "confirmed delete required", "confirmation_required")
        now = float(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            row = self._person_row_locked(user_id, person_id)
            if row is None:
                raise ProvenanceError("person not found", "not_found")
            alias_count = self.db.execute(
                "SELECT COUNT(*) FROM person_aliases "
                "WHERE user_id=? AND person_id=?", (user_id, person_id),
            ).fetchone()[0]
            self.db.execute(
                "DELETE FROM person_aliases WHERE user_id=? AND person_id=?",
                (user_id, person_id))
            self.db.execute(
                "DELETE FROM person_registry WHERE user_id=? AND id=?",
                (user_id, person_id))
            self._audit_locked(
                user_id, "person.deleted",
                {"person_id": person_id, "alias_count": alias_count}, now)
            return {"deleted": True, "alias_count": alias_count}

    def set_personal_preference(
        self, user_id: str, category: str, key: str, value: str,
        consent: bool = False, confirmed_at: float | None = None,
        now: float | None = None, *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        category = _category(category)
        key = _text(key, "preference key", 120)
        value = _text(value, "preference value", 10_000, preserve=True)
        confirmed = _consent(consent, confirmed_at, now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            count = self.db.execute(
                "SELECT COUNT(*) FROM personal_preferences WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            exists = self.db.execute(
                "SELECT 1 FROM personal_preferences WHERE user_id=? AND category=? AND key=?",
                (user_id, category, key),
            ).fetchone()
            if not exists and count >= MAX_PERSONAL_ITEMS_PER_USER:
                raise ProvenanceError("preference storage limit reached")
            self.db.execute(
                """
                INSERT INTO personal_preferences(
                    user_id,category,key,value,consent,confirmed_at,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id,category,key) DO UPDATE SET
                    value=excluded.value,consent=excluded.consent,
                    confirmed_at=excluded.confirmed_at,updated_at=excluded.updated_at
                """,
                (user_id, category, key, value, int(True), confirmed, now, now),
            )
            self._audit_locked(
                user_id, "preference.saved", {"category": category, "key": key}, now
            )
            row = self.db.execute(
                "SELECT * FROM personal_preferences WHERE user_id=? AND category=? AND key=?",
                (user_id, category, key),
            ).fetchone()
            result = dict(row)
            result["consent"] = _boolean(result["consent"])
            return result

    def list_personal_preferences(
        self, user_id: str, category: str | None = None
    ) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM personal_preferences WHERE user_id=? ORDER BY category,key",
                (user_id,),
            ).fetchall()
        result = []
        needle = identity(category) if category is not None else None
        for row in rows:
            item = dict(row)
            item["consent"] = _boolean(item["consent"])
            if needle is not None and identity(item["category"]) != needle:
                continue
            result.append(item)
        return result

    def delete_personal_preference(
        self, user_id: str, category: str, key: str, now: float | None = None,
        *, confirm: bool = False, _manage_transaction: bool = True,
    ) -> bool:
        if confirm is not True:
            raise ProvenanceError("confirmed preference deletion required", "confirmation_required")
        now = float(time.time() if now is None else now)
        category, key = _category(category), _text(key, "preference key", 120)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            cursor = self.db.execute(
                "DELETE FROM personal_preferences WHERE user_id=? AND category=? AND key=?",
                (user_id, category, key),
            )
            if cursor.rowcount:
                self._audit_locked(
                    user_id, "preference.deleted", {"category": category, "key": key}, now
                )
            return bool(cursor.rowcount)

    def create_promise(
        self, user_id: str, category: str, title: str,
        consent: bool = False, confirmed_at: float | None = None,
        now: float | None = None, *, _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        category = _category(category)
        title = _text(title, "promise title", 500)
        confirmed = _consent(consent, confirmed_at, now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            count = self.db.execute(
                "SELECT COUNT(*) FROM personal_promises WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            if count >= MAX_PERSONAL_ITEMS_PER_USER:
                raise ProvenanceError("promise storage limit reached")
            promise_id = secrets.token_urlsafe(12)
            self.db.execute(
                """
                INSERT INTO personal_promises(
                    id,user_id,category,title,status,consent,confirmed_at,
                    created_at,updated_at,completed_at
                ) VALUES(?,?,?,?,'pending',?,?,?,?,NULL)
                """,
                (promise_id, user_id, category, title, int(True), confirmed, now, now),
            )
            self._audit_locked(
                user_id, "promise.created", {"promise_id": promise_id, "category": category}, now
            )
            row = self.db.execute(
                "SELECT * FROM personal_promises WHERE id=? AND user_id=?",
                (promise_id, user_id),
            ).fetchone()
            result = dict(row)
            result["consent"] = _boolean(result["consent"])
            return result

    def list_promises(
        self, user_id: str, category: str | None = None, status: str | None = None
    ) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM personal_promises WHERE user_id=? ORDER BY created_at,id",
                (user_id,),
            ).fetchall()
        category_key = identity(category) if category is not None else None
        result = []
        for row in rows:
            item = dict(row)
            item["consent"] = _boolean(item["consent"])
            if category_key is not None and identity(item["category"]) != category_key:
                continue
            if status is not None and item["status"] != status:
                continue
            result.append(item)
        return result

    def set_promise_status(
        self, user_id: str, promise_id: str, status: str,
        now: float | None = None, *, confirm: bool = False,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        if status not in {"pending", "completed", "cancelled"}:
            raise ProvenanceError("invalid promise status")
        if confirm is not True:
            raise ProvenanceError("confirmed promise update required", "confirmation_required")
        now = float(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            row = self.db.execute(
                "SELECT * FROM personal_promises WHERE id=? AND user_id=?",
                (promise_id, user_id),
            ).fetchone()
            if row is None:
                raise ProvenanceError("promise not found", "not_found")
            completed_at = now if status == "completed" else None
            self.db.execute(
                """
                UPDATE personal_promises SET status=?,updated_at=?,completed_at=?
                WHERE id=? AND user_id=?
                """,
                (status, now, completed_at, promise_id, user_id),
            )
            self._audit_locked(
                user_id, "promise.updated", {"promise_id": promise_id, "status": status}, now
            )
            updated = self.db.execute(
                "SELECT * FROM personal_promises WHERE id=? AND user_id=?",
                (promise_id, user_id),
            ).fetchone()
            result = dict(updated)
            result["consent"] = _boolean(result["consent"])
            return result

    # ---- version-compatible backup sections -------------------------------
    @staticmethod
    def _backup_time(value: Any, label: str, *, optional: bool = False) -> float | None:
        if value is None and optional:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ProvenanceError(f"invalid backup {label}")
        result = float(value)
        if not math.isfinite(result) or result < 0:
            raise ProvenanceError(f"invalid backup {label}")
        return result

    def export_provenance(self, user_id: str) -> dict[str, list[dict[str, Any]]]:
        """Export only owner-scoped records, without database identifiers."""
        with self.lock:
            people = []
            for row in self.db.execute(
                "SELECT * FROM person_registry WHERE user_id=? ORDER BY created_at,id",
                (user_id,),
            ).fetchall():
                aliases = self.db.execute(
                    "SELECT alias FROM person_aliases WHERE user_id=? AND person_id=? ORDER BY alias_key,alias",
                    (user_id, row["id"]),
                ).fetchall()
                people.append({
                    "name": row["name"], "aliases": [item["alias"] for item in aliases],
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                })
            preferences = []
            for row in self.db.execute(
                "SELECT * FROM personal_preferences WHERE user_id=? ORDER BY category,key",
                (user_id,),
            ).fetchall():
                preferences.append({
                    "category": row["category"], "key": row["key"], "value": row["value"],
                    "consent": bool(row["consent"]), "confirmed_at": row["confirmed_at"],
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                })
            promises = []
            for row in self.db.execute(
                "SELECT * FROM personal_promises WHERE user_id=? ORDER BY created_at,id",
                (user_id,),
            ).fetchall():
                promises.append({
                    "category": row["category"], "title": row["title"], "status": row["status"],
                    "consent": bool(row["consent"]), "confirmed_at": row["confirmed_at"],
                    "created_at": row["created_at"], "updated_at": row["updated_at"],
                    "completed_at": row["completed_at"],
                })
        return {
            "people": people,
            "personal_preferences": preferences,
            "personal_promises": promises,
        }

    def validate_provenance_backup(
        self, people: Any, preferences: Any, promises: Any,
    ) -> dict[str, list[dict[str, Any]]]:
        """Validate and normalize new backup sections before any deletion."""
        if not all(isinstance(items, list) for items in (people, preferences, promises)):
            raise ProvenanceError("invalid provenance backup sections")
        if len(people) > MAX_PEOPLE_PER_USER or len(preferences) > MAX_PERSONAL_ITEMS_PER_USER or len(promises) > MAX_PERSONAL_ITEMS_PER_USER:
            raise ProvenanceError("provenance backup exceeds its storage bound")
        normalized_people = []
        identities: set[str] = set()
        for item in people:
            if not isinstance(item, dict):
                raise ProvenanceError("invalid person backup")
            name = _text(item.get("name"), "person name", 120)
            aliases = _aliases(item.get("aliases"))
            if any(identity(alias) == identity(name) for alias in aliases):
                raise ProvenanceError("person alias duplicates canonical name")
            keys = [identity(name), *(identity(alias) for alias in aliases)]
            if any(key in identities for key in keys) or len(set(keys)) != len(keys):
                raise ProvenanceError("duplicate person identity in backup")
            identities.update(keys)
            created = self._backup_time(item.get("created_at"), "person created_at")
            normalized_people.append({
                "name": name, "aliases": aliases, "created_at": created,
                "updated_at": self._backup_time(item.get("updated_at"), "person updated_at"),
            })
        normalized_preferences = []
        seen_preferences = set()
        for item in preferences:
            if not isinstance(item, dict):
                raise ProvenanceError("invalid preference backup")
            category = _category(item.get("category"))
            key = _text(item.get("key"), "preference key", 120)
            if (category, key) in seen_preferences:
                raise ProvenanceError("duplicate preference in backup")
            seen_preferences.add((category, key))
            if item.get("consent") is not True:
                raise ProvenanceError("explicit consent is required", "consent_required")
            created = self._backup_time(item.get("created_at"), "preference created_at")
            confirmed = _consent(True, item.get("confirmed_at", created), created)
            normalized_preferences.append({
                "category": category, "key": key,
                "value": _text(item.get("value"), "preference value", 10_000, preserve=True),
                "consent": True, "confirmed_at": confirmed, "created_at": created,
                "updated_at": self._backup_time(item.get("updated_at"), "preference updated_at"),
            })
        normalized_promises = []
        for item in promises:
            if not isinstance(item, dict):
                raise ProvenanceError("invalid promise backup")
            if item.get("consent") is not True:
                raise ProvenanceError("explicit consent is required", "consent_required")
            status = item.get("status", "pending")
            if status not in {"pending", "completed", "cancelled"}:
                raise ProvenanceError("invalid promise status in backup")
            created = self._backup_time(item.get("created_at"), "promise created_at")
            normalized_promises.append({
                "category": _category(item.get("category")),
                "title": _text(item.get("title"), "promise title", 500),
                "status": status, "consent": True,
                "confirmed_at": _consent(True, item.get("confirmed_at", created), created),
                "created_at": created,
                "updated_at": self._backup_time(item.get("updated_at"), "promise updated_at"),
                "completed_at": self._backup_time(item.get("completed_at"), "promise completed_at", optional=True),
            })
        return {
            "people": normalized_people,
            "personal_preferences": normalized_preferences,
            "personal_promises": normalized_promises,
        }

    def restore_provenance_locked(
        self, user_id: str, backup: dict[str, list[dict[str, Any]]],
    ) -> None:
        """Insert validated records using fresh IDs inside the caller's transaction."""
        for item in backup["people"]:
            person_id = secrets.token_urlsafe(12)
            self.db.execute(
                """
                INSERT INTO person_registry(id,user_id,name,name_key,created_at,updated_at)
                VALUES(?,?,?,?,?,?)
                """,
                (person_id, user_id, item["name"], identity(item["name"]),
                 item["created_at"], item["updated_at"]),
            )
            for alias in item["aliases"]:
                self.db.execute(
                    """
                    INSERT INTO person_aliases(id,user_id,person_id,alias,alias_key,created_at)
                    VALUES(?,?,?,?,?,?)
                    """,
                    (secrets.token_urlsafe(12), user_id, person_id, alias,
                     identity(alias), item["created_at"]),
                )
        for item in backup["personal_preferences"]:
            self.db.execute(
                """
                INSERT INTO personal_preferences(
                    user_id,category,key,value,consent,confirmed_at,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?)
                """,
                (user_id, item["category"], item["key"], item["value"], 1,
                 item["confirmed_at"], item["created_at"], item["updated_at"]),
            )
        for item in backup["personal_promises"]:
            self.db.execute(
                """
                INSERT INTO personal_promises(
                    id,user_id,category,title,status,consent,confirmed_at,
                    created_at,updated_at,completed_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                (secrets.token_urlsafe(12), user_id, item["category"], item["title"],
                 item["status"], 1, item["confirmed_at"], item["created_at"],
                 item["updated_at"], item["completed_at"]),
            )


__all__ = [
    "MAX_ALIASES_PER_PERSON", "MAX_PEOPLE_PER_USER", "MAX_PERSONAL_ITEMS_PER_USER",
    "ProvenanceError", "ProvenanceMixin", "identity",
]
