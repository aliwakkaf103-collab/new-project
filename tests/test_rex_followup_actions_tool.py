"""Synthetic tests for followup.complete/reschedule/drop (E3).

A missed item could be acknowledged/snoozed from chat but not acted
on: completing, moving, or dropping the overdue occurrence itself
had no executor (occurrence.* rejects one-time tasks). Covers
catalog/brain/prompt wiring, fail-closed argument validation (no
promise/task/occurrence ids or expected_* metadata from the model;
reschedule needs an explicitly stated future time), real SQLite
one-time + recurring execution with foreign isolation and series
preservation, review pinning exactly one visible prompt (missing/
ambiguous/acknowledged/snoozed rejected visibly, nothing mutated at
review time), bare/stale/replayed execution failing closed, and
approval-transaction rollback. No network, no real keys.
"""
import pytest

from rex.tools import (
    READ_ONLY_TOOLS,
    WRITE_TOOLS,
    ToolError,
    execute_local_tool,
    normalize_tool_call,
    tool_catalog,
)

NOW = 1_800_000_000.0
DUE = NOW - 3600.0
NEW_DUE = NOW + 86_400.0
TOOLS = ("followup.complete", "followup.reschedule", "followup.drop")


def _args(tool, query="أتصل بأمي"):
    args = {"query": query}
    if tool == "followup.reschedule":
        args["new_due_at"] = NEW_DUE
    return args


def _store_with_users(tmp_path):
    from rex.store import Store

    store = Store(tmp_path / "followup-actions.db")
    owner = store.create_user("owner", "synthetic-password", now=NOW)["id"]
    other = store.create_user("other", "synthetic-password", now=NOW)["id"]
    return store, owner, other


def _seed(store, user, title="أتصل بأمي", due=DUE, recurrence=None):
    return store.create_task(user, title, due, now=due - 3600.0,
                             recurrence=recurrence)


def _visible(store, user, when=NOW):
    return store.list_missed_promises(user, when, visible_only=True)


def _pinned(tool, row, query="أتصل بأمي"):
    return {**_args(tool, query), "promise_id": row["id"],
            "expected_title": row["title"],
            "expected_due_at": float(row["due_at"])}


@pytest.mark.parametrize("tool", TOOLS)
def test_in_catalog_as_write_and_brain_prompt_wiring(tool):
    from rex import model_brain

    assert tool in WRITE_TOOLS and tool not in READ_ONLY_TOOLS
    entry = {i["id"]: i for i in tool_catalog()}[tool]
    assert entry["kind"] == "write"
    assert entry["live"] is False and entry["external_action"] is False
    assert tool in model_brain.WRITE_TOOLS
    assert tool in model_brain.SYRIAN_SYSTEM_PROMPT
    assert len(tool_catalog()) == 112


@pytest.mark.parametrize("tool", TOOLS)
def test_normalize_accepts_only_proposal_form(tool):
    good = _args(tool)
    name, args = normalize_tool_call(tool, dict(good), NOW)
    assert name == tool and args == good
    for bad in (
        {**good, "promise_id": "missed:x"},
        {**good, "task_id": "t1"},
        {**good, "occurrence_key": "x"},
        {**good, "expected_title": "أتصل بأمي"},
        {**good, "expected_due_at": DUE},
        {**good, "user_id": "u2"},
        {},
        {"query": "ع" * 201},
        {**good, "query": "أتصل\nبأمي"},
        {**good, "promise_id": "missed:x",
         "expected_title": "أتصل بأمي", "expected_due_at": "soon"},
        {**good, "promise_id": "missed:x",
         "expected_title": "أتصل بأمي", "expected_due_at": True},
    ):
        with pytest.raises(ToolError):
            normalize_tool_call(tool, bad, NOW)


