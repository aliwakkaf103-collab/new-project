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
        requires_approval = tool in WRITE_TOOLS
        item.update({
            "arguments": normalized,
            "requires_approval": requires_approval,
            "status": "pending_approval" if requires_approval else "read_only",
            "review": {"approved": True, "findings": findings, **review_evidence},
        })
        if not requires_approval:
            return item, None
        approval = self.store.create_approval(
            user_id,
            f"local_tool:{tool}",
            {"tool": tool, "arguments": normalized},
            now,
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
        try:
            result = self.brain.chat(
                text,
                privacy=PrivacyClass.PRIVATE,
                caller_opt_in_private=self._model_private_opt_in,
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
        self.store.append_conversation_turn(user_id, "user", text, now)
        self.store.append_conversation_turn(
            user_id, "assistant", response["text"], now,
            context=self._conversation_context(response),
        )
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
                return self._response("ما في أهدافي محفوظة هلق.")
            lines = [f"• {row['title']} — {row['status']} ({row['progress']}%)" for row in goals]
            return self._response("أهدافي:\n" + "\n".join(lines), goals=goals)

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
            return self._response(f"أنجزت هدف: {row['title']}", goal=row)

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
            return self._response("المحفوظات لديك:\n" + "\n".join(lines), memories=memories)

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

