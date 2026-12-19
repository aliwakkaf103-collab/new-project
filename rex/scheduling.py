"""Local wall-clock helpers for notification policy.

The functions use IANA time zones and never contact a provider.  Ambiguous local
times choose the first fold; nonexistent times move to the nearest valid minute,
preferring forward.  That deterministic behavior is covered by focused tests.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Damascus"
RECURRENCE_KINDS = {"none", "interval", "daily", "weekly"}


class ScheduleError(ValueError):
    pass


def get_zone(name: str) -> ZoneInfo:
    if not isinstance(name, str) or not name.strip():
        raise ScheduleError("invalid time zone")
    try:
        return ZoneInfo(name.strip())
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ScheduleError("invalid time zone") from exc


def parse_clock(value: str) -> int:
    if not isinstance(value, str):
        raise ScheduleError("invalid quiet-hours time")
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ScheduleError("use HH:MM for quiet hours")
    try:
        hour, minute = (int(part) for part in parts)
    except ValueError as exc:
        raise ScheduleError("use HH:MM for quiet hours") from exc
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ScheduleError("invalid quiet-hours time")
    return hour * 60 + minute


def _round_trip(candidate: datetime, zone: ZoneInfo) -> datetime | None:
    try:
        return datetime.fromtimestamp(candidate.timestamp(), zone).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def resolve_local(naive: datetime, zone: ZoneInfo) -> datetime:
    """Resolve a naive local datetime without silently dropping an occurrence."""
    if naive.tzinfo is not None:
        raise ScheduleError("expected a naive local datetime")
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    first_round = _round_trip(first, zone)
    second_round = _round_trip(second, zone)
    if first_round == naive:
        # For an ambiguous time, fold=0 is the first occurrence.
        return first
    if second_round == naive:
        return second
    # A spring-forward gap has no valid fold.  Search nearby wall minutes and
    # prefer the next valid minute, then the previous one as a fallback.
    for distance in range(1, 181):
        for candidate_naive in (
            naive + timedelta(minutes=distance),
            naive - timedelta(minutes=distance),
        ):
            candidate = candidate_naive.replace(tzinfo=zone)
            if _round_trip(candidate, zone) == candidate_naive:
                return candidate
    raise ScheduleError("cannot resolve local time")


def is_ambiguous_local(naive: datetime, zone: ZoneInfo) -> bool:
    """True when a naive local time occurs twice (fall-back fold)."""
    if naive.tzinfo is not None:
        raise ScheduleError("expected a naive local datetime")
    first = naive.replace(tzinfo=zone, fold=0)
    second = naive.replace(tzinfo=zone, fold=1)
    return (
        first.utcoffset() != second.utcoffset()
        and _round_trip(first, zone) == naive
        and _round_trip(second, zone) == naive
    )


def make_recurrence_anchor(due_at: float, timezone_name: str) -> str:
    """Keep the intended naive local time, independent of UTC offset changes."""
    zone = get_zone(timezone_name)
    local = datetime.fromtimestamp(float(due_at), zone)
    return local.replace(tzinfo=None).isoformat()


def parse_recurrence_anchor(value: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ScheduleError("invalid recurrence anchor")
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ScheduleError("invalid recurrence anchor") from exc
    if parsed.tzinfo is not None:
        raise ScheduleError("recurrence anchor must be a naive local time")
    return parsed


def next_occurrence(
    due_at: float,
    recurrence: str,
    timezone_name: str,
    anchor: str | None,
    repeat_minutes: int,
) -> tuple[float, str | None]:
    """Return the immediate next occurrence and its next local anchor.

    Daily/weekly rules advance the naive anchor by calendar days, then resolve
    it in the IANA zone.  Thus 09:00 remains 09:00 across a 23/25-hour day.
    Interval rules intentionally use elapsed minutes instead.  When an
    interval anchor is present it records the series phase (set when a
    single occurrence was moved), so the next occurrence stays on the
    original phase instead of shifting with the moved occurrence.
    """
    if recurrence == "interval":
        if isinstance(repeat_minutes, bool) or not isinstance(repeat_minutes, int) or repeat_minutes <= 0:
            raise ScheduleError("interval recurrence needs a positive minute count")
        step_seconds = repeat_minutes * 60
        if anchor is None:
            return float(due_at) + step_seconds, None
        zone = get_zone(timezone_name)
        phase = resolve_local(parse_recurrence_anchor(anchor), zone).timestamp()
        steps = int((float(due_at) - phase) // step_seconds) + 1
        return phase + steps * step_seconds, anchor
    if recurrence not in {"daily", "weekly"}:
        raise ScheduleError("invalid recurrence kind")
    if anchor is None:
        raise ScheduleError("daily recurrence needs a local anchor")
    zone = get_zone(timezone_name)
    anchor_dt = parse_recurrence_anchor(anchor)
    step = timedelta(days=1 if recurrence == "daily" else 7)
    next_naive = anchor_dt + step
    # Normally one step is sufficient.  The guard also handles a manually
    # rescheduled due_at without allowing an infinite or corrupt schedule loop.
    for _ in range(10_000):
        next_dt = resolve_local(next_naive, zone)
        if next_dt.timestamp() > float(due_at):
            return next_dt.timestamp(), next_naive.isoformat()
        anchor_dt = next_naive
        next_naive = anchor_dt + step
    raise ScheduleError("cannot advance recurrence")


def quiet_info(
    now: float,
    timezone_name: str,
    quiet_start: int | None,
    quiet_end: int | None,
) -> dict[str, float | bool | None]:
    """Return whether a local quiet window is active and its next end epoch."""
    if quiet_start is None or quiet_end is None:
        return {"quiet": False, "deliver_at": None}
    if (
        isinstance(quiet_start, bool)
        or isinstance(quiet_end, bool)
        or not isinstance(quiet_start, int)
        or not isinstance(quiet_end, int)
        or not 0 <= quiet_start <= 1439
        or not 0 <= quiet_end <= 1439
        or quiet_start == quiet_end
    ):
        return {"quiet": False, "deliver_at": None}
    zone = get_zone(timezone_name)
    current = datetime.fromtimestamp(float(now), zone)
    current_minute = current.hour * 60 + current.minute
    if quiet_start < quiet_end:
        active = quiet_start <= current_minute < quiet_end
    else:
        active = current_minute >= quiet_start or current_minute < quiet_end
    if not active:
        return {"quiet": False, "deliver_at": None}

    if quiet_start < quiet_end:
        end_date = current.date()
    elif current_minute >= quiet_start:
        end_date = current.date() + timedelta(days=1)
    else:
        end_date = current.date()
    end_naive = datetime.combine(end_date, datetime.min.time()) + timedelta(minutes=quiet_end)
    deliver_at = resolve_local(end_naive, zone).timestamp()
    # DST transitions and unusual zone data must not produce a past release time.
    while deliver_at <= float(now):
        end_naive += timedelta(days=1)
        deliver_at = resolve_local(end_naive, zone).timestamp()
    return {"quiet": True, "deliver_at": deliver_at}


__all__ = [
    "DEFAULT_TIMEZONE",
    "RECURRENCE_KINDS",
    "ScheduleError",
    "get_zone",
    "is_ambiguous_local",
    "make_recurrence_anchor",
    "next_occurrence",
    "parse_clock",
    "parse_recurrence_anchor",
    "quiet_info",
    "resolve_local",
]