def test_normalize_reschedule_needs_stated_future_time():
    for bad in ({"query": "أتصل بأمي"},
                {"query": "أتصل بأمي", "new_due_at": NOW - 60},
                {"query": "أتصل بأمي", "new_due_at": "soon"},
                {"query": "أتصل بأمي", "new_due_at": True}):
        with pytest.raises(ToolError):
            normalize_tool_call("followup.reschedule", bad, NOW)
    # Complete/drop must not carry a time.
    for tool in ("followup.complete", "followup.drop"):
        with pytest.raises(ToolError):
            normalize_tool_call(tool, {**_args(tool),
                                       "new_due_at": NEW_DUE}, NOW)


@pytest.mark.parametrize("tool,status", [
    ("followup.complete", "completed"),
    ("followup.reschedule", "pending"),
    ("followup.drop", "cancelled"),
])
def test_execute_pinned_one_time_real_sqlite_isolation(
        tmp_path, tool, status):
    store, owner, other = _store_with_users(tmp_path)
    _seed(store, owner)
    _seed(store, other)
    mine = _visible(store, owner)[0]
    foreign = _visible(store, other)[0]
    # A pinned foreign id cannot act on the other user's occurrence.
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, tool, _pinned(tool, foreign),
                           NOW + 1)
    assert len(_visible(store, other, NOW + 1)) == 1

    out = execute_local_tool(store, owner, tool, _pinned(tool, mine),
                             NOW + 2)["result"]
    assert out["title"] == "أتصل بأمي" and out["status"] == status
    assert out["due_at"] == (NEW_DUE if tool == "followup.reschedule"
                             else DUE)
    assert out["series_preserved"] is False
    for key in ("user_id", "occurrence_key", "promise_id", "task_id",
                "id"):
        assert key not in out
    # Prompt gone for the owner; the other user is untouched.
    assert _visible(store, owner, NOW + 3) == []
    assert len(_visible(store, other, NOW + 3)) == 1
    task = store.list_tasks(owner, now=NOW + 3)[0]
    if tool == "followup.complete":
        assert task["status"] == "done"
    elif tool == "followup.drop":
        assert task["status"] == "cancelled"
    else:
        assert task["status"] == "pending"
        assert task["due_at"] == NEW_DUE


@pytest.mark.parametrize("tool", TOOLS)
def test_execute_recurring_preserves_series(tmp_path, tool):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner, title="دوا الضغط", recurrence="daily")
    row = _visible(store, owner)[0]
    args = _pinned(tool, row, query="دوا الضغط")
    if tool == "followup.reschedule":
        # Stay before the next daily slot: moving at/past it is
        # rejected rather than silently dropping that occurrence.
        args["new_due_at"] = DUE + 7200.0
    out = execute_local_tool(
        store, owner, tool, args, NOW + 1)["result"]
    assert out["series_preserved"] is True
    task = store.list_tasks(owner, now=NOW + 2)[0]
    # Series itself stays open and recurring; only the overdue
    # occurrence changed.
    assert task["status"] == "pending"
    assert task["recurrence"] == "daily"
    assert _visible(store, owner, NOW + 2) == []
    occurrences = store.list_task_occurrences(owner, task["id"])
    if tool == "followup.complete":
        assert occurrences[0]["status"] == "completed"
        assert occurrences[-1]["due_at"] == DUE + 86_400.0
        assert occurrences[-1]["status"] == "pending"
    elif tool == "followup.drop":
        assert occurrences[0]["status"] == "cancelled"
        assert occurrences[-1]["due_at"] == DUE + 86_400.0
        assert occurrences[-1]["status"] == "pending"
    else:
        assert occurrences[0]["due_at"] == DUE + 7200.0
        assert occurrences[0]["status"] == "pending"


