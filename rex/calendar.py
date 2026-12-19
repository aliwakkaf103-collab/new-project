"""Owner-scoped local calendar events; no provider or delivery client."""
from __future__ import annotations

import math
import secrets
import time
from contextlib import nullcontext
from datetime import datetime, timedelta
from typing import Any

from .scheduling import DEFAULT_TIMEZONE, ScheduleError, get_zone, resolve_local

MAX_CALENDAR_EVENTS_PER_USER = 500
MAX_CALENDAR_BUFFER_MINUTES = 1440
MAX_CALENDAR_EVENT_SECONDS = 366 * 24 * 60 * 60
MAX_CALENDAR_CONFLICT_REPORT_ITEMS = 100
MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS = 100


class CalendarError(ValueError):
    def __init__(self, message: str, code: str = "invalid_calendar"):
        super().__init__(message)
        self.code = code


def _zone(name: str):
    try:
        return get_zone(name)
    except ScheduleError as exc:
        raise CalendarError(str(exc)) from exc


def _text(value: Any, label: str, maximum: int, *, required: bool = False) -> str:
    if not isinstance(value, str):
        raise CalendarError(f"invalid {label}")
    result = value.strip()
    if len(result) > maximum or (required and not result) or any(ord(char) < 32 for char in result):
        raise CalendarError(f"invalid {label}")
    return result


