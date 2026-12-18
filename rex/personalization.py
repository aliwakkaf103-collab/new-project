"""Consent-gated, owner-scoped personalization proposals and rollback.

This module is deliberately deterministic and offline. It stores proposals, not
learned model behavior, and never contacts a provider or performs an external action.
"""
from __future__ import annotations

import math
import secrets
import time
from typing import Any

from .provenance import MAX_PERSONAL_ITEMS_PER_USER

MAX_PERSONALIZATION_PROPOSALS = 100
PERSONALIZATION_CATEGORY = "personalization"
PERSONALIZATION_KEYS = {"tone", "language", "response_length"}
PERSONALIZATION_VALUES = {
    "tone": {"syrian", "formal", "concise", "detailed"},
    "language": {"ar", "en", "auto"},
    "response_length": {"concise", "normal", "detailed"},
}
_VALUE_ALIASES = {
    "سوري": "syrian", "رسمي": "formal", "مختصرة": "concise", "مفصل": "detailed",
    "عربي": "ar", "إنجليزي": "en", "انجليزي": "en", "تلقائي": "auto", "عادي": "normal",
}
_PROPOSAL_STATUSES = {"proposed", "applied", "rolled_back", "rejected"}


class PersonalizationError(ValueError):
    def __init__(self, message: str, code: str = "invalid_personalization"):
        super().__init__(message)
        self.code = code


def _text(value: Any, label: str, maximum: int) -> str:
    if not isinstance(value, str):
        raise PersonalizationError(f"invalid {label}")
    result = value.strip()
    if not result or len(result) > maximum or "\x00" in result or any(
        ord(character) < 32 for character in result
    ):
        raise PersonalizationError(f"invalid {label}")
    return result


def _number(value: Any, label: str, *, optional: bool = False) -> float | None:
    if value is None and optional:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise PersonalizationError(f"invalid {label}")
    if float(value) < 0:
        raise PersonalizationError(f"invalid {label}")
    return float(value)


def _boolean(value: Any, label: str, *, optional: bool = False) -> bool | None:
    if value is None and optional:
        return None
    if not isinstance(value, bool):
        raise PersonalizationError(f"invalid {label}")
    return value


def _value(key: str, value: Any) -> str:
    result = _text(value, "preference value", 200)
    result = _VALUE_ALIASES.get(result, result)
    if result not in PERSONALIZATION_VALUES[key]:
        raise PersonalizationError("unsupported personalization value", "invalid_preference_value")
    return result