def test_reschedule_recurring_occurrence_keeps_next_series_time(tmp_path):
    # Regression: moving one overdue daily 09:00 occurrence to 11:00
    # reported series_preserved yet shifted the next daily occurrence
    # to 11:00.  The next occurrence must keep the series time.
    from datetime import datetime, timezone

    store, owner, _ = _store_with_users(tmp_path)
    due = datetime(2027, 1, 15, 9, 0, tzinfo=timezone.utc).timestamp()
    now = due + 3600.0  # 10:00, the 09:00 occurrence is overdue
    moved_to = due + 7200.0  # 11:00 the same day
    task = store.create_task(owner, "دوا الضغط", due, now=due - 3600.0,
                             recurrence="daily", timezone_name="UTC")
    row = _visible(store, owner, now)[0]
    assert float(row["due_at"]) == due
    args = {"query": "دوا الضغط", "new_due_at": moved_to,
            "promise_id": row["id"], "expected_title": row["title"],
            "expected_due_at": due}
    out = execute_local_tool(store, owner, "followup.reschedule", args,
                             now)["result"]
    assert out["series_preserved"] is True
    assert out["due_at"] == moved_to
    # The moved occurrence fires at 11:00; the series then advances
    # to tomorrow 09:00, not tomorrow 11:00.
    store.deliver_due(owner, moved_to)
    after = store.get_task(owner, task["id"])
    assert after["due_at"] == due + 86_400.0
    occurrences = store.list_task_occurrences(owner, task["id"])
    assert occurrences[-1]["due_at"] == due + 86_400.0
    assert occurrences[-1]["status"] == "pending"


def test_reschedule_interval_occurrence_keeps_series_phase(tmp_path):
    # Same guarantee for interval recurrence: the phase anchor left
    # by the move keeps the next occurrence on the original phase.
    from datetime import datetime, timezone

    store, owner, _ = _store_with_users(tmp_path)
    due = datetime(2027, 1, 15, 9, 0, tzinfo=timezone.utc).timestamp()
    now = due + 3600.0
    moved_to = due + 7200.0
    task = store.create_task(owner, "دوا الضغط", due, 1440,
                             now=due - 3600.0, recurrence="interval",
                             timezone_name="UTC")
    row = _visible(store, owner, now)[0]
    args = {"query": "دوا الضغط", "new_due_at": moved_to,
            "promise_id": row["id"], "expected_title": row["title"],
            "expected_due_at": due}
    out = execute_local_tool(store, owner, "followup.reschedule", args,
                             now)["result"]
    assert out["series_preserved"] is True
    store.deliver_due(owner, moved_to)
    assert store.get_task(owner, task["id"])["due_at"] == due + 86_400.0


@pytest.mark.parametrize("tool", TOOLS)
def test_execute_bare_stale_replay_fail_closed(tmp_path, tool):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    row = _visible(store, owner)[0]
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, tool, _args(tool), NOW + 1)
    assert len(_visible(store, owner, NOW + 1)) == 1
    for stale in ({**_pinned(tool, row), "expected_title": "غيره"},
                  {**_pinned(tool, row),
                   "expected_due_at": DUE - 60}):
        with pytest.raises(ToolError):
            execute_local_tool(store, owner, tool, stale, NOW + 2)
    assert len(_visible(store, owner, NOW + 2)) == 1
    execute_local_tool(store, owner, tool, _pinned(tool, row), NOW + 3)
    # Replay of the same approved card cannot act twice (for
    # reschedule the moved occurrence is no longer overdue/visible).
    with pytest.raises(ToolError):
        execute_local_tool(store, owner, tool, _pinned(tool, row),
                           NOW + 4)
    assert _visible(store, owner, NOW + 5) == []


@pytest.mark.parametrize("tool", TOOLS)
def test_approval_transaction_rollback(tmp_path, tool):
    store, owner, _ = _store_with_users(tmp_path)
    _seed(store, owner)
    row = _visible(store, owner)[0]
    with pytest.raises(RuntimeError):
        with store.db:
            execute_local_tool(store, owner, tool, _pinned(tool, row),
                               NOW + 1, manage_transaction=False)
            raise RuntimeError("synthetic failure after write")
    assert len(_visible(store, owner, NOW + 2)) == 1
    assert store.list_tasks(owner, now=NOW + 2)[0]["status"] == "pending"
    assert store.list_tasks(owner, now=NOW + 2)[0]["due_at"] == DUE