def _buffer(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_CALENDAR_BUFFER_MINUTES:
        raise CalendarError(f"invalid {label}")
    return value


def _calendar_conflict_limit(value: Any, maximum: int) -> int:
    if (
        isinstance(value, bool) or not isinstance(value, int)
        or not 1 <= value <= maximum
    ):
        raise CalendarError(
            "invalid calendar conflict limit", "invalid_calendar_conflict_limit"
        )
    return value


def _timestamp(value: Any, timezone_name: str, label: str) -> float:
    if isinstance(value, bool):
        raise CalendarError(f"invalid {label}")
    if isinstance(value, (int, float)):
        result = float(value)
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = resolve_local(parsed, _zone(timezone_name))
            result = parsed.timestamp()
        except (ValueError, OverflowError, OSError, ScheduleError) as exc:
            raise CalendarError(f"invalid {label}") from exc
    else:
        raise CalendarError(f"invalid {label}")
    if not math.isfinite(result):
        raise CalendarError(f"invalid {label}")
    return result


def _backup_time(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CalendarError(f"invalid backup {label}")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise CalendarError(f"invalid backup {label}")
    return result


def _local_label(timestamp: float, timezone_name: str) -> str:
    return datetime.fromtimestamp(timestamp, _zone(timezone_name)).isoformat()


class CalendarMixin:
    """Persistent local events with explicit conflict and draft boundaries."""

    @staticmethod
    def _event_dict(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"], "title": row["title"], "start_at": row["start_at"],
            "end_at": row["end_at"], "timezone": row["timezone"],
            "start_local": _local_label(row["start_at"], row["timezone"]),
            "end_local": _local_label(row["end_at"], row["timezone"]),
            "location": row["location"], "description": row["description"],
            "status": row["status"], "buffer_before_minutes": row["buffer_before_minutes"],
            "buffer_after_minutes": row["buffer_after_minutes"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        }

    def _calendar_row(self, user_id: str, event_id: str) -> Any:
        if not isinstance(event_id, str) or not event_id:
            raise CalendarError("event not found", "not_found")
        return self.db.execute(
            "SELECT * FROM calendar_events WHERE user_id=? AND id=?", (user_id, event_id)
        ).fetchone()

    def _calendar_candidate(
        self, user_id: str, values: dict[str, Any], event_id: str | None = None,
    ) -> dict[str, Any]:
        """Validate a complete create/update candidate without writing it."""
        allowed = {
            "title", "start_at", "end_at", "timezone", "location", "description",
            "status", "buffer_before_minutes", "buffer_after_minutes",
        }
        if not isinstance(values, dict) or any(key not in allowed for key in values):
            raise CalendarError("invalid calendar update")
        row = self._calendar_row(user_id, event_id) if event_id is not None else None
        if event_id is not None and row is None:
            raise CalendarError("event not found", "not_found")

        def value(key: str, default: Any) -> Any:
            if key in values:
                return values[key]
            return row[key] if row is not None else default

        timezone_name = value("timezone", DEFAULT_TIMEZONE)
        _zone(timezone_name)
        start = _timestamp(value("start_at", None), timezone_name, "event start")
        end = _timestamp(value("end_at", None), timezone_name, "event end")
        if end <= start or end - start > MAX_CALENDAR_EVENT_SECONDS:
            raise CalendarError("invalid event duration")
        status = value("status", "confirmed")
        if not isinstance(status, str) or status not in {"confirmed", "cancelled"}:
            raise CalendarError("invalid event status")
        candidate = {
            "title": _text(value("title", None), "event title", 200, required=True),
            "start_at": start,
            "end_at": end,
            "timezone": timezone_name,
            "location": _text(value("location", ""), "event location", 500),
            "description": _text(value("description", ""), "event description", 5000),
            "status": status,
            "buffer_before_minutes": _buffer(
                value("buffer_before_minutes", 0), "buffer before"
            ),
            "buffer_after_minutes": _buffer(
                value("buffer_after_minutes", 0), "buffer after"
            ),
        }
        candidate["start_local"] = _local_label(start, timezone_name)
        candidate["end_local"] = _local_label(end, timezone_name)
        return candidate

    def preview_calendar_event(
        self, user_id: str, values: dict[str, Any], event_id: str | None = None,
        *, limit: int = MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
    ) -> dict[str, Any]:
        """Return a bounded conflict preview without inserting or auditing."""
        limit = _calendar_conflict_limit(limit, MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS)
        with self.lock:
            candidate = self._calendar_candidate(user_id, values, event_id)
            # One extra row distinguishes an exact-limit result from a partial
            # one.  Real writes still use the unbounded internal helper below.
            conflicts = [] if candidate["status"] == "cancelled" else self._calendar_conflicts_locked(
                user_id, candidate["start_at"], candidate["end_at"],
                candidate["buffer_before_minutes"], candidate["buffer_after_minutes"],
                exclude_id=event_id, limit=limit + 1,
            )
        truncated = len(conflicts) > limit
        returned = conflicts[:limit]
        item = {**candidate, "id": event_id} if event_id is not None else candidate
        return {
            "item": item,
            "conflicts": returned,
            "count": len(returned),
            "total_count": None if truncated else len(conflicts),
            "total_count_exact": not truncated,
            "limit": limit,
            "truncated": truncated,
            "partial": truncated,
            "has_conflicts": bool(conflicts),
            "requires_confirmation": bool(conflicts),
            "mutated": False,
            "mode": "local_preview",
            "live": False,
            "external_action": False,
        }

    def _calendar_conflicts_locked(
        self, user_id: str, start_at: float, end_at: float,
        buffer_before: int, buffer_after: int, exclude_id: str | None = None,
        *, limit: int | None = None,
    ) -> list[dict[str, Any]]:
        effective_start = start_at - buffer_before * 60
        effective_end = end_at + buffer_after * 60
        conflicts = []
        for row in self.db.execute(
            "SELECT * FROM calendar_events WHERE user_id=? AND status='confirmed' ORDER BY start_at,id",
            (user_id,),
        ).fetchall():
            if row["id"] == exclude_id:
                continue
            other_start = row["start_at"] - row["buffer_before_minutes"] * 60
            other_end = row["end_at"] + row["buffer_after_minutes"] * 60
            if effective_start < other_end and effective_end > other_start:
                conflicts.append({
                    "id": row["id"], "title": row["title"],
                    "start_at": row["start_at"], "end_at": row["end_at"],
                    "overlap_seconds": max(0.0, min(effective_end, other_end) - max(effective_start, other_start)),
                })
                if limit is not None and len(conflicts) >= limit:
                    return conflicts
        return conflicts

    def create_calendar_event(
        self, user_id: str, title: str, start_at: Any, end_at: Any,
        timezone_name: str = DEFAULT_TIMEZONE, location: str = "", description: str = "",
        buffer_before_minutes: int = 0, buffer_after_minutes: int = 0,
        now: float | None = None, *, confirm_conflicts: bool = False,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        candidate = self._calendar_candidate(user_id, {
            "title": title, "start_at": start_at, "end_at": end_at,
            "timezone": timezone_name, "location": location, "description": description,
            "buffer_before_minutes": buffer_before_minutes,
            "buffer_after_minutes": buffer_after_minutes,
        })
        # _manage_transaction=False lets an approval executor write
        # inside the approval transaction so both commit/roll back.
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            count = self.db.execute(
                "SELECT COUNT(*) FROM calendar_events WHERE user_id=?", (user_id,)
            ).fetchone()[0]
            if count >= MAX_CALENDAR_EVENTS_PER_USER:
                raise CalendarError("calendar event limit reached")
            conflicts = self._calendar_conflicts_locked(
                user_id, candidate["start_at"], candidate["end_at"],
                candidate["buffer_before_minutes"], candidate["buffer_after_minutes"],
            )
            if conflicts and confirm_conflicts is not True:
                raise CalendarError("calendar conflict requires confirmation", "conflict")
            event_id = secrets.token_urlsafe(12)
            self.db.execute(
                """
                INSERT INTO calendar_events(
                    id,user_id,title,start_at,end_at,timezone,location,description,status,
                    buffer_before_minutes,buffer_after_minutes,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?, 'confirmed',?,?,?,?)
                """,
                (
                    event_id, user_id, candidate["title"], candidate["start_at"],
                    candidate["end_at"], candidate["timezone"], candidate["location"],
                    candidate["description"], candidate["buffer_before_minutes"],
                    candidate["buffer_after_minutes"], now, now,
                ),
            )
            self._audit_locked(user_id, "calendar.created", {"event_id": event_id}, now)
            row = self._calendar_row(user_id, event_id)
            return {"item": self._event_dict(row), "conflicts": conflicts}

    def get_calendar_event(self, user_id: str, event_id: str) -> dict[str, Any] | None:
        with self.lock:
            row = self._calendar_row(user_id, event_id)
            return self._event_dict(row) if row is not None else None

    def update_calendar_event(
        self, user_id: str, event_id: str, changes: dict[str, Any],
        now: float | None = None, *, confirm_conflicts: bool = False,
        _manage_transaction: bool = True,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            candidate = self._calendar_candidate(user_id, changes, event_id)
            conflicts = [] if candidate["status"] == "cancelled" else self._calendar_conflicts_locked(
                user_id, candidate["start_at"], candidate["end_at"],
                candidate["buffer_before_minutes"], candidate["buffer_after_minutes"],
                exclude_id=event_id,
            )
            if conflicts and confirm_conflicts is not True:
                raise CalendarError("calendar conflict requires confirmation", "conflict")
            self.db.execute(
                """
                UPDATE calendar_events SET title=?,start_at=?,end_at=?,timezone=?,location=?,
                    description=?,status=?,buffer_before_minutes=?,buffer_after_minutes=?,updated_at=?
                WHERE user_id=? AND id=?
                """,
                (
                    candidate["title"], candidate["start_at"], candidate["end_at"],
                    candidate["timezone"], candidate["location"], candidate["description"],
                    candidate["status"], candidate["buffer_before_minutes"],
                    candidate["buffer_after_minutes"], now, user_id, event_id,
                ),
            )
            self._audit_locked(
                user_id, "calendar.updated",
                {"event_id": event_id, "status": candidate["status"]}, now,
            )
            updated = self._calendar_row(user_id, event_id)
            return {"item": self._event_dict(updated), "conflicts": conflicts}

    def delete_calendar_event(
        self, user_id: str, event_id: str, now: float | None = None, *, confirm: bool = False,
        _manage_transaction: bool = True,
    ) -> bool:
        if confirm is not True:
            raise CalendarError("confirmed event deletion required", "confirmation_required")
        now = float(time.time() if now is None else now)
        transaction = self.db if _manage_transaction else nullcontext()
        with self.lock, transaction:
            row = self._calendar_row(user_id, event_id)
            if row is None:
                return False
            self.db.execute("DELETE FROM calendar_events WHERE user_id=? AND id=?", (user_id, event_id))
            self._audit_locked(user_id, "calendar.deleted", {"event_id": event_id}, now)
            return True

    def list_calendar_events(
        self, user_id: str, start_at: Any = None, end_at: Any = None, *,
        date: str | None = None, view: str = "agenda", timezone_name: str = DEFAULT_TIMEZONE,
        now: float | None = None,
    ) -> dict[str, Any]:
        if view not in {"day", "week", "agenda"}:
            raise CalendarError("invalid calendar view")
        now = float(time.time() if now is None else now)
        zone = _zone(timezone_name)
        if date is not None:
            try:
                day = datetime.strptime(date, "%Y-%m-%d").date()
            except (TypeError, ValueError) as exc:
                raise CalendarError("invalid calendar date") from exc
            anchor = datetime.combine(day, datetime.min.time(), tzinfo=zone)
        else:
            anchor = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0)
        if view == "week":
            anchor -= timedelta(days=anchor.weekday())
        days = 1 if view == "day" else 7
        range_start = anchor.timestamp()
        range_end = (anchor + timedelta(days=days)).timestamp()
        if start_at is not None:
            range_start = _timestamp(start_at, timezone_name, "range start")
        if end_at is not None:
            range_end = _timestamp(end_at, timezone_name, "range end")
        if range_end <= range_start:
            raise CalendarError("invalid calendar range")
        with self.lock:
            rows = self.db.execute(
                """
                SELECT * FROM calendar_events
                WHERE user_id=? AND status='confirmed' AND start_at<? AND end_at>?
                ORDER BY start_at,id
                """,
                (user_id, range_end, range_start),
            ).fetchall()
            items = [self._event_dict(row) for row in rows]
        return {
            "items": items, "view": view, "timezone": timezone_name,
            "start_at": range_start, "end_at": range_end,
        }

    def owned_calendar_events(self, user_id: str) -> list[dict[str, Any]]:
        """All owned events, any status, bounded by the per-owner cap.

        Legacy over-cap data fails closed instead of truncating: a
        truncated scan could make a duplicated title look unique (or
        hide the only match), so title resolution must never guess
        from a partial list. Exact-id reads do not use this scan.
        """
        with self.lock:
            rows = self.db.execute(
                """
                SELECT * FROM calendar_events
                WHERE user_id=? ORDER BY start_at,id LIMIT ?
                """,
                (user_id, MAX_CALENDAR_EVENTS_PER_USER + 1),
            ).fetchall()
            if len(rows) > MAX_CALENDAR_EVENTS_PER_USER:
                raise CalendarError(
                    "owned calendar event scan exceeds the per-owner cap",
                    "calendar_scan_truncated",
                )
            return [self._event_dict(row) for row in rows]

    def calendar_conflict_report(
        self, user_id: str, limit: int = MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
    ) -> dict[str, Any]:
        """Return at most ``limit`` unique confirmed-event conflict pairs.

        The scan stops at the first pair beyond the limit, so a dense calendar
        does not materialize a quadratic response.  ``total_count`` is exact
        only for a complete scan; partial results explicitly set both
        ``partial`` and ``truncated`` and leave the total unknown.
        """
        limit = _calendar_conflict_limit(limit, MAX_CALENDAR_CONFLICT_REPORT_ITEMS)
        with self.lock:
            # The existing per-owner event cap is also a hard scan bound.  One
            # extra row detects legacy or manually populated over-cap data.
            raw_rows = self.db.execute(
                """
                SELECT * FROM calendar_events
                WHERE user_id=? AND status='confirmed' ORDER BY start_at,id
                LIMIT ?
                """,
                (user_id, MAX_CALENDAR_EVENTS_PER_USER + 1),
            ).fetchall()
            event_scan_truncated = len(raw_rows) > MAX_CALENDAR_EVENTS_PER_USER
            rows = raw_rows[:MAX_CALENDAR_EVENTS_PER_USER]
            conflicts: list[dict[str, Any]] = []
            conflict_truncated = False
            stop = False
            for index, row in enumerate(rows):
                effective_start = row["start_at"] - row["buffer_before_minutes"] * 60
                effective_end = row["end_at"] + row["buffer_after_minutes"] * 60
                for other in rows[index + 1:]:
                    other_start = other["start_at"] - other["buffer_before_minutes"] * 60
                    other_end = other["end_at"] + other["buffer_after_minutes"] * 60
                    if effective_start >= other_end or effective_end <= other_start:
                        continue
                    if len(conflicts) >= limit:
                        # A further pair proves truncation without counting or
                        # retaining the remaining quadratic pair set.
                        conflict_truncated = True
                        stop = True
                        break
                    events = [
                        {
                            "id": row["id"], "title": row["title"],
                            "start_at": row["start_at"], "end_at": row["end_at"],
                        },
                        {
                            "id": other["id"], "title": other["title"],
                            "start_at": other["start_at"], "end_at": other["end_at"],
                        },
                    ]
                    events.sort(key=lambda event: event["id"])
                    conflicts.append({
                        "event_ids": [event["id"] for event in events],
                        "events": events,
                        "overlap_seconds": max(
                            0.0,
                            min(effective_end, other_end)
                            - max(effective_start, other_start),
                        ),
                    })
                if stop:
                    break
        partial = conflict_truncated or event_scan_truncated
        return {
            "items": conflicts,
            "count": len(conflicts),
            "total_count": None if partial else len(conflicts),
            "total_count_exact": not partial,
            "limit": limit,
            "truncated": partial,
            "partial": partial,
            "conflict_truncated": conflict_truncated,
            "event_scan_truncated": event_scan_truncated,
            "events_scanned": len(rows),
            "event_scan_limit": MAX_CALENDAR_EVENTS_PER_USER,
        }

    def simulate_calendar_sync(
        self, user_id: str, scenario: str = "complete", now: float | None = None,
        timezone_name: str = DEFAULT_TIMEZONE, *,
        conflict_limit: int = MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
    ) -> dict[str, Any]:
        """Dry-run owner events against the existing synthetic calendar fixture."""
        from .calendar_preparation import CALENDAR_SYNC_SCENARIOS
        from .calendar_preparation import simulate_calendar_sync as build_simulation
        from .integrations import fetch_provider

        if scenario not in CALENDAR_SYNC_SCENARIOS:
            raise CalendarError("unknown calendar sync scenario", "invalid_calendar_sync")
        now = float(time.time() if now is None else now)
        if not math.isfinite(now) or now < 0:
            raise CalendarError("invalid simulation time", "invalid_calendar_sync")
        _zone(timezone_name)
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM calendar_events WHERE user_id=? ORDER BY start_at,id",
                (user_id,),
            ).fetchall()
            local_events = [self._event_dict(row) for row in rows]
            conflict_report = self.calendar_conflict_report(
                user_id, limit=conflict_limit
            )
            local_conflicts = conflict_report["items"]
        # fetch_provider is the repository's local synthetic fixture factory;
        # it has no HTTP client and is not a live calendar connection.
        fixture = fetch_provider("calendar", scenario, now)
        result = build_simulation(
            local_events, fixture, scenario=scenario, default_timezone=timezone_name,
        )
        result["local_conflicts"] = local_conflicts
        result["local_conflicts_meta"] = {
            key: value for key, value in conflict_report.items() if key != "items"
        }
        result["local_conflicts_truncated"] = conflict_report["truncated"]
        result["local_conflicts_partial"] = conflict_report["partial"]
        partial_reasons = list(result.get("partial_reasons", []))
        if conflict_report["conflict_truncated"]:
            partial_reasons.append("local_conflict_report_truncated")
        if conflict_report["event_scan_truncated"]:
            partial_reasons.append("local_conflict_event_scan_truncated")
        result["partial"] = bool(partial_reasons)
        result["truncated"] = conflict_report["truncated"]
        result["partial_reasons"] = partial_reasons
        return result

    def invitation_draft(
        self, user_id: str, event_id: str, recipient: str = "", message: str = "",
        now: float | None = None,
    ) -> dict[str, Any]:
        now = float(time.time() if now is None else now)
        recipient = _text(recipient, "invitation recipient", 200)
        message = _text(message, "invitation message", 1000)
        with self.lock:
            row = self._calendar_row(user_id, event_id)
            if row is None:
                raise CalendarError("event not found", "not_found")
            event = self._event_dict(row)
        body = f"دعوة إلى: {event['title']}\n{event['start_local']} — {event['end_local']}"
        if event["location"]:
            body += f"\nالمكان: {event['location']}"
        if message:
            body += f"\n{message}"
        self.record_event(
            user_id, "calendar.invitation_drafted", {"event_id": event_id}, now,
        )
        return {
            "to": recipient, "subject": f"دعوة: {event['title']}", "body": body,
            "format": "text/plain", "send": False, "live": False, "external_action": False,
        }

    # ---- portable backup sections ----------------------------------------
    def export_calendar(self, user_id: str) -> dict[str, list[dict[str, Any]]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM calendar_events WHERE user_id=? ORDER BY created_at,id", (user_id,)
            ).fetchall()
        return {"calendar_events": [{
            "title": row["title"], "start_at": row["start_at"], "end_at": row["end_at"],
            "timezone": row["timezone"], "location": row["location"],
            "description": row["description"], "status": row["status"],
            "buffer_before_minutes": row["buffer_before_minutes"],
            "buffer_after_minutes": row["buffer_after_minutes"],
            "created_at": row["created_at"], "updated_at": row["updated_at"],
        } for row in rows]}

    def validate_calendar_backup(self, items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, list) or len(items) > MAX_CALENDAR_EVENTS_PER_USER:
            raise CalendarError("invalid calendar backup")
        result = []
        for item in items:
            if not isinstance(item, dict):
                raise CalendarError("invalid calendar event backup")
            start = _backup_time(item.get("start_at"), "event start")
            end = _backup_time(item.get("end_at"), "event end")
            if end <= start or end - start > MAX_CALENDAR_EVENT_SECONDS:
                raise CalendarError("invalid event duration")
            timezone_name = item.get("timezone", DEFAULT_TIMEZONE)
            _zone(timezone_name)
            status = item.get("status", "confirmed")
            if status not in {"confirmed", "cancelled"}:
                raise CalendarError("invalid event status")
            result.append({
                "title": _text(item.get("title"), "event title", 200, required=True),
                "start_at": start, "end_at": end, "timezone": timezone_name,
                "location": _text(item.get("location", ""), "event location", 500),
                "description": _text(item.get("description", ""), "event description", 5000),
                "status": status,
                "buffer_before_minutes": _buffer(item.get("buffer_before_minutes", 0), "buffer before"),
                "buffer_after_minutes": _buffer(item.get("buffer_after_minutes", 0), "buffer after"),
                "created_at": _backup_time(item.get("created_at"), "event created_at"),
                "updated_at": _backup_time(item.get("updated_at"), "event updated_at"),
            })
        return result

    def restore_calendar_locked(self, user_id: str, events: list[dict[str, Any]]) -> None:
        for item in events:
            self.db.execute(
                """
                INSERT INTO calendar_events(
                    id,user_id,title,start_at,end_at,timezone,location,description,status,
                    buffer_before_minutes,buffer_after_minutes,created_at,updated_at
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (secrets.token_urlsafe(12), user_id, item["title"], item["start_at"],
                 item["end_at"], item["timezone"], item["location"], item["description"],
                 item["status"], item["buffer_before_minutes"], item["buffer_after_minutes"],
                 item["created_at"], item["updated_at"]),
            )


__all__ = [
    "CalendarError", "CalendarMixin", "MAX_CALENDAR_BUFFER_MINUTES",
    "MAX_CALENDAR_EVENTS_PER_USER",
]
