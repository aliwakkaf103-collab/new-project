"""Domain behaviour for the Rex V1 prototype.

Deterministic local commands always run first. Only when no local command
matches may chat fall through to the free-model brain (rex.model_brain), and
only when a credential was injected via the environment; otherwise the
answer stays honestly labelled local_mock / live: false. The model can only
propose tools; write proposals become approval cards, never direct execution.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .model_brain import PrivacyClass, RexModelBrain
from .model_privacy import (
    DISCLOSURE_AR,
    DISCLOSURE_VERSION,
    ModelPrivacyPrefs,
    live_allowed,
    scan_sensitive,
    sensitive_decision,
)
from .notifications import MAX_BRIEF_FREQUENCY_CAP
from .scheduling import (
    ScheduleError,
    get_zone,
    make_recurrence_anchor,
    next_occurrence,
    resolve_local,
)
from .store import MAX_REPEAT_MINUTES, Store, StoreError, TaskError

try:
    DAMASCUS = ZoneInfo("Asia/Damascus")
except ZoneInfoNotFoundError:  # pragma: no cover - tzdata is a project dependency
    DAMASCUS = timezone(timedelta(hours=3), name="Asia/Damascus")

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_DIACRITICS = re.compile(r"[\u0610-\u061a\u064b-\u065f\u0670\u0640]")
_TRIGGER = re.compile(
    r"^(?:(?:و|ف)\s+)?(?:ذكرني|فكرني|نبهني|zak+erni|fak+erni|nabb?ehni|remind\s+me)\s*", re.IGNORECASE
)
_DURATION_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"بعد\s+(?:نص|نصف)\s*ساعه", re.IGNORECASE), "30"),
    (re.compile(r"بعد\s+ربع\s*ساعه", re.IGNORECASE), "15"),
    (re.compile(r"بعد\s+ساعتين", re.IGNORECASE), "120"),
    (re.compile(r"بعد\s+ساعه", re.IGNORECASE), "60"),
    (re.compile(r"بعد\s+يوم(?:ين)?", re.IGNORECASE), "1440"),
    (re.compile(r"بعد\s+(\d+)\s*(?:دقيقه|دقايق|دقائق)", re.IGNORECASE), "minutes"),
    (re.compile(r"بعد\s+(\d+)\s*(?:ساعه|ساعات)", re.IGNORECASE), "hours"),
    (re.compile(r"after\s+(\d+)\s*(?:minutes?|mins?)", re.IGNORECASE), "minutes"),
    (re.compile(r"in\s+(\d+)\s*(?:minutes?|mins?)", re.IGNORECASE), "minutes"),
    (re.compile(r"after\s+(\d+)\s*(?:hours?|hrs?)", re.IGNORECASE), "hours"),
    (re.compile(r"in\s+(\d+)\s*(?:hours?|hrs?)", re.IGNORECASE), "hours"),
    (re.compile(r"ba3d\s+(?:nos|noss)\s+sa3a", re.IGNORECASE), "30"),
    (re.compile(r"ba3d\s+rbo3\s+sa3a", re.IGNORECASE), "15"),
    (re.compile(r"ba3d\s+sa3tein", re.IGNORECASE), "120"),
    (re.compile(r"ba3d\s+sa3a", re.IGNORECASE), "60"),
    (re.compile(r"ba3d\s+yom", re.IGNORECASE), "1440"),
    (re.compile(r"ba3d\s+(\d+)\s*(?:da2ay2|da2a2eq|da2i2a)", re.IGNORECASE), "minutes"),
    (re.compile(r"ba3d\s+(\d+)\s*(?:sa3a|sa3at)", re.IGNORECASE), "hours"),
]
_REPEAT_PATTERNS: list[tuple[re.Pattern[str], int, str]] = [
    (re.compile(r"كل\s+اسبوع|weekly|every\s+week", re.IGNORECASE), 10_080, "weekly"),
    (re.compile(r"كل\s+يوم|daily|every\s+day", re.IGNORECASE), 1_440, "daily"),
    (re.compile(r"كل\s+ساعتين", re.IGNORECASE), 120, "interval"),
    (re.compile(r"كل\s+ساعه", re.IGNORECASE), 60, "interval"),
    (re.compile(r"كل\s+(\d+)\s*(?:دقيقه|دقايق|دقائق)", re.IGNORECASE), -1, "interval"),
    (re.compile(r"kel\s+sa3tein", re.IGNORECASE), 120, "interval"),
    (re.compile(r"kel\s+sa3a", re.IGNORECASE), 60, "interval"),
    (re.compile(r"kel\s+yom", re.IGNORECASE), 1440, "daily"),
    (re.compile(r"every\s+(\d+)\s*(?:minutes?|mins?)", re.IGNORECASE), -1, "interval"),
]
_DATE_PATTERNS = [
    (re.compile(r"بعد\s+بكرا|بكرا|بكره|tomorrow|bokra", re.IGNORECASE), True),
    (re.compile(r"اليوم|today|allyawm", re.IGNORECASE), False),
]
_CLOCK_PATTERN = re.compile(
    r"الساعه\s+(\d{1,2})(?:\s*(?::|و)\s*(\d{1,2}))?|"
    r"at\s+(\d{1,2})(?::(\d{2}))?",
    re.IGNORECASE,
)
_DAYPART_PATTERNS = [
    (re.compile(r"الصبح|صباحا", re.IGNORECASE), 9),
    (re.compile(r"الظهر|الضهر", re.IGNORECASE), 12),
    (re.compile(r"المسا|مساء", re.IGNORECASE), 18),
    (re.compile(r"الليل", re.IGNORECASE), 21),
]


def normalise_text(text: str) -> str:
    """Normalise only for matching; never send the original to a provider."""
    text = text.translate(_AR_DIGITS).lower()
    text = _DIACRITICS.sub("", text)
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ى", "ي").replace("ة", "ه")
    return re.sub(r"\s+", " ", text).strip()


def _original_title(original: str, cleaned_title: str) -> str:
    """Recover the user's original spelling/case for a parsed task title."""
    if not cleaned_title:
        return ""
    target = [normalise_text(word).strip(" .!?؟:：") for word in cleaned_title.split()]
    words = original.split()
    normalized = [normalise_text(word).strip(" .!?؟:：") for word in words]
    size = len(target)
    if size and size <= len(words):
        for start in range(len(words) - size + 1):
            if normalized[start : start + size] == target:
                return " ".join(words[start : start + size])
    return cleaned_title


def parse_datetime(value: str | float | int, now: float) -> float:
    """Parse an ISO date or epoch, treating naive values as Damascus time."""
    if isinstance(value, bool):
        raise StoreError("invalid date")
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value.strip():
        raise StoreError("invalid date")
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise StoreError("invalid date") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=DAMASCUS)
    # ``now`` is accepted to keep the public helper symmetric with other parsers;
    # naive dates intentionally do not depend on the current time.
    del now
    return parsed.timestamp()


def _label_zone(timezone_name: str):
    try:
        return get_zone(timezone_name)
    except ScheduleError:
        return DAMASCUS


def local_iso(epoch: float, timezone_name: str = "Asia/Damascus") -> str:
    return datetime.fromtimestamp(epoch, _label_zone(timezone_name)).isoformat()


def local_label(epoch: float, timezone_name: str = "Asia/Damascus") -> str:
    return datetime.fromtimestamp(epoch, _label_zone(timezone_name)).strftime("%Y-%m-%d %H:%M %Z")


def _minutes_for_match(pattern: re.Pattern[str], match: re.Match[str], kind: str) -> int | None:
    if kind in {"30", "15", "120", "60", "1440"}:
        return int(kind)
    number = int(match.group(1))
    if kind == "minutes":
        return number
    if kind == "hours":
        return number * 60
    return None


def parse_reminder(text: str, now: float) -> dict[str, Any] | None:
    """Parse a small, deterministic Arabic/Arabizi reminder subset.

    The parser returns an absolute Damascus timestamp and never guesses when no
    time expression is present.  It is intentionally not a general NLP model.
    """
    cleaned = normalise_text(text)
    trigger = _TRIGGER.match(cleaned)
    if trigger is None:
        return None
    body = cleaned[trigger.end() :].strip(" .!?؟")
    spans: list[tuple[int, int]] = []
    due: float | None = None
    repeat = 0
    recurrence = "none"

    # Repeat expressions also provide the first occurrence when no separate
    # 'after' expression is present (for example, «كل ساعتين اشرب مي»).
    for pattern, fixed, recurrence_kind in _REPEAT_PATTERNS:
        match = pattern.search(body)
        if match is None:
            continue
        if fixed == -1:
            repeat = int(match.group(1))
        else:
            repeat = fixed
        recurrence = recurrence_kind
        if repeat <= 0 or repeat > MAX_REPEAT_MINUTES:
            return None
        spans.append(match.span())
        if due is None:
            if recurrence_kind in {"daily", "weekly"}:
                anchor = make_recurrence_anchor(now, "Asia/Damascus")
                due, _ = next_occurrence(
                    now, recurrence_kind, "Asia/Damascus", anchor, repeat
                )
            else:
                due = now + repeat * 60
        break

    for pattern, kind in _DURATION_PATTERNS:
        match = pattern.search(body)
        if match is None:
            continue
        minutes = _minutes_for_match(pattern, match, kind)
        if minutes is None or minutes <= 0 or minutes > MAX_REPEAT_MINUTES:
            return None
        due = now + minutes * 60
        spans.append(match.span())
        break

    date_match = None
    for pattern, is_tomorrow in _DATE_PATTERNS:
        date_match = pattern.search(body)
        if date_match is not None:
            spans.append(date_match.span())
            base = datetime.fromtimestamp(now, DAMASCUS).replace(tzinfo=None)
            if is_tomorrow:
                base += timedelta(days=1)
            due = resolve_local(
                base.replace(hour=9, minute=0, second=0, microsecond=0), DAMASCUS
            ).timestamp()
            break

    clock_match = _CLOCK_PATTERN.search(body)
    if clock_match is not None:
        if clock_match.group(1) is not None:
            hour = int(clock_match.group(1))
            minute = int(clock_match.group(2) or 0)
        else:
            hour = int(clock_match.group(3))
            minute = int(clock_match.group(4) or 0)
        if hour > 23 or minute > 59:
            return None
        spans.append(clock_match.span())
        if date_match is not None:
            base = datetime.fromtimestamp(due, DAMASCUS)
        else:
            base = datetime.fromtimestamp(now, DAMASCUS)
        local_clock = base.replace(tzinfo=None).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        due = resolve_local(local_clock, DAMASCUS).timestamp()
    elif date_match is None:
        for pattern, hour in _DAYPART_PATTERNS:
            daypart = pattern.search(body)
            if daypart is not None:
                spans.append(daypart.span())
                base = datetime.fromtimestamp(now, DAMASCUS).replace(tzinfo=None)
                due = resolve_local(
                    base.replace(hour=hour, minute=0, second=0, microsecond=0), DAMASCUS
                ).timestamp()
                break

    if due is None:
        return None
    if due <= now:
        # A past clock time moves to the next valid local day.  Calendar-day
        # arithmetic keeps the intended wall time across a DST transition.
        local_due = datetime.fromtimestamp(due, DAMASCUS).replace(tzinfo=None)
        next_naive = local_due + timedelta(days=1)
        due = resolve_local(next_naive, DAMASCUS).timestamp()
        while due <= now:
            next_naive += timedelta(days=1)
            due = resolve_local(next_naive, DAMASCUS).timestamp()

    # Remove only the expressions consumed above; the remaining text is the
    # user's task, not model-generated content.
    for start, end in sorted(spans, reverse=True):
        body = body[:start] + " " + body[end:]
    title = re.sub(r"\s+", " ", body).strip(" .!?؟:：")
    title = _original_title(text, title)
    return {
        "title": title,
        "due_at": due,
        "due_local": local_iso(due),
        "repeat_minutes": repeat,
        "recurrence": recurrence,
        "timezone": "Asia/Damascus",
        "needs_title": not title,
    }


def _env_flag(environ: Any, name: str) -> bool:
    return str(environ.get(name, "")).strip().lower() in {"1", "true", "yes"}


def _groq_transport(endpoint: str, headers: dict, payload: dict,
                    timeout: float) -> tuple[int, dict, dict]:
    """Stdlib HTTPS transport; only called when a credential is present."""
    request = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    # Never follow redirects with the credential header attached, and cap
    # the response size: the endpoint is allowlisted, a redirect is not.
    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                return 502, {}, {}
            body = json.loads(raw.decode("utf-8") or "{}")
            return response.status, dict(response.headers), body
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read(65_536).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            body = {}
        return error.code, dict(error.headers or {}), body


