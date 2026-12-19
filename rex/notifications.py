"""Local notification grouping and consented per-type controls."""
from __future__ import annotations

import time
from contextlib import nullcontext
from typing import Any

NOTIFICATION_KINDS = ("task", "brief")
MAX_NOTIFICATION_WINDOW_MINUTES = 7 * 24 * 60
MAX_NOTIFICATION_FREQUENCY_CAP = 1000
# Brief claims are accounted in the bounded brief outbox ledger
# (store.MAX_BRIEF_OUTBOX). A brief cap above that bound could never be
# honoured exactly -- claims beyond the ledger size would be deferred
# conservatively -- so new brief caps are limited to the ledger size
# instead of silently behaving as a lower cap. Keep in sync with
# store.MAX_BRIEF_OUTBOX.
MAX_BRIEF_FREQUENCY_CAP = 200


class NotificationControlError(ValueError):
    def __init__(self, message: str, code: str = "invalid_notification_control"):
        super().__init__(message)
        self.code = code


def _kind(value: Any) -> str:
    if value not in NOTIFICATION_KINDS:
        raise NotificationControlError("invalid notification type")
    return value


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise NotificationControlError(f"invalid {label}")
    return value


class NotificationMixin:
    @staticmethod
    def _default_notification_control(kind: str) -> dict[str, Any]:
        return {
            "kind": kind, "enabled": True, "channel": "in_app", "channel_consent": True,
            "digest_after_minutes": 0, "frequency_cap": 0, "window_minutes": 60,
            "updated_at": None,
        }

    def _notification_control_dict(self, row: Any) -> dict[str, Any]:
        result = dict(row)
        result["enabled"] = bool(result["enabled"])
        result["channel_consent"] = bool(result["channel_consent"])
        return result

    def get_notification_type_preferences(self, user_id: str) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM notification_type_preferences WHERE user_id=?", (user_id,)
            ).fetchall()
        stored = {row["kind"]: self._notification_control_dict(row) for row in rows}
        return [stored.get(kind, self._default_notification_control(kind)) for kind in NOTIFICATION_KINDS]

    def get_notification_type_preference(self, user_id: str, kind: str) -> dict[str, Any]:
        _kind(kind)
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM notification_type_preferences WHERE user_id=? AND kind=?",
                (user_id, kind),
            ).fetchone()
        return self._notification_control_dict(row) if row is not None else self._default_notification_control(kind)

    def notification_type_enabled(self, user_id: str, kind: str) -> bool:
        return self.get_notification_type_preference(user_id, kind)["enabled"]

    def update_notification_type_preference(
        self, user_id: str, kind: str, enabled: bool, channel: str = "in_app",
        channel_consent: bool = True, digest_after_minutes: int = 0,
        frequency_cap: int = 0, window_minutes: int = 60, now: float | None = None,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        # _manage_transaction=False lets an approval executor update the
        # control inside the approval-consumption transaction, so the
        # card and the change commit or roll back together.
        _kind(kind)
        if not isinstance(enabled, bool) or not isinstance(channel_consent, bool):
            raise NotificationControlError("invalid notification control")
        if channel != "in_app" or channel_consent is not True:
            raise NotificationControlError("only consented in-app delivery is available", "channel_consent_required")
        digest = _integer(digest_after_minutes, "digest delay", 0, MAX_NOTIFICATION_WINDOW_MINUTES)
        cap = _integer(frequency_cap, "frequency cap", 0, MAX_NOTIFICATION_FREQUENCY_CAP)
        window = _integer(window_minutes, "frequency window", 1, MAX_NOTIFICATION_WINDOW_MINUTES)
        now = float(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            if kind == "brief" and cap > MAX_BRIEF_FREQUENCY_CAP:
                # Grandfather an unchanged legacy value (stored before
                # this bound, or restored from an older backup) so
                # toggling other controls still works; any change to a
                # new over-bound cap fails closed with a clear error.
                existing = self.db.execute(
                    "SELECT frequency_cap FROM notification_type_preferences"
                    " WHERE user_id=? AND kind=?",
                    (user_id, kind),
                ).fetchone()
                if existing is None or int(existing[0]) != cap:
                    raise NotificationControlError(
                        "brief frequency cap must be at most "
                        f"{MAX_BRIEF_FREQUENCY_CAP}",
                        "brief_frequency_cap_too_large",
                    )
            self.db.execute(
                """
                INSERT INTO notification_type_preferences(
                    user_id,kind,enabled,channel,channel_consent,digest_after_minutes,
                    frequency_cap,window_minutes,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id,kind) DO UPDATE SET
                    enabled=excluded.enabled,channel=excluded.channel,
                    channel_consent=excluded.channel_consent,
                    digest_after_minutes=excluded.digest_after_minutes,
                    frequency_cap=excluded.frequency_cap,window_minutes=excluded.window_minutes,
                    updated_at=excluded.updated_at
                """,
                (user_id, kind, int(enabled), channel, int(channel_consent), digest, cap, window, now),
            )
            self._audit_locked(
                user_id, "notification_type_preferences.updated",
                {"kind": kind, "enabled": enabled, "channel": channel}, now,
            )
        return self.get_notification_type_preference(user_id, kind)

    def group_notifications(self, user_id: str) -> list[dict[str, Any]]:
        """Group existing local task reminders and brief ledger entries."""
        grouped: dict[str, list[dict[str, Any]]] = {kind: [] for kind in NOTIFICATION_KINDS}
        for row in self.list_notifications(user_id):
            item = dict(row)
            item["kind"] = "task"
            grouped["task"].append(item)
        for row in self.list_brief_outbox(user_id):
            item = dict(row)
            item.update({"kind": "brief", "title": "ملخص محلي", "source": "brief_outbox"})
            grouped["brief"].append(item)
        result = []
        for kind in NOTIFICATION_KINDS:
            items = grouped[kind]
            result.append({
                "kind": kind, "items": items, "count": len(items),
                "unread_count": sum(item.get("status") in {"unread", "pending"} for item in items),
                "latest_due_at": max((item["due_at"] for item in items), default=None),
            })
        return result

    # ---- portable controls ------------------------------------------------
    def export_notification_controls(self, user_id: str) -> dict[str, list[dict[str, Any]]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM notification_type_preferences WHERE user_id=? ORDER BY kind", (user_id,)
            ).fetchall()
        return {"notification_type_preferences": [{
            "kind": row["kind"], "enabled": bool(row["enabled"]), "channel": row["channel"],
            "channel_consent": bool(row["channel_consent"]),
            "digest_after_minutes": row["digest_after_minutes"],
            "frequency_cap": row["frequency_cap"], "window_minutes": row["window_minutes"],
            "updated_at": row["updated_at"],
        } for row in rows]}

    def validate_notification_controls_backup(self, items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list) or len(items) > len(NOTIFICATION_KINDS):
            raise NotificationControlError("invalid notification controls backup")
        result = []
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                raise NotificationControlError("invalid notification control backup")
            kind = _kind(item.get("kind"))
            if kind in seen:
                raise NotificationControlError("duplicate notification type in backup")
            seen.add(kind)
            if not isinstance(item.get("enabled"), bool) or not isinstance(item.get("channel_consent"), bool):
                raise NotificationControlError("invalid notification control backup")
            if item["channel"] != "in_app" or item["channel_consent"] is not True:
                raise NotificationControlError("only consented in-app delivery is available")
            updated_at = item.get("updated_at")
            if updated_at is not None and (
                isinstance(updated_at, bool) or not isinstance(updated_at, (int, float))
            ):
                raise NotificationControlError("invalid notification control timestamp")
            result.append({
                "kind": kind, "enabled": item["enabled"], "channel": "in_app",
                "channel_consent": True,
                "digest_after_minutes": _integer(item.get("digest_after_minutes", 0), "digest delay", 0, MAX_NOTIFICATION_WINDOW_MINUTES),
                "frequency_cap": _integer(item.get("frequency_cap", 0), "frequency cap", 0, MAX_NOTIFICATION_FREQUENCY_CAP),
                "window_minutes": _integer(item.get("window_minutes", 60), "frequency window", 1, MAX_NOTIFICATION_WINDOW_MINUTES),
                "updated_at": updated_at,
            })
        return result

    def restore_notification_controls_locked(
        self, user_id: str, controls: list[dict[str, Any]]
    ) -> None:
        for item in controls:
            self.db.execute(
                """
                INSERT INTO notification_type_preferences(
                    user_id,kind,enabled,channel,channel_consent,digest_after_minutes,
                    frequency_cap,window_minutes,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?)
                """,
                (user_id, item["kind"], int(item["enabled"]), "in_app", 1,
                 item["digest_after_minutes"], item["frequency_cap"], item["window_minutes"],
                 item["updated_at"]),
            )


__all__ = [
    "MAX_BRIEF_FREQUENCY_CAP", "MAX_NOTIFICATION_FREQUENCY_CAP",
    "MAX_NOTIFICATION_WINDOW_MINUTES", "NOTIFICATION_KINDS",
    "NotificationControlError", "NotificationMixin",
]