@pytest.mark.parametrize("tool", TOOLS)
def test_service_review_pins_one_visible_rejects_rest(tmp_path, tool):
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store

    def review(args, when):
        return service._review_model_proposal(
            owner, SimpleNamespace(tool=tool, arguments=dict(args),
                                   reason_ar="تصرّف بفائت"), when)

    # Missing prompt: rejected visibly, no dead card.
    item, card = review(_args(tool), NOW + 1)
    assert item["status"] == "rejected_local_review" and card is None

    _seed(store, owner)
    item, card = review(_args(tool), NOW + 2)
    assert item["status"] == "pending_approval" and card is not None
    # Review itself mutated nothing.
    assert len(_visible(store, owner, NOW + 2)) == 1
    assert store.list_tasks(owner, now=NOW + 2)[0]["status"] == "pending"

    # Ambiguous: a second visible twin blocks the card.
    _seed(store, owner, due=DUE - 3600.0)
    item, card = review(_args(tool), NOW + 3)
    assert item["status"] == "rejected_local_review" and card is None

    # Acknowledged/snoozed-only prompts do not resolve either
    # (visible_only, consistent with the prompt tools).
    rows = _visible(store, owner, NOW + 4)
    store.acknowledge_missed_promise(owner, rows[0]["id"], now=NOW + 4)
    store.snooze_missed_promise(owner, rows[1]["id"], 60, now=NOW + 4)
    item, card = review(_args(tool), NOW + 5)
    assert item["status"] == "rejected_local_review" and card is None
    assert store.list_tasks(owner, now=NOW + 5)[0]["status"] == "pending"


@pytest.mark.parametrize("tool", TOOLS)
def test_service_review_full_page_and_store_error_fail_closed(tool):
    from types import SimpleNamespace

    from rex.service import RexService

    class StubStore:
        def __init__(self, rows=None, fail=False):
            self.rows = rows or []
            self.fail = fail

        def list_missed_promises(self, user_id, now, **kwargs):
            if self.fail:
                raise RuntimeError("synthetic store failure")
            return self.rows

    def review(store):
        service = RexService.__new__(RexService)
        service.store = store
        return service._review_model_proposal(
            "owner", SimpleNamespace(tool=tool, arguments=_args(tool),
                                     reason_ar="تصرّف بفائت"), NOW)

    # A full 1000-item page could hide a duplicate: fail closed.
    row = {"id": "missed:x", "title": "أتصل بأمي", "due_at": DUE,
           "status": "pending"}
    item, card = review(StubStore(rows=[row] * 1000))
    assert item["status"] == "rejected_local_review" and card is None
    item, card = review(StubStore(fail=True))
    assert item["status"] == "rejected_local_review" and card is None