class RexService:
    def __init__(self, store: Store, clock=time.time, brain: Any = None,
                 environ: Any = None):
        self.store = store
        self.clock = clock
        env = os.environ if environ is None else environ
        self._model_private_opt_in = _env_flag(env, "REX_MODEL_PRIVATE_OPT_IN")
        if brain is not None:
            self.brain = brain
        else:
            credential = str(env.get("REX_GROQ_API_KEY", "")).strip() or None
            self.brain = RexModelBrain(
                transport=_groq_transport if credential else None,
                credential=credential,
                retention_confirmed=_env_flag(
                    env, "REX_GROQ_ZERO_RETENTION_CONFIRMED"),
                load_cooldown=getattr(store, "get_provider_cooldown", None),
                save_cooldown=(lambda provider, until: store.set_provider_cooldown(
                    provider, until, time.time()))
                if hasattr(store, "set_provider_cooldown") else None,
            )

    def _review_model_proposal(
        self, user_id: str, proposal: Any, now: float
    ) -> tuple[dict[str, Any], dict[str, Any] | None]:
        """Gate one model proposal through local review before any approval.

        The model's own ``requires_approval`` flag is never trusted: the
        local tool catalog decides.  Arguments are normalized by the same
        validator the tool endpoint uses, so an approval created here can
        actually match and execute later; proposals for tools with no
        local executor, or with invalid arguments, are rejected visibly
        instead of becoming dead approval cards.  When the specialist
        helpers are present (``rex.specialists``), their mutual-veto
        review runs first and its normalized arguments are used.
        Imports are lazy because ``rex.tools`` imports this module.
        """
        tool = getattr(proposal, "tool", None)
        arguments = getattr(proposal, "arguments", None)
        item: dict[str, Any] = {
            "tool": tool,
            "arguments": arguments,
            "reason_ar": getattr(proposal, "reason_ar", ""),
            "requires_approval": False,
            "executable_by_model": False,
            "status": "rejected_local_review",
            "review": {"approved": False, "findings": []},
        }
        try:
            from .tools import WRITE_TOOLS, normalize_tool_call
        except Exception:  # fail closed: no local review, no approval
            item["review"]["findings"] = ["local tool review unavailable"]
            return item, None
        normalized: dict[str, Any] | None = None
        findings: list[str] = []
        review_evidence: dict[str, Any] = {}
        try:
            from .specialists import review_local_proposal
        except ImportError:
            review_local_proposal = None  # type: ignore[assignment]
        if review_local_proposal is not None:
            try:
                review = review_local_proposal(tool, arguments, now)
            except Exception as exc:  # a broken reviewer vetoes, never passes
                item["review"]["findings"] = [f"specialist review failed: {exc}"[:200]]
                return item, None
            if not isinstance(review, dict):
                item["review"]["findings"] = ["specialist review returned invalid evidence"]
                return item, None
            review_evidence = {
                "cross_review": review.get("cross_review", {}),
                "specialists": review.get("specialists", []),
            }
            item["review"].update(review_evidence)
            findings = [str(f)[:200] for f in review.get("findings", [])]
            if not review.get("review_approved"):
                item["review"]["findings"] = findings or ["specialist veto"]
                return item, None
            normalized = (review.get("normalized") or {}).get("arguments")
            if not isinstance(normalized, dict):
                item["review"]["findings"] = findings + [
                    "specialist approval without normalized arguments"]
                return item, None
        else:
            try:
                _tool, normalized = normalize_tool_call(tool, arguments, now)
            except Exception as exc:
                item["review"]["findings"] = [str(exc)[:200]]
                return item, None
            findings = ["local tool argument validation passed"]
        if tool == "calendar.create":
            # Conflict confirmation is never carried by this tool, so
            # an event already overlapping a confirmed event (or a
            # calendar already at its per-owner cap) can never
            # execute: reject visibly now instead of issuing a dead
            # approval card. A conflict appearing after the card
            # still fails closed at execution.
            try:
                preview = self.store.preview_calendar_event(user_id, {
                    "title": normalized["title"],
                    "start_at": normalized["start_at"],
                    "end_at": normalized["end_at"],
                    "timezone": normalized["timezone"],
                    "location": normalized["location"],
                    "description": normalized["description"],
                })
                existing = self.store.list_calendar_events(
                    user_id, start_at=0, end_at=4102444800,
                    now=now).get("items") or []
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if preview.get("has_conflicts"):
                clash = (preview.get("conflicts") or [{}])[0]
                item["review"]["findings"] = findings + [
                    "calendar.create overlaps confirmed event "
                    f"title={str(clash.get('title'))[:120]}; "
                    "choose another time"]
                return item, None
            if len(existing) >= 500:
                item["review"]["findings"] = findings + [
                    "calendar.create calendar event limit reached"]
                return item, None
            findings = findings + [
                f"calendar.create title={normalized['title'][:120]} "
                f"timezone={normalized['timezone']} conflicts=0"]
        if tool in {"memory.remember", "memory.forget"}:
            # Remember must target a new key and forget an existing
            # one; reject visibly instead of a dead or overwriting
            # approval card. Forget also surfaces the linked-derivative
            # count in findings so the card is informed.
            list_memories = getattr(self.store, "list_memories", None)
            try:
                rows = list_memories(user_id, query=normalized["key"]) \
                    if list_memories is not None else []
            except Exception:
                rows = []
            exists = any(row.get("memory_key") == normalized["key"]
                         for row in rows if isinstance(row, dict))
            if tool == "memory.remember" and exists:
                item["review"]["findings"] = findings + [
                    "memory.remember key already exists; use memory.correct"]
                return item, None
            if tool == "memory.forget" and not exists:
                item["review"]["findings"] = findings + [
                    "memory.forget key not found for this user"]
                return item, None
            if tool == "memory.forget":
                try:
                    preview = self.store.preview_memory_deletion(
                        user_id, normalized["key"])
                    if preview.get("expected_version"):
                        normalized = {**normalized,
                            "expected_version": preview["expected_version"],
                            "derivatives_count": preview.get("derivative_count", 0),
                            "history_count": preview.get("history_count", 0)}
                    findings = findings + (
                        [preview["disclosure"]] if preview.get("disclosure")
                        else []) + [
                        "memory.forget derivative_count="
                        + str(preview.get("derivative_count", 0))]
                except Exception:
                    item["review"]["findings"] = findings + [
                        "memory.forget preview failed"]
                    return item, None
        if tool == "followup.unsnooze":
            # Resolve the query to exactly one snoozed owned
            # missed-promise prompt now, so the approval payload
            # pins its exact id/title/due/snoozed_until and a
            # missing/ambiguous/pending/acknowledged prompt is
            # rejected visibly instead of becoming a dead card. A
            # full 1000-item page could hide a duplicate beyond the
            # cap, so it fails closed too, as does a store failure.
            try:
                rows = self.store.list_missed_promises(
                    user_id, now, limit=1000)
            except Exception:
                item["review"]["findings"] = findings + [
                    "followup.unsnooze preview failed"]
                return item, None
            wanted = normalise_text(normalized["query"])
            matches = [row for row in rows
                       if isinstance(row, dict)
                       and row.get("status") == "snoozed"
                       and wanted in normalise_text(
                           str(row.get("title", "")))]
            if len(rows) >= 1000 or len(matches) != 1:
                item["review"]["findings"] = findings + [
                    "followup.unsnooze needs exactly one snoozed "
                    "missed promise matching that query"]
                return item, None
            row = matches[0]
            findings = findings + [
                "followup.unsnooze title="
                + str(row.get("title") or "")[:120]
                + " due_at=" + str(row.get("due_at"))
                + " snoozed_until=" + str(row.get("snoozed_until"))]
            normalized = {**normalized, "promise_id": row["id"],
                          "expected_title": row["title"],
                          "expected_due_at": float(row["due_at"]),
                          "expected_snoozed_until":
                              float(row["snoozed_until"])}
        if tool == "followup.snooze":
            # Resolve the query to exactly one visible (pending)
            # owned missed-promise prompt now, so the approval
            # payload pins its exact id/title/due time and a
            # missing/ambiguous/acknowledged/snoozed prompt is
            # rejected visibly instead of becoming a dead card. A
            # full 1000-item page could hide a duplicate beyond the
            # cap, so it fails closed too, as does a store failure.
            try:
                rows = self.store.list_missed_promises(
                    user_id, now, visible_only=True, limit=1000)
            except Exception:
                item["review"]["findings"] = findings + [
                    "followup.snooze preview failed"]
                return item, None
            wanted = normalise_text(normalized["query"])
            matches = [row for row in rows
                       if isinstance(row, dict)
                       and row.get("status") == "pending"
                       and wanted in normalise_text(
                           str(row.get("title", "")))]
            if len(rows) >= 1000 or len(matches) != 1:
                item["review"]["findings"] = findings + [
                    "followup.snooze needs exactly one visible "
                    "missed promise matching that query"]
                return item, None
            row = matches[0]
            findings = findings + [
                "followup.snooze title="
                + str(row.get("title") or "")[:120]
                + " due_at=" + str(row.get("due_at"))
                + " minutes=" + str(normalized["minutes"])]
            normalized = {**normalized, "promise_id": row["id"],
                          "expected_title": row["title"],
                          "expected_due_at": float(row["due_at"])}
        if tool == "followup.acknowledge":
            # Resolve the query to exactly one visible (pending)
            # owned missed-promise prompt now, so the approval
            # payload pins its exact id/title/due time and a
            # missing/ambiguous/acknowledged/snoozed prompt is
            # rejected visibly instead of becoming a dead card. A
            # full 1000-item page could hide a duplicate beyond the
            # cap, so it fails closed too, as does a store failure.
            try:
                rows = self.store.list_missed_promises(
                    user_id, now, visible_only=True, limit=1000)
            except Exception:
                item["review"]["findings"] = findings + [
                    "followup.acknowledge preview failed"]
                return item, None
            wanted = normalise_text(normalized["query"])
            matches = [row for row in rows
                       if isinstance(row, dict)
                       and row.get("status") == "pending"
                       and wanted in normalise_text(
                           str(row.get("title", "")))]
            if len(rows) >= 1000 or len(matches) != 1:
                item["review"]["findings"] = findings + [
                    "followup.acknowledge needs exactly one visible "
                    "missed promise matching that query"]
                return item, None
            row = matches[0]
            findings = findings + [
                "followup.acknowledge title="
                + str(row.get("title") or "")[:120]
                + " due_at=" + str(row.get("due_at"))]
            normalized = {**normalized, "promise_id": row["id"],
                          "expected_title": row["title"],
                          "expected_due_at": float(row["due_at"])}
        if tool in {"followup.complete", "followup.reschedule",
                    "followup.drop"}:
            # Resolve the query to exactly one visible (pending)
            # owned missed promise now, so the approval payload pins
            # its exact id/title/due time and a missing/ambiguous/
            # acknowledged/snoozed prompt is rejected visibly instead
            # of becoming a dead card (visible_only, consistent with
            # the prompt tools). A full 1000-item page could hide a
            # duplicate beyond the cap, so it fails closed too, as
            # does a store failure. Review itself mutates nothing.
            try:
                rows = self.store.list_missed_promises(
                    user_id, now, visible_only=True, limit=1000)
            except Exception:
                item["review"]["findings"] = findings + [
                    f"{tool} preview failed"]
                return item, None
            wanted = normalise_text(normalized["query"])
            matches = [row for row in rows
                       if isinstance(row, dict)
                       and row.get("status") == "pending"
                       and wanted in normalise_text(
                           str(row.get("title", "")))]
            if len(rows) >= 1000 or len(matches) != 1:
                item["review"]["findings"] = findings + [
                    f"{tool} needs exactly one visible "
                    "missed promise matching that query"]
                return item, None
            row = matches[0]
            if tool == "followup.reschedule" and row.get("task_id") \
                    and row.get("occurrence_key"):
                # Reject unsupported recurring moves before an
                # approval card exists; save re-validates the same
                # guard, so a stale card still fails closed.
                try:
                    self.store.check_occurrence_reschedule(
                        user_id, row["task_id"], row["occurrence_key"],
                        float(normalized["new_due_at"]))
                except Exception as exc:
                    item["review"]["findings"] = findings + [
                        f"{tool} rejected: {str(exc)[:200]}"]
                    return item, None
            finding = (
                f"{tool} title="
                + str(row.get("title") or "")[:120]
                + " due_at=" + str(row.get("due_at")))
            if tool == "followup.reschedule":
                finding += (" new_due_at="
                            + str(normalized["new_due_at"]))
            findings = findings + [finding]
            normalized = {**normalized, "promise_id": row["id"],
                          "expected_title": row["title"],
                          "expected_due_at": float(row["due_at"])}
        if tool == "promise.cancel":
            # Resolve category+title to exactly one pending owned
            # promise now, so the approval payload pins its exact id
            # and a missing/completed/cancelled/ambiguous promise is
            # rejected visibly instead of becoming a dead card. A
            # store-read failure fails closed.
            try:
                rows = self.store.list_promises(user_id)
            except Exception:
                item["review"]["findings"] = findings + [
                    "promise.cancel preview failed"]
                return item, None
            wanted = (normalise_text(normalized["category"]),
                      normalise_text(normalized["title"]))
            matches = [row for row in rows
                       if isinstance(row, dict)
                       and row.get("status") == "pending"
                       and (normalise_text(str(row.get("category", ""))),
                            normalise_text(str(row.get("title", ""))))
                       == wanted]
            if len(matches) != 1:
                item["review"]["findings"] = findings + [
                    "promise.cancel needs exactly one pending "
                    "promise with that category and title"]
                return item, None
            row = matches[0]
            findings = findings + [
                "promise.cancel category="
                + str(row.get("category") or "")[:80]
                + " title=" + str(row.get("title") or "")[:120]]
            normalized = {**normalized, "promise_id": row["id"],
                          "expected_category": row["category"],
                          "expected_title": row["title"]}
        if tool == "promise.complete":
            # Resolve category+title to exactly one pending owned
            # promise now, so the approval payload pins its exact id
            # and a missing/completed/cancelled/ambiguous promise is
            # rejected visibly instead of becoming a dead card. A
            # store-read failure fails closed.
            try:
                rows = self.store.list_promises(user_id)
            except Exception:
                item["review"]["findings"] = findings + [
                    "promise.complete preview failed"]
                return item, None
            wanted = (normalise_text(normalized["category"]),
                      normalise_text(normalized["title"]))
            matches = [row for row in rows
                       if isinstance(row, dict)
                       and row.get("status") == "pending"
                       and (normalise_text(str(row.get("category", ""))),
                            normalise_text(str(row.get("title", ""))))
                       == wanted]
            if len(matches) != 1:
                item["review"]["findings"] = findings + [
                    "promise.complete needs exactly one pending "
                    "promise with that category and title"]
                return item, None
            row = matches[0]
            findings = findings + [
                "promise.complete category="
                + str(row.get("category") or "")[:80]
                + " title=" + str(row.get("title") or "")[:120]]
            normalized = {**normalized, "promise_id": row["id"],
                          "expected_category": row["category"],
                          "expected_title": row["title"]}
        if tool == "promise.add":
            # Reject a duplicate pending promise or a full store
            # visibly instead of a dead approval card; a store-read
            # failure fails closed. The approval itself is the
            # explicit consent to record the promise.
            try:
                rows = self.store.list_promises(user_id)
            except Exception:
                item["review"]["findings"] = findings + [
                    "promise.add preview failed"]
                return item, None
            wanted = (normalise_text(normalized["category"]),
                      normalise_text(normalized["title"]))
            if any(isinstance(row, dict)
                   and row.get("status") == "pending"
                   and (normalise_text(str(row.get("category", ""))),
                        normalise_text(str(row.get("title", ""))))
                   == wanted for row in rows):
                item["review"]["findings"] = findings + [
                    "promise.add duplicates a pending promise"]
                return item, None
            if len(rows) >= 500:
                item["review"]["findings"] = findings + [
                    "promise.add storage limit reached"]
                return item, None
        if tool == "preference.set":
            # Reject a no-op visibly instead of a dead approval card,
            # and surface replacement so the card is informed. The
            # approval itself is the explicit consent to save.
            try:
                rows = self.store.list_personal_preferences(user_id)
            except Exception:
                item["review"]["findings"] = findings + [
                    "preference.set preview failed"]
                return item, None
            existing = [
                row for row in rows if isinstance(row, dict)
                and row.get("category") == normalized["category"]
                and row.get("key") == normalized["key"]
            ]
            # Pin the currently stored value (None when creating) so
            # execution fails closed if it changes after the card.
            normalized = {
                **normalized,
                "expected_existing_value": (
                    existing[0].get("value") if existing else None),
            }
            if existing and existing[0].get("value") == normalized["value"]:
                item["review"]["findings"] = findings + [
                    "preference.set changes nothing; value already saved"]
                return item, None
            if existing:
                findings = findings + [
                    "preference.set replaces the existing saved value"]
            elif len(rows) >= 500:
                item["review"]["findings"] = findings + [
                    "preference.set storage limit reached"]
                return item, None
        if tool == "people.merge":
            # Resolve target/sources to exact owned identities now
            # and pin names/aliases into the approval payload; a
            # missing/ambiguous selector or an over-cap merged alias
            # set is rejected visibly instead of a dead/wrong card.
            try:
                from .tools import resolve_people_merge

                pinned = resolve_people_merge(self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "people.merge target="
                + pinned["target"]["expected_name"][:120]
                + " sources=" + ",".join(
                    item["expected_name"][:120]
                    for item in pinned["sources"])]
            normalized = pinned
        if tool == "people.add":
            # A duplicate identity or a full registry can never execute,
            # so reject visibly instead of issuing a dead approval card.
            try:
                from .provenance import MAX_PEOPLE_PER_USER, identity

                rows = self.store.list_people(user_id)
                occupied = {
                    identity(row.get("name", ""))
                    for row in rows if isinstance(row, dict)
                }
                occupied.update(
                    identity(alias)
                    for row in rows if isinstance(row, dict)
                    for alias in (row.get("aliases") or [])
                )
                wanted = [normalized["name"], *normalized["aliases"]]
                if len(rows) >= MAX_PEOPLE_PER_USER:
                    item["review"]["findings"] = findings + [
                        "people.add registry is full"]
                    return item, None
                if any(identity(value) in occupied for value in wanted):
                    item["review"]["findings"] = findings + [
                        "people.add identity already registered"]
                    return item, None
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "people.add name=" + normalized["name"][:120]
                + " aliases=" + str(len(normalized["aliases"]))]
        if tool == "memory.review.resolve":
            # Resolve key+kind+title to exactly one needs_review link
            # now, so the approval payload pins its derivative_id and
            # a missing/ambiguous/already-resolved item is rejected
            # visibly instead of becoming a dead or wrong card.
            try:
                from .tools import resolve_memory_review_item

                row = resolve_memory_review_item(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "memory.review.resolve decision="
                + normalized["decision"] + " kind=" + row["kind"]
                + " title=" + str(row.get("title") or "")[:120]]
            normalized = {**normalized, "derivative_id": row["id"]}
        if tool == "preference.delete":
            # Pin the currently stored value so the card names exactly
            # what will be deleted; a missing preference is rejected
            # visibly instead of becoming a dead card, and a store
            # failure fails closed rather than issuing a blind card.
            try:
                rows = self.store.list_personal_preferences(user_id)
            except Exception:
                item["review"]["findings"] = findings + [
                    "preference.delete preview failed"]
                return item, None
            existing = [
                row for row in rows if isinstance(row, dict)
                and row.get("category") == normalized["category"]
                and row.get("key") == normalized["key"]
            ]
            if not existing:
                item["review"]["findings"] = findings + [
                    "preference.delete preference not found for this user"]
                return item, None
            normalized = {
                **normalized,
                "expected_value": existing[0].get("value"),
            }
            findings = findings + [
                "preference.delete permanently deletes the saved "
                "preference " + normalized["category"] + "/"
                + normalized["key"] + " = "
                + str(existing[0].get("value") or "")[:120]]
        if tool == "approval.cancel":
            # Resolve to exactly one cancellable (pending or approved
            # but unexecuted) unexpired owned approval before any
            # card, pin its id + action + created_at + status, and
            # reject missing/ambiguous/already-resolved selectors
            # visibly instead of a dead card. The card itself is the
            # user's explicit confirmation of the cancellation, and
            # the findings name the target's status and bounded
            # argument summary so the user can tell which card it is.
            try:
                from .tools import (
                    _approval_argument_summary,
                    resolve_cancellable_approval,
                )

                row = resolve_cancellable_approval(
                    self.store, user_id, normalized, now)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                f"approval.cancel action={row.get('action')} "
                f"status={row.get('status')} "
                f"expires_at={row.get('expires_at')} "
                f"arguments={_approval_argument_summary(row.get('payload'))}"]
            normalized = {
                "approval_id": row["id"],
                "expected_action": row["action"],
                "expected_created_at": float(row["created_at"]),
                "expected_status": row["status"],
            }
        if tool == "brief.outbox.clear":
            # Pin the exact current ledger size now, so the approval
            # payload names how many records will be cleared and an
            # empty ledger is rejected visibly instead of becoming a
            # dead card.
            try:
                count = self.store.count_brief_outbox(user_id)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if count < 1:
                item["review"]["findings"] = findings + [
                    "brief.outbox.clear ledger is already empty"]
                return item, None
            findings = findings + [
                f"brief.outbox.clear records={count}"]
            normalized = {"expected_count": count}
        if tool == "notification.read_all":
            # Pin the exact current unread count now, so the
            # approval payload names how many notifications will be
            # marked read and an already-empty inbox is rejected
            # visibly instead of becoming a dead card. Snoozed
            # reminders are not counted and stay snoozed.
            try:
                count = self.store.count_unread_notifications(user_id)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if count < 1:
                item["review"]["findings"] = findings + [
                    "notification.read_all inbox has no unread "
                    "notifications"]
                return item, None
            findings = findings + [
                f"notification.read_all unread={count}"]
            normalized = {"expected_count": count}
        if tool == "file.retention.set":
            # Resolve exactly one owned file and pin its current
            # retention state into the approval payload, so the
            # card names the file and the change, a no-op disable
            # is rejected visibly, and a state change after the
            # card fails closed at execution. Store read failures
            # reject instead of issuing a blind card.
            try:
                from .tools import resolve_file_retention_target

                target = resolve_file_retention_target(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if not normalized["retain"] \
                    and not target["expected_retain"]:
                item["review"]["findings"] = findings + [
                    "file.retention.set retention is already off"]
                return item, None
            findings = findings + [
                "file.retention.set file="
                + str(target.get("name") or "")[:120]
                + " retain=" + str(normalized["retain"]).lower()
                + " currently_retained="
                + str(target["expected_retain"]).lower()]
            normalized = {
                "file_id": target["file_id"],
                "retain": normalized["retain"],
                "retention_seconds": normalized["retention_seconds"],
                "expected_retain": target["expected_retain"],
                "expected_expires_at": target["expected_expires_at"],
            }
        if tool == "conversation.clear":
            # Pin the exact stored-turn count now, so the approval
            # payload names how many turns will be wiped and an
            # already-empty history is rejected visibly instead of
            # becoming a dead card. Preferences stay untouched.
            try:
                count = self.store.count_conversation_turns(user_id)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if count < 1:
                item["review"]["findings"] = findings + [
                    "conversation.clear history is already empty"]
                return item, None
            findings = findings + [
                f"conversation.clear stored_turns={count}"]
            normalized = {"expected_count": count}
        if tool in {"task.delete", "goal.delete", "longtask.delete"}:
            # Resolve the selector to exactly one owned row (any
            # status) and pin its title/status into the approval
            # payload, so the card names exactly what will be
            # permanently deleted and a later rename/status change
            # fails closed at execution. Missing/ambiguous/foreign
            # selectors are rejected visibly, never a dead card.
            try:
                from .tools import (
                    resolve_deletable_goal,
                    resolve_deletable_longtask,
                    resolve_deletable_task,
                )

                resolver = {
                    "task.delete": resolve_deletable_task,
                    "goal.delete": resolve_deletable_goal,
                    "longtask.delete": resolve_deletable_longtask,
                }[tool]
                row = resolver(self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            id_key = {"task.delete": "task_id", "goal.delete": "goal_id",
                      "longtask.delete": "longtask_id"}[tool]
            normalized = {
                id_key: row["id"],
                "expected_title": row["title"],
                "expected_status": row["status"],
            }
            extra_finding = ""
            if tool == "task.delete":
                summary = self.store.task_delete_summary(
                    user_id, row["id"])
                if summary is None:
                    item["review"]["findings"] = findings + [
                        "task.delete target not found"]
                    return item, None
                counts = summary["occurrence_counts"]
                normalized.update({
                    "expected_history_count": summary["history_count"],
                    "expected_history_latest_id":
                        summary["history_latest_id"],
                    "expected_occurrence_counts": counts,
                })
                extra_finding = (
                    f" history_rows={summary['history_count']}"
                    f" completed_occurrences={counts.get('completed', 0)}"
                    f" cancelled_occurrences={counts.get('cancelled', 0)}"
                    f" fired_occurrences={counts.get('fired', 0)}"
                    f" pending_occurrences={counts.get('pending', 0)}"
                    f" other_occurrences={counts.get('other', 0)}")
            if tool == "goal.delete":
                # Pin progress and history size too: the card shows
                # both, history rows survive deletion, and any
                # change after the card fails closed at execution.
                try:
                    history_count = len(self.store.list_goal_history(
                        user_id, row["id"]))
                except Exception as exc:
                    # Row is already owner-resolved above, so the
                    # store's no-history error means a restored or
                    # legacy goal with zero rows, not a foreign id.
                    if str(exc) != "goal history not found":
                        item["review"]["findings"] = findings + [
                            str(exc)[:200]]
                        return item, None
                    history_count = 0
                normalized["expected_progress"] = row["progress"]
                normalized["expected_history_count"] = history_count
                extra_finding = (
                    f" progress={row['progress']}"
                    f" history_rows={history_count} history_kept=true")
            findings = findings + [
                f"{tool} title={str(row.get('title'))[:200]} "
                f"status={row.get('status')}{extra_finding} "
                "permanent=true"]
        if tool == "people.update":
            try:
                from .tools import resolve_updatable_person

                row = resolve_updatable_person(
                    self.store, user_id, normalized["person"])
                # Preview the exact edit now: a no-op or an identity
                # conflict is rejected visibly, never a dead card.
                from .provenance import identity as _identity

                new_name = normalized.get("new_name", row["name"])
                new_aliases = normalized.get(
                    "aliases", row.get("aliases") or [])
                new_aliases = [
                    a for a in new_aliases
                    if _identity(a) != _identity(new_name)]
                if (_identity(new_name) == _identity(row["name"])
                        and {_identity(a) for a in new_aliases}
                        == {_identity(a)
                            for a in row.get("aliases") or []}
                        and new_name == row["name"]):
                    raise ValueError("people.update is unchanged")
                wanted = {_identity(new_name),
                          *(_identity(a) for a in new_aliases)}
                for other in self.store.list_people(user_id):
                    if other.get("id") == row["id"]:
                        continue
                    owned = {_identity(str(other.get("name", ""))),
                             *(_identity(str(a)) for a in
                               other.get("aliases") or [])}
                    if wanted & owned:
                        raise ValueError(
                            "people.update identity belongs to "
                            "another record")
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "people.update name=" + str(row.get("name"))[:120]
                + " new_name=" + str(new_name)[:120]
                + f" aliases={len(new_aliases)}"
                + " memories_touched=false"]
            pinned = {
                "person_id": row["id"],
                "expected_name": row["name"],
                "expected_aliases": sorted(row.get("aliases") or []),
            }
            for key in ("new_name", "aliases"):
                if key in normalized:
                    pinned[key] = normalized[key]
            normalized = pinned
        if tool == "people.delete":
            try:
                from .tools import resolve_deletable_person

                row = resolve_deletable_person(
                    self.store, user_id, normalized["person"])
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "people.delete name=" + str(row.get("name"))[:120]
                + f" aliases={len(row.get('aliases') or [])}"
                + " permanent=true memories_touched=false"]
            normalized = {
                "person_id": row["id"],
                "expected_name": row["name"],
                "expected_aliases": sorted(row.get("aliases") or []),
            }
        if tool == "calendar.update":
            # Resolve the selector to exactly one owned confirmed
            # event that has not ended and pin its title/location/
            # times into the approval payload, so the card names
            # exactly what will change and a later rename/relocation/
            # move fails closed at execution. Unstated fields pin the
            # current value, so an edit can never clear a field by
            # omission. Missing/ambiguous/foreign selectors and no-op
            # edits are rejected visibly, never a dead card.
            try:
                from .tools import resolve_updatable_calendar_event

                row = resolve_updatable_calendar_event(
                    self.store, user_id, normalized, now)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            new_title = normalized.get("new_title", row["title"])
            new_location = normalized.get("new_location", row["location"])
            if new_title == row["title"] and new_location == row["location"]:
                item["review"]["findings"] = findings + [
                    "calendar.update would not change the event"]
                return item, None
            # The store update contract needs explicit conflict
            # confirmation for an event overlapping another confirmed
            # event, and this tool never carries it, so such an edit
            # can never execute: reject visibly now instead of issuing
            # a dead approval card. A conflict appearing after the
            # card still fails closed at execution.
            try:
                preview = self.store.preview_calendar_event(
                    user_id,
                    {"title": new_title, "location": new_location},
                    row["id"])
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if preview.get("has_conflicts"):
                item["review"]["findings"] = findings + [
                    "calendar.update event overlaps another confirmed "
                    "event; resolve the overlap first"]
                return item, None
            findings = findings + [
                f"calendar.update title={str(row.get('title'))[:200]} "
                f"new_title={str(new_title)[:200]} "
                f"location={str(row.get('location'))[:200]} "
                f"new_location={str(new_location)[:200]} "
                f"start_local={row.get('start_local')} "
                f"timezone={row.get('timezone')} "
                f"status={row.get('status')} deleted=false"]
            normalized = {
                "event_id": row["id"],
                "expected_title": row["title"],
                "expected_location": row["location"],
                "expected_start_at": row["start_at"],
                "expected_end_at": row["end_at"],
                "expected_timezone": row["timezone"],
                "new_title": new_title,
                "new_location": new_location,
            }
        if tool == "calendar.reschedule":
            # Resolve the selector to exactly one owned confirmed
            # event that has not ended and pin its title/current
            # times into the approval payload, so the card names
            # exactly what will move and a later rename/move fails
            # closed at execution. Missing/ambiguous/foreign
            # selectors and no-op moves are rejected visibly, never
            # a dead card.
            try:
                from .tools import resolve_reschedulable_calendar_event

                row = resolve_reschedulable_calendar_event(
                    self.store, user_id, normalized, now)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            effective_timezone = normalized.get("timezone") or row["timezone"]
            if (row.get("start_at") == normalized["new_start_at"]
                    and row.get("end_at") == normalized["new_end_at"]
                    and row.get("timezone") == effective_timezone):
                item["review"]["findings"] = findings + [
                    "calendar.reschedule would not change the event"]
                return item, None
            findings = findings + [
                f"calendar.reschedule title={str(row.get('title'))[:200]} "
                f"start_local={row.get('start_local')} "
                f"end_local={row.get('end_local')} "
                f"status={row.get('status')} deleted=false"]
            normalized = {
                "event_id": row["id"],
                "expected_title": row["title"],
                "expected_start_at": row["start_at"],
                "expected_end_at": row["end_at"],
                "expected_timezone": row["timezone"],
                "new_start_at": normalized["new_start_at"],
                "new_end_at": normalized["new_end_at"],
                "timezone": effective_timezone,
            }
        if tool == "calendar.cancel":
            # Resolve the selector to exactly one owned confirmed
            # event that has not ended and pin its title/start into
            # the approval payload, so the card names exactly what
            # will be cancelled and a later rename/move fails closed
            # at execution. Missing/ambiguous/foreign selectors are
            # rejected visibly, never a dead card.
            try:
                from .tools import resolve_cancellable_calendar_event

                row = resolve_cancellable_calendar_event(
                    self.store, user_id, normalized, now)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                f"calendar.cancel title={str(row.get('title'))[:200]} "
                f"start_local={row.get('start_local')} "
                f"status={row.get('status')} deleted=false"]
            normalized = {
                "event_id": row["id"],
                "expected_title": row["title"],
                "expected_start_at": row["start_at"],
            }
        if tool == "memory.correct":
            # A correction for a key the user does not have can never
            # execute; reject visibly instead of a dead approval card.
            list_memories = getattr(self.store, "list_memories", None)
            try:
                rows = list_memories(user_id, query=normalized["key"]) \
                    if list_memories is not None else []
            except Exception:
                rows = []
            if not any(row.get("memory_key") == normalized["key"]
                       for row in rows if isinstance(row, dict)):
                item["review"]["findings"] = findings + [
                    "memory.correct key not found for this user"]
                return item, None
            _preview = getattr(self.store, "preview_memory_deletion", None)
            if _preview is not None:
                try:
                    preview = _preview(user_id, normalized["key"])
                    if preview.get("expected_version"):
                        normalized = {**normalized,
                            "expected_version": preview["expected_version"]}
                except Exception:
                    item["review"]["findings"] = findings + [
                        "memory.correct preview failed"]
                    return item, None
        if tool in {"task.complete", "task.reschedule", "reminder.cancel",
                    "task.reopen", "task.rename", "task.update",
                    "task.repeat"}:
            # Resolve title/query (or verify the id) against this user's
            # open tasks now, so the approval payload carries the exact
            # task_id and an ambiguous/missing/finished task is rejected
            # visibly instead of becoming a dead or wrong approval card.
            _normalise = normalise_text
            try:
                from .tools import resolve_open_task, resolve_reopenable_task

                resolver = (resolve_reopenable_task if tool == "task.reopen"
                            else resolve_open_task)
                row = resolver(self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if tool == "task.rename" and _normalise is not None and (
                _normalise(row.get("title", ""))
                == _normalise(normalized.get("new_title", ""))
            ):
                item["review"]["findings"] = findings + [
                    "task.rename new_title is unchanged"]
                return item, None
            if tool == "task.update":
                # Reject a no-op edit visibly: every supplied field
                # already equals the current value, so the card
                # would change nothing.
                supplied = {k: normalized[k]
                            for k in ("priority", "list_name")
                            if k in normalized}
                unchanged = all(
                    (value == row.get("priority", 0) if key == "priority"
                     else _normalise is not None and _normalise(value)
                     == _normalise(row.get("list_name", "")))
                    for key, value in supplied.items())
                if unchanged:
                    item["review"]["findings"] = findings + [
                        "task.update is unchanged"]
                    return item, None
                findings = findings + [
                    f"task.update current priority="
                    f"{row.get('priority', 0)} list_name="
                    f"{str(row.get('list_name', ''))[:80]}"]
            if tool == "task.repeat":
                # Reject a no-op recurrence change visibly: the card
                # would change nothing.
                if (row.get("recurrence") or "none") == \
                        normalized.get("recurrence") and int(
                        row.get("repeat_minutes", 0)) == \
                        normalized.get("repeat_minutes"):
                    item["review"]["findings"] = findings + [
                        "task.repeat is unchanged"]
                    return item, None
                findings = findings + [
                    f"task.repeat current recurrence="
                    f"{row.get('recurrence') or 'none'} "
                    f"repeat_minutes={row.get('repeat_minutes', 0)}"]
            findings = findings + [
                f"{tool} current status={row.get('status')}"]
            reviewed = {k: normalized[k]
                        for k in ("due_at", "new_title", "priority",
                                  "list_name", "recurrence",
                                  "repeat_minutes")
                        if k in normalized}
            normalized = {"task_id": row["id"], **reviewed}
        if tool in {"goal.complete", "goal.progress", "goal.archive",
                    "goal.reopen", "goal.update"}:
            # Same gate as task lifecycle tools: resolve title/query (or
            # verify the id) against this user's goals in the status the
            # transition requires, so the approval payload carries the
            # exact goal_id and an ambiguous, missing, or wrong-status
            # goal is rejected visibly instead of becoming a dead or
            # wrong approval card. Current status/progress go into the
            # findings so the card shows what will actually change.
            try:
                from .tools import (
                    resolve_active_goal,
                    resolve_archivable_goal,
                    resolve_reopenable_goal,
                )

                resolver = {
                    "goal.archive": resolve_archivable_goal,
                    "goal.reopen": resolve_reopenable_goal,
                }.get(tool, resolve_active_goal)
                row = resolver(self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                f"{tool} current status={row.get('status')} "
                f"progress={row.get('progress', 0)}"]
            if tool == "goal.update":
                current = {"new_title": row.get("title"),
                           "description": row.get("description"),
                           "target_at": row.get("target_at")}
                supplied = {k: normalized[k] for k in current
                            if k in normalized}
                if all(current[k] == v for k, v in supplied.items()):
                    item["review"]["findings"] = findings + [
                        "goal.update changes nothing"]
                    return item, None
            reviewed = {k: normalized[k]
                        for k in ("progress", "new_title", "description",
                                  "target_at") if k in normalized}
            normalized = {"goal_id": row["id"], **reviewed}
        if tool in {"notification.snooze", "notification.read",
                    "notification.unsnooze", "notification.unread"}:
            # Same gate as task/goal lifecycle: resolve title/query (or
            # verify the id) against this user's notifications in the
            # status the transition requires, so the approval payload
            # carries the exact notification_id and an ambiguous,
            # missing, or wrong-status selector is rejected visibly.
            try:
                from .tools import (
                    resolve_read_notification,
                    resolve_snoozable_notification,
                    resolve_snoozed_notification,
                    resolve_unread_notification,
                )

                resolver = {
                    "notification.snooze": resolve_snoozable_notification,
                    "notification.unsnooze": resolve_snoozed_notification,
                    "notification.unread": resolve_read_notification,
                }.get(tool, resolve_unread_notification)
                row = resolver(self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                f"{tool} current status={row.get('status')}"]
            reviewed = {k: normalized[k] for k in ("minutes",)
                        if k in normalized}
            normalized = {"notification_id": row["id"], **reviewed}
        if tool == "longtask.rename":
            # Resolve the selector to one renameable owned long task
            # before any card, pin its exact id + new_title, surface
            # the current title, and reject a no-op rename visibly.
            try:
                from .tools import resolve_renameable_longtask

                row = resolve_renameable_longtask(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if row.get("title") == normalized.get("new_title"):
                item["review"]["findings"] = findings + [
                    "longtask.rename is unchanged"]
                return item, None
            findings = findings + [
                f"longtask.rename current title={row.get('title')} "
                f"status={row.get('status')}"]
            normalized = {"longtask_id": row["id"],
                          "new_title": normalized["new_title"]}
        if tool == "longtask.step_add":
            # Resolve to one step-addable owned long task before any
            # card, pin exact id + step + current total so a step
            # added after the card fails closed; a full (20-step) or
            # finished task is rejected visibly, never a dead card.
            try:
                from .tools import resolve_step_addable_longtask

                row = resolve_step_addable_longtask(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            steps = row.get("steps")
            total = len(steps) if isinstance(steps, list) \
                else int(row.get("total_steps", 0))
            findings = findings + [
                f"longtask.step_add title={row.get('title')} "
                f"status={row.get('status')} steps={total}->"
                f"{total + 1} step={normalized.get('step')}"]
            normalized = {"longtask_id": row["id"],
                          "step": normalized["step"],
                          "expected_total_steps": total}
        if tool == "longtask.step_remove":
            # Resolve to exactly one removable step before any card,
            # pin id + index + text + total so a plan change after
            # the card fails closed; completed/missing/ambiguous
            # steps are rejected visibly, never a dead card.
            try:
                from .tools import resolve_step_removable_longtask

                row, index = resolve_step_removable_longtask(
                    self.store, user_id, normalized,
                    normalized["step"])
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            total = len(row.get("steps") or [])
            findings = findings + [
                f"longtask.step_remove title={row.get('title')} "
                f"status={row.get('status')} steps={total}->"
                f"{total - 1} step_index={index} "
                f"step={normalized.get('step')}"]
            normalized = {"longtask_id": row["id"],
                          "step_index": index,
                          "step": normalized["step"],
                          "expected_total_steps": total}
        if tool in {"longtask.pause", "longtask.resume", "longtask.cancel"}:
            # Same gate as task/goal/notification lifecycle: resolve
            # title/query (or verify the id) against this user's long
            # tasks in the status the transition requires, so the
            # approval payload carries the exact longtask_id and an
            # ambiguous, missing, or wrong-status selector is rejected
            # visibly instead of becoming a dead or wrong card.
            try:
                from .tools import (
                    resolve_cancellable_longtask,
                    resolve_pausable_longtask,
                    resolve_resumable_longtask,
                )

                resolver = {
                    "longtask.pause": resolve_pausable_longtask,
                    "longtask.resume": resolve_resumable_longtask,
                }.get(tool, resolve_cancellable_longtask)
                row = resolver(self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                f"{tool} current status={row.get('status')} "
                f"step={row.get('current_step', 0)}/"
                f"{row.get('total_steps', 0)}"]
            normalized = {"longtask_id": row["id"]}
        if tool == "longtask.advance":
            # Pin the exact current step the card would complete.
            # Only a running task can advance; pending/paused work is
            # rejected visibly (resume first) instead of a dead card,
            # and a newer advance after the card fails closed at
            # execution. The next step title and any attached
            # read-only tool go into findings so the card is informed;
            # a bare text step is labelled simulation there too.
            try:
                from .tools import resolve_advanceable_longtask

                row = resolve_advanceable_longtask(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            step_index = int(row.get("current_step", 0))
            steps = row.get("steps") or []
            next_title = (steps[step_index][:200]
                          if 0 <= step_index < len(steps)
                          and isinstance(steps[step_index], str)
                          else None)
            attached_tool = None
            try:
                for attached in self.store.list_long_task_tools(
                        user_id, row["id"]):
                    if attached.get("step_index") == step_index:
                        attached_tool = attached.get("tool")
                        break
            except Exception:
                attached_tool = None
            findings = findings + [
                f"longtask.advance step={step_index}/"
                f"{row.get('total_steps', 0)}"
                + (f" next={next_title}" if next_title else "")
                + (f" attached_tool={attached_tool}"
                   if attached_tool
                   else " simulation=true (no attached local tool)")]
            normalized = {"longtask_id": row["id"],
                          "step_index": step_index}
        if tool == "longtask.attach":
            # Pin the exact step + read-only tool + normalized nested
            # arguments the card would attach. A completed/cancelled
            # task, a step that already ran, or a step that already
            # carries a tool is rejected visibly instead of becoming
            # a dead or replacing card. Step title and tool name go
            # into findings so the card is informed; attaching never
            # executes the tool.
            try:
                from .tools import (
                    resolve_attachable_longtask,
                    validate_attach_step,
                )

                row = resolve_attachable_longtask(
                    self.store, user_id, normalized)
                step_index = normalized.get(
                    "step_index", int(row.get("current_step", 0)))
                step_title = validate_attach_step(
                    self.store, user_id, row, step_index)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                f"longtask.attach step={step_index}/"
                f"{row.get('total_steps', 0)}"
                + (f" step_title={step_title}" if step_title else "")
                + f" attach_tool={normalized['attach_tool']}"
                + " executes_on_advance=true"]
            normalized = {
                "longtask_id": row["id"],
                "step_index": step_index,
                "attach_tool": normalized["attach_tool"],
                "attach_arguments": normalized["attach_arguments"],
            }
        if tool == "task.undo":
            # Resolve the selector to one owned task and pin the exact
            # history change the card would undo. A task with no
            # undoable change (or whose latest change is its creation,
            # whose undo would delete it) is rejected visibly.
            try:
                from .tools import resolve_undoable_task

                resolved = resolve_undoable_task(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "task.undo undoes "
                + str(resolved["undo"].get("action"))
                + f" current status={resolved['task'].get('status')}"]
            normalized = {
                "task_id": resolved["task"]["id"],
                "history_id": resolved["undo"]["history_id"],
            }
        if tool == "goal.undo":
            # Resolve the selector to one owned goal and pin the exact
            # history change the card would undo. A goal with no
            # undoable change (or whose latest change is its creation,
            # whose undo would delete it) is rejected visibly.
            try:
                from .tools import resolve_undoable_goal

                resolved = resolve_undoable_goal(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "goal.undo undoes "
                + str(resolved["undo"].get("action"))
                + f" current status={resolved['goal'].get('status')} "
                + f"progress={resolved['goal'].get('progress', 0)}"]
            normalized = {
                "goal_id": resolved["goal"]["id"],
                "history_id": resolved["undo"]["history_id"],
            }
        if tool == "longtask.undo":
            # Resolve the selector to one owned long task and pin the
            # exact history change the card would undo. A task with
            # no undoable change (creation, deletion, completed
            # step) is rejected visibly instead of a dead card.
            try:
                from .tools import resolve_undoable_longtask

                resolved = resolve_undoable_longtask(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "longtask.undo undoes "
                + str(resolved["undo"].get("action"))
                + f" current status={resolved['longtask'].get('status')} "
                + f"step={resolved['longtask'].get('current_step', 0)}/"
                + f"{resolved['longtask'].get('total_steps', 0)}"]
            normalized = {
                "longtask_id": resolved["longtask"]["id"],
                "history_id": resolved["undo"]["history_id"],
            }
        if tool == "memory.undo":
            # Pin the exact correction history row for this key; a key
            # with no undoable correction is rejected visibly, and no
            # memory value enters the findings or the card.
            try:
                from .tools import resolve_undoable_memory

                peek = resolve_undoable_memory(
                    self.store, user_id, normalized["key"])
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            findings = findings + [
                "memory.undo undoes corrected key="
                + str(normalized["key"])]
            normalized = {"key": normalized["key"],
                          "history_id": peek["history_id"]}
        if tool in {"occurrence.complete", "occurrence.cancel",
                    "occurrence.reschedule"}:
            # Pin the exact occurrence (task_id + occurrence_key +
            # due_at) the card would change; an ambiguous, missing,
            # resolved, or one-time-task selector is rejected visibly
            # instead of becoming a dead or series-wide card. Current
            # occurrence due/status go into findings; the key itself
            # never enters findings.
            new_due_at = normalized.get("new_due_at")
            try:
                from .tools import resolve_occurrence_target

                resolved = resolve_occurrence_target(
                    self.store, user_id, normalized)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            if tool == "occurrence.reschedule":
                try:
                    self.store.check_occurrence_reschedule(
                        user_id, resolved["task"]["id"],
                        resolved["occurrence"]["occurrence_key"],
                        float(new_due_at))
                except Exception as exc:
                    item["review"]["findings"] = findings + [
                        f"{tool} rejected: {str(exc)[:200]}"]
                    return item, None
            findings = findings + [
                f"{tool} occurrence due_at="
                f"{resolved['occurrence'].get('due_at')} "
                f"status={resolved['occurrence'].get('status')} "
                f"recurrence={resolved['task'].get('recurrence')}"]
            normalized = {
                "task_id": resolved["task"]["id"],
                "occurrence_key": resolved["occurrence"]["occurrence_key"],
                "due_at": float(resolved["occurrence"]["due_at"]),
            }
            if tool == "occurrence.reschedule":
                normalized["new_due_at"] = float(new_due_at)
        if tool == "brief.schedule.set":
            # Pin the exact interval into the approval payload (the
            # current one when the user did not state a new interval)
            # and reject a no-op visibly instead of a dead card. The
            # current state goes into findings so the card shows what
            # will actually change; delivery stays local-only.
            try:
                current = self.store.get_brief_schedule(user_id)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            interval = normalized.get(
                "interval_minutes", current.get("interval_minutes"))
            if bool(current.get("enabled")) == normalized["enabled"] and \
                    current.get("interval_minutes") == interval:
                item["review"]["findings"] = findings + [
                    "brief.schedule.set changes nothing"]
                return item, None
            findings = findings + [
                "brief.schedule.set current enabled="
                + str(bool(current.get("enabled")))
                + f" interval_minutes={current.get('interval_minutes')}"]
            normalized = {"enabled": normalized["enabled"],
                          "interval_minutes": interval}
        if tool == "notification.preferences.set":
            # Pin the full resolved preference state into the approval
            # payload (current values for fields the user did not
            # state) and reject a no-op, or enabling quiet hours with
            # no times anywhere, visibly instead of a dead card.
            try:
                current = self.store.get_notification_preferences(user_id)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            pinned = {
                "quiet_enabled": normalized.get(
                    "quiet_enabled", bool(current.get("quiet_enabled"))),
                "quiet_start": normalized.get(
                    "quiet_start", current.get("quiet_start")),
                "quiet_end": normalized.get(
                    "quiet_end", current.get("quiet_end")),
                "timezone": normalized.get(
                    "timezone", current.get("timezone")),
            }
            if pinned["quiet_enabled"] and (
                    pinned["quiet_start"] is None
                    or pinned["quiet_end"] is None):
                item["review"]["findings"] = findings + [
                    "notification.preferences.set enabling quiet hours "
                    "needs quiet_start and quiet_end"]
                return item, None
            if pinned["quiet_enabled"] == bool(
                    current.get("quiet_enabled")) \
                    and pinned["quiet_start"] == current.get("quiet_start") \
                    and pinned["quiet_end"] == current.get("quiet_end") \
                    and pinned["timezone"] == current.get("timezone"):
                item["review"]["findings"] = findings + [
                    "notification.preferences.set changes nothing"]
                return item, None
            findings = findings + [
                "notification.preferences.set current quiet_enabled="
                + str(bool(current.get("quiet_enabled")))
                + f" quiet_start={current.get('quiet_start')}"
                + f" quiet_end={current.get('quiet_end')}"
                + f" timezone={current.get('timezone')}"]
            normalized = pinned
        if tool == "notification.type.set":
            # Pin the full target (current values for unstated fields)
            # plus the expected current state into the approval payload,
            # and reject a no-op visibly instead of a dead card. A
            # proposal already carrying expected_* is not a model
            # proposal and is rejected rather than trusted.
            if any(k.startswith("expected_") for k in normalized):
                item["review"]["findings"] = findings + [
                    "notification.type.set proposal must not carry "
                    "expected_* controls"]
                return item, None
            try:
                current = self.store.get_notification_type_preference(
                    user_id, normalized["kind"])
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            fields = ("enabled", "digest_after_minutes",
                      "frequency_cap", "window_minutes")
            pinned = {"kind": normalized["kind"]}
            for f in fields:
                cur = bool(current[f]) if f == "enabled" else current[f]
                pinned[f] = normalized.get(f, cur)
                pinned["expected_" + f] = cur
            if (pinned["kind"] == "brief"
                    and pinned["frequency_cap"] > MAX_BRIEF_FREQUENCY_CAP
                    and pinned["frequency_cap"]
                    != pinned["expected_frequency_cap"]):
                item["review"]["findings"] = findings + [
                    "notification.type.set brief frequency_cap must be "
                    f"at most {MAX_BRIEF_FREQUENCY_CAP}"]
                return item, None
            if all(pinned[f] == pinned["expected_" + f] for f in fields):
                item["review"]["findings"] = findings + [
                    "notification.type.set changes nothing"]
                return item, None
            findings = findings + [
                "notification.type.set kind=" + normalized["kind"]
                + " current enabled=" + str(bool(current["enabled"]))
                + f" digest_after_minutes={current['digest_after_minutes']}"
                + f" frequency_cap={current['frequency_cap']}"
                + f" window_minutes={current['window_minutes']}"
                + " (in-app only; nothing is sent externally)"]
            normalized = pinned
        if tool == "conversation.preferences.set":
            # Pin the full resolved preference state into the approval
            # payload (current values for fields the user did not
            # state; clear_history only when explicitly proposed) and
            # reject a no-op visibly instead of a dead card. Findings
            # state the stored-turn count and that disabling alone
            # keeps stored history, so the card is informed.
            try:
                current = self.store.get_conversation_preferences(user_id)
                stored = self.store.count_conversation_turns(user_id)
            except Exception as exc:
                item["review"]["findings"] = findings + [str(exc)[:200]]
                return item, None
            pinned = {
                "enabled": normalized.get(
                    "enabled", bool(current.get("enabled"))),
                "max_turns": normalized.get(
                    "max_turns", current.get("max_turns")),
                "clear_history": normalized.get("clear_history", False),
            }
            if pinned["enabled"] == bool(current.get("enabled")) \
                    and pinned["max_turns"] == current.get("max_turns") \
                    and not (pinned["clear_history"] and stored > 0):
                item["review"]["findings"] = findings + [
                    "conversation.preferences.set changes nothing"]
                return item, None
            findings = findings + [
                "conversation.preferences.set current enabled="
                + str(bool(current.get("enabled")))
                + f" max_turns={current.get('max_turns')}"
                + f" stored_turns={stored}"
                + " (disabling alone keeps stored history; "
                "clear_history wipes it)"]
            normalized = pinned
        requires_approval = tool in WRITE_TOOLS
        item.update({
            "arguments": normalized,
            "requires_approval": requires_approval,
            "status": "pending_approval" if requires_approval else "read_only",
            "review": {"approved": True, "findings": findings, **review_evidence},
        })
        if not requires_approval:
            return item, None
        approval_payload = {"tool": tool, "arguments": normalized}
        preview_builder = getattr(self.store, "build_approval_preview", None)
        approval_kwargs = {}
        if preview_builder is not None:
            approval_kwargs["preview"] = preview_builder(
                f"local_tool:{tool}", approval_payload,
                review={"decision": "needs_approval", "findings": findings, "veto": False})
        approval = self.store.create_approval(
            user_id, f"local_tool:{tool}", approval_payload, now, **approval_kwargs,
        )
        card = {
            "tool": tool,
            "arguments": normalized,
            "reason_ar": item["reason_ar"],
            "approval_required": True,
            "executed": False,
            "approval": approval,
        }
        return item, card

    def _model_fallback(self, user_id: str, text: str, now: float) -> dict[str, Any]:
        """Free-model path for non-command chat; honest local degradation."""
        local_text = (
            "أنا في وضع محلي تجريبي، وما في نموذج حي موصول. "
            "جرّب «تذكر المفتاح: القيمة»، «شو بتذكر عني»، أو «ذكّرني بعد ساعتين …»."
        )
        # Per-user opt-in gate: env flag is an operator ceiling, not consent.
        # Held first message is never sent or replayed; disclosure returned.
        _get_prefs = getattr(self.store, "get_model_privacy_prefs", None)
        # Legacy/stub stores without the prefs table keep the old
        # operator-ceiling behaviour; the real Store always has it.
        prefs_row = _get_prefs(user_id) if _get_prefs else {
            "opt_in": True, "disclosure_version": DISCLOSURE_VERSION,
            "sensitive_mode": "block", "allow_fallback_resend": True,
            "opted_at": None}
        prefs = ModelPrivacyPrefs(
            user_id=user_id, opt_in=prefs_row["opt_in"],
            disclosure_version=prefs_row["disclosure_version"],
            sensitive_mode=prefs_row["sensitive_mode"],
            allow_fallback_resend=prefs_row["allow_fallback_resend"],
            opted_at=prefs_row["opted_at"])
        allowed, reason = live_allowed(
            self._model_private_opt_in, True, True, prefs)
        if not allowed and reason != "operator_ceiling_off":
            return self._response(
                local_text, degradation_reason=reason,
                disclosure_ar=DISCLOSURE_AR,
                disclosure_version=DISCLOSURE_VERSION)
        scan = scan_sensitive(text)
        action, send_text = sensitive_decision(scan, prefs)
        if action in ("block", "ask"):
            return self._response(
                "وقفت الإرسال للنموذج الحي لأن رسالتك فيها محتوى حساس "
                f"({', '.join(scan.categories)}). ما انبعت شي.",
                degradation_reason="sensitive_blocked",
                sensitive_categories=scan.categories)
        if action == "send":
            send_text = text
        try:
            result = self.brain.chat(
                send_text,
                privacy=PrivacyClass.PRIVATE,
                caller_opt_in_private=self._model_private_opt_in and prefs.opt_in,
                allow_fallback_resend=prefs.allow_fallback_resend,
            )
        except Exception:  # provider/config errors degrade, never crash chat
            return self._response(local_text, degradation_reason="model_error")
        if not getattr(result, "live", False):
            return self._response(
                local_text,
                degradation_reason=getattr(result, "degradation_reason", None),
                retry_after_seconds=getattr(result, "retry_after_seconds", None),
            )
        proposals: list[dict[str, Any]] = []
        approval_cards: list[dict[str, Any]] = []
        for proposal in getattr(result, "proposals", []) or []:
            item, card = self._review_model_proposal(user_id, proposal, now)
            proposals.append(item)
            if card is not None:
                approval_cards.append(card)
        return {
            "text": result.text,
            "mode": "live_free",
            "live": True,
            "provider": getattr(result, "provider", None),
            "model": getattr(result, "model", None),
            "proposals": proposals,
            "approval_cards": approval_cards,
            "resent_to_fallback": bool(getattr(result, "resent_to_fallback", False)),
            "sensitive_categories": scan.categories,
        }

    def _now(self) -> float:
        return float(self.clock())

    @staticmethod
    def _response(text: str, **extra: Any) -> dict[str, Any]:
        return {"text": text, "mode": "local_mock", "live": False, **extra}

    def _goal_matches(self, user_id: str, query: str) -> list[dict[str, Any]]:
        normalized = normalise_text(query)
        return [
            row for row in self.store.list_goals(user_id)
            if normalise_text(row["title"]) == normalized or normalized in normalise_text(row["title"])
        ]

    @staticmethod
    def _context_row(row: Any) -> dict[str, str] | None:
        if not isinstance(row, dict):
            return None
        if row.get("memory_key"):
            return {
                "id": row["memory_key"], "memory_key": row["memory_key"],
                "title": row["memory_key"],
            }
        if row.get("id") and row.get("title"):
            return {"id": row["id"], "title": row["title"]}
        return None

    @classmethod
    def _conversation_context(cls, response: dict[str, Any]) -> dict[str, Any]:
        context: dict[str, Any] = {}
        # Clarifications carry the candidate context forward.  This lets a user
        # ask for a choice and then select it without reviving stale context from
        # an unrelated, newer response.
        sources = [response]
        saved_context = response.get("context")
        if isinstance(saved_context, dict):
            sources.append(saved_context)
        for source in sources:
            for key in ("goals", "tasks", "memories"):
                rows = source.get(key)
                if isinstance(rows, list):
                    context[key] = [item for row in rows if (item := cls._context_row(row))]
            for key in ("goal", "task", "memory"):
                item = cls._context_row(source.get(key))
                if item:
                    context[key] = item
        return context

    @staticmethod
    def _followup_turns(turns: list[dict[str, Any]]) -> tuple[str | None, dict[str, Any]]:
        """Return only the latest user turn and its immediately following reply.

        Older context is not a safe default: a new answer without candidates must
        invalidate it.  Clarification replies explicitly carry candidates forward.
        """
        for index in range(len(turns) - 1, -1, -1):
            turn = turns[index]
            if turn.get("role") != "user":
                continue
            previous_context: dict[str, Any] = {}
            if index + 1 < len(turns) and turns[index + 1].get("role") == "assistant":
                candidate = turns[index + 1].get("context")
                if isinstance(candidate, dict):
                    previous_context = candidate
            return turn.get("content"), previous_context
        return None, {}

    # Courtesy and small-talk tokens (in normalise_text form) that must never
    # be consumed as a correction value: «لا تمام» or "no problem" are replies,
    # not corrections of a just-saved fact.
    _COURTESY_VALUES = {
        "شكرا", "تمام", "مشكله", "باس", "عادي", "فارقه", "معقول", "ماشي",
        "مقبول", "داعي", "problem", "problems", "thanks", "thank", "fine",
        "okay", "ok", "good", "alright", "worries", "trouble", "nevermind",
    }
    # Bare correction signals: an isolated word that can only mean "correct
    # something".  Ordinary negation phrases («مو مشكلة», «لا بأس») are
    # multi-word and deliberately excluded.
    _CORRECTION_BARE = {
        "لا", "لأ", "ليس", "غير", "غلط", "مو", "مش", "صحح", "عدل",
        "wrong", "correct", "edit", "no", "not",
    }

    @classmethod
    def _correction_attempt(cls, text: str) -> bool:
        """True only for wording that is genuinely a correction attempt.

        Courtesy phrases («مو مشكلة», «لا بأس», «لا تمام», «لا شكرا»,
        "no problem") are ordinary chat: they neither ask a clarification
        question nor mutate anything.
        """
        if cls._negation_value(text) is not None:
            return True
        normalized = normalise_text(text).strip(" .!?؟")
        return normalized in cls._CORRECTION_BARE

    @classmethod
    def _negation_value(cls, text: str) -> str | None:
        """Extract an explicit correction value, never an inferred value.

        Multiword corrections use a comma/colon so that a negated command such
        as «لا تحذف المهمة» cannot be mistaken for a replacement value.  The
        legacy single-token forms «لا English» and «no French» remain
        supported, but courtesy tokens («لا تمام», «no problem») are never
        treated as correction values.
        """
        prefix = r"(?:لا|la|laa|ليس|غير\s+صحيح|غلط|مش\s+هيك|wrong|no|not)"
        match = re.match(
            rf"^\s*{prefix}\s*[,،:：]\s*(.+)$", text.strip(), re.IGNORECASE
        )
        if match is None:
            match = re.match(
                r"^\s*(?:لا|la|laa|wrong|no|not)\s+(\S+)\s*$",
                text.strip(), re.IGNORECASE,
            )
        if match is None:
            return None
        value = match.group(1).strip(" .!?؟")
        if normalise_text(value) in {
            "انجز", "انهي", "اكمل", "تنجز", "احذف", "حذف", "تحذف", "انسي", "انس",
            "تنسي", "تنس", "عدل", "صحح", "تعدل", "تصحح", "تذكر", "احفظ", "تحفظ",
            "اكتب", "ابحث", "اشتر", "احجز", "ارسل", "افتح", "اغلق", "complete",
            "finish", "delete", "remove", "forget", "edit", "correct", "update",
            "modify", "remember", "save", "remind",
        }:
            return None
        if normalise_text(value) in cls._COURTESY_VALUES:
            return None
        return value

    @staticmethod
    def _negated_action(text: str) -> str | None:
        """Recognize explicit negated local commands without executing them."""
        cleaned = normalise_text(text).strip(" .!?؟")
        prefix = r"(?:لا|ليس|غير|غلط|مش|مو|ما|not|don't|dont|do\s+not)"
        verbs = {
            "complete": r"(?:انجز|انهي|اكمل|تنجز|complete|finish)",
            "delete": r"(?:احذف|حذف|تحذف|delete|remove)",
            # «لا تنسى» is an ordinary instruction ("don't forget"), not a
            # negation of a prior action, so forget is deliberately absent.
            "correct": r"(?:عدل|صحح|تعدل|تصحح|edit|correct|update|modify)",
            "save": r"(?:تذكر|احفظ|تحفظ|remember|save)",
            "reminder.create": r"(?:ذكرني|تذكرني|zak+erni|fak+erni|remind\s+me)",
        }
        for action, verb in verbs.items():
            if re.match(
                rf"^{prefix}\s*[,،:]?\s*(?:(?:اريد|ابغا|عايز|بدي|want(?:\s+to)?)\s+)?"
                rf"(?:ان\s+)?{verb}(?:\s+.*)?$",
                cleaned, re.IGNORECASE,
            ):
                return action
        return None

    @staticmethod
    def _action_from_verb(verb: str) -> str | None:
        normalized = normalise_text(verb)
        if normalized in {"انجز", "انهي", "اكمل", "complete", "finish"}:
            return "complete"
        if normalized in {"احذف", "حذف", "delete", "remove"}:
            return "delete"
        if normalized in {"انسي", "انس", "forget"}:
            return "forget"
        if normalized in {"عدل", "صحح", "edit", "correct", "update", "modify"}:
            return "correct"
        return None

    @staticmethod
    def _kind_from_object(value: str | None) -> str | None:
        if value is None:
            return None
        return {
            "الهدف": "goal", "goal": "goal", "the goal": "goal",
            "المهمه": "task", "task": "task", "the task": "task",
            "reminder": "task", "the reminder": "task",
            "الذاكره": "memory", "memory": "memory", "the memory": "memory",
            "التذكير": "task",
        }.get(normalise_text(value))

    @classmethod
    def _ellipsis_command(cls, text: str) -> dict[str, Any] | None:
        """Parse only explicit ellipsis commands; unknown wording stays unresolved."""
        original = text.strip()
        normalized = normalise_text(original).strip(" .!?؟")
        value = None
        if ":" in original or "：" in original:
            separator = ":" if ":" in original else "："
            normalized = normalized.split(separator, 1)[0].strip(" .!?؟")
            # Matching is normalized, but stored correction values must retain
            # the user's original spelling and case.
            value = original.split(separator, 1)[1].strip(" .!?؟")
        # English pronoun/reference forms.
        match = re.match(
            r"^(?P<verb>complete|finish|delete|remove|forget|edit|correct|update)"
            r"(?:\s+(?P<reference>it|that|this|the\s+goal|the\s+task|the\s+memory|the\s+reminder))?$",
            normalized, re.IGNORECASE,
        )
        if match:
            action = cls._action_from_verb(match.group("verb"))
            reference = match.group("reference")
            kind = cls._kind_from_object(reference)
            if reference and reference.lower() in {"it", "that", "this"} and kind is None:
                kind = None
            return {
                "action": action, "kind": kind, "value": value,
                "reference": "pronoun" if reference else "bare",
            }
        # Arabic verbs may be followed by a pronoun or an explicit object.
        match = re.match(
            r"^(?P<verb>انجز|انهي|اكمل|احذف|حذف|انسي|انس|عدل|صحح)"
            r"(?P<pronoun>ها|ه|و)?"
            r"(?:\s+(?P<object>الهدف|المهمه|الذاكره|التذكير))?$",
            normalized,
        )
        if match:
            action = cls._action_from_verb(match.group("verb"))
            kind = cls._kind_from_object(match.group("object"))
            return {
                "action": action, "kind": kind, "value": value,
                "reference": "pronoun" if match.group("pronoun") else (
                    "object" if match.group("object") else "bare"
                ),
            }
        return None

    @classmethod
    def _ordinal_command(cls, text: str) -> dict[str, Any] | None:
        normalized = normalise_text(text).strip(" .!?؟")
        ordinals = {
            "الاول": 0, "الثاني": 1, "الثالث": 2, "الرابع": 3, "الخامس": 4,
            "first": 0, "second": 1, "third": 2, "fourth": 3, "fifth": 4,
        }
        match = re.match(
            r"^(?:(?P<verb>انجز|انهي|اكمل|احذف|حذف|انسي|انس|عدل|صحح|complete|finish|delete|remove|forget|edit|correct|update)\s+)?"
            r"(?:(?P<object>الهدف|المهمه|الذاكره|التذكير|goal|task|memory|reminder)\s+)?"
            r"(?P<ordinal>الاول|الثاني|الثالث|الرابع|الخامس|first|second|third|fourth|fifth)$",
            normalized, re.IGNORECASE,
        )
        if match is None:
            return None
        action = cls._action_from_verb(match.group("verb")) if match.group("verb") else None
        return {
            "action": action, "kind": cls._kind_from_object(match.group("object")),
            "ordinal": ordinals[match.group("ordinal").lower()],
        }

    @staticmethod
    def _preference_command_parts(command: str) -> tuple[str, str] | None:
        """Parse only an explicitly preference-marked correction command."""
        match = re.match(
            r"^(?:صحح|عدّل|correct)\s+(?:تفضيل|preference)\s+(.+)$",
            command.strip(), re.IGNORECASE,
        )
        if match is None:
            return None
        expression = match.group(1).strip()
        if ":" not in expression and "：" not in expression:
            return None
        key, value = re.split(r"[:：]", expression, maxsplit=1)
        key, value = key.strip(), value.strip()
        if not key or not value:
            return None
        return key, value

    def _preference_correction_result(
        self, user_id: str, key: str, value: str, now: float,
    ) -> dict[str, Any] | None:
        """Use the optional detector only for a recognized explicit preference key."""
        recorder = getattr(self.store, "record_personalization_correction", None)
        if not callable(recorder):
            return None
        from .personalization import (
            PERSONALIZATION_KEYS,
            PersonalizationError,
            canonical_preference_key,
        )

        try:
            if canonical_preference_key(key) not in PERSONALIZATION_KEYS:
                raise PersonalizationError(
                    "unsupported personalization preference", "invalid_preference_key"
                )
            return recorder(user_id, "personalization", key, value, now=now)
        except PersonalizationError as exc:
            # Do not fall through and mutate a memory after a failed preference
            # correction.  The caller can ask for a valid explicit correction.
            return {"error": exc}

    @staticmethod
    def _memory_command_parts(command: str) -> tuple[str, str] | None:
        parts = command.strip().split(maxsplit=1)
        if len(parts) != 2 or not re.match(
            r"^(?:تذكر|احفظ|remember|صحح|عدّل|correct)\b", parts[0], re.IGNORECASE
        ):
            return None
        expression = re.sub(r"^(?:أن|ان|that)\s+", "", parts[1], flags=re.IGNORECASE)
        if ":" not in expression and "：" not in expression:
            return None
        key, value = re.split(r"[:：]", expression, maxsplit=1)
        if not key.strip() or not value.strip():
            return None
        return key.strip(), value.strip()

    @staticmethod
    def _goal_command_title(command: str) -> str | None:
        match = re.match(
            r"^(?:هدفي|اريد هدف|أريد هدف|goal)\s*(?::|：)?\s*(.+)$",
            command.strip(), re.IGNORECASE,
        )
        return match.group(1).strip(" .!?؟") if match else None

    def _clarification(
        self, text: str, context: dict[str, Any] | None = None, *,
        reason: str = "missing_reference", candidates: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        ambiguity: dict[str, Any] = {"reason": reason}
        if candidates is not None:
            summaries = [item for row in candidates if (item := self._context_row(row))]
            ambiguity["candidate_count"] = len(candidates)
            ambiguity["candidates"] = summaries[:5]
        extra: dict[str, Any] = {"clarification": True, "ambiguity": ambiguity}
        if context:
            extra["context"] = context
        return self._response(text, **extra)

    def _available_candidates(
        self, user_id: str, context: dict[str, Any], kind: str | None = None
    ) -> list[tuple[str, dict[str, Any]]]:
        """Resolve context ids against current rows owned by this user only."""
        kinds = (kind,) if kind in {"goal", "task", "memory"} else ("goal", "task", "memory")
        available: dict[str, dict[str, dict[str, Any]]] = {}
        if "goal" in kinds:
            available["goal"] = {row["id"]: row for row in self.store.list_goals(user_id)}
        if "task" in kinds:
            available["task"] = {row["id"]: row for row in self.store.list_tasks(user_id)}
        if "memory" in kinds:
            available["memory"] = {
                row["memory_key"]: row for row in self.store.list_memories(user_id)
            }
        result: list[tuple[str, dict[str, Any]]] = []
        seen: set[tuple[str, str]] = set()
        for current_kind in kinds:
            plural = {"goal": "goals", "task": "tasks", "memory": "memories"}[current_kind]
            rows = context.get(plural)
            if not isinstance(rows, list):
                single = context.get(current_kind)
                rows = [single] if isinstance(single, dict) else []
            for item in rows:
                if not isinstance(item, dict):
                    continue
                if current_kind == "memory":
                    identifier = item.get("memory_key") or item.get("id")
                else:
                    identifier = item.get("id")
                if not isinstance(identifier, str) or not identifier:
                    continue
                current = available[current_kind].get(identifier)
                identity = (current_kind, identifier)
                if current is not None and identity not in seen:
                    result.append((current_kind, current))
                    seen.add(identity)
        return result

    def _complete_task_followup(
        self, user_id: str, task_id: str, row: dict[str, Any],
        now: float, context: dict[str, Any],
    ) -> dict[str, Any]:
        """Occurrence-scoped completion: chat never closes a recurring series.

        A recurring task is completed through its current open occurrence
        (an already-due one first, else the earliest upcoming), which
        preserves the series exactly like the canonical occurrence endpoint.
        A one-shot task resolves through the same path and ends as before.
        """
        task = self.store.get_task(user_id, task_id)
        if task is None:
            return self._clarification(
                "سؤال واحد: المهمة لم تعد متاحة. اكتب الاسم من جديد.",
                context, reason="stale_reference", candidates=[row],
            )
        if task["status"] == "done":
            return self._response(
                f"المهمة «{task['title']}» من مكتمل من قبل.",
                task=task, followup=True, already_completed=True,
                resolved_from="conversation_context",
            )
        try:
            occurrences = self.store.list_task_occurrences(user_id, task_id)
        except TaskError:
            return self._clarification(
                "سؤال واحد: المهمة لم تعد متاحة. اكتب الاسم من جديد.",
                context, reason="stale_reference", candidates=[row],
            )
        open_occurrences = [
            item for item in occurrences if item["status"] in {"pending", "fired"}
        ]
        if not open_occurrences:
            return self._response(
                "ما في حدث مفتوح لهذه المهمة؛ لم أغلق السلسلة.",
                task=task, followup=True, changed=False,
                reason="no_open_occurrence",
            )
        current = min(
            open_occurrences,
            key=lambda item: (float(item["due_at"]) > now, float(item["due_at"])),
        )
        try:
            result = self.store.complete_occurrence(
                user_id, task_id, current["occurrence_key"], now
            )
        except TaskError:
            fresh = self.store.get_task(user_id, task_id) or task
            return self._response(
                "حدث هذه المهمة انحل قبل التنفيذ؛ السلسلة بقيت كما هي.",
                task=fresh, followup=True, changed=False,
                reason="occurrence_already_resolved",
            )
        after = result["task"]
        text = f"أنجزت مهمة: {after['title']}"
        if result.get("series_preserved"):
            text += " — السلسلة مستمرة"
        return self._response(
            text, task=after, occurrence=result["occurrence"],
            series_preserved=bool(result.get("series_preserved")),
            followup=True, resolved_from="conversation_context",
        )

    def _apply_context_action(
        self, user_id: str, action: str, kind: str, row: dict[str, Any],
        value: str | None, now: float, context: dict[str, Any],
    ) -> dict[str, Any]:
        """Apply one explicitly selected local operation, or ask for more input."""
        identifier = row.get("memory_key") if kind == "memory" else row.get("id")
        if not isinstance(identifier, str) or not identifier:
            return self._clarification(
                "سؤال واحد: المرجع غير صالح. اكتب الاسم من جديد.",
                context, reason="invalid_reference", candidates=[row],
            )
        try:
            if action == "complete":
                if kind == "goal":
                    if row.get("status") == "completed":
                        return self._response(
                            f"الهدف «{row['title']}» من مكتمل من قبل.",
                            goal=row, followup=True, already_completed=True,
                            resolved_from="conversation_context",
                        )
                    updated = self.store.complete_goal(user_id, identifier, now=now)
                    return self._response(
                        f"أنجزت هدف: {updated['title']}", goal=updated,
                        followup=True, resolved_from="conversation_context",
                    )
                if kind == "task":
                    return self._complete_task_followup(
                        user_id, identifier, row, now, context
                    )
                else:
                    return self._clarification(
                        "سؤال واحد: الإكمال متاح للأهداف والمهام فقط.",
                        context, reason="unsupported_action", candidates=[row],
                    )
            elif action == "delete":
                if kind == "goal":
                    deleted = self.store.delete_goal(user_id, identifier, now=now)
                    if deleted:
                        return self._response(
                            f"حذفت هدف: {row['title']}", followup=True,
                            resolved_from="conversation_context",
                        )
                elif kind == "task":
                    deleted = self.store.delete_task(user_id, identifier, now=now)
                    if deleted:
                        return self._response(
                            f"حذفت مهمة: {row['title']}", followup=True,
                            resolved_from="conversation_context",
                        )
                elif kind == "memory":
                    deleted = self.store.delete_memory(user_id, identifier, now=now)
                    if deleted:
                        return self._response(
                            "حذفت الذاكرة، وما رح تظهر بالحفظ أو البحث.", followup=True,
                            resolved_from="conversation_context",
                        )
                else:
                    return self._clarification(
                        "سؤال واحد: نوع العنصر غير معروف.", context,
                        reason="unsupported_action", candidates=[row],
                    )
            elif action == "forget":
                if kind != "memory":
                    return self._clarification(
                        "سؤال واحد: أفهم «انسى» للذاكرة فقط. اكتب مفتاحها.",
                        context, reason="unsupported_action", candidates=[row],
                    )
                deleted = self.store.delete_memory(user_id, identifier, now=now)
                if deleted:
                    return self._response(
                        "حذفت الذاكرة، وما رح تظهر بالحفظ أو البحث.", followup=True,
                        resolved_from="conversation_context",
                    )
            elif action == "correct":
                if value is None or not value.strip():
                    return self._clarification(
                        "سؤال واحد: اكتب القيمة المصححة بعد نقطتين، مثلاً: صححها: English.",
                        context, reason="correction_value_required", candidates=[row],
                    )
                if kind == "memory":
                    updated = self.store.patch_memory(
                        user_id, identifier, {"value": value}, now=now
                    )
                    return self._response(
                        f"صححت: {updated['memory_key']} = {updated['value']}",
                        memory=updated, history_id=updated["history_id"], followup=True,
                        resolved_from="conversation_context",
                    )
                if kind == "goal":
                    updated = self.store.update_goal(
                        user_id, identifier, {"title": value[:500]}, now=now
                    )
                    return self._response(
                        f"صححت هدفك: {updated['title']}", goal=updated, followup=True,
                        resolved_from="conversation_context",
                    )
                if kind == "task":
                    updated = self.store.update_task(
                        user_id, identifier, title=value[:500], now=now
                    )
                    if updated is not None:
                        return self._response(
                            f"صححت المهمة: {updated['title']}", task=updated, followup=True,
                            resolved_from="conversation_context",
                        )
                else:
                    return self._clarification(
                        "سؤال واحد: نوع التصحيح غير مدعوم.", context,
                        reason="unsupported_action", candidates=[row],
                    )
            else:
                return self._clarification(
                    "سؤال واحد: اكتب إجراءً واضحاً: إكمال، حذف، أو تصحيح.",
                    context, reason="action_required", candidates=[row],
                )
        except StoreError:
            # In particular, linked memory derivatives must not be silently
            # deleted or hidden by a follow-up command.
            return self._response(
                "لم أنفذ تغييراً. في قيود على العناصر المرتبطة؛ افتح المعاينة والتأكيد من الواجهة.",
                clarification=True, ambiguity={"reason": "linked_or_invalid_records"},
                context=context,
            )
        return self._clarification(
            "سؤال واحد: العنصر السابق لم يعد متاحاً. اكتب الاسم من جديد.",
            context, reason="stale_reference", candidates=[row],
        )

    def _resolve_conversation_followup(
        self, user_id: str, text: str, turns: list[dict[str, Any]], now: float
    ) -> dict[str, Any] | None:
        previous_user, context = self._followup_turns(turns)
        if previous_user is None:
            return None

        # A negated command is a local no-op, never a correction value and never
        # a request that should fall through to a model.
        negated_action = self._negated_action(text)
        if negated_action:
            return self._response(
                "لم أنفذ أي تغيير؛ فهمت طلب النفي.", changed=False,
                negated_action=negated_action,
            )

        corrected_value = self._negation_value(text)
        if corrected_value is not None:
            if not corrected_value or normalise_text(corrected_value) in {
                "الهدف", "المهمه", "الذاكره", "التذكير", "it", "that", "this",
            }:
                return self._clarification(
                    "سؤال واحد: اكتب القيمة أو الهدف المطلوب بوضوح.",
                    context, reason="correction_value_required",
                )
            memory_parts = self._memory_command_parts(previous_user)
            if memory_parts:
                key, _ = memory_parts
                current = next(
                    (
                        row for row in self.store.list_memories(user_id)
                        if normalise_text(row["memory_key"]) == normalise_text(key)
                    ),
                    None,
                )
                if current is None:
                    return self._clarification(
                        "سؤال واحد: ما مفتاح الذاكرة الذي تقصده؟", context,
                        reason="stale_reference",
                    )
                return self._apply_context_action(
                    user_id, "correct", "memory", current, corrected_value, now, context
                )
            if self._goal_command_title(previous_user):
                selected = context.get("goal")
                current = (
                    self.store.get_goal(user_id, selected["id"])
                    if isinstance(selected, dict) and isinstance(selected.get("id"), str)
                    else None
                )
                if current is None:
                    candidates = self._available_candidates(user_id, context, "goal")
                    if len(candidates) == 1:
                        current = candidates[0][1]
                    elif len(candidates) > 1:
                        return self._clarification(
                            "سؤال واحد: أي هدف تقصد؟ اكتب ترتيبه أو اسمه.",
                            context, reason="multiple_candidates",
                            candidates=[row for _, row in candidates],
                        )
                if current is None:
                    return self._clarification(
                        "سؤال واحد: ما الهدف الذي تقصده؟", context,
                        reason="missing_reference",
                    )
                return self._apply_context_action(
                    user_id, "correct", "goal", current, corrected_value, now, context
                )
            if _TRIGGER.match(normalise_text(previous_user)):
                return self._clarification(
                    "سؤال واحد: هل تقصد تعديل التذكير السابق أم إنشاء تذكير جديد؟",
                    context, reason="reminder_edit_required",
                )
            # A list response can provide candidates for a later correction too.
            candidates = self._available_candidates(user_id, context)
            if len(candidates) > 1:
                return self._clarification(
                    "سؤال واحد: هناك عدة عناصر مطابقة. اكتب ترتيبه أو الاسم بالضبط.",
                    context, reason="multiple_candidates",
                    candidates=[row for _, row in candidates],
                )
            if len(candidates) == 1:
                kind, row = candidates[0]
                return self._apply_context_action(
                    user_id, "correct", kind, row, corrected_value, now, context
                )
            return self._clarification(
                "سؤال واحد: اكتب المفتاح أو الهدف والتصحيح المطلوب، مثلاً: صحح اللغة: English.",
                context, reason="correction_target_required",
            )

        ordinal = self._ordinal_command(text)
        if ordinal and (context or ordinal["action"]):
            candidates = self._available_candidates(user_id, context, ordinal["kind"])
            if not candidates:
                return self._clarification(
                    "سؤال واحد: لا يوجد عنصر سابق صالح للاختيار.",
                    context, reason="no_candidates",
                )
            if ordinal["kind"] is None and len({kind for kind, _ in candidates}) > 1:
                return self._clarification(
                    "سؤال واحد: هناك أهداف ومهام أو ذاكرة. اكتب نوع العنصر.",
                    context, reason="ambiguous_candidate_type",
                    candidates=[row for _, row in candidates],
                )
            if ordinal["action"] is None:
                return self._clarification(
                    "سؤال واحد: ماذا تريد أن تفعل بهذا العنصر؟",
                    context, reason="action_required", candidates=[row for _, row in candidates],
                )
            index = ordinal["ordinal"]
            if index >= len(candidates):
                return self._clarification(
                    "سؤال واحد: رقم الاختيار خارج القائمة.",
                    context, reason="ordinal_out_of_range", candidates=[row for _, row in candidates],
                )
            kind, row = candidates[index]
            return self._apply_context_action(
                user_id, ordinal["action"], kind, row, None, now, context
            )

        ellipsis = self._ellipsis_command(text)
        if ellipsis:
            action = ellipsis["action"]
            if action is None:
                return self._clarification(
                    "سؤال واحد: لم أفهم الإجراء.", context, reason="unsupported_action"
                )
            candidates = self._available_candidates(user_id, context, ellipsis["kind"])
            if not candidates:
                return self._clarification(
                    "سؤال واحد: لا يوجد مرجع سابق واضح. اكتب الاسم أو اخرج قائمة أولاً.",
                    context, reason="no_candidates",
                )
            if ellipsis["kind"] is None and len({kind for kind, _ in candidates}) > 1:
                return self._clarification(
                    "سؤال واحد: هناك عدة أنواع من العناصر. اكتب الهدف أو المهمة أو الذاكرة.",
                    context, reason="ambiguous_candidate_type",
                    candidates=[row for _, row in candidates],
                )
            if len(candidates) > 1:
                return self._clarification(
                    "سؤال واحد: هناك عدة عناصر مطابقة. اكتب ترتيبه أو الاسم بالضبط.",
                    context, reason="multiple_candidates",
                    candidates=[row for _, row in candidates],
                )
            kind, row = candidates[0]
            return self._apply_context_action(
                user_id, action, kind, row, ellipsis["value"], now, context
            )

        if self._correction_attempt(text):
            return self._clarification(
                "سؤال واحد: اكتب التصحيح أو الإجراء والهدف بوضوح.",
                context, reason="explicit_target_required",
            )
        return None

    def chat(self, user_id: str, text: str) -> dict[str, Any]:
        now = self._now()
        preferences = self.store.get_conversation_preferences(user_id)
        if not preferences["enabled"]:
            return self._chat(user_id, text, now)
        turns = self.store.list_conversation(user_id, 4)
        response = self._resolve_conversation_followup(user_id, text, turns, now)
        if response is None:
            response = self._chat(user_id, text, now)
        try:
            saved = self.store.append_conversation_pair(
                user_id, text, response["text"], now,
                context=self._conversation_context(response),
            )
        except Exception:
            saved = {"history_saved": False, "secret_redacted": False, "redacted_count": 0}
        response = dict(response)
        response["history_saved"] = saved.get("history_saved", False)
        response["secret_redacted"] = saved.get("secret_redacted", False)
        if saved.get("secret_redacted"):
            response["secret_notice"] = "لاحظت سراً محتملاً فحذفته من السياق المحفوظ؛ راجع تدويره إن كان حقيقياً"
        return response

    def _chat(self, user_id: str, text: str, now: float | None = None) -> dict[str, Any]:
        now = self._now() if now is None else now
        cleaned = normalise_text(text)
        if not cleaned:
            return self._response("اكتب رسالتك من فضلك.")

        negated_action = self._negated_action(text)
        if negated_action:
            return self._response(
                "لم أنفذ أي تغيير؛ فهمت طلب النفي.", changed=False,
                negated_action=negated_action,
            )
        if self._correction_attempt(text):
            return self._response(
                "سؤال واحد: اكتب التصحيح أو الإجراء والهدف بوضوح.",
                clarification=True, ambiguity={"reason": "explicit_target_required"},
            )

        goal_save = re.match(
            r"^(?:هدفي|اريد هدف|أريد هدف|goal)\s*(?::|：)?\s*(.+)$", cleaned, re.IGNORECASE
        )
        if goal_save:
            title = re.sub(
                r"^(?:هدفي|اريد هدف|أريد هدف|goal)\s*(?::|：)?\s*", "", text.strip(),
                count=1, flags=re.IGNORECASE,
            ).strip(" .!?؟")
            if not title:
                return self._response("اكتب هدفك، مثلاً: هدفي: تعلم العربية.")
            row = self.store.create_goal(user_id, title[:500], now=now)
            return self._response(f"حفظت هدفك: {row['title']}", goal=row)

        if re.match(r"^(?:شو اهدافي|شنو اهدافي|اهدافي|my goals|goals)$", cleaned):
            goals = self.store.list_goals(user_id)
            if not goals:
                return self._response("ما في أهداف محفوظة عندك هلق.")
            lines = [f"• {row['title']} — {row['status']} ({row['progress']}%)" for row in goals]
            return self._response("أهدافك:\n" + "\n".join(lines), goals=goals)

        complete_goal = re.match(
            r"^(?:انجز|أنجز|complete)\s+(?:ال)?هدف\s+(.+)$", cleaned, re.IGNORECASE
        )
        if complete_goal:
            query = re.sub(
                r"^(?:انجز|أنجز|complete)\s+(?:ال)?هدف\s+", "", text.strip(), count=1, flags=re.IGNORECASE
            ).strip()
            matches = self._goal_matches(user_id, query or complete_goal.group(1))
            if not matches:
                return self._response("ما لقيت هدف بهذا الاسم.")
            if len(matches) > 1:
                return self._clarification(
                    "في عدة أهداف مطابقة. اكتب ترتيبه أو الاسم بالضبط.",
                    {"goals": matches}, reason="multiple_candidates", candidates=matches,
                )
            if matches[0]["status"] == "completed":
                return self._response(
                    f"الهدف «{matches[0]['title']}» من مكتمل من قبل.",
                    goal=matches[0], already_completed=True,
                )
            try:
                row = self.store.complete_goal(user_id, matches[0]["id"], now=now)
            except StoreError:
                return self._response("تعذر إكمال الهدف. جرّب من واجهة الأهداف.")
            return self._response(f"علّمت هدفك كمكتمل: {row['title']}", goal=row)

        delete_goal = re.match(
            r"^(?:احذف|حذف|delete)\s+(?:ال)?هدف\s+(.+)$", cleaned, re.IGNORECASE
        )
        if delete_goal:
            query = re.sub(
                r"^(?:احذف|حذف|delete)\s+(?:ال)?هدف\s+", "", text.strip(), count=1, flags=re.IGNORECASE
            ).strip()
            matches = self._goal_matches(user_id, query or delete_goal.group(1))
            if not matches:
                return self._response("ما لقيت هدف بهذا الاسم.")
            if len(matches) > 1:
                return self._clarification(
                    "في عدة أهداف مطابقة. اكتب ترتيبه أو الاسم بالضبط.",
                    {"goals": matches}, reason="multiple_candidates", candidates=matches,
                )
            self.store.delete_goal(user_id, matches[0]["id"], now=now)
            return self._response(f"حذفت هدف: {matches[0]['title']}")

        if re.match(
            r"^(?:شو بدك تعمل هلق|شنو بدك تعمل هلق|شو خطتي|شنو الخطة|what should i do|plan)$",
            cleaned,
        ):
            from .personal import build_local_brief, local_brief_text

            brief = build_local_brief(self.store, user_id, now)
            return self._response(local_brief_text(brief), brief=brief)

        if re.search(r"^(?:شو|وشو|ما هي|what do you remember|memory)\b.*(?:تذكر|تحفظ|remember)|^(?:what do you remember|memory)$", cleaned):
            memories = self.store.list_memories(user_id)
            if not memories:
                return self._response("ما في شي محفوظ عندي هلق.")
            lines = [f"• {row['memory_key']}: {row['value']}" for row in memories]
            return self._response("المحفوظات عندي:\n" + "\n".join(lines), memories=memories)

        save = re.match(r"^(?:تذكر|احفظ|remember)\s+(?:ان\s+|that\s+)?(.+)$", cleaned, re.IGNORECASE)
        if save:
            # Use the original text for stored content; normalisation is only for
            # recognizing the command and must not lowercase or rewrite a fact.
            original_parts = text.strip().split(maxsplit=1)
            expression = original_parts[1].strip() if len(original_parts) == 2 else ""
            expression = re.sub(r"^(?:أن|ان|that)\s+", "", expression, flags=re.IGNORECASE)
            if ":" in expression or "：" in expression:
                key, value = re.split(r"[:：]", expression, maxsplit=1)
            else:
                key, value = "ملاحظة", expression
            key, value = key.strip(), value.strip()
            if not key or not value:
                return self._response("اكتب المفتاح والقيمة، مثلاً: تذكر اللغة: العربية.")
            row = self.store.save_memory(user_id, key[:120], value[:10_000], now=now)
            return self._response(f"حفظت: {key} = {value}", memory=row)

        preference_parts = self._preference_command_parts(text)
        if preference_parts is not None:
            key, value = preference_parts
            correction = self._preference_correction_result(user_id, key, value, now)
            if correction is None:
                return self._response("تسجيل تفضيلات التصحيح غير متاح في هذه النسخة.")
            if "error" in correction:
                return self._response(
                    "تعذر تسجيل هذا التصحيح. استخدم مفتاح وقيمة تفضيل مدعومين.",
                    clarification=True,
                    ambiguity={"reason": "invalid_preference_correction"},
                )
            if correction.get("proposal") is not None:
                return self._response(
                    "سجلت تكرار التصحيح. الاقتراح يحتاج موافقتك وتأكيدك قبل التطبيق.",
                    proposal=correction["proposal"], correction=correction["pattern"],
                )
            return self._response(
                "سجلت التصحيح الأول. لن أغير التفضيل تلقائياً.",
                correction=correction["pattern"],
            )

        correct = re.match(r"^(?:صحح|عدّل|correct)\s+(.+)$", cleaned, re.IGNORECASE)
        if correct:
            original_parts = text.strip().split(maxsplit=1)
            expression = original_parts[1].strip() if len(original_parts) == 2 else correct.group(1).strip()
            expression = re.sub(r"^(?:أن|ان|that)\s+", "", expression, flags=re.IGNORECASE)
            if ":" in expression or "：" in expression:
                key, value = re.split(r"[:：]", expression, maxsplit=1)
            else:
                return self._response("اكتب المفتاح والقيمة المصححة، مثلاً: صحح اللغة: العربية.")
            key, value = key.strip(), value.strip()
            if not key or not value:
                return self._response("اكتب المفتاح والقيمة المصححة.")
            current = next(
                (row for row in self.store.list_memories(user_id) if row["memory_key"] == key), None
            )
            if current is None:
                return self._response("ما لقيت ذاكرة بهذا المفتاح.")
            row = self.store.patch_memory(
                user_id, key, {"value": value}, now=now
            )
            return self._response(
                f"صححت: {key} = {value}", memory=row, history_id=row["history_id"]
            )

        forget = re.match(r"^(?:انسي|انس|احذف|forget)\s+(.+)$", cleaned, re.IGNORECASE)
        if forget:
            original_parts = text.strip().split(maxsplit=1)
            query = original_parts[1].strip() if len(original_parts) == 2 else forget.group(1).strip()
            normalized_query = normalise_text(query)
            matches = [
                row
                for row in self.store.list_memories(user_id)
                if normalise_text(row["memory_key"]) == normalized_query
                or normalized_query in normalise_text(row["value"])
            ]
            if not matches:
                return self._response("ما لقيت ذاكرة مطابقة.")
            if len(matches) > 1:
                return self._clarification(
                    "في عدة نتائج. اكتب ترتيبه أو مفتاح الذاكرة بالضبط.",
                    {"memories": matches}, reason="multiple_candidates", candidates=matches,
                )
            try:
                self.store.delete_memory(user_id, matches[0]["memory_key"], now=now)
            except StoreError:
                # Keep the offline command deterministic without hiding linked work.
                return self._response(
                    "في مهام أو تذكيرات مرتبطة بهذه الذاكرة. افتح المعاينة وتأكيد الحذف من الواجهة."
                )
            return self._response("حذفت الذاكرة، وما رح تظهر بالحفظ أو البحث.")

        if re.match(r"^(?:شو مهامي|ما هي مهامي|list tasks|tasks)$", cleaned):
            tasks = [row for row in self.store.list_tasks(user_id) if row["status"] == "pending"]
            if not tasks:
                return self._response("ما في مهام pending.")
            lines = [
                f"• {row['title']} — {local_label(row['due_at'], row.get('timezone', 'Asia/Damascus'))}"
                for row in tasks
            ]
            return self._response("مهامك:\n" + "\n".join(lines), tasks=tasks)

        if _TRIGGER.match(cleaned):
            parsed = parse_reminder(text, now)
            if parsed is None:
                return self._response("ما فهمت وقت التذكير. اكتب مثلاً: ذكّرني بعد ساعتين اشرب مي.")
            if parsed["needs_title"]:
                return self._response(
                    f"ذكّرك بمتى؟ الوقت المقترح: {local_label(parsed['due_at'])}. اكتب شو بدك تذكرني."
                )
            task = self.store.create_task(
                user_id,
                parsed["title"],
                parsed["due_at"],
                parsed["repeat_minutes"],
                now=now,
                recurrence=parsed["recurrence"],
                timezone_name=parsed["timezone"],
            )
            return self._response(
                f"حفظت التذكير: {parsed['title']} — {local_label(parsed['due_at'])}",
                task=task,
                reminder=parsed,
            )

        if re.match(r"^(?:help|مساعدة|شو فيك تعمل)$", cleaned):
            return self._response(
                "أقدر أحفظ وأصحح وأحذف الذاكرة، وأضيف مهام وتذكيرات وأهدافاً، وأعرض ملخصاً شخصياً محلياً. "
                "هذا build محلي تجريبي؛ لا يوجد نموذج حي أو ربط حسابات."
            )

        return self._model_fallback(user_id, text, now)

    def search(
        self, user_id: str, query: str, *, file_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Search only local user-owned records; web search is not enabled."""
        from .documents import DocumentError, extract_document, search_segments

        needle = normalise_text(query)
        if not needle:
            return []
        results: list[dict[str, Any]] = []
        if file_id is None:
            for row in self.store.list_memories(user_id):
                if needle in normalise_text(f"{row['memory_key']} {row['value']}"):
                    results.append(
                        {
                            "source": "memory",
                            "id": row["memory_key"],
                            "title": row["memory_key"],
                            "snippet": row["value"],
                            "updated_at": row["updated_at"],
                        }
                    )
            for row in self.store.list_tasks(user_id):
                if needle in normalise_text(row["title"]):
                    results.append(
                        {
                            "source": "task",
                            "id": row["id"],
                            "title": row["title"],
                            "snippet": local_label(row["due_at"]),
                            "updated_at": row["updated_at"],
                        }
                    )
        for row in self.store.list_files(user_id):
            if file_id is not None and row["id"] != file_id:
                continue
            full = self.store.get_file(user_id, row["id"])
            if full is None:
                continue
            name_matches = search_segments(
                [{"locator": "file name", "text": row["name"]}], query, limit=1
            )
            matches: list[dict[str, Any]] = []
            try:
                extracted = extract_document(
                    row["id"], row["name"], row["mime"], full["content"],
                    content_encoding=full.get("content_encoding") or "utf8",
                )
                matches = search_segments(extracted["segments"], query, limit=20)
            except DocumentError:
                # Legacy rows can predate structural validation.  They remain
                # searchable by name, but no unvalidated content is quoted.
                matches = []
            if matches:
                for match in matches:
                    results.append({
                        "source": "file",
                        "id": row["id"],
                        "title": row["name"],
                        "snippet": match["quote"],
                        "citation": match["locator"],
                        "locator": match["locator"],
                        "page": match.get("page"),
                        "sheet": match.get("sheet"),
                        "cell": match.get("cell"),
                        "line": match.get("line"),
                        "match": match["match"],
                        "permission_scope": "owner_only",
                        "updated_at": row["created_at"],
                    })
            elif name_matches:
                results.append({
                    "source": "file",
                    "id": row["id"],
                    "title": row["name"],
                    "snippet": "نص محلي محفوظ",
                    "citation": "file name",
                    "permission_scope": "owner_only",
                    "updated_at": row["created_at"],
                })
        return results


__all__ = [
    "DAMASCUS",
    "RexService",
    "local_iso",
    "local_label",
    "normalise_text",
    "parse_datetime",
    "parse_reminder",
]

