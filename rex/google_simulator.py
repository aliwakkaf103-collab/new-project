"""Disabled, in-process Google read simulation. No app/API registration or I/O.

Only GoogleSimulatorHarness can prepare a reader. A reader is bound to a seeded
synthetic tenant outside the request; request strings cannot change that binding
or grant themselves a scope. Scope URIs are inert policy labels, not endpoints.
The harness is a test boundary, not a Python sandbox or a consent mechanism.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import OrderedDict, deque
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import RLock
from types import MappingProxyType
from typing import Any

from .google_simulator_fixtures import FIXTURE_VERSION, TENANTS, TEST_NOW, Row, fixtures

GMAIL_METADATA = "https://www.googleapis.com/auth/gmail.metadata"
CALENDAR_LIST = "https://www.googleapis.com/auth/calendar.calendarlist.readonly"
CALENDAR_EVENTS = "https://www.googleapis.com/auth/calendar.events.readonly"
CALENDAR_FREEBUSY = "https://www.googleapis.com/auth/calendar.freebusy"
DRIVE_METADATA = "https://www.googleapis.com/auth/drive.metadata.readonly"
MARKER = "محاكاة محلية، بيانات اصطناعية فقط"
MAX_PAGES = 10
MAX_PAGE_SIZE = 10
_WINDOW = timedelta(days=7)
_LIMIT = 256
_ID = re.compile(r"[a-z][a-z0-9-]{0,47}")


@dataclass(frozen=True)
class _Rule:
    service: str
    scope: str
    table: str
    fields: tuple[str, ...]
    allowed: frozenset[str] = frozenset()
    required: frozenset[str] = frozenset()
    paged: bool = False


_MAIL_FIELDS = ("id", "thread_id", "received_at", "sender_name", "sender", "subject", "labels", "unread")
_EVENT_FIELDS = (
    "id", "calendar_id", "title", "start", "end", "timezone", "all_day", "time_kind", "status",
    "series_id", "occurrence_id", "recurrence", "own_response", "possible_offsets",
)
_FILE_FIELDS = ("id", "name", "mime_type", "size", "modified_at", "owner", "parent_id")
_PAGE = frozenset(("page_size", "page"))
_TIME = frozenset(("start", "end"))
_RULES = MappingProxyType({
    "gmail.labels.list": _Rule("gmail", GMAIL_METADATA, "labels", ("id", "name")),
    "gmail.messages.list": _Rule(
        "gmail", GMAIL_METADATA, "messages", ("id", "thread_id"),
        _PAGE | {"sender", "subject", "label"} | _TIME, paged=True,
    ),
    "gmail.messages.get_metadata": _Rule(
        "gmail", GMAIL_METADATA, "messages", _MAIL_FIELDS, frozenset({"id"}), frozenset({"id"}),
    ),
    "calendar.calendarlist.list": _Rule(
        "calendar", CALENDAR_LIST, "calendars", ("id", "name", "timezone"),
        _PAGE | {"include_shared"}, paged=True,
    ),
    "calendar.events.list": _Rule(
        "calendar", CALENDAR_EVENTS, "events", _EVENT_FIELDS,
        _PAGE | _TIME | {"calendar_id", "include_shared"}, _TIME | {"calendar_id"}, paged=True,
    ),
    "calendar.events.get": _Rule(
        "calendar", CALENDAR_EVENTS, "events", _EVENT_FIELDS,
        frozenset({"calendar_id", "id", "include_shared"}), frozenset({"calendar_id", "id"}),
    ),
    "calendar.freebusy.query": _Rule(
        "calendar", CALENDAR_FREEBUSY, "events", (),
        _TIME | {"calendar_ids", "include_shared"}, _TIME | {"calendar_ids"},
    ),
    "drive.files.list": _Rule(
        "drive", DRIVE_METADATA, "files", _FILE_FIELDS,
        _PAGE | _TIME | {"name", "owner", "mime_type", "parent_id", "include_shared"}, paged=True,
    ),
    "drive.files.get_metadata": _Rule(
        "drive", DRIVE_METADATA, "files", _FILE_FIELDS,
        frozenset({"id", "include_shared"}), frozenset({"id"}),
    ),
})
SCOPES = frozenset(rule.scope for rule in _RULES.values())


class _PageHandle:
    """An opaque, in-process pagination handle, never logged or sent anywhere."""

    __slots__ = ()


@dataclass(frozen=True)
class _PageState:
    tenant: str
    operation: str
    options_digest: str
    revision: int
    offset: int


_REASONS = {
    "disabled": "اختبار Google معطّل. ما ربطنا أي حساب.",
    "unknown_operation": "العملية غير مسموحة في وضع الاختبار.",
    "scope_denied": "ما قدرنا نأكد صلاحية القراءة المطلوبة. وقفنا القراءة.",
    "expired": "انتهت صلاحية الاختبار. وقفنا القراءة بلا ربط أو تجديد.",
    "bad_input": "مدخلات الاختبار غير مسموحة أو ناقصة.",
    "not_visible": "ما قدرنا نأكد حق القراءة لهذا العنصر ضمن نطاق الاختبار.",
    "isolation": "وقفنا القراءة لأن عزل بيانات الاختبار ما تحقق.",
    "page": "هذه صفحة من نتائج المحاكاة فقط، وليست نتيجة كاملة.",
    "page_invalid": "ما قدرنا نأكد صلاحية متابعة هذه الصفحة. ابدأ قراءة جديدة.",
    "stale": "تغيّرت البيانات التجريبية خلال القراءة. ابدأ قراءة جديدة.",
    "expired_sync": "انتهت صلاحية مؤشر المزامنة التجريبي. يلزم تعداد جديد ضمن نافذة محددة.",
    "rebuilt": "أُعيد بناء النتيجة ضمن نافذة محددة من بيانات تجريبية فقط.",
    "partial": "قدرنا نقرأ جزء من البيانات التجريبية بس؛ النتيجة مو كاملة.",
    "unavailable": "ما قدرنا نقرأ البيانات التجريبية حالياً؛ ما فينا نقول إنها فاضية.",
    "gone": "اختفى عنصر تجريبي أثناء القراءة؛ ما فينا نأكد اكتمال النتيجة.",
    "quota": "استُنفدت حصة المحاكاة؛ القراءة غير متاحة حالياً.",
    "rate_limit": "وقف الاختبار عند حدّ المحاكاة؛ ما أعدنا الطلب تلقائياً.",
    "page_loop": "تكرر مؤشر صفحة الاختبار؛ أوقفنا التعداد قبل اكتماله.",
    "page_limit": "وصلت القراءة لحدّ صفحات الاختبار؛ النتيجة غير مكتملة.",
    "availability_partial": "بعض أوقات التقويم التجريبي غير محسومة؛ التفرّغ مو مؤكّد.",
    "complete": "اكتملت القراءة ضمن النطاق التجريبي المذكور فقط.",
}


class _Stop(Exception):
    def __init__(self, reason: str, code: int, *, status: str = "rejected", retry_after: int | None = None):
        self.reason = reason
        self.code = code
        self.status = status
        self.retry_after = retry_after
        super().__init__(reason)


@dataclass(frozen=True)
class _Page:
    items: list[dict[str, Any]]
    next_page: _PageHandle | None = None
    reason: str = "complete"
    sliced: bool = False
    unread_ids: frozenset[str] = frozenset()


def _time(value: Any) -> datetime:
    if type(value) is not str or len(value) > 40 or "T" not in value:
        raise _Stop("bad_input", 422)
    try:
        instant = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
        if instant.utcoffset() is not None and 2000 <= instant.year <= 2100:
            return instant.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        pass
    raise _Stop("bad_input", 422)


def _text(value: Any, limit: int = 80) -> str:
    if type(value) is not str or not value.strip() or len(value) > limit:
        raise _Stop("bad_input", 422)
    if any(unicodedata.category(char).startswith("C") for char in value):
        raise _Stop("bad_input", 422)
    return value.strip().casefold()


def _ids(value: Any) -> str:
    if type(value) is not str or not _ID.fullmatch(value):
        raise _Stop("bad_input", 422)
    return value


def _options(rule: _Rule, params: dict[str, Any]) -> dict[str, Any]:
    if params.keys() - rule.allowed or rule.required - params.keys():
        raise _Stop("bad_input", 422)
    result: dict[str, Any] = {}
    if rule.paged:
        size = params.get("page_size", 2)
        if type(size) is not int or not 1 <= size <= MAX_PAGE_SIZE:
            raise _Stop("bad_input", 422)
        result["page_size"] = size
    if rule.service in ("drive", "calendar"):
        shared = params.get("include_shared", False)
        if type(shared) is not bool:
            raise _Stop("bad_input", 422)
        result["include_shared"] = shared
    if "start" in params or "end" in params:
        start, end = _time(params.get("start")), _time(params.get("end"))
        if not start < end <= start + _WINDOW:
            raise _Stop("bad_input", 422)
        result.update(start=start, end=end)
    for field in ("id", "parent_id", "calendar_id"):
        if field in params:
            result[field] = _ids(params[field])
    if "calendar_ids" in params:
        ids = params["calendar_ids"]
        if type(ids) not in (tuple, list) or not 1 <= len(ids) <= 5:
            raise _Stop("bad_input", 422)
        result["calendar_ids"] = tuple(dict.fromkeys(_ids(item) for item in ids))
    for field in ("sender", "subject", "label", "name", "owner", "mime_type"):
        if field in params:
            result[field] = _text(params[field])
    return result


def _selection_key(options: dict[str, Any]) -> str:
    # Values have already been normalized to bounded local primitives. Bind
    # handles to the query without retaining raw search text in the harness.
    return hashlib.sha256(repr(tuple(sorted(options.items()))).encode()).hexdigest()


def _public_text(value: Any) -> Any:
    if isinstance(value, str):
        return "".join(char for char in value if not unicodedata.category(char).startswith("C"))
    if isinstance(value, tuple):
        return [_public_text(item) for item in value]
    return deepcopy(value)


def _visible(rows: list[Row], identity: str) -> Row:
    for row in rows:
        if row.fields["id"] == identity:
            return row
    # Do not distinguish a missing row from an inaccessible or foreign row.
    raise _Stop("not_visible", 404)


def _in_window(row: Row, options: dict[str, Any], field: str) -> bool:
    return "start" not in options or options["start"] <= _time(row.fields[field]) < options["end"]


def _event_windows(row: Row) -> tuple[datetime, datetime]:
    return _time(row.fields["low"]), _time(row.fields["high"])


def _overlap(row: Row, options: dict[str, Any]) -> bool:
    low, high = _event_windows(row)
    return low < options["end"] and high > options["start"]


def _response(
    service: str, status: str, reason: str, items: list[dict[str, Any]] | None = None,
    *, code: int = 200, next_page: _PageHandle | None = None, retry_after: int | None = None,
) -> dict[str, Any]:
    warning = _REASONS[reason]
    if status == "partial" and reason not in ("page", "partial", "availability_partial"):
        warning = f"{_REASONS['partial']} {warning}"
    status_label = {
        "complete": "مكتملة ضمن نطاق المحاكاة", "partial": "جزئية", "unavailable": "غير متاحة",
        "rejected": "مرفوضة", "disabled": "معطّلة",
    }[status]
    return {
        "mode": "simulation", "live": False, "data_only": True, "read_only": True,
        "network_enabled": False, "oauth_enabled": False, "real_account_connections": False,
        "source": f"synthetic://{service}", "label": MARKER, "fixture_version": FIXTURE_VERSION,
        "status": status, "status_label": status_label,
        "completeness": status if status in ("complete", "partial") else "unavailable",
        "reason": reason, "code": code, "items": items if items is not None else [],
        "last_complete_at": None, "next_page": next_page, "retry_after": retry_after, "warning": warning,
    }


class GoogleSimulator:
    """Disabled without an explicit in-process test harness and tenant binding."""

    def __init__(self) -> None:
        self._harness: GoogleSimulatorHarness | None = None
        self._tenant: str | None = None

    def read(
        self, service: str, operation: str, scope: str, *, all_pages: bool = False, **params: Any,
    ) -> dict[str, Any]:
        """Read one local result; `all_pages=True` performs a bounded aggregate walk.

        A page is always partial relative to the original query if its prefix
        or suffix is missing. Pass its opaque handle back under the same query.
        Rejected or unavailable results never carry items or a continuation.
        """
        if self._harness is None or self._tenant is None:
            return _response("google", "disabled", "disabled", code=403)
        return self._harness._read(self._tenant, service, operation, scope, all_pages, params)


class GoogleSimulatorHarness:
    """Local fixture and fault controls. Never instantiate from product code."""

    _FAULTS = frozenset({
        "partial", "unavailable", "rate_limit", "quota", "gone", "revoke", "foreign_row", "page_loop",
        "duplicate", "stale", "expired_sync", "expire",
    })

    def __init__(self, *, seed: int = 120121122, now: str = TEST_NOW) -> None:
        if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
            raise ValueError("seed must be a nonnegative 32-bit integer")
        try:
            self._start = _time(now)
        except _Stop as exc:
            raise ValueError("the harness needs an explicit fixture instant") from exc
        self._seed = seed
        self._lock = RLock()
        self._generation = 0
        self.reset()

    def reset(self) -> None:
        with self._lock:
            self._generation += 1
            self._now = self._start
            self._rows = {tenant: fixtures(tenant, self._seed) for tenant in TENANTS}
            # A layout/filter choice and a service scope never grant file visibility.
            self._drive_visibility = {
                tenant: {row.fields["id"] for row in tables["files"] if row.shared and row.visible}
                for tenant, tables in self._rows.items()
            }
            # A shared calendar is likewise visible only through an explicit
            # grant plus include_shared=True; the shared flag alone grants nothing.
            self._calendar_visibility = {
                tenant: {row.fields["id"] for row in tables["calendars"] if row.shared and row.visible}
                for tenant, tables in self._rows.items()
            }
            self._grants = {tenant: set(SCOPES) for tenant in TENANTS}
            self._grants["tenant-b"].remove(CALENDAR_FREEBUSY)
            self._revisions = dict.fromkeys(TENANTS, 0)
            self._pages: dict[_PageHandle, _PageState] = {}
            self._last: OrderedDict[tuple[Any, ...], str] = OrderedDict()
            self._faults: dict[tuple[str, str], deque[str]] = {}
            self._audit: deque[dict[str, Any]] = deque(maxlen=_LIMIT)

    def reader(self, tenant: str) -> GoogleSimulator:
        if type(tenant) is not str or tenant not in TENANTS:
            raise ValueError("unknown synthetic tenant")
        reader = GoogleSimulator()
        reader._tenant = tenant
        reader._harness = self
        return reader

    def advance(self, *, seconds: int) -> None:
        if type(seconds) is not int or not 0 <= seconds <= 366 * 86400:
            raise ValueError("advance by a bounded number of synthetic seconds")
        with self._lock:
            new_time = self._now + timedelta(seconds=seconds)
            if new_time - self._start > timedelta(days=366):
                raise ValueError("the synthetic clock cannot advance beyond its fixture horizon")
            self._now = new_time

    def revoke(self, tenant: str, scope: str) -> None:
        if tenant not in TENANTS or scope not in SCOPES:
            raise ValueError("unknown synthetic tenant or scope")
        with self._lock:
            self._grants[tenant].discard(scope)
            self._invalidate(tenant)

    def revoke_file_visibility(self, tenant: str, identity: str) -> None:
        """Test control: revoke one shared fixture grant without changing the row or scope."""
        with self._lock:
            if (type(tenant) is not str or tenant not in TENANTS or type(identity) is not str
                    or not any(row.shared and row.fields["id"] == identity for row in self._rows[tenant]["files"])):
                raise ValueError("unknown shared fixture row")
            grants = self._drive_visibility[tenant]
            if identity in grants:
                grants.remove(identity)
                self._invalidate(tenant)

    def revoke_calendar_visibility(self, tenant: str, identity: str) -> None:
        """Test control: revoke one shared-calendar grant without changing the row or scope."""
        with self._lock:
            if (type(tenant) is not str or tenant not in TENANTS or type(identity) is not str
                    or not any(row.shared and row.fields["id"] == identity
                               for row in self._rows[tenant]["calendars"])):
                raise ValueError("unknown shared fixture calendar")
            grants = self._calendar_visibility[tenant]
            if identity in grants:
                grants.remove(identity)
                self._invalidate(tenant)

    def remove(self, tenant: str, table: str, identity: str) -> None:
        """Test control only: delete a seeded row without accepting new data."""
        with self._lock:
            if tenant not in TENANTS or table not in self._rows[tenant]:
                raise ValueError("unknown fixture tenant or table")
            records = self._rows[tenant][table]
            if not any(row.fields["id"] == identity for row in records):
                raise ValueError("unknown fixture row")
            self._rows[tenant][table] = [row for row in records if row.fields["id"] != identity]
            self._invalidate(tenant)

    def script(self, tenant: str, operation: str, *steps: str) -> None:
        """Each authorized, valid provider page consumes one named fault or 'ok'."""
        if (tenant not in TENANTS or operation not in _RULES or len(steps) > MAX_PAGES
                or any(step != "ok" and step not in self._FAULTS for step in steps)):
            raise ValueError("invalid script ID or step")
        with self._lock:
            self._faults[tenant, operation] = deque(steps)

    def audit(self) -> tuple[dict[str, Any], ...]:
        """A detached copy with only metadata and fixed taxonomy labels."""
        with self._lock:
            return tuple(entry.copy() for entry in self._audit)

    def _invalidate(self, tenant: str) -> None:
        self._revisions[tenant] += 1
        # Leave revision markers for page handles to distinguish stale from invalid.
        for key in [key for key in self._last if key[0] == tenant]:
            self._last.pop(key)

    def _authorize(self, tenant: str, rule: _Rule) -> None:
        if tenant not in self._grants or rule.scope not in self._grants[tenant]:
            raise _Stop("scope_denied", 403)
        if self._now - self._start >= _WINDOW:
            raise _Stop("expired", 401)

    def _log(self, tenant: str, rule: _Rule | None, operation: str, scope: str | None, reason: str) -> None:
        self._audit.append({
            "method": "READ", "tenant": tenant if tenant in TENANTS else "unknown",
            "service": rule.service if rule else "unknown",
            "operation": operation if rule else "unknown", "scope": scope, "reason": reason,
            "at": self._now.isoformat(), "generation": self._generation,
        })

    def _visible_rows(self, tenant: str, table: str) -> list[Row]:
        rows = self._rows[tenant][table]
        if any(row.tenant != tenant for row in rows):
            raise _Stop("isolation", 403)
        return [row for row in rows if row.visible]

    def _visible_files(self, tenant: str, include_shared: bool) -> list[Row]:
        grants = self._drive_visibility[tenant]
        return [row for row in self._visible_rows(tenant, "files")
                if not row.fields.get("trashed")
                and (not row.shared or (include_shared and row.fields["id"] in grants))]

    def _visible_calendars(self, tenant: str, include_shared: bool) -> list[Row]:
        grants = self._calendar_visibility[tenant]
        return [row for row in self._visible_rows(tenant, "calendars")
                if not row.shared or (include_shared and row.fields["id"] in grants)]

    def _select(self, tenant: str, rule: _Rule, options: dict[str, Any]) -> list[Row]:
        if rule.table == "files":
            rows = self._visible_files(tenant, options["include_shared"])
        elif rule.table == "calendars":
            rows = self._visible_calendars(tenant, options["include_shared"])
        else:
            rows = self._visible_rows(tenant, rule.table)
        if rule.table == "messages":
            rows = [row for row in rows if _in_window(row, options, "received_at")]
            for field in ("sender", "subject"):
                if field in options:
                    rows = [row for row in rows if options[field] in row.fields[field].casefold()]
            if "label" in options:
                # An unknown or invisible label is indistinguishable from a
                # known label with no messages: no label-existence oracle.
                label = options["label"]
                known = {row.fields["id"].casefold() for row in self._visible_rows(tenant, "labels")}
                rows = [row for row in rows if label in known
                        and label in {item.casefold() for item in row.fields["labels"]}]
        if rule.table == "events":
            calendars = self._visible_calendars(tenant, options["include_shared"])
            requested = options.get("calendar_ids") or (options["calendar_id"],)
            for identity in requested:
                _visible(calendars, identity)
            rows = [row for row in rows if row.fields["calendar_id"] in requested]
            if "start" in options:
                rows = [row for row in rows if _overlap(row, options)]
        if rule.table == "files":
            if "parent_id" in options:
                parent = _visible(rows, options["parent_id"])
                if parent.fields.get("mime_type") != "application/vnd.google-apps.folder":
                    raise _Stop("not_visible", 404)
                rows = [row for row in rows if row.fields.get("parent_id") == options["parent_id"]]
            rows = [row for row in rows if _in_window(row, options, "modified_at")]
            for field in ("name", "owner", "mime_type"):
                if field in options:
                    rows = [row for row in rows if options[field] in row.fields[field].casefold()]
        if "id" in options:
            return [_visible(rows, options["id"])]
        return sorted(rows, key=lambda row: row.fields["id"])

    def _project(
        self, rows: list[Row], rule: _Rule, tenant: str, options: dict[str, Any],
    ) -> list[dict[str, Any]]:
        visible_folders = set()
        if rule.table == "files":
            visible_folders = {
                row.fields["id"] for row in self._visible_files(tenant, options["include_shared"])
                if row.fields.get("mime_type") == "application/vnd.google-apps.folder"
            }
        result = []
        for row in rows:
            item = {key: _public_text(row.fields[key]) for key in rule.fields if key in row.fields}
            if rule.table == "files":
                item["shared"] = row.shared
                # Enumeration completeness does not confirm parent linkage:
                # an invisible parent is reported explicitly, never dropped
                # silently and never leaked by id.
                if item.get("parent_id") is None:
                    item["parent_visibility"] = "none"
                elif item["parent_id"] in visible_folders:
                    item["parent_visibility"] = "confirmed"
                else:
                    item["parent_id"] = None
                    item["parent_visibility"] = "unconfirmed"
            result.append(item)
        return result

    @staticmethod
    def _busy(rows: list[Row], options: dict[str, Any]) -> _Page:
        buckets: dict[str, list[tuple[datetime, datetime]]] = {key: [] for key in options["calendar_ids"]}
        uncertain: set[str] = set()
        for row in rows:
            fields = row.fields
            if fields["status"] == "cancelled":
                continue
            identity = fields["calendar_id"]
            if fields["status"] != "confirmed" or fields["time_kind"] not in ("zoned", "date"):
                uncertain.add(identity)
                continue
            low, high = _event_windows(row)
            buckets[identity].append((max(options["start"], low), min(options["end"], high)))
        items = []
        for identity, bounds in buckets.items():
            merged: list[tuple[datetime, datetime]] = []
            for low, high in sorted(bounds):
                if merged and low <= merged[-1][1]:
                    merged[-1] = (merged[-1][0], max(high, merged[-1][1]))
                else:
                    merged.append((low, high))
            items.append({
                "calendar_id": identity, "completeness": "partial" if identity in uncertain else "complete",
                "busy": [{"start": low.isoformat(), "end": high.isoformat()} for low, high in merged],
            })
        return _Page(items, reason="availability_partial" if uncertain else "complete")

    def _page(
        self, tenant: str, op: str, rule: _Rule, options: dict[str, Any], cursor: _PageHandle | None,
        handles: dict[_PageHandle, _PageState],
    ) -> _Page:
        self._authorize(tenant, rule)
        offset = 0
        options_digest = _selection_key(options)
        if cursor is not None:
            if type(cursor) is not _PageHandle:
                raise _Stop("page_invalid", 403)
            state = handles.get(cursor)
            if state is None or (state.tenant, state.operation, state.options_digest) != (tenant, op, options_digest):
                raise _Stop("page_invalid", 403)
            if state.revision != self._revisions[tenant]:
                raise _Stop("stale", 410, status="unavailable")
            offset = state.offset
        rows = self._select(tenant, rule, options)
        script = self._faults.get((tenant, op))
        fault = script.popleft() if script else "ok"
        if fault == "revoke":
            self.revoke(tenant, rule.scope)
            self._authorize(tenant, rule)
        elif fault == "expire":
            self._now = self._start + _WINDOW
            self._authorize(tenant, rule)
        elif fault == "foreign_row":
            other = next(item for item in TENANTS if item != tenant)
            foreign = self._rows[other][rule.table]
            # Inject a provider-side row with the wrong owner, never just an error flag.
            rows = [*rows, foreign[0] if foreign else Row(other, {"id": "foreign-row"})]
        elif fault == "rate_limit":
            raise _Stop(fault, 429, status="unavailable", retry_after=60)
        elif fault in ("unavailable", "quota", "gone", "stale", "expired_sync"):
            code = {"unavailable": 503, "quota": 403, "gone": 404, "stale": 410, "expired_sync": 410}[fault]
            raise _Stop(fault, code, status="unavailable")
        if any(row.tenant != tenant or not row.visible for row in rows):
            raise _Stop("isolation", 403)
        if op == "calendar.freebusy.query":
            if fault == "partial":
                # A missing source must never produce apparently complete empty intervals.
                return _Page([], reason="availability_partial")
            return self._busy(rows, options)
        if cursor is not None and fault == "page_loop":
            return _Page([], cursor, sliced=True)
        size = options.get("page_size", len(rows))
        selected = rows[offset:offset + size]
        if fault == "partial":
            selected = selected[:1]
            items = self._project(selected, rule, tenant, options)
            return _Page(items, reason="partial", sliced=offset > 0, unread_ids=self._unread(op, selected))
        if fault == "duplicate" and selected:
            selected = [*selected, rows[max(0, offset - 1)]]
        items = list({item["id"]: item for item in self._project(selected, rule, tenant, options)}.values())
        next_page = None
        if offset + size < len(rows):
            if len(handles) >= _LIMIT:
                handles.pop(next(iter(handles)))
            next_page = _PageHandle()
            handles[next_page] = _PageState(tenant, op, options_digest, self._revisions[tenant], offset + size)
        return _Page(items, next_page, sliced=offset > 0 or next_page is not None,
                     unread_ids=self._unread(op, selected))

    @staticmethod
    def _unread(op: str, selected: list[Row]) -> frozenset[str]:
        if op != "gmail.messages.list":
            return frozenset()
        return frozenset(row.fields["id"] for row in selected if row.fields["unread"])

    def _read(
        self, tenant: str, service: str, operation: str, scope: str, all_pages: bool, params: dict[str, Any],
    ) -> dict[str, Any]:
        with self._lock:
            rule = _RULES.get(operation) if type(operation) is str else None
            if rule is None or type(service) is not str or rule.service != service:
                self._log(tenant, None, "unknown", None, "unknown_operation")
                return _response("google", "rejected", "unknown_operation", code=403)
            confirmed_scope = rule.scope if type(scope) is str and scope == rule.scope else None
            try:
                if not confirmed_scope:
                    raise _Stop("scope_denied", 403)
                self._authorize(tenant, rule)
                if type(all_pages) is not bool or (all_pages and (not rule.paged or "page" in params)):
                    raise _Stop("bad_input", 422)
                if "page" in params and type(params["page"]) is not _PageHandle:
                    raise _Stop("page_invalid", 403)
                options = _options(rule, params)
                try:
                    return self._read_pages(tenant, operation, rule, options, params.get("page"), all_pages)
                except _Stop as first:
                    if first.reason != "expired_sync" or not all_pages or rule.table not in ("messages", "events", "files"):
                        raise
                    self._log(tenant, rule, operation, confirmed_scope, first.reason)
                    # A modeled sync expiry triggers one bounded listing, never a live delta call.
                    # Respect a caller's narrower window instead of silently widening it.
                    if "start" not in options:
                        options.update(start=self._now - _WINDOW, end=self._now)
                    result = self._read_pages(tenant, operation, rule, options, None, all_pages=True)
                    result["rebuilt"] = result["status"] == "complete"
                    if result["rebuilt"]:
                        result["reason"] = "rebuilt"
                        result["warning"] = _REASONS["rebuilt"]
                        self._log(tenant, rule, operation, confirmed_scope, "rebuilt")
                    return result
            except _Stop as stop:
                self._log(tenant, rule, operation, confirmed_scope, stop.reason)
                return _response(rule.service, stop.status, stop.reason, code=stop.code, retry_after=stop.retry_after)

    def _read_pages(
        self, tenant: str, op: str, rule: _Rule, options: dict[str, Any],
        cursor: _PageHandle | None, all_pages: bool,
    ) -> dict[str, Any]:
        items: list[dict[str, Any]] = []
        ids: set[str] = set()
        unread: set[str] = set()
        seen: set[_PageHandle] = set()
        next_page = None
        code = 200
        retry_after = None
        reason = "complete"
        # An aggregate walk keeps scratch cursors in the call, never in shared state.
        handles: dict[_PageHandle, _PageState] = {} if all_pages else self._pages
        # Reuse a success time across page-size variants; not across tenants or filters.
        key = (tenant, op, _selection_key({k: v for k, v in options.items() if k != "page_size"}))
        for _ in range(MAX_PAGES if all_pages else 1):
            try:
                page = self._page(tenant, op, rule, options, cursor, handles)
            except _Stop as stop:
                if stop.status != "unavailable" or stop.reason == "expired_sync":
                    raise
                self._authorize(tenant, rule)
                if not items or stop.reason == "stale":
                    self._log(tenant, rule, op, rule.scope, stop.reason)
                    result = _response(rule.service, "unavailable", stop.reason,
                                       code=stop.code, retry_after=stop.retry_after)
                    result["last_complete_at"] = self._last.get(key)
                    return result
                reason, code, retry_after = stop.reason, stop.code, stop.retry_after
                self._log(tenant, rule, op, rule.scope, stop.reason)
                break
            if page.next_page is not None and (page.next_page is cursor or page.next_page in seen):
                reason = "page_loop"
                self._log(tenant, rule, op, rule.scope, reason)
                break
            self._log(tenant, rule, op, rule.scope,
                      page.reason if page.reason != "complete" else ("page" if page.sliced else "complete"))
            unread.update(page.unread_ids)
            for item in page.items:
                if "id" not in item or item["id"] not in ids:
                    items.append(item)
                    if "id" in item:
                        ids.add(item["id"])
            if page.reason != "complete":
                reason = page.reason
                break
            if not all_pages:
                next_page = page.next_page
                reason = "page" if page.sliced else "complete"
                break
            if page.next_page is None:
                break
            seen.add(page.next_page)
            cursor = page.next_page
        else:
            reason = "page_limit"
            self._log(tenant, rule, op, rule.scope, reason)
        self._authorize(tenant, rule)
        if reason != "complete" and not items:
            # An interruption without any verified item is not a partial success.
            # Keep its machine-readable cause but don't claim any records were read.
            result = _response(rule.service, "unavailable", reason, code=503 if code == 200 else code,
                               retry_after=retry_after)
            result["warning"] = _REASONS["unavailable"]
            result["last_complete_at"] = self._last.get(key)
            return result
        status = "complete" if reason == "complete" else "partial"
        if status == "complete":
            if len(self._last) >= _LIMIT and key not in self._last:
                self._last.popitem(last=False)
            self._last[key] = self._now.isoformat()
        result = _response(rule.service, status, reason, items, code=code, next_page=next_page, retry_after=retry_after)
        result["last_complete_at"] = self._last.get(key)
        basis = {field: value.isoformat() if isinstance(value, datetime) else value
                 for field, value in options.items() if field in ("start", "end", "include_shared", "calendar_ids",
                                                                   "calendar_id", "label", "parent_id")}
        result["coverage"] = {
            "tenant_bound": True, "operation": op, "visible_only": True,
            "filters": sorted(set(options) - {"page_size"}), **basis,
        }
        if op == "gmail.messages.list":
            result["unread"] = {
                "value": len(unread),
                "kind": "exact_in_scope" if status == "complete" else "verified_lower_bound",
            }
        return result