class PersonalizationMixin:
    @staticmethod
    def _proposal_dict(row: Any) -> dict[str, Any]:
        result = dict(row)
        result["consent"] = bool(result["consent"])
        result["before_exists"] = bool(result["before_exists"])
        result["before_consent"] = (
            None if result["before_consent"] is None else bool(result["before_consent"])
        )
        return result

    def _proposal_locked(self, user_id: str, proposal_id: str) -> Any:
        if not isinstance(proposal_id, str) or not proposal_id or len(proposal_id) > 180:
            raise PersonalizationError("invalid proposal id", "not_found")
        return self.db.execute(
            "SELECT * FROM personalization_proposals WHERE id=? AND user_id=?",
            (proposal_id, user_id),
        ).fetchone()

    def _preference_locked(self, user_id: str, category: str, key: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM personal_preferences WHERE user_id=? AND category=? AND key=?",
            (user_id, category, key),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["consent"] = bool(result["consent"])
        return result

    def _write_preference_locked(
        self, user_id: str, category: str, key: str, value: str,
        consent: bool, confirmed_at: float | None, now: float,
    ) -> dict[str, Any]:
        exists = self.db.execute(
            "SELECT 1 FROM personal_preferences WHERE user_id=? AND category=? AND key=?",
            (user_id, category, key),
        ).fetchone()
        if exists is None:
            count = self.db.execute(
                "SELECT COUNT(*) FROM personal_preferences WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            if count >= MAX_PERSONAL_ITEMS_PER_USER:
                raise PersonalizationError("preference storage limit reached")
        self.db.execute(
            """
            INSERT INTO personal_preferences(
                user_id,category,key,value,consent,confirmed_at,created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id,category,key) DO UPDATE SET
                value=excluded.value,consent=excluded.consent,
                confirmed_at=excluded.confirmed_at,updated_at=excluded.updated_at
            """,
            (user_id, category, key, value, int(consent), confirmed_at, now, now),
        )
        self._audit_locked(user_id, "preference.saved", {"category": category, "key": key}, now)
        preference = self._preference_locked(user_id, category, key)
        if preference is None:  # pragma: no cover - defensive transaction assertion
            raise PersonalizationError("preference update failed")
        return preference

    def create_personalization_proposal(
        self, user_id: str, category: str, key: str, value: str,
        consent: bool = False, confirmed_at: float | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        category = _text(category, "preference category", 80)
        key = _text(key, "preference key", 120)
        if category != PERSONALIZATION_CATEGORY or key not in PERSONALIZATION_KEYS:
            raise PersonalizationError("unsupported personalization preference", "invalid_preference_key")
        if consent is not True:
            raise PersonalizationError("explicit consent is required", "consent_required")
        confirmed = _number(confirmed_at if confirmed_at is not None else now, "consent confirmation time")
        after_value = _value(key, value)
        with self.lock, self.db:
            count = self.db.execute(
                "SELECT COUNT(*) FROM personalization_proposals WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            if count >= MAX_PERSONALIZATION_PROPOSALS:
                raise PersonalizationError("personalization proposal limit reached")
            before = self._preference_locked(user_id, category, key)
            proposal_id = secrets.token_urlsafe(12)
            self.db.execute(
                """
                INSERT INTO personalization_proposals(
                    id,user_id,category,key,before_value,before_consent,before_confirmed_at,
                    before_exists,after_value,status,consent,confirmed_at,created_at,updated_at,
                    applied_at,rolled_back_at
                ) VALUES(?,?,?,?,?,?,?,?,?,'proposed',?, ?,?,?,NULL,NULL)
                """,
                (
                    proposal_id, user_id, category, key,
                    before["value"] if before else None,
                    int(before["consent"]) if before else None,
                    before["confirmed_at"] if before else None,
                    int(before is not None), after_value, int(True), confirmed, now, now,
                ),
            )
            self._audit_locked(
                user_id, "personalization.proposed",
                {"proposal_id": proposal_id, "category": category, "key": key}, now,
            )
            row = self._proposal_locked(user_id, proposal_id)
            return self._proposal_dict(row)

    def list_personalization_proposals(
        self, user_id: str, status: str | None = None
    ) -> list[dict[str, Any]]:
        if status is not None and status not in _PROPOSAL_STATUSES:
            raise PersonalizationError("invalid proposal status")
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM personalization_proposals WHERE user_id=? ORDER BY created_at,id",
                (user_id,),
            ).fetchall()
        result = [self._proposal_dict(row) for row in rows]
        return [item for item in result if status is None or item["status"] == status]

    def get_personalization_proposal(self, user_id: str, proposal_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self._proposal_locked(user_id, proposal_id)
        return self._proposal_dict(row) if row is not None else None

    def apply_personalization_proposal(
        self, user_id: str, proposal_id: str, now: float | None = None, *, confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            raise PersonalizationError("confirmed proposal application required", "confirmation_required")
        now = float(time.time() if now is None else now)
        with self.lock, self.db:
            row = self._proposal_locked(user_id, proposal_id)
            if row is None:
                raise PersonalizationError("proposal not found", "not_found")
            if row["status"] != "proposed" or not row["consent"]:
                raise PersonalizationError("only a consented proposed item can be applied", "invalid_state")
            preference = self._write_preference_locked(
                user_id, row["category"], row["key"], row["after_value"], True, now, now
            )
            self.db.execute(
                """
                UPDATE personalization_proposals
                SET status='applied',applied_at=?,updated_at=? WHERE id=? AND user_id=?
                """,
                (now, now, proposal_id, user_id),
            )
            self._audit_locked(
                user_id, "personalization.applied", {"proposal_id": proposal_id}, now
            )
            updated = self._proposal_locked(user_id, proposal_id)
            return {"proposal": self._proposal_dict(updated), "preference": preference}

    def rollback_personalization_proposal(
        self, user_id: str, proposal_id: str, now: float | None = None, *, confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            raise PersonalizationError("confirmed proposal rollback required", "confirmation_required")
        now = float(time.time() if now is None else now)
        with self.lock, self.db:
            row = self._proposal_locked(user_id, proposal_id)
            if row is None:
                raise PersonalizationError("proposal not found", "not_found")
            if row["status"] != "applied":
                raise PersonalizationError("only an applied proposal can be rolled back", "invalid_state")
            if row["before_exists"]:
                preference = self._write_preference_locked(
                    user_id, row["category"], row["key"], row["before_value"],
                    bool(row["before_consent"]), row["before_confirmed_at"], now,
                )
            else:
                self.db.execute(
                    "DELETE FROM personal_preferences WHERE user_id=? AND category=? AND key=?",
                    (user_id, row["category"], row["key"]),
                )
                self._audit_locked(
                    user_id, "preference.deleted",
                    {"category": row["category"], "key": row["key"]}, now,
                )
                preference = None
            self.db.execute(
                """
                UPDATE personalization_proposals
                SET status='rolled_back',rolled_back_at=?,updated_at=? WHERE id=? AND user_id=?
                """,
                (now, now, proposal_id, user_id),
            )
            self._audit_locked(
                user_id, "personalization.rolled_back", {"proposal_id": proposal_id}, now
            )
            updated = self._proposal_locked(user_id, proposal_id)
            return {"proposal": self._proposal_dict(updated), "preference": preference}

    def discard_personalization_proposal(
        self, user_id: str, proposal_id: str, now: float | None = None, *, confirm: bool = False,
    ) -> dict[str, Any]:
        if confirm is not True:
            raise PersonalizationError("confirmed proposal discard required", "confirmation_required")
        now = float(time.time() if now is None else now)
        with self.lock, self.db:
            row = self._proposal_locked(user_id, proposal_id)
            if row is None:
                raise PersonalizationError("proposal not found", "not_found")
            if row["status"] != "proposed":
                raise PersonalizationError("only a proposed item can be discarded", "invalid_state")
            self.db.execute(
                """
                UPDATE personalization_proposals SET status='rejected',updated_at=?
                WHERE id=? AND user_id=?
                """,
                (now, proposal_id, user_id),
            )
            self._audit_locked(
                user_id, "personalization.discarded", {"proposal_id": proposal_id}, now
            )
            return self._proposal_dict(self._proposal_locked(user_id, proposal_id))

    def export_personalization_proposals(self, user_id: str) -> list[dict[str, Any]]:
        result = []
        for item in self.list_personalization_proposals(user_id):
            item.pop("user_id", None)
            result.append(item)
        return result

    @classmethod
    def validate_personalization_proposals_backup(cls, items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list) or len(items) > MAX_PERSONALIZATION_PROPOSALS:
            raise PersonalizationError("invalid personalization proposal backup")
        result = []
        for item in items:
            if not isinstance(item, dict):
                raise PersonalizationError("invalid personalization proposal backup")
            category = _text(item.get("category"), "preference category", 80)
            key = _text(item.get("key"), "preference key", 120)
            if category != PERSONALIZATION_CATEGORY or key not in PERSONALIZATION_KEYS:
                raise PersonalizationError("invalid personalization backup key")
            after_value = _value(key, item.get("after_value"))
            before_value = item.get("before_value")
            if before_value is not None:
                before_value = _text(before_value, "previous preference value", 10_000)
            before_exists = _boolean(item.get("before_exists", False), "previous preference existence")
            before_consent = _boolean(item.get("before_consent"), "previous consent", optional=True)
            if before_exists and before_value is None:
                raise PersonalizationError("previous preference value is missing")
            if not before_exists and (before_value is not None or before_consent is not None):
                raise PersonalizationError("invalid previous preference metadata")
            status = item.get("status", "proposed")
            if status not in _PROPOSAL_STATUSES:
                raise PersonalizationError("invalid proposal status backup")
            consent = _boolean(item.get("consent"), "proposal consent")
            confirmed_at = _number(item.get("confirmed_at"), "proposal consent time", optional=True)
            if consent and confirmed_at is None:
                raise PersonalizationError("consented proposal needs a confirmation time")
            created_at = _number(item.get("created_at"), "proposal creation time")
            updated_at = _number(item.get("updated_at"), "proposal update time")
            applied_at = _number(item.get("applied_at"), "proposal application time", optional=True)
            rolled_back_at = _number(item.get("rolled_back_at"), "proposal rollback time", optional=True)
            if status == "applied" and applied_at is None:
                raise PersonalizationError("applied proposal needs an application time")
            if status == "rolled_back" and rolled_back_at is None:
                raise PersonalizationError("rolled-back proposal needs a rollback time")
            proposal_id = item.get("id")
            if proposal_id is not None and (
                not isinstance(proposal_id, str) or not proposal_id or len(proposal_id) > 180
            ):
                raise PersonalizationError("invalid proposal id backup")
            result.append({
                "id": proposal_id, "category": category, "key": key,
                "before_value": before_value, "before_consent": before_consent,
                "before_confirmed_at": _number(
                    item.get("before_confirmed_at"), "previous consent time", optional=True
                ),
                "before_exists": before_exists, "after_value": after_value, "status": status,
                "consent": consent, "confirmed_at": confirmed_at,
                "created_at": created_at, "updated_at": updated_at,
                "applied_at": applied_at, "rolled_back_at": rolled_back_at,
            })
        return result

    def restore_personalization_proposals_locked(
        self, user_id: str, items: list[dict[str, Any]]
    ) -> None:
        for item in items:
            self.db.execute(
                """
                INSERT INTO personalization_proposals(
                    id,user_id,category,key,before_value,before_consent,before_confirmed_at,
                    before_exists,after_value,status,consent,confirmed_at,created_at,updated_at,
                    applied_at,rolled_back_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    secrets.token_urlsafe(12), user_id, item["category"], item["key"],
                    item["before_value"], int(item["before_consent"]) if item["before_consent"] is not None else None,
                    item["before_confirmed_at"], int(item["before_exists"]), item["after_value"],
                    item["status"], int(item["consent"]), item["confirmed_at"], item["created_at"],
                    item["updated_at"], item["applied_at"], item["rolled_back_at"],
                ),
            )


__all__ = [
    "MAX_PERSONALIZATION_PROPOSALS", "PERSONALIZATION_CATEGORY", "PERSONALIZATION_KEYS",
    "PERSONALIZATION_VALUES", "PersonalizationError", "PersonalizationMixin",
]