def test_reschedule_daily_past_next_slot_rejected_series_intact(tmp_path):
    # Regression (review round 2): moving a missed Saturday 09:00
    # daily occurrence to Sunday 11:00 reported series_preserved yet
    # dropped the Sunday 09:00 occurrence (next became Monday).  The
    # unsupported move is now rejected before approval and at save,
    # and the series is left exactly as it was.
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from rex.service import RexService
    from rex.store import StoreError, TaskError

    store, owner, _ = _store_with_users(tmp_path)
    due = datetime(2027, 1, 16, 9, 0, tzinfo=timezone.utc).timestamp()
    assert datetime.fromtimestamp(due, timezone.utc).weekday() == 5
    now = due + 3600.0
    moved_to = due + 26 * 3600.0  # Sunday 11:00, past Sunday 09:00
    task = store.create_task(owner, "دوا الضغط", due, now=due - 3600.0,
                             recurrence="daily", timezone_name="UTC")
    row = _visible(store, owner, now)[0]
    # Rejected at review: no approval card is created.
    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(
            tool="followup.reschedule",
            arguments={"query": "دوا الضغط", "new_due_at": moved_to},
            reason_ar="نقل"), now)
    assert item["status"] == "rejected_local_review" and card is None
    # Rejected again at save/execution, mutating nothing.
    args = {"query": "دوا الضغط", "new_due_at": moved_to,
            "promise_id": row["id"], "expected_title": row["title"],
            "expected_due_at": due}
    with pytest.raises(StoreError):
        execute_local_tool(store, owner, "followup.reschedule", args, now)
    occurrence = store.list_task_occurrences(owner, task["id"])[0]
    with pytest.raises(TaskError):
        store.reschedule_occurrence(
            owner, task["id"], occurrence["occurrence_key"], moved_to,
            now=now)
    after = store.get_task(owner, task["id"])
    assert after["due_at"] == due and after["status"] == "pending"
    assert len(_visible(store, owner, now)) == 1
    # A move before the next slot still works and truly preserves
    # the series: Sunday 09:00 remains the next occurrence.
    out = execute_local_tool(
        store, owner, "followup.reschedule",
        {**args, "new_due_at": due + 7200.0}, now)["result"]
    assert out["series_preserved"] is True
    store.deliver_due(owner, due + 7200.0)
    assert store.get_task(owner, task["id"])["due_at"] == due + 86_400.0


def test_reschedule_interval_ambiguous_fallback_anchor_rejected(tmp_path):
    # Regression (review round 2): America/New_York fall-back, an
    # every-90-minutes occurrence at the second 01:30 moved to 02:45
    # reported series_preserved yet the next occurrence became 03:30
    # instead of 03:00, because the interval phase anchor is a naive
    # local time restored to the first 01:30.  The unsupported move
    # is rejected and the series phase is untouched.
    from datetime import datetime
    from zoneinfo import ZoneInfo

    from rex.store import TaskError

    store, owner, _ = _store_with_users(tmp_path)
    zone = ZoneInfo("America/New_York")
    due = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1).timestamp()
    moved_to = datetime(2026, 11, 1, 2, 45, tzinfo=zone).timestamp()
    next_slot = datetime(2026, 11, 1, 3, 0, tzinfo=zone).timestamp()
    assert next_slot - due == 90 * 60
    task = store.create_task(owner, "دوا الضغط", due, 90,
                             now=due - 3600.0, recurrence="interval",
                             timezone_name="America/New_York")
    occurrence = store.list_task_occurrences(owner, task["id"])[0]
    with pytest.raises(TaskError):
        store.check_occurrence_reschedule(
            owner, task["id"], occurrence["occurrence_key"], moved_to)
    with pytest.raises(TaskError):
        store.reschedule_occurrence(
            owner, task["id"], occurrence["occurrence_key"], moved_to,
            now=due - 1800.0)
    after = store.get_task(owner, task["id"])
    assert after["due_at"] == due and after["status"] == "pending"
    # The untouched series still advances on phase to 03:00.
    store.deliver_due(owner, due)
    assert store.get_task(owner, task["id"])["due_at"] == next_slot


