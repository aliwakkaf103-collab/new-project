"""Simulation-only calendar sync contracts and timezone evidence.

This module deliberately has no provider client, credential lookup, OAuth flow,
or network I/O.  It defines a small canonical event contract, proves the local
IANA-zone resolution policy with deterministic evidence, and turns local events
plus the existing synthetic calendar fixture into a dry-run plan.  A plan is not
a synchronization operation: ``applied`` and ``external_action`` stay false.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from .calendar import (
    MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
    MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
    MAX_CALENDAR_EVENT_SECONDS,
    MAX_CALENDAR_EVENTS_PER_USER,
    CalendarError,
    _buffer,
    _local_label,
    _text,
    _timestamp,
    _zone,
)
from .scheduling import DEFAULT_TIMEZONE, ScheduleError, resolve_local

CALENDAR_SYNC_CONTRACT_VERSION = 1
MAX_CALENDAR_SYNC_ITEMS = 500
CALENDAR_SYNC_SCENARIOS = ("complete", "partial", "rate_limited", "unavailable")
CALENDAR_SYNC_ACTIONS = (
    "unchanged", "would_create", "would_import", "review", "local_cancelled",
    "ignored_cancelled",
)

_CANONICAL_FIELDS = (
    "title", "start_at", "end_at", "timezone", "location", "description",
    "status", "buffer_before_minutes", "buffer_after_minutes",
)
_CONTENT_FIELDS = (
    "title", "start_at", "end_at", "timezone", "location", "description",
)
_METADATA_FIELDS = {
    "id", "sync_key", "source", "created_at", "updated_at", "start_local",
    "end_local",
}


def _hash_payload(value: dict[str, Any]) -> str:
    encoded = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _metadata_time(value: Any, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CalendarError(f"invalid {label}", "invalid_calendar_sync")
    result = float(value)
    if not math.isfinite(result) or result < 0:
        raise CalendarError(f"invalid {label}", "invalid_calendar_sync")
    return result


def canonical_calendar_event(
    item: Any, default_timezone: str = DEFAULT_TIMEZONE, *, fixture: bool = False,
) -> dict[str, Any]:
    """Validate and normalize one event without retaining provider identity.

    Fixture items may use the existing synthetic ``start``/``end`` aliases.
    Unknown fields, non-synthetic sources, inconsistent local labels, invalid
    durations, and non-finite timestamps fail closed.  The returned hashes are
    deterministic and exclude owner ids and random local/fixture ids.
    """
    if not isinstance(item, dict):
        raise CalendarError("calendar sync event must be an object", "invalid_calendar_sync")
    if any(not isinstance(key, str) for key in item):
        raise CalendarError("calendar sync fields must be strings", "invalid_calendar_sync")
    allowed = set(_CANONICAL_FIELDS) | _METADATA_FIELDS
    if fixture:
        allowed |= {"start", "end"}
    unknown = set(item) - allowed
    if unknown:
        raise CalendarError(
            f"unknown calendar sync fields: {sorted(unknown)}", "invalid_calendar_sync"
        )
    if fixture and ({"start", "end"} & set(item)):
        if "start_at" in item or "end_at" in item:
            raise CalendarError(
                "fixture event cannot mix start/end aliases", "invalid_calendar_sync"
            )
        item = {**item, "start_at": item.get("start"), "end_at": item.get("end")}

    event_id = item.get("id")
    if event_id is not None and (
        not isinstance(event_id, str) or not event_id.strip()
        or any(ord(char) < 32 for char in event_id) or len(event_id) > 180
    ):
        raise CalendarError("invalid calendar sync event id", "invalid_calendar_sync")
    sync_key = item.get("sync_key", event_id)
    if sync_key is not None and (
        not isinstance(sync_key, str) or not sync_key.strip()
        or any(ord(char) < 32 for char in sync_key) or len(sync_key) > 180
    ):
        raise CalendarError("invalid calendar sync key", "invalid_calendar_sync")
    source = item.get("source")
    if source is not None and (
        not isinstance(source, str) or not source.startswith("synthetic://")
        or len(source) > 200
    ):
        raise CalendarError("calendar sync source must be synthetic", "invalid_calendar_sync")
    if fixture and source != "synthetic://calendar":
        raise CalendarError("fixture event has an invalid source", "invalid_calendar_sync")

    timezone_name = item.get("timezone", default_timezone)
    _zone(timezone_name)
    start = _timestamp(item.get("start_at"), timezone_name, "event start")
    end = _timestamp(item.get("end_at"), timezone_name, "event end")
    if end <= start or end - start > MAX_CALENDAR_EVENT_SECONDS:
        raise CalendarError("invalid event duration", "invalid_calendar_sync")
    status = item.get("status", "confirmed")
    if not isinstance(status, str) or status not in {"confirmed", "cancelled"}:
        raise CalendarError("invalid event status", "invalid_calendar_sync")
    values = {
        "title": _text(item.get("title"), "event title", 200, required=True),
        "start_at": start,
        "end_at": end,
        "timezone": timezone_name,
        "location": _text(item.get("location", ""), "event location", 500),
        "description": _text(item.get("description", ""), "event description", 5000),
        "status": status,
        "buffer_before_minutes": _buffer(
            item.get("buffer_before_minutes", 0), "buffer before"
        ),
        "buffer_after_minutes": _buffer(
            item.get("buffer_after_minutes", 0), "buffer after"
        ),
    }
    try:
        start_local = _local_label(start, timezone_name)
        end_local = _local_label(end, timezone_name)
    except (OverflowError, OSError, ValueError) as exc:
        raise CalendarError("calendar sync timestamp is out of range", "invalid_calendar_sync") from exc
    for key, expected in (("start_local", start_local), ("end_local", end_local)):
        if key in item and item[key] != expected:
            raise CalendarError(
                f"inconsistent {key} in calendar sync event", "invalid_calendar_sync"
            )
    _metadata_time(item.get("created_at"), "event created_at")
    _metadata_time(item.get("updated_at"), "event updated_at")
    content = {key: values[key] for key in _CONTENT_FIELDS}
    fingerprint = {**content, **{
        key: values[key] for key in (
            "status", "buffer_before_minutes", "buffer_after_minutes"
        )
    }}
    return {
        **values,
        "id": event_id,
        "sync_key": sync_key,
        "source": source,
        "start_local": start_local,
        "end_local": end_local,
        "content_key": _hash_payload(content),
        "fingerprint": _hash_payload(fingerprint),
    }


def calendar_sync_contract() -> dict[str, Any]:
    """Return the disabled, provider-agnostic local sync contract manifest."""
    return {
        "contract": "local-calendar-sync",
        "version": CALENDAR_SYNC_CONTRACT_VERSION,
        "mode": "preparation_only",
        "simulation_only": True,
        "owner_scope": "user_id",
        "sync_persistence": "none",
        "fixture_source": "synthetic://calendar",
        "conflict_limits": {
            "report_items": MAX_CALENDAR_CONFLICT_REPORT_ITEMS,
            "preview_items": MAX_CALENDAR_CONFLICT_PREVIEW_ITEMS,
            "event_scan_limit": MAX_CALENDAR_EVENTS_PER_USER,
            "early_stop": True,
            "partial_fields": ["partial", "truncated", "total_count_exact"],
        },
        "canonical_fields": list(_CANONICAL_FIELDS),
        "timestamp_policy": {
            "storage": "UTC epoch seconds",
            "naive_local": "IANA zone resolution; first fold, nearest valid minute for gaps",
            "aware_input": "offset is preserved through conversion to epoch seconds",
            "fingerprint": "deterministic sha256 of canonical JSON; owner/id excluded",
        },
        "matching_policy": {
            "primary": "explicit sync_key or event id",
            "fallback": "canonical content hash",
            "fuzzy_matching": False,
            "missing_remote_means_delete": False,
            "changed_matches": "review; no direction is guessed",
        },
        "lifecycle_operations": [
            {"operation": "list", "scope": "owner", "status": "local_available"},
            {"operation": "create", "scope": "owner", "status": "local_available"},
            {"operation": "update", "scope": "owner", "status": "local_available"},
            {"operation": "cancel", "scope": "owner", "status": "local_available"},
            {"operation": "delete", "scope": "owner", "status": "confirmed_local_delete"},
        ],
        "simulated_actions": list(CALENDAR_SYNC_ACTIONS),
        "blocked_operations": [
            "oauth", "credential_lookup", "live_fetch", "link_account",
            "push", "send", "publish", "remote_delete",
        ],
        "consent": {
            "applies_to": "future_live_sync", "required": True,
            "granted": False, "status": "not_requested",
            "real_account_linking": False,
        },
        "activation_blockers": [
            "owner explicit approval and a separately reviewed provider contract",
            "least-privilege read-only scope review before any future live read",
            "no provider write, remote delete, send, or account-linking capability in this batch",
            "credential, network, retention, and recovery review before activation",
        ],
        "network_enabled": False,
        "oauth_enabled": False,
        "credential_lookup": False,
        "real_account_connections": False,
        "external_action": False,
        "live": False,
    }


def _round_trip(candidate: datetime, zone: Any) -> datetime | None:
    try:
        return datetime.fromtimestamp(candidate.timestamp(), zone).replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def _fold_details(naive: datetime, zone: Any) -> list[dict[str, Any]]:
    result = []
    for fold in (0, 1):
        candidate = naive.replace(tzinfo=zone, fold=fold)
        valid = _round_trip(candidate, zone) == naive
        offset = candidate.utcoffset()
        entry: dict[str, Any] = {
            "fold": fold,
            "valid": valid,
            "offset_seconds": int(offset.total_seconds()) if offset is not None else None,
            "utc": None,
        }
        if valid:
            try:
                entry["utc"] = datetime.fromtimestamp(
                    candidate.timestamp(), timezone.utc
                ).isoformat()
            except (OverflowError, OSError, ValueError):
                entry["valid"] = False
        result.append(entry)
    return result


def _local_evidence(naive: datetime, zone: Any) -> dict[str, Any]:
    folds = _fold_details(naive, zone)
    valid_folds = [entry for entry in folds if entry["valid"]]
    offsets = {entry["offset_seconds"] for entry in valid_folds}
    if len(valid_folds) == 2 and len(offsets) == 2:
        classification = "ambiguous"
        policy = "first_fold"
    elif valid_folds:
        classification = "normal"
        policy = "exact_local_time"
    else:
        classification = "nonexistent"
        policy = "nearest_valid_minute_prefer_forward"
    try:
        resolved = resolve_local(naive, zone)
    except ScheduleError as exc:
        raise CalendarError("cannot resolve local calendar time", "invalid_timezone_evidence") from exc
    offset = resolved.utcoffset()
    shifted_minutes = None
    if classification == "nonexistent":
        shifted_minutes = int(
            (resolved.replace(tzinfo=None) - naive).total_seconds() / 60
        )
    return {
        "requested_local": naive.isoformat(),
        "classification": classification,
        "policy": policy,
        "selected": {
            "local": resolved.isoformat(),
            "utc": datetime.fromtimestamp(resolved.timestamp(), timezone.utc).isoformat(),
            "offset_seconds": int(offset.total_seconds()) if offset is not None else None,
            "fold": resolved.fold,
        },
        "folds": folds,
        "shifted_minutes": shifted_minutes,
    }


def _day_boundary(naive: datetime, zone: Any) -> datetime | None:
    """Resolve a day boundary, preferring the first fold and forward gaps."""
    for fold in (0, 1):
        candidate = naive.replace(tzinfo=zone, fold=fold)
        if _round_trip(candidate, zone) == naive:
            return candidate
    # A midnight gap must not move the start of a day into the previous date.
    # Search only forward and only within the requested local date.
    for distance in range(1, 24 * 60 + 1):
        candidate_naive = naive + timedelta(minutes=distance)
        if candidate_naive.date() != naive.date():
            break
        candidate = candidate_naive.replace(tzinfo=zone, fold=0)
        if _round_trip(candidate, zone) == candidate_naive:
            return candidate
    return None


def _day_range_evidence(day: Any, zone: Any) -> dict[str, Any]:
    start_naive = datetime.combine(day, datetime.min.time())
    end_naive = start_naive + timedelta(days=1)
    start = _day_boundary(start_naive, zone)
    end = _day_boundary(end_naive, zone)
    result: dict[str, Any] = {
        "date": day.isoformat(),
        "requested_start": start_naive.isoformat(),
        "requested_end": end_naive.isoformat(),
        "wall_clock_days": 1,
        "dst_aware": True,
        "boundary_policy": "first fold; nonexistent midnight moves forward within the date",
    }
    if start is None or end is None:
        result.update({
            "start_at": None, "end_at": None, "elapsed_hours": None,
            "valid": False, "reason": "no valid boundary within the local date",
        })
        return result
    start_at = start.timestamp()
    end_at = end.timestamp()
    if end_at <= start_at:
        result.update({
            "start_at": None, "end_at": None, "elapsed_hours": None,
            "valid": False, "reason": "invalid local day range",
        })
        return result
    result.update({
        "start_at": start_at, "end_at": end_at,
        "elapsed_hours": (end_at - start_at) / 3600, "valid": True,
    })
    return result


def _transition_scan(zone: Any, year: int) -> list[dict[str, Any]]:
    """Find hourly brackets, then refine each offset change to the second."""
    start = datetime(year, 1, 1, tzinfo=timezone.utc)
    end = datetime(year + 1, 1, 1, tzinfo=timezone.utc)
    hours = int((end - start).total_seconds() // 3600)
    previous = start
    previous_offset = previous.astimezone(zone).utcoffset()
    transitions: list[dict[str, Any]] = []
    for hour in range(1, hours + 1):
        current = start + timedelta(hours=hour)
        current_offset = current.astimezone(zone).utcoffset()
        if current_offset != previous_offset:
            # Hourly sampling finds the bracket; binary search avoids losing
            # half-hour folds/gaps or sampling the wrong side of midnight.
            low = int(previous.timestamp())
            high = int(current.timestamp())
            while high - low > 1:
                middle = (low + high) // 2
                middle_offset = datetime.fromtimestamp(
                    middle, timezone.utc
                ).astimezone(zone).utcoffset()
                if middle_offset == previous_offset:
                    low = middle
                else:
                    high = middle
            transition = datetime.fromtimestamp(high, timezone.utc)
            before = transition - timedelta(seconds=1)
            before_local = before.astimezone(zone).replace(tzinfo=None)
            after_local = transition.astimezone(zone).replace(tzinfo=None)
            if current_offset > previous_offset:
                # The nonexistent interval starts just after the last valid
                # second and ends at the first valid local time after it.
                interval_start = before_local + timedelta(seconds=1)
                interval_end = after_local
                kind = "spring_forward"
            else:
                # The repeated interval starts at the post-transition local
                # time and ends just after the last pre-transition second.
                interval_start = after_local
                interval_end = before_local + timedelta(seconds=1)
                kind = "fall_back"
            if interval_end > interval_start:
                requested_local = interval_start + (interval_end - interval_start) / 2
            else:
                # Unusual date-line/political changes may not form a simple
                # gap/fold.  Still return deterministic evidence for the scan.
                requested_local = before_local + (after_local - before_local) / 2
            transitions.append({
                "kind": kind,
                "before_utc": before.isoformat(),
                "after_utc": transition.isoformat(),
                "before_offset_seconds": int(previous_offset.total_seconds()),
                "after_offset_seconds": int(current_offset.total_seconds()),
                "requested_local": requested_local,
                "local_date": after_local.date(),
            })
        previous = current
        previous_offset = current_offset
    return transitions


def calendar_timezone_evidence(
    timezone_name: str = DEFAULT_TIMEZONE, year: int = 2026,
) -> dict[str, Any]:
    """Return deterministic normal/fold/gap and DST day-length evidence.

    Transition discovery is a bounded one-hour scan of the requested calendar
    year.  It is evidence about the installed IANA zone database, not a claim
    about a provider's timezone service or a downloaded tzdata file.
    """
    if isinstance(year, bool) or not isinstance(year, int) or not 2000 <= year <= 2100:
        raise CalendarError("invalid timezone evidence year", "invalid_timezone_evidence")
    zone = _zone(timezone_name)
    all_transitions = _transition_scan(zone, year)
    transitions = all_transitions[:4]
    transition_items = []
    day_ranges = []
    for transition in transitions:
        local = _local_evidence(transition["requested_local"], zone)
        transition_items.append({
            "kind": transition["kind"],
            "before_utc": transition["before_utc"],
            "after_utc": transition["after_utc"],
            "before_offset_seconds": transition["before_offset_seconds"],
            "after_offset_seconds": transition["after_offset_seconds"],
            "local_time": local,
        })
        day_ranges.append(_day_range_evidence(transition["local_date"], zone))
    normal = _local_evidence(datetime(year, 6, 15, 9, 0), zone)
    return {
        "mode": "timezone_evidence",
        "timezone": timezone_name,
        "year": year,
        "source": "local_zoneinfo",
        "policy": {
            "ambiguous": "choose fold=0 (the first occurrence)",
            "nonexistent": "move to the nearest valid minute, preferring forward",
            "aware_input": "convert the supplied offset to an epoch timestamp",
        },
        "normal": normal,
        "transitions": transition_items,
        "day_ranges": day_ranges,
        "transition_scan": {
            "interval_seconds": 3600,
            "scan_window": "UTC calendar year",
            "found": len(all_transitions),
            "returned_limit": 4,
            "truncated": len(all_transitions) > 4,
        },
        "network_used": False,
        "live": False,
    }


def _action(action: str, **values: Any) -> dict[str, Any]:
    return {"action": action, **values}


def _validate_unique_sync_keys(events: list[dict[str, Any]], label: str) -> None:
    seen: set[str] = set()
    for event in events:
        key = event["sync_key"]
        if key is None:
            continue
        if key in seen:
            raise CalendarError(
                f"duplicate {label} sync key", "invalid_calendar_sync"
            )
        seen.add(key)


def simulate_calendar_sync(
    local_events: Any, fixture_result: Any, *, scenario: str = "complete",
    default_timezone: str = DEFAULT_TIMEZONE,
) -> dict[str, Any]:
    """Build a conservative dry-run plan from owner events and a synthetic fixture.

    Exact sync keys or canonical content matches are ``unchanged``; changed
    matches are ``review`` rather than guessed updates.  Unmatched confirmed
    rows are labelled ``would_create``/``would_import`` only as simulations.
    Missing remote rows never imply deletion, and no method writes to the store.
    """
    if scenario not in CALENDAR_SYNC_SCENARIOS:
        raise CalendarError("unknown calendar sync scenario", "invalid_calendar_sync")
    if not isinstance(local_events, list) or len(local_events) > MAX_CALENDAR_SYNC_ITEMS:
        raise CalendarError("invalid local calendar sync events", "invalid_calendar_sync")
    if not isinstance(fixture_result, dict):
        raise CalendarError("invalid synthetic calendar fixture", "invalid_calendar_sync")
    if scenario in {"rate_limited", "unavailable"}:
        # Validate the outage contract too: never turn an unavailable source
        # into a create/import plan, even when its payload is malformed.
        if fixture_result.get("items", []) != []:
            raise CalendarError("unavailable fixture contains events", "invalid_calendar_sync")
    if (
        fixture_result.get("source") != "synthetic://calendar"
        or fixture_result.get("mode") != "simulation"
        or fixture_result.get("live") is not False
        or fixture_result.get("data_only") is not True
    ):
        raise CalendarError("calendar fixture is not synthetic simulation data", "invalid_calendar_sync")
    expected_status = {
        "complete": "ok", "partial": "partial",
        "rate_limited": "rate_limited", "unavailable": "unavailable",
    }[scenario]
    if fixture_result.get("status") != expected_status:
        raise CalendarError("calendar fixture scenario mismatch", "invalid_calendar_sync")
    _zone(default_timezone)
    local = [canonical_calendar_event(item, default_timezone) for item in local_events]
    _validate_unique_sync_keys(local, "local")
    result: dict[str, Any] = {
        "contract": "local-calendar-sync",
        "version": CALENDAR_SYNC_CONTRACT_VERSION,
        "mode": "simulation",
        "scenario": scenario,
        "status": expected_status,
        "source": "synthetic://calendar",
        "actions": [],
        "applied": False,
        "mutated": False,
        "external_action": False,
        "network_used": False,
        "real_account_data": False,
        "live": False,
        "matching_policy": "exact sync key/content only; changed matches require review",
        "warnings": [fixture_result.get("warning")] if fixture_result.get("warning") else [],
    }
    partial_reasons: list[str] = []
    if expected_status == "partial":
        partial_reasons.append("partial_synthetic_fixture")
    elif expected_status in {"rate_limited", "unavailable"}:
        partial_reasons.append(f"{expected_status}_synthetic_fixture")
    result["partial"] = bool(partial_reasons)
    result["truncated"] = False
    result["partial_reasons"] = partial_reasons
    if scenario in {"rate_limited", "unavailable"}:
        result.update({
            "local_event_count": len(local), "fixture_event_count": 0,
            "counts": {}, "non_actions": [
                "No local or fixture event was changed.",
                "No live calendar was contacted or linked.",
            ],
        })
        return result

    raw_items = fixture_result.get("items", [])
    if not isinstance(raw_items, list) or len(raw_items) > MAX_CALENDAR_SYNC_ITEMS:
        raise CalendarError("invalid synthetic calendar fixture items", "invalid_calendar_sync")
    remote = [
        canonical_calendar_event(item, default_timezone, fixture=True) for item in raw_items
    ]
    _validate_unique_sync_keys(remote, "fixture")
    actions: list[dict[str, Any]] = []
    used_remote: set[int] = set()
    blocked_remote: set[int] = set()
    for local_event in local:
        candidates = [
            index for index, remote_event in enumerate(remote)
            if index not in used_remote and index not in blocked_remote
            and local_event["sync_key"] is not None
            and remote_event["sync_key"] == local_event["sync_key"]
        ]
        if not candidates:
            candidates = [
                index for index, remote_event in enumerate(remote)
                if index not in used_remote and index not in blocked_remote
                and remote_event["content_key"] == local_event["content_key"]
            ]
        if len(candidates) > 1:
            # Do not also emit import actions for rows that could not be
            # matched unambiguously.  A review is the only proposed outcome.
            blocked_remote.update(candidates)
            actions.append(_action(
                "review", local_event_id=local_event["id"],
                fixture_event_ids=[remote[index]["id"] for index in candidates],
                reason="ambiguous_canonical_match",
            ))
            continue
        if not candidates:
            if local_event["status"] == "cancelled":
                actions.append(_action(
                    "local_cancelled", local_event_id=local_event["id"],
                    target="none",
                ))
            else:
                actions.append(_action(
                    "would_create", local_event_id=local_event["id"],
                    target="synthetic_fixture", applied=False,
                ))
            continue
        index = candidates[0]
        used_remote.add(index)
        remote_event = remote[index]
        if local_event["fingerprint"] == remote_event["fingerprint"]:
            actions.append(_action(
                "unchanged", local_event_id=local_event["id"],
                fixture_event_id=remote_event["id"],
            ))
        else:
            changed = [
                key for key in _CANONICAL_FIELDS
                if local_event[key] != remote_event[key]
            ]
            actions.append(_action(
                "review", local_event_id=local_event["id"],
                fixture_event_id=remote_event["id"], changed_fields=changed,
                reason="matched_event_changed_requires_explicit_direction",
            ))
    for index, remote_event in enumerate(remote):
        if index in used_remote or index in blocked_remote:
            continue
        if remote_event["status"] == "cancelled":
            actions.append(_action(
                "ignored_cancelled", fixture_event_id=remote_event["id"], target="none"
            ))
        else:
            actions.append(_action(
                "would_import", fixture_event_id=remote_event["id"],
                target="local_calendar", applied=False,
            ))
    counts: dict[str, int] = {}
    for action in actions:
        counts[action["action"]] = counts.get(action["action"], 0) + 1
    result.update({
        "actions": actions,
        "local_event_count": len(local),
        "fixture_event_count": len(remote),
        "counts": counts,
        "non_actions": [
            "No local or fixture event was created, updated, cancelled, deleted, or sent.",
            "No live calendar was contacted or linked; missing remote rows do not imply deletion.",
        ],
    })
    return result


__all__ = [
    "CALENDAR_SYNC_ACTIONS",
    "CALENDAR_SYNC_CONTRACT_VERSION",
    "CALENDAR_SYNC_SCENARIOS",
    "MAX_CALENDAR_SYNC_ITEMS",
    "calendar_sync_contract",
    "calendar_timezone_evidence",
    "canonical_calendar_event",
    "simulate_calendar_sync",
]