def test_reschedule_onto_existing_next_slot_rejected_at_review(tmp_path):
    # Regression (review round 3): a missed daily occurrence whose
    # series pointer already advanced to the next slot, moved onto
    # that already-existing next recurrence time, passed review and
    # produced an approval card, then failed at save on the
    # occupied-slot check even though nothing had changed.  Review
    # now applies the same occupied-slot check as save, so no card
    # is created for the occupied time.
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from rex.service import RexService
    from rex.store import TaskError

    store, owner, _ = _store_with_users(tmp_path)
    due = datetime(2027, 1, 16, 9, 0, tzinfo=timezone.utc).timestamp()
    next_slot = due + 86_400.0  # Sunday 09:00, already exists
    now = due + 3600.0
    task = store.create_task(owner, "دوا الضغط", due, now=due - 3600.0,
                             recurrence="daily", timezone_name="UTC")
    # Saturday fires and is missed; the series pointer advances and
    # the Sunday occurrence row already occupies next_slot.
    store.deliver_due(owner, due)
    assert store.get_task(owner, task["id"])["due_at"] == next_slot
    row = _visible(store, owner, now)[0]
    assert float(row["due_at"]) == due
    # Rejected at review: no approval card is created.
    service = RexService.__new__(RexService)
    service.store = store
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(
            tool="followup.reschedule",
            arguments={"query": "دوا الضغط", "new_due_at": next_slot},
            reason_ar="نقل"), now)
    assert item["status"] == "rejected_local_review" and card is None
    # The shared check and save reject identically, mutating nothing.
    occurrence = next(
        item for item in store.list_task_occurrences(owner, task["id"])
        if float(item["due_at"]) == due)
    with pytest.raises(TaskError):
        store.check_occurrence_reschedule(
            owner, task["id"], occurrence["occurrence_key"], next_slot)
    with pytest.raises(TaskError):
        store.reschedule_occurrence(
            owner, task["id"], occurrence["occurrence_key"], next_slot,
            now=now)
    after = store.get_task(owner, task["id"])
    assert after["due_at"] == next_slot and after["status"] == "pending"
    assert len(_visible(store, owner, now)) == 1
    # A free slot still reviews and moves, series untouched.
    item, card = service._review_model_proposal(
        owner, SimpleNamespace(
            tool="followup.reschedule",
            arguments={"query": "دوا الضغط", "new_due_at": due + 7200.0},
            reason_ar="نقل"), now)
    assert item["status"] == "pending_approval" and card is not None


def test_reschedule_fired_recurring_delivers_once_at_chosen_time(tmp_path):
    # Regression (review round 4): a daily reminder fired Saturday
    # 09:00 and rescheduled to a free Saturday 11:00 slot reported
    # success, but the scheduler never delivered the moved
    # occurrence: its notification turned unread immediately with a
    # future time and the occurrence stayed pending even after
    # Sunday's recurrence.  The detached occurrence now delivers
    # exactly once at the chosen time, series untouched.
    from datetime import datetime, timezone

    store, owner, _ = _store_with_users(tmp_path)
    due = datetime(2027, 1, 16, 9, 0, tzinfo=timezone.utc).timestamp()
    assert datetime.fromtimestamp(due, timezone.utc).weekday() == 5
    moved_to = due + 7200.0  # Saturday 11:00, a free slot
    next_slot = due + 86_400.0  # Sunday 09:00
    now = due + 3600.0
    task = store.create_task(owner, "دوا الضغط", due, now=due - 3600.0,
                             recurrence="daily", timezone_name="UTC")
    # Saturday 09:00 fires; the series pointer advances to Sunday.
    fired = store.deliver_due(owner, due)
    assert len(fired["notifications"]) == 1
    assert store.get_task(owner, task["id"])["due_at"] == next_slot
    row = _visible(store, owner, now)[0]
    assert float(row["due_at"]) == due
    args = {"query": "دوا الضغط", "new_due_at": moved_to,
            "promise_id": row["id"], "expected_title": row["title"],
            "expected_due_at": due}
    out = execute_local_tool(store, owner, "followup.reschedule", args,
                             now)["result"]
    assert out["series_preserved"] is True
    assert out["due_at"] == moved_to
    # Not unread early, and the series still points at Sunday 09:00.
    notes = store.list_notifications(owner)
    assert len(notes) == 1
    assert notes[0]["status"] == "snoozed"
    assert notes[0]["due_at"] == moved_to
    assert store.count_unread_notifications(owner) == 0
    assert store.get_task(owner, task["id"])["due_at"] == next_slot
    # Before the chosen time the scheduler delivers nothing for it.
    early = store.deliver_due(owner, moved_to - 60)
    assert early["notifications"] == [] and early["claimed"] == []
    # At the intended actual time it delivers exactly once and the
    # moved occurrence fires; the series is unchanged.
    delivered = store.deliver_due(owner, moved_to)
    assert len(delivered["notifications"]) == 1
    assert delivered["notifications"][0]["due_at"] == moved_to
    assert delivered["notifications"][0]["status"] == "unread"
    occurrences = {
        float(item["due_at"]): item["status"]
        for item in store.list_task_occurrences(owner, task["id"])
    }
    assert occurrences[moved_to] == "fired"
    assert occurrences[next_slot] == "pending"
    assert store.get_task(owner, task["id"])["due_at"] == next_slot
    again = store.deliver_due(owner, moved_to)
    assert again["notifications"] == [] and again["claimed"] == []
    assert len(store.list_notifications(owner)) == 1
    # Sunday's recurrence then fires normally and advances the
    # series; the moved occurrence does not stay pending.
    sunday = store.deliver_due(owner, next_slot)
    assert len(sunday["claimed"]) == 1
    assert len(sunday["notifications"]) == 1
    assert sunday["notifications"][0]["due_at"] == next_slot
    assert store.get_task(owner, task["id"])["due_at"] == next_slot + 86_400.0
    occurrences = {
        float(item["due_at"]): item["status"]
        for item in store.list_task_occurrences(owner, task["id"])
    }
    assert occurrences[moved_to] == "fired"
    assert occurrences[next_slot] == "fired"


def test_reschedule_fired_one_time_delivers_once_at_chosen_time(tmp_path):
    # Regression (review round 5): an already-fired one-time
    # reminder rescheduled to a future time left its old
    # notification unread immediately despite the future due time,
    # and at the new time the scheduler delivered nothing (the
    # existing notification suppressed delivery).  Review, save and
    # scheduler together must defer it and deliver exactly once at
    # the chosen time with the correct final state.
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store
    due = NOW - 7200.0
    moved_to = NOW + 7200.0
    task = _seed(store, owner, due=due)
    # The one-time reminder fires; its notification is unread.
    fired = store.deliver_due(owner, due)
    assert len(fired["notifications"]) == 1
    assert store.count_unread_notifications(owner) == 1
    row = _visible(store, owner, NOW)[0]
    assert float(row["due_at"]) == due
    args = {"query": "أتصل بأمي", "new_due_at": moved_to}
    # Review produces a card and mutates nothing.
    item, card = service._review_model_proposal(
        owner,
        SimpleNamespace(tool="followup.reschedule", arguments=dict(args),
                        reason_ar="انقل الفائت"),
        NOW,
    )
    assert item["status"] == "pending_approval" and card is not None
    assert store.count_unread_notifications(owner) == 1
    # Approved save: notification is deferred, not unread early.
    pinned = {**args, "promise_id": row["id"],
              "expected_title": row["title"], "expected_due_at": due}
    out = execute_local_tool(store, owner, "followup.reschedule",
                             pinned, NOW)["result"]
    assert out["due_at"] == moved_to
    notes = store.list_notifications(owner)
    assert len(notes) == 1
    assert notes[0]["status"] == "snoozed"
    assert notes[0]["due_at"] == moved_to
    assert store.count_unread_notifications(owner) == 0
    # Before the chosen time the scheduler delivers nothing.
    early = store.deliver_due(owner, moved_to - 60)
    assert early["notifications"] == [] and early["claimed"] == []
    # At the intended time exactly one delivery, correct final state.
    delivered = store.deliver_due(owner, moved_to)
    assert len(delivered["notifications"]) == 1
    assert delivered["notifications"][0]["due_at"] == moved_to
    assert delivered["notifications"][0]["status"] == "unread"
    assert store.count_unread_notifications(owner) == 1
    occurrences = store.list_task_occurrences(owner, task["id"])
    assert len(occurrences) == 1
    assert float(occurrences[0]["due_at"]) == moved_to
    assert occurrences[0]["status"] == "fired"
    assert store.get_task(owner, task["id"])["status"] == "fired"
    again = store.deliver_due(owner, moved_to)
    assert again["notifications"] == [] and again["claimed"] == []
    assert len(store.list_notifications(owner)) == 1


def test_second_reschedule_preserves_deferred_delivery(tmp_path):
    # Regression (review round 6): a fired one-time reminder
    # rescheduled once, whose new time then passes without the
    # scheduler running, shows missed again and can be rescheduled
    # a second time.  That second move turned the deferred
    # notification unread before the final due time and the
    # scheduler delivered nothing at the final time.  Deferred
    # delivery must survive the second move: exactly one delivery
    # at the final time, no early unread.
    from types import SimpleNamespace

    from rex.service import RexService

    store, owner, _ = _store_with_users(tmp_path)
    service = RexService.__new__(RexService)
    service.store = store
    due = NOW - 7200.0
    first_move = NOW + 3600.0
    second_now = first_move + 1800.0
    final_move = second_now + 7200.0
    task = _seed(store, owner, due=due)
    fired = store.deliver_due(owner, due)
    assert len(fired["notifications"]) == 1
    # First reschedule defers the notification to first_move.
    row = _visible(store, owner, NOW)[0]
    pinned = {"query": "أتصل بأمي", "new_due_at": first_move,
              "promise_id": row["id"], "expected_title": row["title"],
              "expected_due_at": due}
    out = execute_local_tool(store, owner, "followup.reschedule",
                             pinned, NOW)["result"]
    assert out["due_at"] == first_move
    assert store.count_unread_notifications(owner) == 0
    # first_move passes without the scheduler running: the item
    # shows missed again at second_now.
    row = _visible(store, owner, second_now)[0]
    assert float(row["due_at"]) == first_move
    # Second reschedule through review + approved save.
    args = {"query": "أتصل بأمي", "new_due_at": final_move}
    item, card = service._review_model_proposal(
        owner,
        SimpleNamespace(tool="followup.reschedule", arguments=dict(args),
                        reason_ar="انقل الفائت مرة تانية"),
        second_now,
    )
    assert item["status"] == "pending_approval" and card is not None
    pinned = {**args, "promise_id": row["id"],
              "expected_title": row["title"],
              "expected_due_at": first_move}
    out = execute_local_tool(store, owner, "followup.reschedule",
                             pinned, second_now)["result"]
    assert out["due_at"] == final_move
    notes = store.list_notifications(owner)
    assert len(notes) == 1
    assert notes[0]["status"] == "snoozed"
    assert notes[0]["due_at"] == final_move
    assert store.count_unread_notifications(owner) == 0
    # Before the final time the scheduler delivers nothing.
    early = store.deliver_due(owner, final_move - 60)
    assert early["notifications"] == [] and early["claimed"] == []
    # At the final time exactly one delivery, correct final state.
    delivered = store.deliver_due(owner, final_move)
    assert len(delivered["notifications"]) == 1
    assert delivered["notifications"][0]["due_at"] == final_move
    assert delivered["notifications"][0]["status"] == "unread"
    assert store.count_unread_notifications(owner) == 1
    occurrences = store.list_task_occurrences(owner, task["id"])
    assert len(occurrences) == 1
    assert float(occurrences[0]["due_at"]) == final_move
    assert occurrences[0]["status"] == "fired"
    assert store.get_task(owner, task["id"])["status"] == "fired"
    again = store.deliver_due(owner, final_move)
    assert again["notifications"] == [] and again["claimed"] == []
    assert len(store.list_notifications(owner)) == 1
